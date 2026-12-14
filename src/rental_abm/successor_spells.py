"""Discounted reletting after tenant turnover, including cuts and withdrawal of later spells."""
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .opening_rent import exceeds_wait_limit
from .landlord_calendar import retained_months
try:
    from ._calendar_accel import fill_spell_period
except ImportError:
    fill_spell_period = None
try:
    from ._calendar_accel import discount_bills
except ImportError:
    # An earlier build still supports the original recurrence.
    discount_bills = None


@dataclass
class Spell:
    rent: np.ndarray
    match: np.ndarray
    withdraw: np.ndarray
    next_cap: np.ndarray
    reserved: float


def _prices(opening, current, caps, factors):
    # The existing public quote can fall at milestones. Apply today's cost floor,
    # asking ceiling and the previous signed legal rent at the projected condition.
    initial = np.minimum(opening.rent, caps)
    floor = np.minimum(current.floor, caps)
    return np.minimum(current.quote_cap, np.maximum(floor, factors[:, None] * initial))


def _cap_levels(prices, offers, factors, permanent, generations):
    if not permanent:
        return np.array([np.inf])
    # A subsequent signed perpetual rent is itself the cap for its successor.
    # Merge floating-point paths equivalent to a billionth of a dollar.
    # Union and subtraction on the rounded prices avoid sorting the entire
    # accumulated set on every generation. Keep output and frontier ordered.
    levels = set(np.round(prices.ravel(), 9).tolist())
    frontier = np.array(sorted(levels))
    for _ in range(generations):
        reachable = [_prices(first, current, frontier, factors).ravel()
                     for i, first in enumerate(offers) for current in offers[i:]]
        fresh = set(np.round(np.concatenate(reachable), 9).tolist()) - levels
        if not fresh:
            break
        levels.update(fresh)
        frontier = np.array(sorted(fresh))
    return np.array(sorted(levels))


def _spell(opening, current, caps, factors, deadline, limit, permanent):
    rent = _prices(opening, current, caps, factors)
    feasible = np.minimum(current.floor, caps) <= current.quote_cap
    match = np.asarray(current.probability(rent), dtype=float) * feasible
    match = np.broadcast_to(match, rent.shape)
    # Additional unpaid months if the owner continues to list, including a
    # reserved match's one-month delay. After the final cut the hazard is constant.
    fail = 1 - match[-1]
    wait = np.divide(fail, match[-1], out=np.full_like(fail, np.inf), where=match[-1]>0)
    withdraw = np.zeros_like(rent, dtype=bool)
    # Earlier ages never trigger withdrawal. No later state reads their wait.
    for age in range(len(factors)-1, deadline-1, -1):
        if age < len(factors)-1:
            wait = np.multiply(1-match[age], 1+wait, out=np.zeros_like(wait), where=match[age]<1)
        withdraw[age] = exceeds_wait_limit(wait + current.reserved_share, limit)
    # Unreachable boundary states at the maximum possible number of turnovers
    # have zero continuation inside the finite horizon.
    indices = (np.minimum(np.searchsorted(caps, np.round(rent, 9)), len(caps)-1)
               if permanent else np.zeros(rent.shape, dtype=np.intp))
    return Spell(rent, match, withdraw, indices, current.reserved_share)


def successor_calendar(n, term, retention, discount, offers, caps, factors, deadline, limit, permanent, outside_bills):
    """Continuation from a signed home. Columns give rent and four withdrawal exposures.

    outside_bills gives the monthly active exposure, indexed active exposure,
    fixed upkeep basis and operating costs saved by withdrawing. Values are
    discounted to the relevant signing date. The initial household's own rent
    is added separately, since several opening quotes share this calendar.
    """
    paying = retained_months(n, term, retention, discount)
    future = np.zeros((n+term+2, len(caps), 5))
    opening_values = np.zeros_like(future)
    outside = np.zeros((n+1, 4))
    if (discount_bills is not None and outside_bills.shape == (n, 4) and
            outside_bills.dtype == np.float64 and outside_bills.flags.c_contiguous and outside_bills.flags.aligned):
        discount_bills(outside_bills, outside, discount)
    else:
        for t in range(n-1, -1, -1):
            outside[t] = discount * (outside_bills[t] + outside[t+1])
    if fill_spell_period is None:
        next_age = np.minimum(np.arange(len(factors))+1, len(factors)-1)
    awaiting = np.zeros((len(offers), len(factors), len(caps), 5))
    expiry_discount = discount**term
    for j in range(len(offers)-1, -1, -1):
        live = offers[j]
        terms = [_spell(opening, live, caps, factors, deadline, limit, permanent) for opening in offers[:j+1]]
        end = offers[j+1].start if j+1 < len(offers) else n
        if fill_spell_period is not None:
            packed = np.empty((len(terms), len(factors), len(caps), 4))
            for i, spell in enumerate(terms):
                packed[i, :, :, 0] = spell.rent
                packed[i, :, :, 1] = spell.match
                packed[i, :, :, 2] = spell.withdraw
                packed[i, :, :, 3] = spell.next_cap
            fill_spell_period(paying, outside, future, opening_values, awaiting, packed, live.start, end,
                              term, discount, retention, live.reserved_share)
            continue
        for t in range(end-1, live.start-1, -1):
            future[t] = expiry_discount * (retention*future[t+term] +
                                           (1-retention)*discount*opening_values[t+term+1])
            for i, spell in enumerate(terms):
                s = spell.reserved
                after = (1-s)*future[t] + s*discount*future[t+1]
                collected = after[spell.next_cap]
                collected[:, :, 0] += spell.rent*((1-s)*paying[t] + s*discount*paying[t+1])
                match = spell.match[:, :, None]
                value = match*collected + (1-match)*discount*awaiting[i][next_age]
                if spell.withdraw.any():
                    value[spell.withdraw, 0] = 0.
                    value[spell.withdraw, 1:] = outside[t]
                awaiting[i] = value
            opening_values[t] = awaiting[j][0]
    return future[:n+1]


@lru_cache(maxsize=128)
def _markdown_schedule(n, deadline, stages):
    """Prices are mutable per unit. The age multipliers only depend on the rule."""
    ages = np.arange(min(n, max(deadline, *(age for age, _ in stages)))+1)
    factors = np.ones(len(ages))
    for age, rate in stages:
        factors[ages >= age] *= 1-rate
    distinct = np.unique(factors)
    factors.flags.writeable = distinct.flags.writeable = False
    return factors, distinct


def signed_spell_cash(mass, prices, n, term, retention, discount, reserved, permanent, offers,
                      pricing, outside_bills, cache):
    """Average the cash of immediate and reserved signatures over the first-match distribution."""
    paying = retained_months(n, term, retention, discount)
    result = np.zeros((prices.shape[1], 5))
    if not n or not len(mass):
        return result.T
    stages = pricing.markdown_milestones
    deadline = pricing.vacancy_deadline_months
    factors, distinct = _markdown_schedule(n, deadline, tuple(stages))
    future = None
    if n > term+1 and retention < 1 and offers:
        key = (n, tuple((o.start, o.rent, o.floor, o.quote_cap) for o in offers),
               outside_bills[0].tobytes(), tuple(np.unique(prices)) if permanent else ())
        if key not in cache:
            caps = _cap_levels(prices, offers, distinct, permanent, n//term+1)
            future = successor_calendar(n, term, retention, discount, offers, caps, factors, deadline,
                                        pricing.withdrawal_max_wait_months, permanent, outside_bills)
            cache[key] = caps, future
        caps, future = cache[key]
        index = np.searchsorted(caps, np.round(prices, 9)) if permanent else 0
    for lag, share in ((0, 1-reserved), (1, reserved)):
        if not share:
            continue
        t = np.arange(len(mass)) + lag
        weights = share*mass*(discount**t[:, None])
        result[:, 0] += (weights*prices*paying[t, None]).sum(axis=0)
        if future is not None:
            result += (weights[:, :, None]*future[t[:, None], index]).sum(axis=0)
    return result.T
