import math

from src.domain import allocation
from src.domain.prediction import predict_density


def order(oid, target, tolerance, options):
    return {"id": oid, "name": oid, "target_density": target, "tolerance": tolerance, "options": options}


def grade(label, amount, density):
    return {"grade": label, "amount_ml": amount, "predicted_density": density}


def test_within_band_is_inclusive_with_tolerance_epsilon():
    assert allocation.within(0.5, 0.5, 0.0)
    assert allocation.within(0.52, 0.5, 0.02)
    assert not allocation.within(0.53, 0.5, 0.02)


def test_plan_picks_most_orders_not_most_ink():
    orders = [
        order("big", 1.0, 0.1, [grade("a", 60, 1.0)]),
        order("small-1", 1.0, 0.1, [grade("a", 20, 1.0)]),
        order("small-2", 1.0, 0.1, [grade("a", 20, 1.0)]),
        order("small-3", 1.0, 0.1, [grade("a", 20, 1.0)]),
    ]
    result = allocation.plan(70, 0, 0, orders)
    assert sorted(a["order_id"] for a in result["allocations"]) == ["small-1", "small-2", "small-3"]
    assert result["planned_ml"] == 60
    assert result["unfulfilled"] == ["big"]


def test_plan_uses_cheapest_qualifying_grade_per_order():
    orders = [
        order("o", 1.0, 0.01, [
            grade("bad", 10, 1.5),      # outside band, ignored even though cheapest
            grade("cheap", 15, 1.0),
            grade("rich", 25, 1.0),
        ]),
    ]
    result = allocation.plan(100, 0, 0, orders)
    assert result["allocations"][0]["grade"] == "cheap"
    assert result["allocations"][0]["amount_ml"] == 15


def test_reserved_and_consumed_ink_leave_capacity():
    orders = [order("o1", 1.0, 0.1, [grade("a", 40, 1.0)]),
              order("o2", 1.0, 0.1, [grade("a", 40, 1.0)])]
    # 30 consumed + 20 reserved => only 50 left, only one 40 ml order fits.
    result = allocation.plan(100, 30, 20, orders)
    assert len(result["allocations"]) == 1
    assert result["available_ml"] == 50
    assert result["unfulfilled"] == ["o2"]


def test_reserved_over_capacity_yields_nothing_but_no_negative():
    result = allocation.plan(100, 80, 40, [order("o", 1.0, 0.1, [grade("a", 10, 1.0)])])
    assert result["available_ml"] == 0
    assert result["allocations"] == []


def test_orders_without_qualifying_grade_are_unfulfilled():
    orders = [order("o", 1.0, 0.01, [grade("a", 10, 2.0)])]
    result = allocation.plan(100, 0, 0, orders)
    assert result["unfulfilled"] == ["o"]
    assert result["allocations"] == []


def test_tie_breaks_earlier_order():
    orders = [order("later", 1.0, 0.1, [grade("a", 50, 1.0)]),
              order("earlier", 1.0, 0.1, [grade("a", 50, 1.0)])]
    result = allocation.plan(50, 0, 0, orders)
    assert [a["order_id"] for a in result["allocations"]] == ["later"]


def test_zero_retained_calibration_is_rejected():
    model = {"retained": [], "scaler_mean": [], "scaler_scale": [], "coefficients": [], "intercept": 1.0}
    try:
        predict_density(model, {})
    except ValueError as error:
        assert "no retained channel" in str(error)
    else:
        raise AssertionError("expected ValueError")


def test_predict_density_matches_manual_ridge_math():
    model = {
        "retained": ["viscosity_s", "ink_temp_c"],
        "scaler_mean": [60.0, 23.0],
        "scaler_scale": [10.0, 4.0],
        "coefficients": [0.2, -0.28],
        "intercept": 1.55,
    }
    expected = 1.55 + ((70 - 60) / 10.0) * 0.2 + ((20 - 23) / 4.0) * -0.28
    assert math.isclose(predict_density(model, {"viscosity_s": 70, "ink_temp_c": 20}), round(expected, 6))


def test_predict_density_requires_channel_measurement():
    model = {"retained": ["viscosity_s"], "scaler_mean": [60.0], "scaler_scale": [10.0],
             "coefficients": [0.2], "intercept": 1.55}
    try:
        predict_density(model, {"ink_temp_c": 20})
    except ValueError as error:
        assert "viscosity_s" in str(error)
    else:
        raise AssertionError("expected ValueError")
