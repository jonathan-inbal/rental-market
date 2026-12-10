"""Public same-neighborhood inventory and a twelve-month vacancy forecast."""
from collections import defaultdict
import math
from scipy.special import expit


FEATURES = ("intercept", "log_ask_to_base", "log1p_own_age", "log1p_rival_mean_age",
            "log1p_rival_count", "log_base_to_rival_ask", "log_base_to_1500", "log_quality_to_5")


def vacancy_features(ask, base, own_age, mean_age, count, peer_price, quality, *, log=math.log, log1p=math.log1p):
    return (1., log(ask/base), log1p(own_age), log1p(mean_age), log1p(count),
            log(base/peer_price), log(base/1500.), log(quality/5.))


class LocalInventory:
    """Freeze all active listings before the first landlord quotes a price."""
    def __init__(self, units, month):
        self.areas = defaultdict(lambda: [0, 0, 0., 0])
        self.listings = {}
        for unit in units:
            age = 0 if unit.listing_start_month is None else max(0, month-unit.listing_start_month)
            price = unit.asking_rent if age and unit.last_listing_month == month-1 else 0.
            area = self.areas[unit.neighborhood_id]
            area[0] += 1
            area[1] += age
            area[2] += price
            area[3] += int(price > 0)
            self.listings[unit.id] = age, price

    def signals(self, unit, base):
        count, total_age, total_price, priced = self.areas[unit.neighborhood_id]
        # A prospective admission or released home may not have a current public listing.
        age, prior_price = self.listings.get(unit.id, (0, 0.))
        others = count - int(unit.id in self.listings)
        priced -= int(prior_price > 0)
        return (age, (total_age-age)/others if others else 0., others,
                (total_price-prior_price)/priced if priced else base)


def predicted_wait(weights, ask, base, signals, quality):
    if min(ask, base, signals[-1]) <= 0:
        return None
    x = vacancy_features(ask, base, *signals, quality)
    # Keep the same arithmetic for fitted NumPy scalars and JSON/TOML floats.
    index = 0.
    for weight, feature in zip(weights, x, strict=True):
        index += float(weight) * feature
    return float(12 * expit(index))


def discounted_months(month, last_quote, start, grace):
    """Hold opening quote for grace exposures, then mark down each month."""
    if start is None:
        return max(0, month-last_quote)
    return max(0, month-max(last_quote, start+grace-1))
