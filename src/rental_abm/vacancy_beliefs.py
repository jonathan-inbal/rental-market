"""An owner's monthly lease-up belief, observed before matching and updated after it."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import accumulate
import math

import numpy as np
from scipy.special import expit

from .information import information_rng, sample_size


RULES = ("fitted", "fixed_heuristic", "adaptive_heuristic")


class ComparableRents:
    """Owner-visible neighborhood means by quality, always excluding the subject unit."""

    def __init__(self, records):
        rows = sorted((r for r in records if r.rent is not None and r.rent > 0),
                      key=lambda row: row.quality)
        self.by_unit = {r.unit: r for r in rows}
        self.qualities = [r.quality for r in rows]
        self.rents = list(accumulate((r.rent for r in rows), initial=0.))
        self.total_quality = sum(self.qualities)

    def mean(self, unit, quality, band, adjustment):
        own = self.by_unit.get(unit)
        low = bisect_left(self.qualities, quality-band)
        high = bisect_right(self.qualities, quality+band)
        inside = own is not None and quality-band <= own.quality <= quality+band
        count = high-low-int(inside)
        if count:
            return (self.rents[high]-self.rents[low]-(own.rent if inside else 0.))/count
        count = len(self.qualities)-int(own is not None)
        if count:
            avg_q = (self.total_quality-(own.quality if own else 0.))/count
            avg_r = (self.rents[-1]-(own.rent if own else 0.))/count
            return avg_r*max(0., 1+adjustment*(quality-avg_q))
        return None


def vacancy_probability(ask, anchor, vacancy_gap, weights):
    """The same logistic prior for one owner or an array of independent owners."""
    a, b, c = weights
    return expit(a - b*np.log(np.maximum(.01, ask)/anchor) - c*vacancy_gap)


@dataclass(frozen=True)
class VacancyDemand:
    anchor: float
    vacancy_gap: float
    weights: tuple
    reserved_share: float = 0.

    def probability(self, ask):
        return vacancy_probability(ask, self.anchor, self.vacancy_gap, self.weights)


class VacancyBeliefs:
    def __init__(self, city, market, pricing):
        self.city, self.market, self.pricing = city, market, pricing
        self.prior = (pricing.belief_intercept, pricing.belief_price_weight, pricing.belief_vacancy_weight)
        self.weights = {i: tuple(owner.vacancy_belief_weights or self.prior)
                        if pricing.vacancy_belief_rule == "adaptive_heuristic" else self.prior
                        for i, owner in city.landlords.items()}
        self.reserved_share = {
            i: owner.observed_reserved_matches / owner.observed_listing_matches
            for i, owner in city.landlords.items() if owner.observed_listing_matches
        }
        self.stock = Counter(u.neighborhood_id for u in city.apartments.values() if u.on_market)
        self.contexts = {}

    def demand(self, owner, unit, quality, fallback):
        area = unit.neighborhood_id
        key = owner.id, area
        score = 1. if owner.information_score is None else owner.information_score
        if self.market.condition is not None:
            ev = self.market.evidence(owner.id, area, score, unit.id, quality, fallback)
            return VacancyDemand(ev.base, ev.vacancy_pressure-self.pricing.belief_reference_vacancy,
                                 self.weights[owner.id], self.reserved_share.get(owner.id, 0.))
        if key not in self.contexts:
            signed = self.market.sample("signed", owner.id, area, score)
            rivals = self.market.sample("vacant", owner.id, area, score)
            # Withheld quotes and construction are not publicly competing asks.
            posted = [r for r in rivals if r.rent is not None]
            self.contexts[key] = ComparableRents(signed), ComparableRents(posted), {r.unit for r in posted}
        signed, listed, posted_ids = self.contexts[key]
        args = unit.id, quality, self.market.band, self.market.adjustment
        reference = self.market.listing_reference(owner.id, area, score, unit.id, quality)
        anchor = reference.adjusted if reference is not None else (signed.mean(*args) or listed.mean(*args) or fallback)
        if anchor is None:
            return None  # A peer's previous private rent is not an observable fallback.
        exposure = score*self.stock[area]
        vacancy_gap = (min(1., (len(posted_ids)-int(unit.id in posted_ids))/exposure)
                       - self.pricing.belief_reference_vacancy if exposure else 0.)
        return VacancyDemand(max(.01, anchor), vacancy_gap, self.weights[owner.id], self.reserved_share.get(owner.id, 0.))

    def observe(self):
        """Freeze the public offers and each observer's covariates before any tenant chooses."""
        by_area = defaultdict(list)
        for unit in sorted(self.city.available(), key=lambda u: u.id):
            if unit.last_listing_month == self.city.month:
                by_area[unit.neighborhood_id].append(unit)
        neighborhoods = defaultdict(set)
        for unit in self.city.physical_units():
            neighborhoods[unit.owner_id].add(unit.neighborhood_id)
        observations = {}
        for owner in self.city.landlords.values():
            ids, features = [], []
            score = 1. if owner.information_score is None else owner.information_score
            for area in sorted(neighborhoods[owner.id]):
                if self.market.condition is not None:
                    observed = self.market.condition.observed_now(owner.id, area, score, by_area[area])
                else:
                    own = [u for u in by_area[area] if u.owner_id == owner.id]
                    peers = [u for u in by_area[area] if u.owner_id != owner.id]
                    count = sample_size(len(peers), score)
                    if 0 < count < len(peers):
                        rng = information_rng(self.market.seed, "monitor-listings", self.city.month, owner.id, area)
                        peers = [peers[i] for i in sorted(rng.choice(len(peers), count, replace=False))]
                    observed = own + (peers if count else [])
                for u in observed:
                    demand = self.demand(owner, u, u.quality, u.last_rent if u.owner_id == owner.id else None)
                    if demand is not None:
                        ids.append(u.id)
                        features.append((1., -math.log(max(.01, u.asking_rent)/demand.anchor), -demand.vacancy_gap))
            observations[owner.id] = ids, features
        return observations

    def settle(self, observations):
        """One score-gradient update per landlord and month. Unconfirmed disappearances are censored."""
        city, p = self.city, self.pricing
        reserved = city.reserved_ids()
        taken = city.leases.keys() | reserved
        unsold = {u.id for u in city.available() if u.last_listing_month == city.month}
        for owner_id, (ids, features) in observations.items():
            known = [i for i, uid in enumerate(ids) if uid in taken or uid in unsold]
            weights = np.asarray(self.weights[owner_id], dtype=float)
            predicted = actual = brier = None
            signed = 0
            if known:
                x = np.asarray(features)[known]
                y = np.array([int(ids[i] in taken) for i in known])
                probability = expit(x @ weights)
                signed = int(y.sum())
                predicted, actual = float(probability.mean()), float(y.mean())
                brier = float(np.mean((probability-y)**2))
                if p.vacancy_belief_rule == "adaptive_heuristic":
                    weights += p.belief_learning_rate*(x.T @ (y-probability))/(len(y)+p.belief_batch_damping)
                    weights[1:] = np.maximum(0., weights[1:])
                    owner = city.landlords[owner_id]
                    owner.vacancy_belief_weights = tuple(map(float, weights))
                    if p.renewal_pricing_rule == "vacancy_parity":
                        owner.observed_listing_matches += signed
                        owner.observed_reserved_matches += sum(ids[i] in reserved for i in known)
            yield dict(month=city.month, landlord_id=owner_id, observed=len(known), signed_or_reserved=signed,
                       censored=len(ids)-len(known), mean_predicted=predicted, observed_rate=actual, brier=brier,
                       intercept_after=weights[0], price_weight_after=weights[1], vacancy_weight_after=weights[2])
