"""Queries for shared return-ink buckets, mixing orders, pickups and receipts."""

from uuid import uuid4

from psycopg.types.json import Jsonb


BUCKET_SUMMARY = "id, name, capacity_ml, created_at"
ORDER_SUMMARY = (
    "id, bucket_id, run_id, name, target_density, tolerance, fulfilled_at, fulfilled_pickup_id, created_at"
)
PICKUP_SUMMARY = (
    "id, bucket_id, order_id, grade_id, reserved_ml, actual_ml, status, created_at, received_at"
)


def insert_bucket(conn, name, capacity_ml, actor_id):
    return conn.execute(
        f"""INSERT INTO ink_buckets(id,name,capacity_ml,created_by) VALUES (%s,%s,%s,%s)
        RETURNING {BUCKET_SUMMARY}""",
        (uuid4(), name, capacity_ml, actor_id),
    ).fetchone()


def bucket_by_name(conn, name):
    return conn.execute("SELECT id FROM ink_buckets WHERE name=%s", (name,)).fetchone()


def order_by_name(conn, bucket_id, name):
    return conn.execute(
        "SELECT id FROM ink_orders WHERE bucket_id=%s AND name=%s", (bucket_id, name),
    ).fetchone()


def retrieve_bucket(conn, bucket_id, lock=False):
    statement = "SELECT * FROM ink_buckets WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (bucket_id,)).fetchone()


def latest_buckets(conn, limit, offset):
    return conn.execute(
        f"SELECT {BUCKET_SUMMARY} FROM ink_buckets ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def insert_order(conn, bucket_id, run_id, name, target_density, tolerance, actor_id):
    return conn.execute(
        f"""INSERT INTO ink_orders(id,bucket_id,run_id,name,target_density,tolerance,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING {ORDER_SUMMARY}""",
        (uuid4(), bucket_id, run_id, name, target_density, tolerance, actor_id),
    ).fetchone()


def insert_grade(conn, order_id, label, amount_ml, predicted_density, measurements):
    return conn.execute(
        """INSERT INTO ink_order_grades(id,order_id,label,amount_ml,predicted_density,measurements)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING id, order_id, label, amount_ml, predicted_density, measurements""",
        (uuid4(), order_id, label, amount_ml, predicted_density, Jsonb(measurements)),
    ).fetchone()


def retrieve_order(conn, order_id, lock=False):
    statement = "SELECT * FROM ink_orders WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (order_id,)).fetchone()


def orders_for_bucket(conn, bucket_id):
    return conn.execute(
        f"SELECT {ORDER_SUMMARY} FROM ink_orders WHERE bucket_id=%s ORDER BY created_at, id",
        (bucket_id,),
    ).fetchall()


def grades_for_order(conn, order_id):
    return conn.execute(
        """SELECT id, order_id, label, amount_ml, predicted_density, measurements
        FROM ink_order_grades WHERE order_id=%s ORDER BY amount_ml, label""",
        (order_id,),
    ).fetchall()


def retrieve_grade(conn, order_id, label):
    return conn.execute(
        """SELECT id, order_id, label, amount_ml, predicted_density, measurements
        FROM ink_order_grades WHERE order_id=%s AND label=%s""",
        (order_id, label),
    ).fetchone()


def pending_pickup(conn, order_id):
    return conn.execute(
        "SELECT id FROM ink_pickups WHERE order_id=%s AND status='pending'", (order_id,),
    ).fetchone()


def bucket_usage(conn, bucket_id):
    """Material consumed by received pickups plus material reserved by pending ones."""
    return conn.execute(
        """SELECT
            COALESCE(SUM(actual_ml) FILTER (WHERE status='received'), 0) AS consumed_ml,
            COALESCE(SUM(reserved_ml) FILTER (WHERE status='pending'), 0) AS reserved_ml,
            COALESCE(SUM(actual_ml), 0) AS drawn_ml
        FROM ink_pickups WHERE bucket_id=%s""",
        (bucket_id,),
    ).fetchone()


def insert_pickup(conn, bucket_id, order_id, grade_id, reserved_ml, actor_id):
    return conn.execute(
        f"""INSERT INTO ink_pickups(id,bucket_id,order_id,grade_id,reserved_ml,created_by)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING {PICKUP_SUMMARY}""",
        (uuid4(), bucket_id, order_id, grade_id, reserved_ml, actor_id),
    ).fetchone()


def retrieve_pickup(conn, pickup_id, lock=False):
    statement = "SELECT * FROM ink_pickups WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (pickup_id,)).fetchone()


def mark_received(conn, pickup_id, actual_ml):
    return conn.execute(
        f"""UPDATE ink_pickups SET status='received', actual_ml=%s, received_at=now()
        WHERE id=%s AND status='pending' RETURNING {PICKUP_SUMMARY}""",
        (actual_ml, pickup_id),
    ).fetchone()


def mark_fulfilled(conn, order_id, pickup_id):
    return conn.execute(
        """UPDATE ink_orders SET fulfilled_at=now(), fulfilled_pickup_id=%s
        WHERE id=%s AND fulfilled_at IS NULL RETURNING id""",
        (pickup_id, order_id),
    ).fetchone()


def unfulfill(conn, order_id, pickup_id):
    return conn.execute(
        """UPDATE ink_orders SET fulfilled_at=NULL, fulfilled_pickup_id=NULL
        WHERE id=%s AND fulfilled_pickup_id=%s AND fulfilled_at IS NOT NULL RETURNING id""",
        (order_id, pickup_id),
    ).fetchone()


def insert_receipt(conn, pickup_id, receipt_key, actual_ml, measurements, predicted_density):
    return conn.execute(
        """INSERT INTO ink_receipts(id,pickup_id,receipt_key,actual_ml,measurements,predicted_density)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(pickup_id,receipt_key) DO NOTHING
        RETURNING id, pickup_id, receipt_key, actual_ml, measurements, predicted_density, created_at""",
        (uuid4(), pickup_id, receipt_key, actual_ml, Jsonb(measurements), predicted_density),
    ).fetchone()


def retrieve_receipt(conn, pickup_id, receipt_key):
    return conn.execute(
        """SELECT id, pickup_id, receipt_key, actual_ml, measurements, predicted_density, created_at
        FROM ink_receipts WHERE pickup_id=%s AND receipt_key=%s""",
        (pickup_id, receipt_key),
    ).fetchone()


def receipts_for_pickup(conn, pickup_id):
    return conn.execute(
        """SELECT id, pickup_id, receipt_key, actual_ml, measurements, predicted_density, created_at
        FROM ink_receipts WHERE pickup_id=%s ORDER BY created_at, id""",
        (pickup_id,),
    ).fetchall()


def received_pickups(conn, bucket_id):
    return conn.execute(
        f"""SELECT {PICKUP_SUMMARY} FROM ink_pickups
        WHERE bucket_id=%s AND status='received' ORDER BY received_at, id""",
        (bucket_id,),
    ).fetchall()
