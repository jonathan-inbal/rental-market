"""Project the apartment's wear clock and repeated lease expiries using decision-date information."""
from dataclasses import dataclass
from functools import lru_cache
from collections.abc import Callable

import numpy as np

from .maintenance import quality_factor
from .renovations import wear_clock_origin, worn_quality
from .listing_outcomes import spell_draw
from .entities import ExpiryOutcome


def expiring_tenants(city):
    """Freeze the eligible cohort before reservations execute and leases can disappear."""
    return {aid: lease.tenant_id for aid, lease in city.leases.items()
            if lease.next_review_month == city.month and aid not in city.renovation_notices
            and (lease.renewal_notice_month is None or lease.offered_renewal_rent is not None)}


def record_expiries(city, incumbents, policy, lookback):
    history = [event for event in getattr(city, "expiry_history", ()) if event.month > city.month-lookback]
    for aid, tenant_id in incumbents.items():
        lease = city.leases.get(aid)
        renewed = lease is not None and lease.tenant_id == tenant_id and lease.next_review_month > city.month
        history.append(ExpiryOutcome(city.month, aid, policy.regulated(city.apartments[aid]), renewed))
    city.expiry_history = history


class RenewalEvidence:
    """Own expiries and an information-score sample of local peers in the same rent regime."""
    def __init__(self, city, month, pricing, seed):
        self.pricing, self.seed = pricing, seed
        self.groups, self.rates = {}, {}
        for event in getattr(city, "expiry_history", ()):
            if month - pricing.lookback_months <= event.month < month:
                unit = city.apartments[event.apartment_id]
                self.groups.setdefault((unit.neighborhood_id, event.regulated), []).append((unit.owner_id, event))

    def retention(self, owner, area, regulated):
        key = owner.id, area, regulated, owner.information_score
        if key not in self.rates:
            score = 1. if owner.information_score is None else owner.information_score
            count = self.pricing.renewal_retention_prior_weight
            stayed = count * self.pricing.renewal_retention_prior
            for owner_id, event in self.groups.get((area, regulated), ()):
                if owner_id == owner.id or spell_draw(self.seed, owner.id, event.apartment_id, event.month) < score:
                    count += 1
                    stayed += event.renewed
            self.rates[key] = stayed / count
        return self.rates[key]


@dataclass(frozen=True)
class ConditionPeriod:
    start: int
    quality: float
    fixed: float       # Before future inflation.
    assessment: float
    market_rent: float
    quote_cap: float
    demand: object


class ConditionOutlook:
    """Wear and assessments advance on their actual dates. The owner sees only today's market."""
    def __init__(self, unit, quality, appraisal, owner, costs, *, as_of, handover):
        self.unit, self.owner, self.last_rent = unit, owner, unit.last_rent
        self.market, self.beliefs = appraisal.market, appraisal.beliefs
        self.pricing, self.economy = appraisal.pricing, appraisal.economy
        self.contracts = appraisal.occupied.get(unit.neighborhood_id, ())
        self.costs, self.start, self.quality = costs, handover, quality
        e = appraisal.economy
        self.base = costs.fixed / quality_factor(quality, e)
        interval = e.degradation_interval_months
        self.next_wear = handover + interval - (as_of + handover - wear_clock_origin(unit)) % interval
        self.cache = {}

    def periods(self, horizon, initial_demand):
        key = horizon, initial_demand
        if key not in self.cache:
            self.cache[key] = self._periods(horizon, initial_demand)
        return self.cache[key]

    def _periods(self, horizon, initial_demand):
        unit, owner = self.unit, self.owner
        e, costs, quality = self.economy, self.costs, self.quality
        changes = {0: quality}
        if e.degradation_enabled:
            for tick in range(self.next_wear, horizon, e.degradation_interval_months):
                lower = worn_quality(quality, 1, e)
                if lower == quality:
                    break
                changes[tick] = quality = lower
        # Market data are frozen. The bill can change only at the first review or
        # the first scheduled review after a change of condition.
        reviews = set()
        if e.maintenance_rent_share:
            for offset in changes:
                elapsed = max(0, max(self.start, offset) - costs.review_in)
                interval = e.maintenance_rent_review_months
                due = costs.review_in + ((elapsed + interval - 1) // interval) * interval
                if due < horizon:
                    reviews.add(due)
        assessment, result = costs.surcharge, []
        for offset in sorted(changes.keys() | reviews):
            if offset in changes:
                quality = changes[offset]
                ev = self.market.evidence(owner.id,unit.neighborhood_id,owner.information_score,unit.id,quality,self.last_rent)
                rent = ev.new_lease_rent or (ev.base if ev.positive_reference else 0.)
                multiple = self.pricing.occupied_rent_cap_multiple
                if self.pricing.uses_listing_reference:
                    ref = ev.listing_reference.rent if ev.listing_reference else None
                else:
                    ref = self.market.occupied_reference(self.contracts, quality)[0]
                ceiling = multiple * ref if multiple is not None and ref is not None else float("inf")
                fixed = self.base * quality_factor(quality, e)
                demand = initial_demand if quality == self.quality or self.beliefs is None else (
                    self.beliefs.demand(owner, unit, quality, self.last_rent))
            if offset in reviews:
                assessment = self.market.assessment(owner.id, unit.neighborhood_id, owner.information_score,
                                                   unit.id, quality, e.maintenance_rent_share, assessment)
            result.append(ConditionPeriod(offset, quality, fixed, assessment, rent, ceiling, demand))
        return tuple(result)


@lru_cache(maxsize=4096)
def retained_months(n, term, retention, v):
    """Discounted paying months until the original household leaves or the window closes."""
    retention_curve = retention ** (np.arange(n) // term)
    return np.r_[0., np.cumsum(v ** np.arange(1, n+1) * retention_curve)][::-1].copy()


@dataclass(frozen=True)
class RelettingTerms:
    start: int
    rent: float
    floor: float
    quote_cap: float
    probability: Callable
    reserved_share: float

    def match_probability(self, agreed, inherited_cap):
        # A perpetual legal ceiling can itself permit a below-cost rent.
        feasible = np.minimum(inherited_cap, self.floor) <= self.quote_cap
        return self.probability(agreed) * feasible


def signed_income(mass, prices, n, term, retention, v, reserved, permanent, offers):
    """Renewal-reward recursion. A lease pays for one term, then renews or releases the unit.

    The successor also gets a full lease and the same opportunity to renew at each expiry.
    Each dollar is discounted from its actual payment date. Forecast rents on a continuing
    contract are held fixed and a perpetual cap follows a lower successor rent.
    """
    if not len(mass) or not n:
        return np.zeros(prices.shape[1])
    paying = retained_months(n, term, retention, v)
    starts = np.arange(len(mass))
    # The replacement's continuation depends on the inherited rent only under perpetual stabilization.
    caps = np.unique(np.r_[prices.ravel(), [offer.rent for offer in offers]]) if permanent else np.array([np.inf])
    extra = np.zeros((n + term + 2, len(caps)))
    vacant = np.zeros_like(extra)
    if n > term and retention < 1.:
        # Work backward from the last expiry. 'extra' is future successor income after
        # the household whose lease starts on this date eventually declines renewal.
        for j in range(len(offers)-1, -1, -1):
            offer = offers[j]
            lo, reserved_next = offer.start, offer.reserved_share
            hi = offers[j+1].start if j+1 < len(offers) else n
            agreed = np.minimum(offer.rent, caps)
            h = offer.match_probability(agreed, caps)
            next_cap = np.searchsorted(caps, agreed) if permanent else np.array([0])
            # One term can be solved together since every expiry looks at
            # dates at least a term ahead. The triangular weights sum the
            # sequence of unsuccessful rental rounds within this block.
            fail = (1.-h)*v
            dates = np.arange(term)
            lags = dates[None,:]-dates[:,None]
            weights = np.where(lags[:,:,None] >= 0, fail**np.maximum(0,lags[:,:,None]), 0.)
            while hi > lo:
                begin = max(lo, hi-term)
                t = np.arange(begin, hi)
                expiry = t+term
                extra[t] = v**term * (retention*extra[expiry] + (1.-retention)*v*vacant[expiry+1])
                now = agreed*paying[t,None] + extra[t[:,None], next_cap]
                following = agreed*paying[t+1,None] + extra[t[:,None]+1, next_cap] if reserved_next else 0.
                matches = h*((1.-reserved_next)*now + reserved_next*v*following)
                matches[-1] += fail*vacant[hi]
                vacant[t] = np.einsum("ijc,jc->ic", weights[:len(t),:len(t)], matches)
                hi = begin
    cap_index = np.searchsorted(caps, prices) if permanent else 0
    def starts_at(t):
        return (v**t)[:, None] * (prices * paying[t, None] + extra[t[:, None], cap_index])
    result = (1.-reserved) * starts_at(starts)
    if reserved:
        result += reserved * starts_at(starts+1)
    return (mass * result).sum(axis=0)
