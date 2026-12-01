"""Choose which mixing orders one shared return-ink bucket can serve.

An order may offer several trial grades. Each grade carries the amount of ink it
draws from the bucket and the density predicted by the approved model. A grade
qualifies when that density falls inside the order's target band. The plan picks
at most one qualifying grade per order so that as many orders as possible are
formed without going over the bucket, and among equally large plans uses the
least ink so the remainder stays available for re-planning.

Because every selected order is worth exactly one, and an order always uses its
smallest qualifying amount, this reduces to taking the cheapest order costs
first: the largest affordable prefix of costs is both the maximum count and, for
that count, the minimum total. The plan is therefore deterministic when costs
tie: earlier orders win.
"""
EPS = 1e-9


def within(value, target, tolerance):
    """True when a predicted density meets the order's target band."""
    return abs(float(value) - float(target)) <= float(tolerance) + EPS


def _cheapest_option(order):
    target = float(order["target_density"])
    tolerance = float(order["tolerance"])
    options = [
        option for option in order["options"]
        if within(option["predicted_density"], target, tolerance)
    ]
    if not options:
        return None
    return min(
        options,
        key=lambda option: (
            float(option["amount_ml"]),
            abs(float(option["predicted_density"]) - target),
            str(option["grade"]),
        ),
    )


def plan(capacity_ml, consumed_ml, reserved_ml, orders):
    """Allocate a bucket among open orders.

    ``consumed_ml`` is material already weighed out, ``reserved_ml`` is material
    claimed for weighing but not yet received. Both are removed from the
    capacity before anything is planned, so claims already taken to the scale
    keep their ink even while their receipt is late.
    """
    capacity = float(capacity_ml)
    available = capacity - float(consumed_ml) - float(reserved_ml)
    if available < 0:
        available = 0.0

    ranked = []
    unfulfilled = []
    for index, order in enumerate(orders):
        option = _cheapest_option(order)
        if option is None:
            unfulfilled.append(order["id"])
            continue
        ranked.append((float(option["amount_ml"]), index, order, option))
    ranked.sort(key=lambda item: (item[0], item[1]))

    allocations = []
    planned = 0.0
    for amount, _, order, option in ranked:
        if planned + amount <= available + EPS:
            planned += amount
            allocations.append({
                "order_id": order["id"],
                "name": order.get("name"),
                "grade": option["grade"],
                "amount_ml": round(amount, 3),
                "predicted_density": round(float(option["predicted_density"]), 6),
                "target_density": round(float(order["target_density"]), 6),
            })
        else:
            unfulfilled.append(order["id"])
    return {
        "available_ml": round(available, 3),
        "planned_ml": round(planned, 3),
        "allocations": allocations,
        "unfulfilled": unfulfilled,
    }
