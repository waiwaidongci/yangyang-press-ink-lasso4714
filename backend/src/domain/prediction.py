"""Estimate optical density from trial measurements with a fitted calibration.

The calibration is produced by :func:`src.domain.algorithm.evaluate` and stored
with the approved run, so later allocations reuse exactly the model a reviewer
approved instead of refitting it.
"""
import math


def predict_density(model, measurements):
    """Return the calibrated density for one set of measured process values."""
    retained = list(model["retained"])
    means = list(model["scaler_mean"])
    scales = list(model["scaler_scale"])
    coefficients = list(model["coefficients"])
    if not retained:
        raise ValueError("The calibration has no retained channel.")
    if not len(retained) == len(means) == len(scales) == len(coefficients):
        raise ValueError("The calibration is inconsistent with its retained channels.")
    total = float(model["intercept"])
    for channel, mean, scale, coefficient in zip(retained, means, scales, coefficients):
        if channel not in measurements:
            raise ValueError(f"Trial measurement is missing channel {channel}.")
        value = float(measurements[channel])
        scale = float(scale)
        if scale == 0.0:
            raise ValueError("The calibration contains a zero channel scale.")
        total += ((value - float(mean)) / scale) * float(coefficient)
    if not math.isfinite(total):
        raise ValueError("The calibration produced a non-finite density estimate.")
    return round(total, 6)
