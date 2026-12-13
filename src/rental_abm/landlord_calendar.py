"""Project the apartment's wear clock and repeated lease expiries using decision-date information."""
from dataclasses import dataclass
from functools import lru_cache
from collections.abc import Callable

import numpy as np

from .maintenance import quality_factor
from .renovations import wear_clock_origin, worn_quality
from .listing_outcomes import spell_draw
from .entities import ExpiryOutcome

try:
    from ._calendar_accel import fill_cap_period as _native_period
except ImportError:
    _native_period = None


def expiring_tenants(city):
    """Freeze the eligible cohort before reservations execute and leases can disappear."""
    return {aid: lease.tenant_id for aid, lease in city.leases.items()
            if lease.next_review_month == city.month and aid not in city.renovation_notices
            and (lease.renewal_notice_month is None or lease.offered_renewal_rent is not None)}


def record_expiries(city, incumbents, policy, lookback, events=()):
    history = [event for event in getattr(city, "expiry_history", ()) if event.month > city.month-lookback]
    paid = {(e["source_id"], e["tenant_id"]): e for e in events if e["event"] == "buyout_completed"}
    for aid, tenant_id in incumbents.items():
        lease = city.leases.get(aid)
        renewed = lease is not None and lease.tenant_id == tenant_id and lease.next_review_month > city.month
        deal = paid.get((aid, tenant_id))
        history.append(ExpiryOutcome(city.month, aid, policy.regulated(city.apartments[aid]), renewed,
                                     "buyout" if deal else "ordinary",
                                     deal.get("would_renew_without_buyout") if deal else None))
    city.expiry_history = history


class RenewalEvidence:
    """Own expiries and an information-score sample of local peers in the same rent regime."""
    def __init__(self, city, month, pricing, seed):
        self.pricing, self.seed = pricing, seed
        self.groups, self.rates = {}, {}
        for event in getattr(city, "expiry_history", ()):
            if event.cause == "buyout" and event.would_renew_without_buyout is None:
                continue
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
                if (owner_id == owner.id or score == 1.
                        or (score > 0. and spell_draw(self.seed, owner.id, event.apartment_id, event.month) < score)):
                    count += 1
                    stayed += event.would_renew_without_buyout if event.cause == "buyout" else event.renewed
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
    def __init__(self, unit, quality, appraisal, owner, costs, *, as_of, handover, plan_successors=True, include_own=True):
        self.unit, self.owner, self.last_rent = unit, owner, unit.last_rent
        self.market, self.beliefs = appraisal.market, appraisal.beliefs
        self.pricing, self.economy = appraisal.pricing, appraisal.economy
        self.contracts = appraisal.occupied.get(unit.neighborhood_id, ())
        self.costs, self.start, self.quality = costs, handover, quality
        self.appraisal, self.as_of = appraisal, as_of
        self.plan_successors, self.include_own = plan_successors, include_own
        self.successors = {}
        e = appraisal.economy
        factor = quality_factor(quality, e)
        self.base = costs.fixed / factor if factor else (unit.maintenance_base_cost or 0.)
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
        if e.tax_rate:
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
                                                   unit.id, quality, e.tax_rate, assessment)
            target, hazard = rent, demand
            if self.market.condition is not None and self.plan_successors and unit.rentable_at(quality):
                key = offset, quality, assessment
                if key not in self.successors:
                    self.successors[key] = self.successor_quote(offset, quality, fixed, assessment, ceiling, ev)
                target, hazard = self.successors[key]
            result.append(ConditionPeriod(offset, quality, fixed, assessment, target, ceiling, hazard))
        return tuple(result)

    def successor_quote(self, offset, quality, fixed, assessment, cap, ev):
        """Apply the 36-month policy at the projected condition, using today's information.

        The nested 36-month appraisal closes its own later turnovers at the
        achieved-rent curve. This gives a finite planning depth. The outer
        calendar also enforces the legal cap inherited along each price path.
        """
        from .landlord_profit import Costs, RentForecast
        unit, owner, app = self.unit, self.owner, self.appraisal
        protected = app.policy.regulated(unit)
        start = max(self.start, offset)
        bill = Costs(fixed*self.costs.monthly_growth**start, assessment,
                     self.market.assessment(owner.id, unit.neighborhood_id, owner.information_score, unit.id,
                                            quality, self.economy.tax_rate, assessment),
                     max(0, self.costs.review_in-start), self.costs.monthly_growth)
        floor = (bill.fixed+assessment)*(1. if protected else self.pricing.vacancy_floor_multiple)
        prior = self.beliefs.demand(owner, unit, quality, self.last_rent)
        outlook = ConditionOutlook(unit, quality, app, owner, bill, as_of=self.as_of+start,
                                   handover=0, plan_successors=False, include_own=self.include_own)
        market = self.market.condition
        # A reserve with no private or public rental history can use the same
        # reletting decision as another such unit of this owner in this area.
        # Preserve any difference in upkeep, protections, observations or wear
        # that falls inside the nested pricing horizon.
        subject = None if unit.id in market.unobserved_reserves else unit.id
        own_history = self.include_own and quality == unit.quality
        wear = min(outlook.next_wear, self.pricing.opening_horizon_months) if self.economy.degradation_enabled else None
        key = (owner.id, owner.information_score, unit.neighborhood_id, subject, protected,
               quality, own_history, bill, outlook.base, wear, cap, prior)
        if key in market.successor_quotes:
            return market.successor_quotes[key]
        forecast = RentForecast(ev, quality, protected, self.pricing, self.economy, float("inf"), bill, floor,
            perpetual=protected and getattr(app.policy, "cap_survives_turnover", False),
            contract_cap=getattr(app.policy, "annual_cap", None), review_interval=app.policy.review_interval,
            vacancy_demand=prior, outlook=outlook, retention=app.expiries.retention(owner, unit.neighborhood_id, protected))
        forecast.quote_ceiling = cap
        market.configure(forecast, unit, quality, owner, own_history)
        target = forecast.fresh_asking_rent
        result = (floor if target is None else target), forecast.vacancy_demand
        market.successor_quotes[key] = result
        return result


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


def _batched_successor_values(paying, term, retention, v, cap_count, schedule):
    """Apply the same lease transitions to a wide price grid with NumPy."""
    n = len(paying)-1
    extra = np.zeros((n+term+2, cap_count))
    vacant = np.zeros_like(extra)
    expiry_discount, release = v**term, (1.-retention)*v
    for start, end, rents, match, next_cap, reserved in reversed(schedule):
        fail = (1.-match)*v
        # Within a term, every expiry is in an already solved block. Sum
        # consecutive failed rounds in groups of 1, 2, 4, ... for every cap.
        powers = []
        stride, factor = 1, fail
        while stride < min(term, end-start):
            powers.append((stride, factor))
            stride, factor = 2*stride, factor*factor
        while end > start:
            begin = max(start, end-term)
            expiry = slice(begin+term, end+term)
            relist = slice(begin+term+1, end+term+1)
            extra[begin:end] = expiry_discount*(retention*extra[expiry] + release*vacant[relist])
            now = rents*paying[begin:end,None] + extra[begin:end,next_cap]
            later = rents*paying[begin+1:end+1,None] + extra[begin+1:end+1,next_cap] if reserved else 0.
            value = match*((1.-reserved)*now + reserved*v*later)
            value[-1] += fail*vacant[end]
            for stride, factor in powers:
                if stride >= len(value):
                    break
                value[:-stride] += factor*value[stride:]
            vacant[begin:end] = value
            end = begin
    return extra[:n+1]


def _successor_values(paying, term, retention, v, caps, offers, permanent):
    """Income after the initial household leaves, by signing date and inherited cap.

    Once a successor signs, the inherited cap can only stay put or fall. Solving
    caps from low to high makes the continuation at a lower cap already known.
    A failed listing round carries one vacant value forward, so no matrix of
    all pairs of months within a lease term is needed.
    """
    n = len(paying)-1
    schedule = []
    # A dozen inherited prices amortize the NumPy block operations in the
    # 36-, 120- and 240-month windows. Most bucket quotes have only a few.
    batched = len(caps) >= 12
    for i, offer in enumerate(offers):
        end = offers[i+1].start if i+1 < len(offers) else n
        agreed = np.minimum(offer.rent, caps)
        chances = offer.match_probability(agreed, caps)
        next_caps = np.searchsorted(caps, agreed) if permanent else np.array([0])
        if not batched:
            agreed, chances, next_caps = agreed.tolist(), chances.tolist(), next_caps.tolist()
        schedule.append((offer.start, end, agreed, chances, next_caps, offer.reserved_share))
    if batched:
        return _batched_successor_values(paying, term, retention, v, len(caps), schedule)
    discount_to_expiry = v**term
    if _native_period is not None:
        paying = np.require(paying, dtype=float, requirements=["C", "A"])
        by_cap = np.zeros((len(caps), n + term + 2))
        vacant = np.empty(n + term + 2)
        for cap, extra in enumerate(by_cap):
            vacant.fill(0.)
            for start, end, rents, probabilities, next_caps, reserved in reversed(schedule):
                successor = extra if next_caps[cap] == cap else by_cap[next_caps[cap]]
                _native_period(paying, extra, vacant, successor, start, end, term, v,
                               discount_to_expiry, retention, rents[cap], probabilities[cap], reserved)
        return by_cap[:, :n+1].T
    paying = paying.tolist()
    release = (1.-retention)*v  # A departure costs one month before relisting.
    by_cap = []
    for cap in range(len(caps)):
        extra = [0.] * (n + term + 2)
        vacant = [0.] * (n + term + 2)
        for start, end, rents, probabilities, next_caps, reserved in reversed(schedule):
            rent, match, next_cap = rents[cap], probabilities[cap], next_caps[cap]
            successor = extra if next_cap == cap else by_cap[next_cap]
            fail = (1.-match)*v
            immediate, delayed = 1.-reserved, reserved*v
            for t in range(end-1, start-1, -1):
                expiry = t+term
                extra[t] = discount_to_expiry*(retention*extra[expiry] + release*vacant[expiry+1])
                now = rent*paying[t] + successor[t]
                following = rent*paying[t+1] + successor[t+1]
                vacant[t] = fail*vacant[t+1] + match*(immediate*now + delayed*following)
        by_cap.append(extra[:n+1])
    return np.asarray(by_cap).T


def signed_income(mass, prices, n, term, retention, v, reserved, permanent, offers):
    """PV of initial and successor rents, including renewals and reservation delays."""
    if not len(mass) or not prices.size or not n:
        return np.zeros(prices.shape[1])
    paying = retained_months(n, term, retention, v)
    starts = np.arange(len(mass))
    extra = None
    if n > term+1 and retention < 1. and offers:
        if permanent:
            # A successor can never inherit a cap above the highest initial one.
            highest = np.max(prices)
            reachable = [offer.rent for offer in offers if offer.rent < highest]
            caps = np.unique(np.concatenate((prices.ravel(), reachable)))
        else:
            caps = np.array([np.inf])
        extra = _successor_values(paying, term, retention, v, caps, offers, permanent)
        cap_index = np.searchsorted(caps, prices) if permanent else 0

    def starts_at(t):
        receipts = prices*paying[t, None]
        if extra is not None:
            receipts += extra[t[:, None], cap_index]
        return (v**t)[:, None] * receipts

    result = (1.-reserved) * starts_at(starts)
    if reserved:
        result += reserved * starts_at(starts+1)
    return (mass*result).sum(axis=0)
