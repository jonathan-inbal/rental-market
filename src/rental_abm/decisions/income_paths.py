"""Locate reversals of utility as the monthly income increment varies.

This module supplies candidate boundaries. Bargaining and matched welfare
evaluate their own original utility at those boundaries and solve for levels.
"""
from dataclasses import dataclass
from math import exp, fsum, inf, log

from scipy.optimize import brentq

from ..moving_cost import MINIMUM_SPENDING_SHARE


@dataclass(frozen=True, slots=True)
class IncomePeriod:
    """Over a constant segment of the lease, total income is base + x."""
    base: float
    bills: float
    spending: float
    reference: float
    amenity: float
    exponent: float
    commute: float
    commute_scale: float  # sensitivity / reference income
    center: float
    lower: float
    upper: float
    knot: float
    quality_scale: float  # amplitude / (condition + softness)
    moving: float = 0.
    discount: float = 1.

    def kinks(self):
        if self.moving:
            yield self.bills + self.moving / (1 - MINIMUM_SPENDING_SHARE) - self.base
        if self.quality_scale:
            yield self.reference * exp(self.knot) - self.base
            at_knot = self.center + self.lower * self.knot
            for bound in (1., 10.):
                if bound <= at_knot and self.lower:
                    z = (bound - self.center) / self.lower
                elif bound > at_knot and self.upper:
                    z = self.knot + (bound - at_knot) / self.upper
                else:
                    continue
                if z < 709:
                    yield self.reference * exp(z) - self.base

    def derivative_terms(self, x):
        """Yield (shift, power, multiplier) for each term in dU/dx.

        Between adjacent kinks, the center is linear in log income or
        constant. The moving-cost floor also has a simple log derivative.
        """
        y = self.base + x
        move = self.moving if (y - self.bills) * (1 - MINIMUM_SPENDING_SHARE) > self.moving else 0.
        yield self.base - self.bills - move, -1., self.spending
        if self.amenity and self.exponent:
            yield self.base, self.exponent - 1., self.amenity * self.exponent / self.reference**self.exponent
        if self.commute and self.commute_scale:
            yield self.base + 1 / self.commute_scale, -1., -self.commute
        if self.quality_scale:
            z = log(y / self.reference)
            raw = self.center + self.lower * min(z, self.knot) + self.upper * max(0., z-self.knot)
            if 1. < raw < 10.:
                slope = self.lower if z < self.knot else self.upper
                yield self.base, -1., -self.quality_scale * slope


def _power(x, power):
    if power == 0:
        return 1.
    if power == -1:
        return 1. / x if x > 0 else inf
    return x**power if x > 0 else (0. if power > 0 else inf)


def _turns(terms, left, right, tolerance):
    """Isolate stationary points without assuming one peak or sampling a grid.

    Each signed power and its derivative is monotone on this open interval.
    Summing their endpoint ranges bounds U' and U'' even for several distinct
    income streams. A fixed sign of U'' permits at most one crossing of U'.
    """
    def slope(x):
        return fsum(c * _power(x + shift, p) for shift, p, c in terms)

    stack = [(left, right)]
    while stack:
        a, b = stack.pop()
        low = high = low2 = high2 = 0.
        for shift, p, c in terms:
            u, v = a + shift, b + shift
            f, g = c * _power(u, p), c * _power(v, p)
            low += min(f, g)
            high += max(f, g)
            if p:
                f, g = c * p * _power(u, p-1), c * p * _power(v, p-1)
                low2 += min(f, g)
                high2 += max(f, g)
        if low >= 0 or high <= 0:
            continue
        mid = (a + b) / 2
        if b-a <= tolerance or mid in (a, b):
            yield mid
        elif low2 >= 0 or high2 <= 0:
            sa, sb = slope(a), slope(b)
            if sa == 0:
                yield a
            if sb == 0:
                yield b
            if sa < 0 < sb or sb < 0 < sa:
                yield brentq(slope, a, b, xtol=tolerance)
        else:
            if slope(mid) == 0:
                yield mid
            stack.extend(((a, mid), (mid, b)))


def income_breakpoints(periods, low, high, tolerance):
    """Interior thresholds and turns in monthly dollars, in ascending order."""
    low = max(low, max(p.bills - p.base for p in periods))
    if low >= high:
        return ()
    cuts = {x for p in periods for x in p.kinks() if low < x < high}
    edges = [low, *sorted(cuts), high]
    for left, right in zip(edges, edges[1:]):
        combined = {}
        mid = (left + right) / 2
        for period in periods:
            for shift, power, c in period.derivative_terms(mid):
                key = (shift, power)
                combined[key] = combined.get(key, 0.) + period.discount * c
        terms = [(shift, power, c) for (shift, power), c in combined.items() if c]
        cuts.update(_turns(terms, left, right, tolerance))
    return tuple(sorted(x for x in cuts if low < x < high))
