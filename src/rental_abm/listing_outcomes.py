"""Information-limited vacancy forecasts and independent choices of opening asks."""
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from scipy.special import expit, logit

from .information import information_rng


@lru_cache(maxsize=131072)
def spell_draw(seed, observer, unit, start):
    """A peer's listing stays visible (or invisible) across its entire advertising spell."""
    return float(information_rng(int(seed), "observed-spell", str(observer), str(unit),
                                 int(start) if start is not None else None).random())


@dataclass(frozen=True)
class LocalMatchRates:
    log_prices: tuple
    rates: tuple
    reserved_share: float
    anchor: float
    vacancy_gap: float
    price_weight: float

    def probability(self, ask):
        x = np.log(np.maximum(.01, ask))
        rates = np.interp(x, self.log_prices, self.rates)
        # A continuing ask can lie outside the new month's candidate range.
        # Extend the owner's prior slope there; an extreme price still carries a cost.
        if np.any(x < self.log_prices[0]) or np.any(x > self.log_prices[-1]):
            distance = x-np.clip(x, self.log_prices[0], self.log_prices[-1])
            return expit(logit(np.clip(rates, 1e-12, 1-1e-12))-self.price_weight*distance)
        return rates


def opening_menu(typical, floor, ceiling, spread):
    return np.clip([typical*(1-spread), typical, typical*(1+spread)], floor, ceiling)


def copy_rent(rents, qualities, target_quality, fallback, floor, ceiling):
    """A median of attainable rents, widening the local quality range only if empty."""
    for band in (1., 2.):
        matched = rents[np.abs(qualities-target_quality) <= band]
        if len(matched):
            return float(np.clip(np.median(matched), floor, ceiling)), len(matched)
    return fallback, 0


def quick_comparable_count(agreements, quality, ask, max_rounds):
    """Count distinct comparable apartments that achieved the proposed high ask promptly."""
    return len({uid for uid, q, rent, rounds in agreements
                if abs(q-quality) <= 1 and rent >= ask and 1 <= rounds <= max_rounds})


def decreasing_rates(probabilities, weights):
    """Pool adjacent price levels when sampling noise reverses the price ordering."""
    blocks = []
    for rate, weight in zip(probabilities, weights, strict=True):
        blocks.append([rate*weight, weight, 1])
        while len(blocks) > 1 and blocks[-2][0]/blocks[-2][1] < blocks[-1][0]/blocks[-1][1]:
            last = blocks.pop()
            blocks[-1] = [x+y for x,y in zip(blocks[-1], last, strict=True)]
    return tuple(float(s/w) for s,w,n in blocks for _ in range(n))


def posterior_match_rates(prices, knots, log_observed, qualities, target, matches, caps, base,
                          price_width, quality_width, prior_rounds):
    """Frequency of matching at each price knot, shrunk toward the owner's prior.

    The last axes index prices and the owner's ordered observations. Any leading
    rows are independent fits and can have different visibility and legal limits.
    """
    quality = np.exp(-.5*((qualities-target)/quality_width)**2)
    weights = quality[..., None, :] * np.exp(-.5*((knots[..., :, None]-log_observed[..., None, :])/price_width)**2)
    if caps is not None:
        weights *= prices[..., :, None] <= np.asarray(caps)[..., None, :]
    counts = weights.sum(axis=-1)
    successes = (weights @ matches[..., None])[..., 0]
    return (successes + prior_rounds*base)/(counts+prior_rounds), counts


def local_match_rates(prior, asks, floor, milestones, offered, qualities, matches, target_quality,
                      *, price_width, quality_width, prior_rounds, caps=None, extra_knots=(), with_support=False):
    """One Bernoulli trial per observed round, evaluated at that round's actual ask."""
    factors = np.cumprod([1.] + [1-rate for _,rate in milestones])
    prices = np.unique(np.maximum(.01, np.r_[np.maximum(floor, np.outer(asks, factors)).ravel(), extra_knots]))
    knots = np.log(prices)
    base = np.clip(prior.probability(np.exp(knots)), 1e-8, 1-1e-8)
    log_observed = np.log(np.maximum(.01, offered))
    rates, counts = posterior_match_rates(prices, knots, log_observed, qualities, target_quality,
        np.asarray(matches), caps, base, price_width, quality_width, prior_rounds)
    fit = LocalMatchRates(tuple(knots), decreasing_rates(rates, counts+prior_rounds), prior.reserved_share,
                          prior.anchor, prior.vacancy_gap, prior.weights[1])
    if with_support:
        return fit, tuple(counts[np.searchsorted(prices, np.maximum(.01, asks))])
    return fit


def market_prior(prior, peers, own, quality, asks, floor, pricing):
    return prior


def peer_history(prior, peers, own, quality, asks, floor, pricing):
    if not peers:
        return prior
    return local_match_rates(prior, asks, floor, pricing.markdown_milestones,
                             np.array([r.rent for r in peers]), np.array([r.quality for r in peers]),
                             np.array([r.matched for r in peers]), quality,
                             price_width=pricing.outcome_price_width, quality_width=pricing.outcome_quality_width,
                             prior_rounds=pricing.outcome_prior_rounds)


def unit_history(prior, peers, own, quality, asks, floor, pricing):
    # A completed unsuccessful round is evidence even at a binding cost floor.
    # Market-time exposure stops on a match, reservation or withdrawal.
    return peer_history(prior, (*peers, *own), (), quality, asks, floor, pricing)


VACANCY_FORECASTS = {"unit_history": unit_history, "peer_history": peer_history, "market_prior": market_prior}


def settle_listing_round(city):
    """Record only public search opportunities, distinguishing a reservation from rent collection."""
    reservations = {p.destination_id: p.destination_rent for p in (*city.pending, *city.pending_moves)
                    if p.destination_id is not None}
    for uid, post in city.posted_rents.get(city.month, {}).items():
        lease = city.leases.get(uid)
        unit = city.apartments[uid]
        if lease is not None or uid in reservations:
            post.matched = True
            post.agreed_rent = lease.rent if lease else reservations[uid]
        elif unit.on_market and unit.available_from <= city.month:
            post.matched = False


class ObservedRounds:
    """One row per completed listing round. Censored spells contribute only observed exposure."""
    def __init__(self, city, month, window, seed, own_window=None):
        self.seed = seed
        self.by_area = {}
        self.peer_ids = set()
        self.by_unit = {}
        self.samples = {}
        self.forecasts = {}
        own_window = window if own_window is None else own_window
        for t in range(max(1, month-max(window, own_window)), month):
            for row in city.posted_rents.get(t, {}).values():
                if row.matched is not None:
                    if t >= month-own_window:
                        self.by_unit.setdefault(row.apartment_id, []).append(row)
                    if t >= month-window:
                        owner = city.apartments[row.apartment_id].owner_id
                        self.by_area.setdefault(row.neighborhood_id, []).append((owner, row))
                        self.peer_ids.add(row.apartment_id)

    def sample(self, owner, area, exclude):
        score = 1. if owner.information_score is None else owner.information_score
        key = owner.id, area, score
        if key not in self.samples:
            self.samples[key] = [r for oid, r in self.by_area.get(area, ())
                if oid == owner.id or score == 1. or
                (score > 0. and spell_draw(self.seed, owner.id, r.apartment_id, r.listing_start_month) < score)]
        rows = self.samples[key]
        # Never-admitted reserve units have no local listing to exclude.
        return rows.copy() if exclude not in self.peer_ids else [r for r in rows if r.apartment_id != exclude]

    def comparable_prices(self, f, rows, quality):
        """The ordinary feasible ask, nearby trial prices and comparable signed rents."""
        p = f.pricing
        achieved = [r for r in rows if r.matched and not r.cap_bound and r.agreed_rent is not None]
        if f.has_bucket_target:
            typical = float(np.clip(f.evidence.quote_anchor, f.floor, f.quote_ceiling))
        else:
            typical = f.evaluate(f.grid(f.floor, f.quote_ceiling),p.opening_horizon_months,pricing_window=True).rent
        copied, n = copy_rent(np.asarray([r.agreed_rent for r in achieved]), np.asarray([r.quality for r in achieved]),
                              quality, typical, f.floor, f.quote_ceiling)
        f.observed_rounds, f.signed_comps = len(rows), n
        return (*opening_menu(typical, f.floor, f.quote_ceiling, p.outcome_quote_spread), copied), achieved

    def select_prices(self, f, quality, prices, achieved):
        low, usual, high, copied = prices
        p = f.pricing
        if p.opening_decision_rule == "copy_signed_comparable":
            f.opening_candidates = (copied,)
            return
        candidates = [usual, low]
        if p.outcome_min_quick_comps_for_increase:
            agreements = ((r.apartment_id, r.quality, r.agreed_rent, r.month-r.listing_start_month+1)
                          for r in achieved if r.listing_start_month is not None)
            confirmations = quick_comparable_count(agreements, quality, high, p.outcome_quick_match_rounds)
            if confirmations >= p.outcome_min_quick_comps_for_increase:
                candidates.append(high)
        else:
            candidates.append(high)
        f.opening_candidates = tuple(dict.fromkeys(candidates))

    def configure(self, f, unit, quality, owner, *, include_own=True):
        if f.quote_ceiling < f.floor:
            return
        p = f.pricing
        rows = self.sample(owner, unit.neighborhood_id, unit.id)
        f.observed_rounds = len(rows)
        menu = None
        if f.vacancy_demand is not None and p.vacancy_forecast_rule != "market_prior":
            own = ()
            if p.vacancy_forecast_rule == "peer_history":
                # Reproduce the historical peer-only estimator at its original four prices.
                menu, achieved = self.comparable_prices(f, rows, quality)
                knots = menu
            else:
                if include_own and quality == unit.quality:
                    # A renovation changes the product. Only the subject's rounds at the
                    # current physical condition can update its as-is forecast.
                    own = tuple(r for r in self.by_unit.get(unit.id, ()) if r.quality == quality)
                f.own_rounds = len(own)
                f.own_floor_failures = sum(not r.matched and r.at_cost_floor is True for r in own)
                knots = [*f.grid(f.floor, f.quote_ceiling), f.floor]
                if include_own and quality == unit.quality and unit.asking_rent > 0:
                    knots.append(float(np.clip(unit.asking_rent, f.floor, f.quote_ceiling)))
                # Observed price levels supply the curve used by *any* quote policy.
                # Do not recalibrate demand just because that policy tries another price.
                observed_prices = {r.rent for r in (*rows, *own) if f.floor < r.rent < f.quote_ceiling}
                knots.extend(sorted(observed_prices))
            if rows or own or p.vacancy_forecast_rule not in ("unit_history", "peer_history"):
                subject = unit.id if unit.id in self.by_unit or unit.id in self.peer_ids else None
                key = (owner.id, owner.information_score, unit.neighborhood_id, subject, quality, bool(own),
                       f.vacancy_demand, tuple(knots), f.floor, p.vacancy_forecast_rule)
                if key not in self.forecasts:
                    rule = VACANCY_FORECASTS[p.vacancy_forecast_rule]
                    self.forecasts[key] = rule(f.vacancy_demand, rows, own, quality, knots, f.floor, p)
                f.vacancy_demand = self.forecasts[key]
        if p.opening_decision_rule != "reference":
            if menu is None:
                menu, achieved = self.comparable_prices(f, rows, quality)
            self.select_prices(f, quality, menu, achieved)
