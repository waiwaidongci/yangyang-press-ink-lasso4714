"""Shared return-ink buckets: orders, allocation, pickups and receipts.

The workflow in one place:

* Several mixing orders share one bucket of return ink.
* An order offers trial grades; the approved run's calibration estimates each
  grade's density from its trial measurements.
* :func:`plan` keeps as many orders as fit in the bucket, choosing qualifying
  usage amounts, and leaves the remainder for re-planning.
* A pickup claims ink for one order and reserves it before weighing, so claimed
  ink is unavailable to concurrent pickups even while its receipt is late.
* A receipt reports the cumulative weighed amount and measured values; the
  bucket is deducted by actuals and the plan is recomputed from the remainder,
  mixing unqualified original orders with any new ones.
"""
from decimal import Decimal

from src.database import pool
from src.domain import allocation
from src.domain.prediction import predict_density
from src.enums import Verdict
from src.errors import Problem
from src.models import audit, ink, reviews, runs


# Rounding tolerance when comparing stored numeric values.
EPS = 1e-9


def _floats(record):
    return {key: float(value) if isinstance(value, Decimal) else value for key, value in record.items()}


def _bucket(conn, bucket_id, lock=False):
    bucket = ink.retrieve_bucket(conn, bucket_id, lock=lock)
    if bucket is None:
        raise Problem(404, "bucket_missing", "Return-ink bucket was not found.")
    return bucket


def _approved_calibration(conn, run_id):
    status = runs.retrieve(conn, run_id)
    if status is None:
        raise Problem(404, "run_missing", "Run was not found.")
    if status["state"] != "succeeded":
        raise Problem(409, "run_not_complete", "Density estimation requires a successful run.")
    review = reviews.retrieve(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "run_not_approved", "Density estimation requires an approved model.")
    stored = runs.calibration(conn, run_id)
    if stored is None:
        raise Problem(409, "calibration_missing", "The approved run has no stored calibration.")
    return stored["model"]


def create_bucket(data, actor_id):
    with pool.connection() as conn:
        if ink.bucket_by_name(conn, data.name) is not None:
            raise Problem(409, "bucket_name_conflict", "That bucket name already exists.")
        item = ink.insert_bucket(conn, data.name, data.capacity_ml, actor_id)
        audit.record(conn, actor_id, "ink.bucket_created", item["id"], {"name": data.name, "capacity_ml": float(data.capacity_ml)})
    return _floats(item)


def list_buckets(limit, offset):
    with pool.connection() as conn:
        return [_floats(item) for item in ink.latest_buckets(conn, limit, offset)]


def create_order(data, actor_id):
    with pool.connection() as conn:
        bucket = _bucket(conn, data.bucket_id)
        model = _approved_calibration(conn, data.run_id)
        labels = [grade.label for grade in data.grades]
        if len(set(labels)) != len(labels):
            raise Problem(422, "duplicate_grade", "Grade labels must be unique within an order.")
        try:
            prepared = [
                (grade, predict_density(model, grade.measurements.model_dump()))
                for grade in data.grades
            ]
        except ValueError as error:
            raise Problem(422, "invalid_measurements", str(error)) from None
        if not any(allocation.within(density, data.target_density, data.tolerance) for _, density in prepared):
            raise Problem(422, "no_qualifying_grade", "No grade is predicted inside the target density band.")
        if ink.order_by_name(conn, bucket["id"], data.name) is not None:
            raise Problem(409, "order_name_conflict", "That order name already exists in this bucket.")
        order = ink.insert_order(
            conn, bucket["id"], data.run_id, data.name, data.target_density, data.tolerance, actor_id,
        )
        for grade, density in prepared:
            ink.insert_grade(conn, order["id"], grade.label, grade.amount_ml, density, grade.measurements.model_dump())
        audit.record(conn, actor_id, "ink.order_created", order["id"], {
            "bucket_id": str(bucket["id"]), "run_id": str(data.run_id), "grades": len(prepared),
        })
        return _order_detail(conn, order)


def _order_detail(conn, order):
    return {**_floats(order), "grades": [_floats(grade) for grade in ink.grades_for_order(conn, order["id"])]}


def order(order_id):
    with pool.connection() as conn:
        record = ink.retrieve_order(conn, order_id)
        if record is None:
            raise Problem(404, "order_missing", "Mixing order was not found.")
        return _order_detail(conn, record)


def _candidate_orders(conn, bucket_id):
    """Open orders that are neither fulfilled nor already holding a weighing claim."""
    pending = {
        str(row["order_id"])
        for row in conn.execute(
            "SELECT order_id FROM ink_pickups WHERE bucket_id=%s AND status='pending'", (bucket_id,),
        )
    }
    candidates = []
    for record in ink.orders_for_bucket(conn, bucket_id):
        if record["fulfilled_at"] is not None or str(record["id"]) in pending:
            continue
        grades = ink.grades_for_order(conn, record["id"])
        candidates.append({
            "id": record["id"],
            "name": record["name"],
            "target_density": record["target_density"],
            "tolerance": record["tolerance"],
            "options": [
                {"grade": grade["label"], "amount_ml": grade["amount_ml"], "predicted_density": grade["predicted_density"]}
                for grade in grades
            ],
        })
    return candidates


def _plan(conn, bucket):
    usage = ink.bucket_usage(conn, bucket["id"])
    result = allocation.plan(
        float(bucket["capacity_ml"]), float(usage["consumed_ml"]), float(usage["reserved_ml"]),
        _candidate_orders(conn, bucket["id"]),
    )
    return {
        "bucket_id": bucket["id"],
        "capacity_ml": float(bucket["capacity_ml"]),
        "consumed_ml": round(float(usage["consumed_ml"]), 3),
        "reserved_ml": round(float(usage["reserved_ml"]), 3),
        **result,
    }


def plan(bucket_id):
    with pool.connection() as conn:
        bucket = _bucket(conn, bucket_id)
        return _plan(conn, bucket)


def claim_pickup(bucket_id, data, actor_id):
    """Reserve ink for one order before it is weighed, never beyond capacity."""
    with pool.connection() as conn:
        # The bucket row serializes concurrent pickups so their reservations cannot
        # together exceed the bucket.
        bucket = _bucket(conn, bucket_id, lock=True)
        order = ink.retrieve_order(conn, data.order_id, lock=True)
        if order is None or order["bucket_id"] != bucket["id"]:
            raise Problem(404, "order_missing", "Mixing order was not found in this bucket.")
        if order["fulfilled_at"] is not None:
            raise Problem(409, "order_fulfilled", "This order is already formed.")
        if ink.pending_pickup(conn, order["id"]) is not None:
            raise Problem(409, "pickup_pending", "This order already has ink at the scale.")
        grade = ink.retrieve_grade(conn, order["id"], data.grade)
        if grade is None:
            raise Problem(404, "grade_missing", "Trial grade was not found for this order.")
        if not allocation.within(grade["predicted_density"], order["target_density"], order["tolerance"]):
            raise Problem(422, "grade_not_qualifying", "That grade is predicted outside the target density band.")
        amount = float(data.amount_ml) if data.amount_ml is not None else float(grade["amount_ml"])
        if amount > float(grade["amount_ml"]) + EPS:
            raise Problem(422, "amount_exceeds_grade", "Requested amount exceeds that grade's trial usage.")
        usage = ink.bucket_usage(conn, bucket["id"])
        available = float(bucket["capacity_ml"]) - float(usage["consumed_ml"]) - float(usage["reserved_ml"])
        if amount > available + EPS:
            raise Problem(409, "bucket_exhausted", "The bucket does not have enough ink for this pickup.")
        pickup = ink.insert_pickup(conn, bucket["id"], order["id"], grade["id"], round(amount, 3), actor_id)
        audit.record(conn, actor_id, "ink.pickup_claimed", pickup["id"], {
            "bucket_id": str(bucket["id"]), "order_id": str(order["id"]), "grade": grade["label"], "reserved_ml": round(amount, 3),
        })
        return _floats(pickup)


def receive(bucket_id, data, receipt_key, actor_id):
    """Apply a weighing receipt, deduct by actuals, then re-plan the remainder.

    The receipt reports the cumulative weighed amount for its pickup, so a retry
    with the same key is a no-op and never double-deducts.
    """
    with pool.connection() as conn:
        bucket = _bucket(conn, bucket_id, lock=True)
        pickup = ink.retrieve_pickup(conn, data.pickup_id, lock=True)
        if pickup is None or pickup["bucket_id"] != bucket["id"]:
            raise Problem(404, "pickup_missing", "Pickup was not found in this bucket.")
        order = ink.retrieve_order(conn, pickup["order_id"])
        stored = runs.calibration(conn, order["run_id"])
        if stored is None:
            raise Problem(409, "calibration_missing", "The order's run has no stored calibration.")
        try:
            predicted = predict_density(stored["model"], data.measurements.model_dump())
        except ValueError as error:
            raise Problem(422, "invalid_measurements", str(error)) from None

        key = receipt_key or str(data.pickup_id)
        if data.actual_ml > pickup["reserved_ml"] + Decimal("0.0005"):
            raise Problem(422, "over_reserved", "Weighed amount exceeds the reserved amount.")
        if pickup["status"] == "received" and ink.retrieve_receipt(conn, pickup["id"], key) is None:
            raise Problem(409, "pickup_received", "This pickup was already weighed with a different receipt key.")
        created = ink.insert_receipt(
            conn, pickup["id"], key, data.actual_ml, data.measurements.model_dump(), predicted,
        )
        if created is None:
            existing = ink.retrieve_receipt(conn, pickup["id"], key)
            if existing["actual_ml"] != Decimal(str(data.actual_ml)):
                raise Problem(409, "receipt_conflict", "This receipt key was already used with a different amount.")
            return _receipt_response(conn, bucket, existing, ink.retrieve_pickup(conn, pickup["id"]), replayed=True)

        updated = ink.mark_received(conn, pickup["id"], data.actual_ml)
        formed = allocation.within(predicted, order["target_density"], order["tolerance"])
        if formed:
            ink.mark_fulfilled(conn, order["id"], pickup["id"])
        else:
            # A later receipt that falls outside the band returns the order to the
            # re-planning pool; its weighed ink stays consumed.
            ink.unfulfill(conn, order["id"], pickup["id"])
        audit.record(conn, actor_id, "ink.receipt_recorded", created["id"], {
            "bucket_id": str(bucket["id"]), "order_id": str(order["id"]),
            "actual_ml": float(data.actual_ml), "predicted_density": predicted, "formed": formed,
        })
        return _receipt_response(conn, bucket, created, updated, replayed=False)


def _receipt_response(conn, bucket, receipt, pickup, replayed):
    order = ink.retrieve_order(conn, pickup["order_id"])
    formed = order["fulfilled_at"] is not None
    return {
        "receipt": _floats(receipt),
        "pickup": _floats(pickup),
        "formed": formed,
        "replayed": replayed,
        "plan": _plan(conn, bucket),
    }


def handoff(bucket_id):
    """Shift handoff list: actual weighed amounts and predicted densities.

    Only orders whose weighed density is inside the band count as formed.
    """
    with pool.connection() as conn:
        bucket = _bucket(conn, bucket_id)
        entries = []
        for record in ink.orders_for_bucket(conn, bucket["id"]):
            received = [
                item for item in ink.received_pickups(conn, bucket["id"])
                if item["order_id"] == record["id"]
            ]
            actual = sum(float(item["actual_ml"]) for item in received)
            densities = []
            for item in received:
                receipts = ink.receipts_for_pickup(conn, item["id"])
                if receipts:
                    densities.append(float(receipts[-1]["predicted_density"]))
            predicted = densities[-1] if densities else None
            formed = record["fulfilled_at"] is not None
            entries.append({
                "order_id": record["id"],
                "name": record["name"],
                "target_density": float(record["target_density"]),
                "tolerance": float(record["tolerance"]),
                "actual_ml": round(actual, 3),
                "predicted_density": None if predicted is None else round(predicted, 6),
                "formed": formed,
            })
        return {
            "bucket_id": bucket["id"],
            "capacity_ml": float(bucket["capacity_ml"]),
            "entries": entries,
            "formed_count": sum(1 for entry in entries if entry["formed"]),
        }
