"""Allocation and pickup tests against a live PostgreSQL.

Skipped unless ``TEST_DATABASE_URL`` points at a disposable database. The same
URL must also be exported as ``DATABASE_URL`` so the application pool connects.
"""
import os
import threading
import uuid

import pytest

from src.database import migrate, pool


TEST_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture(scope="module", autouse=True)
def database():
    pool.open(wait=True)
    migrate()
    with pool.connection() as conn:
        conn.execute("TRUNCATE users CASCADE")
        analyst = conn.execute(
            "INSERT INTO users(id,username,role,password_hash) VALUES(%s,'analyst','analyst','x:y') RETURNING id",
            (uuid.uuid4(),),
        ).fetchone()["id"]
        dataset = conn.execute(
            """INSERT INTO datasets(id,name,checksum,rows,row_count,created_by)
            VALUES(%s,'d','0'*64,'[]',1,%s) RETURNING id""",
            (uuid.uuid4(), analyst),
        ).fetchone()["id"]
        run = conn.execute(
            """INSERT INTO runs(id,dataset_id,created_by,state,parameters,report,finished_at)
            VALUES(%s,%s,%s,'succeeded','{}','{}',now()) RETURNING id""",
            (uuid.uuid4(), dataset, analyst),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO reviews(run_id,reviewer_id,verdict,note) VALUES(%s,%s,'approve','approved for allocation')",
            (run, analyst),
        )
        # Constant density 1.6 so predicted values are easy to reason about.
        conn.execute(
            "INSERT INTO run_calibrations(run_id,model) VALUES(%s,%s)",
            (run, '{"retained":[],"scaler_mean":[],"scaler_scale":[],"coefficients":[],"intercept":1.6}'),
        )
        conn.execute(
            "UPDATE run_calibrations SET model=%s WHERE run_id=%s",
            ('{"retained":["viscosity_s"],"scaler_mean":[60],"scaler_scale":[1],"coefficients":[0],"intercept":1.6}', run),
        )
    yield {"actor": analyst, "run": run}
    pool.close()


MEASUREMENTS = {"viscosity_s": 62, "humidity_pct": 50, "ink_temp_c": 23,
                "press_speed": 6000, "return_flow_ml": 600, "mix_minutes": 20}


def _bucket(service, schema, actor, capacity):
    return service.create_bucket(schema.BucketInput(name=f"b-{uuid.uuid4().hex[:8]}", capacity_ml=capacity), actor)


def _order(service, schema, actor, run, bucket_id, name, amount, target=1.6, tolerance=0.05):
    return service.create_order(schema.OrderInput(
        bucket_id=bucket_id, run_id=run, name=name, target_density=target, tolerance=tolerance,
        grades=[schema.GradeInput(label="g", amount_ml=amount, measurements=schema.TrialMeasurement(**MEASUREMENTS))],
    ), actor)


def test_concurrent_pickups_never_over_reserve(database):
    from src.errors import Problem
    from src.schemas import ink as schema
    from src.services import ink as service

    actor, run = database["actor"], database["run"]
    bucket = _bucket(service, schema, actor, 100)
    orders = [_order(service, schema, actor, run, bucket["id"], f"o{i}", 40)["id"] for i in range(6)]

    outcomes = []
    lock = threading.Lock()

    def claim(oid):
        try:
            pickup = service.claim_pickup(bucket["id"], schema.PickupInput(order_id=oid, grade="g"), actor)
            with lock:
                outcomes.append(pickup["reserved_ml"])
        except Problem:
            with lock:
                outcomes.append(0)

    threads = [threading.Thread(target=claim, args=(oid,)) for oid in orders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(outcomes) <= 100
    assert len([value for value in outcomes if value]) == 2


def test_receipt_is_idempotent_and_rededucts_actuals(database):
    from src.schemas import ink as schema
    from src.services import ink as service

    actor, run = database["actor"], database["run"]
    bucket = _bucket(service, schema, actor, 200)
    order = _order(service, schema, actor, run, bucket["id"], "one", 80)
    pickup = service.claim_pickup(bucket["id"], schema.PickupInput(order_id=order["id"], grade="g"), actor)
    receipt = schema.ReceiptInput(pickup_id=pickup["id"], actual_ml=75, measurements=schema.TrialMeasurement(**MEASUREMENTS))

    first = service.receive(bucket["id"], receipt, "k", actor)
    second = service.receive(bucket["id"], receipt, "k", actor)

    assert first["replayed"] is False
    assert second["replayed"] is True
    assert first["formed"] is True
    assert service.plan(bucket["id"])["consumed_ml"] == 75


def test_late_receipt_returns_remainder_to_open_orders(database):
    from src.schemas import ink as schema
    from src.services import ink as service

    actor, run = database["actor"], database["run"]
    bucket = _bucket(service, schema, actor, 100)
    held = _order(service, schema, actor, run, bucket["id"], "held", 70)
    waiting = _order(service, schema, actor, run, bucket["id"], "waiting", 40)
    pickup = service.claim_pickup(bucket["id"], schema.PickupInput(order_id=held["id"], grade="g"), actor)

    # The claim reserves 70 ml, so the 40 ml order cannot be planned yet.
    assert service.plan(bucket["id"])["allocations"] == []

    receipt = schema.ReceiptInput(pickup_id=pickup["id"], actual_ml=50, measurements=schema.TrialMeasurement(**MEASUREMENTS))
    result = service.receive(bucket["id"], receipt, "late", actor)

    # Only 50 ml were used, so the remainder now serves the waiting order.
    assert [item["order_id"] for item in result["plan"]["allocations"]] == [waiting["id"]]
