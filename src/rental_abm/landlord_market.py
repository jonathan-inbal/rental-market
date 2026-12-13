"""Point-in-time, owner-specific neighborhood evidence shared by fitting and decisions."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from math import log, log1p
from typing import NamedTuple

import numpy as np

from .information import information_rng, sample_size
from .condition_pricing import ConditionMarket
from .policies import make_policy


class Observation(NamedTuple):
    unit: str
    quality: float
    rent: float | None
    age: int = 0
    new_lease: bool = False
    signed_wait: int | None = None


FEATURES = ("intercept", "log_ask_to_signed", "log_listed_to_signed", "vacancy_pressure",
            "log1p_listing_age", "log_quality_to_5", "log_signed_to_1500", "regulated")
TENANCY_FEATURES = (*FEATURES, "log_new_to_signed", "log_signings_to_vacancies", "core",
                    "log_fast_lease_odds", "log_low_ask_to_signed", "log_prior_to_new")


class ListingReference(NamedTuple):
    rent: float
    count: int
    source: str
    mean_age: float | None
    adjusted: float
    bucket_position: float | None = None


@dataclass(frozen=True)
class Evidence:
    base: float
    listed: float
    signed_count: int
    vacant_count: int
    priced_count: int
    mean_age: float
    vacancy_pressure: float
    positive_reference: bool = True
    new_lease_rent: float | None = None
    log_signings_to_vacancies: float = 0.
    core: bool = False
    last_contract: float | None = None
    fast_lease_odds: float = 0.
    low_ask_ratio: float = 0.
    price_index: float = 1.
    listing_reference: ListingReference | None = None

    @property
    def quote_anchor(self):
        return self.listing_reference.adjusted if self.listing_reference is not None else self.base

    def features(self, quality, regulated):
        # Price coordinate is set at evaluation for each proposed quote.
        return (1., 0., log(self.listed / self.base), self.vacancy_pressure,
                log1p(self.mean_age), log(quality / 5.), log(self.base / 1500.), float(regulated))

    def tenancy_features(self, quality, regulated):
        new=self.new_lease_rent or self.base
        prior=self.last_contract if self.last_contract is not None and self.last_contract>0 else new
        common=list(self.features(quality, regulated))
        common[6]-=log(self.price_index)
        return (*common, log(new/self.base),
                self.log_signings_to_vacancies, float(self.core), self.fast_lease_odds,
                self.low_ask_ratio,log(prior/new))


def comparable(records, quality, band, adjustment):
    """Return a quality-matched mean, or the continuous quality-adjusted local mean."""
    priced = [r for r in records if r.rent is not None and r.rent > 0]
    if not priced:
        return None
    matches = [r.rent for r in priced if abs(r.quality - quality) <= band]
    if matches:
        return sum(matches) / len(matches)
    avg_q = sum(r.quality for r in priced) / len(priced)
    return max(0., 1 + adjustment * (quality - avg_q)) * sum(r.rent for r in priced) / len(priced)


def listing_history(city, month, lookback):
    """One lowest public ask per advertising spell within the completed-month window."""
    minima = {}
    previous = {}
    for t in range(max(0, month-lookback), month):
        for post in city.posted_rents.get(t, {}).values():
            unit = post.apartment_id
            start = post.listing_start_month
            if start is None:
                # Older snapshots have only monthly postings. A gap starts a new spell.
                last = previous.get(unit)
                start = last[1] if last and last[0] == t-1 else t
            previous[unit] = (t, start)
            key = (post.neighborhood_id, unit, start)
            rent = post.lowest_rent if post.lowest_rent is not None else post.rent
            if key not in minima or rent < minima[key].rent:
                minima[key] = Observation(unit, post.quality, rent)
    areas = defaultdict(list)
    for (area, _, _), row in sorted(minima.items()):
        areas[area].append(row)
    return areas


def price_bucket_means(rows, buckets):
    """Equal-mass groups of sorted asks. Split an observation's weight at a bucket edge."""
    prices = np.sort([row.rent for row in rows])
    cumulative = np.concatenate(([0.], np.cumsum(prices)))
    # Each listing carries 'buckets' integer shares, each bucket holds len(prices) shares.
    edges = np.arange(buckets+1) * len(prices)
    whole, remainder = np.divmod(edges, buckets)
    totals = buckets*cumulative[whole] + remainder*np.append(prices, 0.)[whole]
    means = np.diff(totals)/len(prices)
    # With sparse or tied data, roundoff must not move a price beyond the observed bucket.
    return np.clip(means, prices[whole[:-1]], prices[(edges[1:]-1)//buckets])


class MarketMonth:
    def __init__(self, month, seed, signed, vacant, stock, *, contracts=None, band=1., adjustment=.10, core=None, price_index=1., pricing=None, history=None, quality_range=(1., 10.)):
        self.month, self.seed = month, seed
        self.stock = stock
        self.band, self.adjustment = band, adjustment
        self.core = core
        self.price_index=price_index
        self.signed = {k: sorted(v, key=lambda r: r.unit) for k, v in signed.items()}
        self.vacant = {k: sorted(v, key=lambda r: r.unit) for k, v in vacant.items()}
        self.contracts = {k: sorted(v, key=lambda r: r.unit) for k, v in (contracts or {}).items()}
        self.samples = {}
        self.observed_units = {r.unit for areas in (self.signed, self.vacant)
                               for records in areas.values() for r in records}
        self.evidence_by_subject = {}
        self.pricing = pricing
        self.condition = None
        self.history = history or {}
        self.history_ids = {r.unit for rows in self.history.values() for r in rows}
        self.observed_units.update(self.history_ids)
        self.quality_range = quality_range
        self.bucket_samples = {}
        self.listing_references = {}
        self.vacant_ids = {r.unit for rows in self.vacant.values() for r in rows}

    @staticmethod
    def vacancies(city, t):
        vacant = defaultdict(list)
        reserved = city.reserved_ids()
        for u in city.apartments.values():
            if u.id in city.leases or u.id in reserved or not u.on_market or u.available_from > t:
                continue
            has_post = u.last_listing_month is not None and u.last_listing_month >= t - 1
            age = max(0, t - max(1,u.listing_start_month)) if u.listing_start_month is not None and has_post else 0
            vacant[u.neighborhood_id].append(Observation(u.id, u.quality, u.asking_rent if has_post else None, age))
        return {area: sorted(rows, key=lambda r: r.unit) for area, rows in vacant.items()}

    @classmethod
    def from_city(cls, city, config, *, as_of=None, regulated=None, cap_survives_turnover=None):
        t = city.month if as_of is None else as_of
        latest = {}
        # Both histories are chronological. Exclude this month's transactions.
        for history, new_lease in ((city.initial_market_rents, True), (city.renewal_history, False),
                                   (city.rental_history, True)):
            for r in reversed(history):
                if r.month < t - config.pricing.lookback_months:
                    break
                if r.month < t and (r.apartment_id not in latest or r.month > latest[r.apartment_id][0].month):
                    latest[r.apartment_id] = r, new_lease
        signed = defaultdict(list)
        for r, new_lease in latest.values():
            signed[r.neighborhood_id].append(Observation(r.apartment_id, r.quality, r.rent,
                                                        new_lease=new_lease,signed_wait=r.listing_wait))
        vacant = cls.vacancies(city, t)
        contracts = defaultdict(list)
        for aid, lease in city.leases.items():
            unit = city.apartments[aid]
            contracts[unit.neighborhood_id].append(Observation(aid, unit.quality, lease.rent))
        p, e = config.pricing, config.economy
        history = listing_history(city, t, p.listing_history_months) if p.quote_reference_rule == "listing_price_buckets" else None
        market = cls(t, config.run.seed, signed, vacant, Counter(u.neighborhood_id for u in city.apartments.values()),
                   contracts=contracts, band=config.pricing.comparable_quality_band, adjustment=config.pricing.comparable_quality_adjustment,
                   core=city.core_neighborhood_id or config.economy.core_neighborhood_id,
                   price_index=(1+config.economy.inflation_rate)**(city.month/12), pricing=p, history=history,
                   quality_range=(e.minimum_quality, e.maximum_quality or max(10., e.minimum_quality)))
        if p.quote_reference_rule == "condition_buckets":
            if regulated is None or cap_survives_turnover is None:
                policy = make_policy(config.run.scenario, e.annual_cap, e.review_interval)
                if regulated is None:
                    regulated = policy.regulated
                if cap_survives_turnover is None:
                    cap_survives_turnover = getattr(policy, "cap_survives_turnover", False)
            market.condition = ConditionMarket(city, config, t, vacant, regulated,
                                              cap_survives_turnover=cap_survives_turnover)
        return market

    def sample(self, role, owner, area, score):
        key = role, owner, area, score
        if key not in self.samples:
            records = {"signed": self.signed, "vacant": self.vacant, "assessment": self.contracts, "history": self.history}[role].get(area, ())
            n = sample_size(len(records), score)
            if 0 < n < len(records):
                rng = information_rng(self.seed, "landlord-market", self.month, role, owner, area)
                take = sorted(rng.choice(len(records), n, replace=False))
                records = [records[i] for i in take]
            self.samples[key] = records if n else ()
        return self.samples[key]

    def refresh_listing_inventory(self, city):
        """Freeze live asks after moves and construction, before any owner reprices."""
        if self.condition is not None:
            return False  # Every decision this month uses the same pre-posting condition snapshot.
        vacant = self.vacancies(city, self.month)
        if self.vacant == vacant:
            return False
        self.vacant = vacant
        self.vacant_ids = {r.unit for rows in vacant.values() for r in rows}
        self.observed_units = self.vacant_ids | self.history_ids | {r.unit for rows in self.signed.values() for r in rows}
        self.samples = {k: v for k, v in self.samples.items() if k[0] != "vacant"}
        self.listing_references.clear()
        self.evidence_by_subject.clear()
        return True

    def evidence(self, owner, area, score, unit_id, quality, fallback):
        score = 1. if score is None else score
        if self.condition is not None:
            market = self.condition
            subject = None if unit_id in market.unobserved_reserves else unit_id
            key = owner, area, score, market.units[unit_id][2], subject, quality
            if key not in self.evidence_by_subject:
                comps = market.peers(owner, area, score, unit_id)
                ask, src, deal, _ = market.references(owner, area, score, unit_id, quality)
                vacancy, seen = market.vacancy(owner, area, score, unit_id)
                n = sum(comps.asks.counts)
                ref = ListingReference(ask, n, src, None, ask) if n else None
                self.evidence_by_subject[key] = Evidence(max(.01, deal), max(.01, ask), len(comps.agreements),
                    seen, seen, 0., vacancy, deal > 0, deal, core=area == self.core, listing_reference=ref)
            return self.evidence_by_subject[key]
        # Excluding an unobserved subject cannot remove a comparable. Dormant
        # units of the same owner often request exactly the same information.
        subject = unit_id if unit_id in self.observed_units else None
        key = owner, area, score, subject, quality, fallback
        if key not in self.evidence_by_subject:
            self.evidence_by_subject[key] = self._evidence(owner, area, score, unit_id, quality, fallback)
        return self.evidence_by_subject[key]

    def bucket_reference(self, owner, area, score, unit_id, quality):
        # A single sampled price distribution serves all target qualities, including renovations.
        subject = unit_id if unit_id in self.history_ids else None
        key = owner, area, score, subject
        if key not in self.bucket_samples:
            rows = [r for r in self.sample("history", owner, area, score) if r.unit != subject]
            self.bucket_samples[key] = (price_bucket_means(rows, self.pricing.listing_price_buckets),
                                        len(rows)) if rows else ((), 0)
        means, count = self.bucket_samples[key]
        if not count:
            return None
        low, high = self.quality_range
        fraction = min(1., max(0., (quality-low)/(high-low))) if high > low else .5
        index = (len(means)-1)*fraction
        left = int(index)
        rent = float(means[left] + (index-left)*(means[min(left+1, len(means)-1)]-means[left]))
        live = [r.age for r in self.sample("vacant", owner, area, score) if r.unit != unit_id and r.rent is not None]
        age = sum(live)/len(live) if live else None
        return ListingReference(rent, count, "listing_price_bucket", age, self.age_adjusted(rent, age), index+1)

    def age_adjusted(self, rent, age):
        if age is None:
            return rent
        p = self.pricing
        change = p.listing_age_price_slope*(p.listing_age_reference_months-age)
        return rent*(1+max(-p.listing_age_max_adjustment, min(p.listing_age_max_adjustment, change)))

    def listing_reference(self, owner, area, score, unit_id, quality):
        """Return the selected historical bucket or live comparable with its vacancy-age adjustment."""
        p = self.pricing
        if p is None or not p.uses_listing_reference:
            return None
        key = owner, area, score, unit_id if unit_id in self.vacant_ids or unit_id in self.history_ids else None, quality
        if key not in self.listing_references and p.quote_reference_rule == "listing_price_buckets":
            self.listing_references[key] = self.bucket_reference(owner, area, score, unit_id, quality)
        if key not in self.listing_references:
            rows = [r for r in self.sample("vacant", owner, area, score)
                    if r.unit != unit_id and r.rent is not None]
            reference = None
            if rows:
                scale = 1.
                for band, source in ((self.band, "quality_matches"),
                                     (self.band + p.listing_band_expansion, "expanded_quality_band")):
                    matches = [r for r in rows if abs(r.quality-quality) <= band]
                    if matches:
                        break
                else:
                    matches, source = rows, "quality_adjusted"
                    avg_quality = sum(r.quality for r in rows)/len(rows)
                    scale = max(0., 1+self.adjustment*(quality-avg_quality))
                rent = scale*sum(r.rent for r in matches)/len(matches)
                age = sum(r.age for r in matches)/len(matches)
                reference = ListingReference(rent, len(matches), source, age, self.age_adjusted(rent, age))
            self.listing_references[key] = reference
        return self.listing_references[key]

    def _evidence(self, owner, area, score, unit_id, quality, fallback):
        signed = [r for r in self.sample("signed", owner, area, score) if r.unit != unit_id]
        vacant = [r for r in self.sample("vacant", owner, area, score) if r.unit != unit_id]
        signed_price = comparable(signed, quality, self.band, self.adjustment)
        ask = comparable(vacant, quality, self.band, self.adjustment)
        # One cent only protects logs; an economic zero is still a feasible quote.
        reference = signed_price or ask or max(0., fallback)
        base = max(.01,reference)
        age = sum(r.age for r in vacant) / len(vacant) if vacant else 0.
        # Normalize by public admitted stock to make the signal portable across city sizes.
        exposure = score * self.stock.get(area, 0)
        pressure = log1p(100 * len(vacant) / exposure) - log(11.) if exposure else 0.
        new = [r for r in signed if r.new_lease]
        new_rent = comparable(new, quality, self.band, self.adjustment) or reference
        waits=[r.signed_wait for r in new if r.signed_wait is not None]
        fast=sum(w==0 for w in waits)
        fast_odds=log1p(fast)-log1p(len(waits)-fast)
        near=sorted(r.rent for r in vacant if r.rent and abs(r.quality-quality)<=self.band)
        low=near[(len(near)-1)//4] if near else (ask or base)
        return Evidence(base, ask or base, len(signed), len(vacant),
                        sum(r.rent is not None and r.rent > 0 for r in vacant), age, pressure, reference>0,
                        new_rent, log1p(len(new))-log1p(len(vacant)), area == self.core, fallback,
                        fast_odds,log(low/base),self.price_index,
                        self.listing_reference(owner, area, score, unit_id, quality))

    @cached_property
    def _assessment_cache(self):
        # Outstanding contracts are frozen for the life of this market snapshot.
        return {r.unit for rows in self.contracts.values() for r in rows}, {}

    def assessment(self, owner, area, score, unit_id, quality, share, fallback):
        # The actual periodic assessment uses all outstanding contracts within one
        # quality point. The owner forecasts it from its visible fraction of those contracts.
        if not share:
            return 0.
        score = 1. if score is None else score
        contract_ids, samples = self._assessment_cache
        subject = unit_id if unit_id in contract_ids else None
        key = owner, area, score, subject, quality
        if key not in samples:
            sample = self.sample("assessment", owner, area, score)
            rents = [r.rent for r in sample if r.unit != subject and abs(r.quality-quality) <= 1.]
            samples[key] = sum(rents), len(rents)
        total, count = samples[key]
        return share*total/count if count else fallback

    def occupied_reference(self, contracts, quality):
        matches = [r.rent for r in contracts if abs(r.quality-quality) <= self.band]
        if matches:
            return sum(matches)/len(matches), len(matches), "quality_matches"
        if contracts:
            mean_quality = sum(r.quality for r in contracts)/len(contracts)
            mean_rent = sum(r.rent for r in contracts)/len(contracts)
            return mean_rent*max(0., 1+self.adjustment*(quality-mean_quality)), len(contracts), "quality_adjusted"
        return None, 0, "empty_neighborhood"
