"""Point-in-time, owner-specific neighborhood evidence shared by fitting and decisions."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import log, log1p
from typing import NamedTuple

from .information import information_rng, sample_size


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


class MarketMonth:
    def __init__(self, month, seed, signed, vacant, stock, *, contracts=None, band=1., adjustment=.10, core=None, price_index=1.):
        self.month, self.seed = month, seed
        self.stock = stock
        self.band, self.adjustment = band, adjustment
        self.core = core
        self.price_index=price_index
        self.signed = {k: sorted(v, key=lambda r: r.unit) for k, v in signed.items()}
        self.vacant = {k: sorted(v, key=lambda r: r.unit) for k, v in vacant.items()}
        self.contracts = {k: sorted(v, key=lambda r: r.unit) for k, v in (contracts or {}).items()}
        self.samples = {}

    @classmethod
    def from_city(cls, city, config, *, as_of=None):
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
        signed, vacant = defaultdict(list), defaultdict(list)
        for r, new_lease in latest.values():
            signed[r.neighborhood_id].append(Observation(r.apartment_id, r.quality, r.rent,
                                                        new_lease=new_lease,signed_wait=r.listing_wait))
        reserved = city.reserved_ids()
        for u in city.apartments.values():
            if u.id in city.leases or u.id in reserved or not u.on_market or u.available_from > t:
                continue
            # Use the price already public before the month's first decision.
            has_post = u.last_listing_month is not None and u.last_listing_month >= t - 1
            age = max(0, t - max(1,u.listing_start_month)) if u.listing_start_month is not None and has_post else 0
            vacant[u.neighborhood_id].append(Observation(u.id, u.quality, u.asking_rent if has_post else None, age))
        contracts = defaultdict(list)
        for aid, lease in city.leases.items():
            unit = city.apartments[aid]
            contracts[unit.neighborhood_id].append(Observation(aid, unit.quality, lease.rent))
        return cls(t, config.run.seed, signed, vacant, Counter(u.neighborhood_id for u in city.apartments.values()),
                   contracts=contracts, band=config.pricing.comparable_quality_band, adjustment=config.pricing.comparable_quality_adjustment,
                   core=city.core_neighborhood_id or config.economy.core_neighborhood_id,
                   price_index=(1+config.economy.inflation_rate)**(city.month/12))

    def sample(self, role, owner, area, score):
        key = role, owner, area, score
        if key not in self.samples:
            records = {"signed": self.signed, "vacant": self.vacant, "assessment": self.contracts}[role].get(area, ())
            n = sample_size(len(records), score)
            if 0 < n < len(records):
                rng = information_rng(self.seed, "landlord-market", self.month, role, owner, area)
                take = sorted(rng.choice(len(records), n, replace=False))
                records = [records[i] for i in take]
            self.samples[key] = records if n else ()
        return self.samples[key]

    def evidence(self, owner, area, score, unit_id, quality, fallback):
        score = 1. if score is None else score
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
                        fast_odds,log(low/base),self.price_index)

    def assessment(self, owner, area, score, unit_id, quality, share, fallback):
        # The actual periodic assessment uses all outstanding contracts within one
        # quality point. The owner forecasts it from its visible fraction of those contracts.
        sample = self.sample("assessment", owner, area, 1. if score is None else score)
        rents = [r.rent for r in sample if r.unit != unit_id and abs(r.quality-quality) <= 1.]
        return share*sum(rents)/len(rents) if rents and share else (fallback if share else 0.)

    def occupied_reference(self, contracts, quality):
        matches = [r.rent for r in contracts if abs(r.quality-quality) <= self.band]
        if matches:
            return sum(matches)/len(matches), len(matches), "quality_matches"
        if contracts:
            mean_quality = sum(r.quality for r in contracts)/len(contracts)
            mean_rent = sum(r.rent for r in contracts)/len(contracts)
            return mean_rent*max(0., 1+self.adjustment*(quality-mean_quality)), len(contracts), "quality_adjusted"
        return None, 0, "empty_neighborhood"
