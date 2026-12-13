"""Double-precision income inversion for matched-policy welfare reports."""
import numpy as np

from ._metal_welfare import spending_hint
from .decisions.utility import centered_quality, quality_center


BUDGET_FIELDS = ("k", "b", "d", "time", "ref", "exponent", "sensitivity", "expense", "r")
QUALITY_FIELDS = ("quality", "center_intercept", "lower_slope", "upper_slope",
                  "log_knot", "quality_weight", "quality_softness")
# Limit temporary arrays for large cities and long reporting windows.
_ROWS_PER_BATCH = 131072


def _utility(terms, spending, *, error_margin=False):
    k, amenity, other, commute, reference, exponent, sensitivity, expenses, rent = terms[:9]
    total = spending + rent + expenses
    spending_value = k * np.log(spending)
    amenity_value = amenity * (total/reference)**exponent
    commute_cost = commute * np.log1p(sensitivity*total/reference)
    value = spending_value + amenity_value + other - commute_cost
    quality_value = 0.
    if len(terms) > 9:
        quality, intercept, lower, upper, knot, weight, softness = terms[9:]
        center = quality_center(intercept, lower, upper, knot, total/reference)
        quality_value = weight * centered_quality(quality, center, softness)
        value += quality_value
    if error_margin:
        scale = (1 + np.abs(spending_value) + np.abs(amenity_value) + np.abs(other)
                 + np.abs(commute_cost) + np.abs(quality_value))
        return value, 256 * np.finfo(float).eps * scale
    return value


def _bisect(terms, goal, low, high, rounds):
    for _ in range(rounds):
        mid = (low+high)/2
        short = _utility(terms, mid) < goal
        low, high = np.where(short, mid, low), np.where(short, high, mid)
    return low, high


def _hint_bracket(terms, goal, high, hint, rounds):
    hint = np.asarray(hint, dtype=float)
    k, amenity, _, commute, reference, exponent, sensitivity, expenses, rent = terms[:9]
    quality, _, lower, upper, _, weight, softness = terms[9:]
    # On these rows, c * dU/dc is bounded below by the left-hand margin.
    # A rent/expense offset only reduces the negative income derivatives.
    eligible = ((reference > 0) & (rent >= 0) & (expenses >= 0) & (exponent >= 0)
                & (amenity >= 0) & (commute >= 0) & (sensitivity >= 0) & (weight >= 0)
                & (quality + softness > 0) & np.isfinite(hint) & (hint > 0))
    with np.errstate(divide="ignore", invalid="ignore", over="ignore", under="ignore"):
        slope_cost = weight*np.maximum(0., np.maximum(lower, upper))/(quality+softness)
        eligible &= k - commute - slope_cost > 1e-8*np.maximum(1., np.abs(k))
        if not eligible.any():
            return None
        # Refine the inexpensive Metal estimate with two CPU utility evaluations.
        delta = hint * 4e-6
        lower_x, upper_x = hint-delta, hint+delta
        u0, u1 = _utility(terms, lower_x), _utility(terms, upper_x)
        estimate = lower_x + (goal-u0)*(upper_x-lower_x)/(u1-u0)
        # Recreate the original dyadic endpoints, including midpoint rounding.
        # This loop uses comparisons only. No monetary result comes from Metal.
        low, top = np.zeros_like(high), high
        for _ in range(rounds):
            mid = (low+top)/2
            below = mid < estimate
            low, top = np.where(below, mid, low), np.where(below, top, mid)
        u0, margin0 = _utility(terms, low, error_margin=True)
        u1, margin1 = _utility(terms, top, error_margin=True)
        valid = (eligible & np.isfinite(estimate) & ((low == 0) | (u0+margin0 < goal))
                 & ((top == high) | (u1-margin1 > goal)))
    if not valid.any():
        return None
    if not valid.all():
        # A near tie, an inaccurate GPU hint or a nonmonotone custom utility
        # gets every original double-precision decision for the skipped rounds.
        redo = ~valid
        subset = tuple(field[redo] for field in terms)
        low[redo], top[redo] = _bisect(subset, goal[redo], np.zeros(redo.sum()), high[redo], rounds)
    return low, top


def _solve_batch(terms, goal, initial_high):
    high = initial_high.copy()
    low = np.zeros_like(high)
    for _ in range(100):
        short = _utility(terms, high) < goal
        if not short.any():
            break
        high[short] *= 2
    else:
        raise ValueError("Could not bracket the income-equivalent comparison")
    rounds = 64
    if len(terms) > 9:
        hint = spending_hint(terms, high, goal)
        if hint is not None:
            prefix = 32
            bracket = _hint_bracket(terms, goal, high, hint, prefix)
            if bracket is not None:
                low, high = bracket
                rounds -= prefix
    low, high = _bisect(terms, goal, low, high, rounds)
    return (low+high)/2


def spending_for_utility(terms, goal, initial_high):
    """Invert the recorded bundle utility at the reference policy's utility."""
    if len(goal) <= _ROWS_PER_BATCH:
        return _solve_batch(terms, goal, initial_high)
    spending = np.empty_like(initial_high)
    for start in range(0, len(goal), _ROWS_PER_BATCH):
        rows = slice(start, start+_ROWS_PER_BATCH)
        spending[rows] = _solve_batch(tuple(field[rows] for field in terms), goal[rows], initial_high[rows])
    return spending
