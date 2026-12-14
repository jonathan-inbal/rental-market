"""Resolve buyouts without imposing income monotonicity on preferences."""
from functools import lru_cache

from scipy.optimize import brentq

from .valuation import minimum_ask


def split_surplus(ask, bid, tenant_share, *, context=None):
    if bid <= ask:
        return None
    return ask + tenant_share * (bid - ask)


def negotiate(value, stay, bid, points, rule, economy, context):
    """Try the ordinary split first, then the first continuous improving range."""
    value = lru_cache(maxsize=None)(value)
    tol = economy.root_tolerance
    goal = stay + economy.utility_tolerance
    ask = minimum_ask(value, stay, bid, tol, breakpoints=points)
    if ask is None:
        return None, None, None
    payment = rule(ask, bid, economy.bargaining_share, context=context)
    if payment is None or not points or value(payment) > goal:
        return ask, payment, None

    # A split can land in a gap between two acceptable payment ranges. Keep
    # the landlord's actual maximum and the minimum ask intact for accounting.
    path = (0., *points, bid)
    for i, peak in enumerate(path):
        if value(peak) <= goal:
            continue
        lo = 0. if not i else minimum_ask(value, goal, peak, tol, lower=path[i-1])
        hi = bid
        for left, right in zip(path[i:], path[i+1:]):
            if value(right) <= goal:
                hi = brentq(lambda p: value(p) - goal, left, right, xtol=tol)
                break
        interval = (max(ask, lo), hi)
        payment = rule(*interval, economy.bargaining_share, context=context)
        return ask, payment, interval
    return ask, None, None
