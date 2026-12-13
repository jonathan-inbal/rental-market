"""Vacancy pricing over a finite landlord horizon, with end-of-month settlement."""
from dataclasses import dataclass
from functools import lru_cache
import math
import sys

from .listing_pressure import vacancy_features
from .information import information_rng


def posted_opening_rent(seed, unit_id, spell_start, target, floor, ceiling, spread):
    if not spread:
        return target
    low, high = max(floor, target*(1-spread)), min(ceiling, target*(1+spread))
    if low == high:
        return low
    return float(information_rng(seed, "opening-listing-price", unit_id, spell_start).uniform(low, high))


@lru_cache(maxsize=128)
def discount_schedule(horizon, monthly_rate):
    # Entry n is the PV of one dollar per month from month n+1 through H.
    discount = 1 / (1 + monthly_rate)
    tail = [0.] * (horizon + 1)
    for n in reversed(range(horizon)):
        tail[n] = tail[n + 1] + discount**(n + 1)
    return tuple(tail)


def rent_receipts_pv(rent, wait, tail):
    if wait >= len(tail) - 1:
        return 0.
    n = math.floor(wait)
    fraction = wait - n
    return rent * ((1 - fraction) * tail[n] + fraction * tail[n + 1])


def opening_hold_months(wait):
    # exp(log(3)) can exceed 3 by one ulp. An exact whole-month wait should
    # not add another full round of asking at the opening price.
    nearest = round(wait)
    months = nearest if abs(wait - nearest) <= 4 * math.ulp(wait) else math.ceil(wait)
    return max(1, months)


def exceeds_wait_limit(wait, limit):
    """Treat equality to numerical precision as a decision to keep listing."""
    return wait > limit + 8 * math.ulp(limit)


@dataclass(frozen=True)
class OpeningQuote:
    rent: float
    wait: float
    receipts_pv: float
    expenses_pv: float

    @property
    def net_pv(self):
        return self.receipts_pv - self.expenses_pv


@lru_cache(maxsize=128)
def grid_multipliers(low, high, points):
    if points == 1:
        return (low,)
    return tuple(low + (high - low) * i / (points - 1) for i in range(points))


def opening_quote(pricing, economy, base, quality, signals, cost, floor, ceiling, *, fixed_rent=None):
    """Compare feasible asks, or evaluate an already posted initialization quote."""
    horizon = pricing.opening_horizon_months
    discount = economy.monthly_discount_rate
    tail = discount_schedule(horizon, discount)
    expenses = cost * tail[0]
    reference = base if base > 0 else max(floor, fixed_rent or 0.)
    if reference <= 0:
        return OpeningQuote(0., 0., 0., expenses)
    age, rival_age, count, peer = signals
    features = vacancy_features(reference, reference, age, rival_age, count, peer or reference, quality)
    weights = pricing.opening_hazard_weights
    # A geometric lease-up hazard pays in the signing month. Its expected
    # number of completely vacant months is failure odds, (1-p)/p.
    log_wait_at_base = sum(w*x for w, x in zip(weights, features, strict=True))
    if fixed_rent is None:
        grid = grid_multipliers(pricing.grid_min_multiplier, pricing.grid_max_multiplier, pricing.grid_points)
        rents = sorted({min(ceiling, max(floor, reference*m)) for m in grid})
    else:
        rents = (fixed_rent,)
    best = None
    for rent in rents:
        log_wait = (log_wait_at_base + weights[1] * (math.log(rent) - math.log(reference))
                    if rent > 0 else -math.inf)
        wait = math.exp(min(log_wait, math.log(sys.float_info.max)))
        receipts = rent_receipts_pv(rent, wait, tail)
        # Expenses are identical for every candidate. This comparison also
        # preserves the lower-ask tie break when all candidates yield no rent.
        if best is None or receipts > best.receipts_pv:
            best = OpeningQuote(rent, wait, receipts, expenses)
    return best
