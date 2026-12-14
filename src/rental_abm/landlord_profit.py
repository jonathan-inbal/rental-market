"""Expected discounted rental cash flow, measured from the owner's decision month."""
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
import math

import numpy as np
from scipy.special import expit
from scipy.optimize import brentq, minimize_scalar

from .opening_rent import exceeds_wait_limit, grid_multipliers
from .tenancy_cash import SignedTenancy
from .landlord_calendar import ConditionPeriod, RelettingTerms, retained_months, signed_income
from .successor_spells import signed_spell_cash
from .landlord_market import TENANCY_FEATURES


@lru_cache(maxsize=2048)
def annuity(n, v):
    """PV of one dollar at the end of each of n months."""
    if n <= 0:
        return 0.
    return n if v == 1 else v*math.expm1(n*math.log(v))/(v-1)


def prorated_annuity(months, discount):
    """A fractional last settlement pays its fraction of that month's discounted flow."""
    whole = math.floor(months)
    fraction = months-whole
    return annuity(whole,discount) + (fraction*discount**(whole+1) if fraction else 0.)


def active_pv(n, v, deadline, unlet):
    # Complete failures pay upkeep until withdrawal. Successful units remain active.
    if isinstance(deadline, np.ndarray):
        length = np.minimum(n,deadline)
        until_exit = length if v == 1 else v*np.expm1(length*math.log(v))/(v-1)
    else:
        until_exit = annuity(min(n,deadline),v)
    return annuity(n,v) - unlet*(annuity(n,v)-until_exit)


@lru_cache(maxsize=1024)
def calendar(n, rounds, term, v):
    delay = month_offsets(rounds)
    def discounted_sequence(length):
        return length if v == 1 else v*np.expm1(length*math.log(v))/(v-1)
    first_term = v**delay*discounted_sequence(np.minimum(term,n-delay))
    later_terms = v**(delay+term)*discounted_sequence(np.maximum(0,n-delay-term))
    return delay,first_term,later_terms


@lru_cache(maxsize=128)
def month_offsets(rounds):
    months = np.arange(rounds)[:, None]
    months.flags.writeable = False
    return months


def price_effect(rents, base, model, weights, price_index):
    safe=np.maximum(.01,rents)
    effect=weights[1]*np.log(safe/base)
    for j,knot in enumerate(model.price_knots,len(TENANCY_FEATURES)):
        effect+=weights[j]*np.maximum(0.,np.log(safe/(knot*price_index)))
    return effect


def hazards(rents, base, first_index, later_index, model, age, offsets, price_index=1., demand=None):
    if demand is not None:
        chances = demand.probability(rents)
        shape = (len(offsets), rents.shape[-1])
        return chances if chances.shape == shape else np.broadcast_to(chances, shape)
    later = expit(later_index+price_effect(rents,base,model,model.later,price_index)
                  +model.later[-1]*np.log1p(offsets+age))
    if not age and len(offsets):
        opening=rents[0] if rents.ndim==2 else rents
        later[0]=expit(first_index+price_effect(opening,base,model,model.first,price_index))
    return later


def hold_rounds(wait):
    """Vector counterpart to opening_hold_months, with the same integer tolerance."""
    nearest = np.rint(wait)
    rounded = np.where(np.abs(wait-nearest) <= 4*np.spacing(wait),nearest,np.ceil(wait))
    return np.maximum(1.,rounded)


def frozen_wait(rents, base, first_index, later_index, model, age, rounds,price_index=1., demand=None):
    """Expected fully vacant months if the current ask were held through the cutoff."""
    d = np.arange(rounds)[:,None]
    probabilities = hazards(rents,base,first_index,later_index,model,age,d,price_index,demand)
    return np.cumprod(1-probabilities,axis=0).sum(axis=0)


@dataclass(frozen=True)
class LeasePath:
    mass: np.ndarray       # Probability of first signing at each possible delay
    prices: np.ndarray     # Contract signed at that date
    first_pv: np.ndarray   # Discounted first-contract dollar-months per signing date
    mature_pv: np.ndarray
    unlet: np.ndarray
    first: np.ndarray
    later: np.ndarray     # Conditional probability at the first subsequent round
    survival: np.ndarray  # Unsigned probability after each round

    def receipts(self, following, permanent_cap):
        continuation = np.where(permanent_cap,np.minimum(following,self.prices),following)
        return (self.mass*(self.first_pv*self.prices + self.mature_pv*continuation)).sum(axis=0)


def markdown_factor(markdown, hold, offsets, *, age=0, milestones=()):
    """Discount the current ask only for cuts crossed after its current listing age."""
    if milestones:
        factor = 1.
        for threshold, rate in milestones:
            if age < threshold:
                factor = factor * np.where(offsets >= threshold-age, 1-rate, 1.)
        return factor
    return (1-markdown)**np.maximum(0, offsets-hold+1)


def scheduled_asks(rents, floor, markdown, hold, offsets, *, age=0, milestones=()):
    factor = markdown_factor(markdown, hold, offsets, age=age, milestones=milestones)
    return np.maximum(np.minimum(rents, floor), rents * factor)


@lru_cache(maxsize=512)
def _markdown_factors(rounds, markdown, hold, age, milestones):
    factor = markdown_factor(markdown, hold, month_offsets(rounds), age=age, milestones=milestones)
    factors = np.broadcast_to(factor, (rounds, 1))
    return factors


def _scheduled_calendar(rents, floor, markdown, hold, offsets, *, age=0, milestones=()):
    if np.isscalar(hold):
        factors = _markdown_factors(len(offsets), markdown, hold, age if milestones else 0, milestones)
        return np.maximum(np.minimum(rents, floor), rents * factors)
    return scheduled_asks(rents, floor, markdown, hold, offsets, age=age, milestones=milestones)


def lease_path(rents, base, floor, first_index, later_index, model, *,
               horizon, deadline, age, term, v, markdown, hold,price_index=1., demand=None, milestones=()):
    rounds = min(horizon,int(np.max(deadline)))
    d,initial,mature = calendar(horizon,rounds,term,v)
    prices = _scheduled_calendar(rents,floor,markdown,hold,d,age=age,milestones=milestones)
    h = hazards(prices,base,first_index,later_index,model,age,d,price_index,demand)
    return _first_match_path(prices, h, d, initial, mature, deadline)


def _first_match_path(prices, h, d, initial, mature, deadline):
    """A withdrawal censors only paths that have not already matched."""
    rounds = len(d)
    if isinstance(deadline,np.ndarray):
        h = np.where(d < deadline,h,0.)
    survival = np.cumprod(1-h,axis=0)
    before = np.ones_like(h)
    before[1:] = survival[:-1]
    zeros = np.zeros(prices.shape[1], dtype=float)
    return LeasePath(before*h,prices,initial,mature,survival[-1] if rounds else 1.+zeros,
                     h[0] if rounds else zeros,h[1] if rounds>1 else zeros,survival)


def _geometric_wait(probability):
    """Expected failures before the first success at a constant monthly hazard."""
    return np.divide(1.-probability, probability, out=np.full_like(probability, np.inf, dtype=float),
                     where=probability > 0)


def _unpaid_wait(h, reserved):
    survival = np.cumprod(1-h, axis=0)
    tail = np.divide(survival[-1]*(1-h[-1]),h[-1],out=np.where(survival[-1]>0,np.inf,0.),where=h[-1]>0)
    return survival.sum(axis=0) + tail + reserved


def _changing_deadlines(h, first, window, limit, reserved):
    """Review each still-vacant path. Hold the last known hazard flat past the window.

    Each change affects at most 'window' review dates. At other dates the
    geometric formula is exact, even over a twenty-year project.
    """
    n = len(h)
    if first >= n:
        return n
    rates = h[first:]
    waits = _geometric_wait(rates)
    changes = np.nonzero(np.any(rates[1:] != rates[:-1], axis=1))[0] + 1
    for change in changes:
        start = max(0, change-window+1)
        if start == change:
            continue
        # Work back from the next change. A run of k identical trials
        # contributes sum(f**j for j=1..k), with f**k reaching the next run.
        previous = rates[start:change]
        if np.all(previous == previous[-1]) and np.all(rates[change:change+window-1] == rates[change]):
            survive = np.cumprod(1.-previous, axis=0)
            failures = np.cumsum(survive, axis=0)[::-1]
            waits[start:change] = failures + np.multiply(
                survive[::-1], _geometric_wait(rates[change]), out=np.zeros_like(survive), where=survive[::-1]>0)
        else:
            # Multiple changes inside a single lookahead (short wear intervals).
            for t in range(start, change):
                waits[t] = _unpaid_wait(rates[t:t+window], 0.)
    stops = exceeds_wait_limit(waits+reserved, limit)
    if not stops.any():
        return n
    deadlines = np.where(stops.any(axis=0), first+np.argmax(stops, axis=0), n)
    return int(deadlines[0]) if np.all(deadlines == deadlines[0]) else deadlines


@dataclass(frozen=True)
class Costs:
    fixed: float
    surcharge: float
    reassessed: float
    review_in: int
    monthly_growth: float = 1.

    def pv(self, n, v, deadline, unlet, offset, *, active=None, indexed=None):
        if active is None:
            active = active_pv(n,v,deadline,unlet)
        if indexed is None:
            indexed = active if self.monthly_growth == 1 else (
                active_pv(n,v*self.monthly_growth,deadline,unlet)*self.monthly_growth**(offset-1))
        expenses = self.fixed*indexed + self.reassessed*active
        if self.surcharge == self.reassessed:
            return expenses
        review = min(n,max(0,self.review_in-offset))
        before = active if review == n else active_pv(review,v,deadline,unlet)
        return expenses + (self.surcharge-self.reassessed)*before


@dataclass(frozen=True)
class Value:
    rent: float
    receipts: float
    expenses: float
    active: float
    wait: float
    first: float
    later: float
    unlet: float = 0.
    indexed_active: float | None = None
    valuation_months: float | None = None
    planning_wait: float | None = None
    parity_rent: float | None = None
    replacement_quote: float | None = None
    replacement_profit: float | None = None
    withdrawn_months_pv: float = 0.  # Indexed, discounted outside-use months on the still-unlet path.
    withdrawn_fixed_pv: float | None = None  # Fixed-upkeep basis for a quality-linked alternative use.

    @property
    def net(self):
        return self.receipts-self.expenses


def fractional_value(at, months, wait):
    """Prorate the last discounted month of gross receipts and active expenses."""
    lower = math.floor(months)
    fraction = months-lower
    start = at(lower)
    changes = {}
    if fraction:
        end = at(lower+1)
        for name in ("receipts","expenses","active","indexed_active","withdrawn_months_pv","withdrawn_fixed_pv"):
            a,b = getattr(start,name),getattr(end,name)
            if a is not None:
                changes[name] = a+fraction*(b-a)
    return replace(start,valuation_months=months,planning_wait=wait,**changes)


class RentForecast:
    rentable = True  # Forecasts in older checkpoints were for rentable units.

    def __init__(self, evidence, quality, regulated, pricing, economy, ceiling, costs, floor=0., perpetual=False,
                 tenure=0, *, contract_cap=None, review_interval=None, vacancy_demand=None, outlook=None, retention=None,
                 rentable=None):
        self.vacancy_prior = self.vacancy_demand = vacancy_demand
        self.evidence = evidence
        self.pricing = pricing
        self.model = pricing.profit_model
        self.tenure=tenure
        # An uninhabitable unit still needs a cost calendar, but has no rental hazard or asking price.
        if rentable is None:
            rentable = quality > 0 and quality >= economy.rental_quality_floor
        self.rentable = rentable
        self.features = ()
        if rentable:
            self.features = (evidence.tenancy_features(quality,regulated)+(0.,)*len(self.model.price_knots) if self.model.tenancy
                             else evidence.features(quality,regulated))
        self.rent_anchor = evidence.base if evidence.positive_reference else 0.
        self.regulated = regulated
        self.v = economy.monthly_discount_factor
        self.term = economy.review_interval if review_interval is None else review_interval
        self.ceiling = ceiling
        self.costs = costs
        self.outlook, self.quality = outlook, quality
        self.retention = pricing.renewal_retention_prior if retention is None else retention
        self.withdrawn_cost = economy.withdrawn_monthly_cost
        self.floor = floor
        self.perpetual = perpetual
        cap = contract_cap
        if cap is None:
            cap = economy.inflation_rate if economy.stabilized_cap_mode == "inflation" else economy.annual_cap
        self.flat_cap = cap == 0.
        self.contract_cap = cap
        self.first_index = self.index(self.model.first) if rentable else -math.inf
        self.later_index = self.index(self.model.later) if rentable else -math.inf
        self.opening_candidates = None
        self.pre_renovation_ask = None
        self.observed_rounds = self.signed_comps = 0
        self.own_rounds = self.own_floor_failures = 0
        self.openings = {}
        self.departures = {}
        self._review_context = None
        self._review_decisions = {}
        self._successor_calendars = {}
        self._cohorts = {}
        self.quote_ceiling = ceiling
        self.cap_reference = (None, 0, "disabled")

    @cached_property
    def signed(self):
        """Both cohorts for callers inspecting the forecast."""
        if self.model.tenancy:
            for incumbent in (False, True):
                self.signed_cohort(incumbent)
        return self._cohorts

    def signed_cohort(self, incumbent):
        if incumbent not in self._cohorts:
            history = self.model.tenancy
            market = self.evidence.new_lease_rent or self.rent_anchor
            profile = history.profile(self.evidence,incumbent,self.regulated,self.perpetual,self.tenure)
            self._cohorts[incumbent] = SignedTenancy(history,profile,self.term,market,
                                                      self.regulated,self.perpetual,self.contract_cap)
        return self._cohorts[incumbent]

    @property
    def has_bucket_target(self):
        return self.pricing.quote_reference_rule == "listing_price_buckets" and self.evidence.listing_reference is not None

    @property
    def variable_horizon(self):
        return self.pricing.rental_horizon_rule == "term_plus_vacancy"

    @property
    def wait_limit(self):
        return self.pricing.vacancy_forecast_limit_months if self.variable_horizon else self.pricing.opening_horizon_months

    def listing_window(self, horizon, age=0):
        # Wait-based reviews use the prospective price path to determine an exit.
        if self.regulated or self.pricing.withdrawal_rule == "vacancy_wait_review":
            return horizon
        return min(horizon, max(0,self.pricing.vacancy_deadline_months-age))

    def _changing_listing(self, rents, age, rounds, delay):
        """Reprice an unsigned listing at scheduled wear dates, preserving spell age.

        The pricing date of an upgrade is its handover. An expiry can instead
        release an existing home after a short delay, during which wear continues.
        Reuse the condition calendar and owner information used for later leases.
        """
        outlook = self.outlook
        if (self.pricing.successor_vacancy_rule != "listing_calendar" or outlook is None
                or not outlook.economy.degradation_enabled or outlook.next_wear >= rounds+delay
                or self.quality <= outlook.economy.minimum_quality or not rounds):
            return None
        periods = self.condition_periods(rounds+delay)
        if len(periods) == 1:
            return None
        starts = {max(0, period.start-delay): period for period in periods}
        shape = (rounds, len(rents))
        prices, chances = np.empty(shape), np.empty(shape)
        previous = rents
        p = self.pricing
        edges = [*starts, rounds]
        for start, end in zip(edges, edges[1:]):
            period = starts[start]
            if period.start == 0:
                floor, cap, demand = self.floor, self.quote_ceiling, self.vacancy_demand
            else:
                cost = period.fixed*self.costs.monthly_growth**(delay+start) + period.assessment
                floor = min(self.ceiling, cost*(1. if self.regulated else p.vacancy_floor_multiple))
                cap, demand = min(self.ceiling, period.quote_cap), period.demand
            # Offset one includes a cut due on the very date of deterioration.
            lead = int(start > 0)
            factors = _markdown_factors(end-start+lead, p.vacancy_discount_rate, 1,
                                        age+start-lead, p.markdown_milestones)[lead:]
            prices[start:end] = np.clip(previous*factors, floor, cap)
            if floor > cap or demand is None:
                chances[start:end] = 0.
            else:
                chances[start:end] = demand.probability(prices[start:end])
                previous = prices[end-1]
        return prices, chances

    def additional_unpaid_wait(self, rents, age, hold):
        """Wait conditional on staying listed, before deciding whether to withdraw."""
        rents = np.atleast_1d(rents)
        if self.quote_ceiling < self.floor:
            return np.full(rents.shape, np.inf)
        rounds = self.pricing.vacancy_forecast_limit_months
        reserved = self.vacancy_demand.reserved_share if self.vacancy_demand else 0.
        changing = self._changing_listing(rents, age, rounds, 0)
        if changing is not None:
            return _unpaid_wait(changing[1], reserved)
        stages = self.pricing.markdown_milestones
        if self.vacancy_demand is not None and stages and age >= stages[-1][0]:
            wait = _geometric_wait(self.vacancy_demand.probability(rents)) + reserved
            # Preserve the original comparison at a numerically tied withdrawal.
            if not np.any(np.abs(wait-self.pricing.withdrawal_max_wait_months) < 1e-10):
                return wait
        offsets = month_offsets(rounds)
        prices = _scheduled_calendar(rents,self.floor,self.pricing.vacancy_discount_rate,hold,offsets,
                                     age=age,milestones=self.pricing.markdown_milestones)
        h = hazards(prices,self.evidence.base,self.first_index,self.later_index,self.model,age,offsets,
                    self.evidence.price_index,self.vacancy_demand)
        return _unpaid_wait(h, reserved)

    def reviewed_deadlines(self,rents,n,age,hold):
        first = max(0,self.pricing.vacancy_deadline_months-age)
        if first >= n:
            return n
        # Within a fixed-hold heuristic forecast, every quote has one relevant
        # review. Reusing its exact decision at the winning price works for
        # both the short pricing horizon and the longer investment horizon.
        if self.vacancy_demand is not None:
            p = self.pricing
            scalar_hold = np.isscalar(hold)
            if scalar_hold:
                context = (first, age, hold, self.floor, self.quote_ceiling, self.vacancy_demand,
                           p.vacancy_discount_rate, p.markdown_milestones, p.vacancy_forecast_limit_months, p.withdrawal_max_wait_months)
                if self._review_context == context and len(rents) == 1:
                    stop = self._review_decisions.get(rents[0])
                    if stop is not None:
                        return first if stop else n
            prices = scheduled_asks(rents,self.floor,p.vacancy_discount_rate,hold,first,age=age,milestones=p.markdown_milestones)
            remaining_hold = max(1,hold-first) if scalar_hold else np.maximum(1,hold-first)
            wait = self.additional_unpaid_wait(prices,age+first,remaining_hold)
            stops = exceeds_wait_limit(wait,p.withdrawal_max_wait_months)
            if scalar_hold:
                self._review_context = context
                self._review_decisions = dict(zip(rents, stops))
            if stops.all():
                return first
            return np.where(stops, first, n) if stops.any() else n
        ends = np.full(rents.shape,n)
        # The fitted hazard also changes with listing age at each review.
        for offset in range(first,n):
            prices = scheduled_asks(rents,self.floor,self.pricing.vacancy_discount_rate,hold,offset,
                                    age=age,milestones=self.pricing.markdown_milestones)
            wait = self.additional_unpaid_wait(prices,age+offset,np.maximum(1,hold-offset))
            stop = exceeds_wait_limit(wait,self.pricing.withdrawal_max_wait_months)
            ends = np.where((ends==n) & stop,offset,ends)
            if np.all(ends<n):
                break
        return int(ends[0]) if np.all(ends==ends[0]) else ends

    def index(self, coefficients):
        return math.fsum(a*b for a,b in zip(self.features,coefficients))

    @cached_property
    def fresh_asking_rent(self):
        """Today's feasible quote for a newly advertised unit at this quality."""
        if not self.rentable or self.floor > self.quote_ceiling:
            return None
        menu = self.grid(self.floor, self.quote_ceiling)
        if len(menu) == 1:
            return float(menu[0])
        return self.opening(self.floor).rent

    def compare_pre_renovation_ask(self, ask):
        """Extend the target menu after fitting demand, so both quotes face the same evidence."""
        self.pre_renovation_ask = ask
        if ask is None or self.floor > self.quote_ceiling:
            return
        candidate = min(self.quote_ceiling, max(self.floor, ask))
        menu = self.grid(self.floor, self.quote_ceiling)
        if candidate not in menu:
            self.opening_candidates = (*menu, candidate)

    def grid(self, floor, ceiling):
        if self.opening_candidates is not None:
            return np.clip(self.opening_candidates, min(floor,ceiling), ceiling)
        if self.has_bucket_target:
            return np.array([min(ceiling, max(floor, self.evidence.quote_anchor))])
        if not self.evidence.positive_reference and self.evidence.listing_reference is None:
            return np.array([min(floor,ceiling)])
        multipliers = grid_multipliers(self.pricing.grid_min_multiplier,self.pricing.grid_max_multiplier,
                                      self.pricing.grid_points)
        grid = np.clip(self.evidence.quote_anchor*np.asarray(multipliers),min(floor,ceiling),ceiling)
        return np.unique(grid)

    def probability(self, rents, coefficients, old=None):
        if self.vacancy_demand is not None and old is None:
            return self.vacancy_demand.probability(rents)
        z = self.index(coefficients)+price_effect(rents,self.evidence.base,self.model,coefficients,self.evidence.price_index)
        if old is not None:
            z += coefficients[-1]*np.log(np.maximum(.01,rents)/max(.01,old))
            if self.model.tenancy:
                z+=coefficients[-2]*math.log1p(self.tenure/12)
        return expit(z)

    def path(self,rents,n,age,hold, *, delay=0):
        deadline = self.listing_window(n,age)
        clock = self.listing_window(self.wait_limit,age)
        base = self.evidence.base
        fixed_hold = self.pricing.vacancy_markdown_rule in ("fixed", "milestones")
        if fixed_hold:
            if hold is None:
                hold = max(1, self.pricing.vacancy_markdown_after_months - age)
        else:
            wait = frozen_wait(rents,base,self.first_index,self.later_index,self.model,age,clock,self.evidence.price_index,self.vacancy_demand)
            if hold is None:
                hold = hold_rounds(wait)
        changing = self._changing_listing(rents, age, n, delay)
        if changing is None:
            if self.pricing.withdrawal_rule == "vacancy_wait_review":
                deadline = self.reviewed_deadlines(rents,n,age,hold)
            path = lease_path(rents,base,self.floor,self.first_index,self.later_index,self.model,
                              horizon=n,deadline=deadline,age=age,term=self.term,v=self.v,
                              markdown=self.pricing.vacancy_discount_rate,hold=hold,price_index=self.evidence.price_index,
                              demand=self.vacancy_demand,milestones=self.pricing.markdown_milestones)
        else:
            prices, h = changing
            p = self.pricing
            deadline = _changing_deadlines(h, max(0, p.vacancy_deadline_months-age),
                                           p.vacancy_forecast_limit_months, p.withdrawal_max_wait_months,
                                           self.vacancy_demand.reserved_share)
            rounds = int(np.max(deadline))
            d, initial, mature = calendar(n, rounds, self.term, self.v)
            path = _first_match_path(prices[:rounds], h[:rounds], d, initial, mature, deadline)
        if fixed_hold:
            # Time through the pricing cutoff even for spells that exit unpaid.
            limit = min(clock,n)
            wait = path.survival[:limit].sum(axis=0) + max(0,limit-len(path.mass))*path.unlet
        return path,deadline,wait

    def _pricing_cash(self, rents, n, delay, age, occupied, hold):
        """Operating PV when a signed price is collected through the pricing horizon."""
        if occupied:
            receipts = rents * annuity(n, self.v)
            wait = unlet = np.zeros_like(rents, dtype=float)
            first = later = np.ones_like(rents, dtype=float)
            deadline = n
        else:
            path, deadline, wait = self.path(rents, n, age, hold)
            paying_months = path.first_pv + path.mature_pv
            # A reservation takes the listing but first pays in the following month.
            if self.vacancy_demand is not None and self.vacancy_demand.reserved_share:
                first_payment = self.v ** (1 + np.arange(len(path.mass))[:, None])
                paying_months = paying_months - self.vacancy_demand.reserved_share * first_payment
            receipts = (path.mass * path.prices * paying_months).sum(axis=0)
            first, later, unlet = path.first, path.later, path.unlet
        active = active_pv(n, self.v, deadline, unlet)
        growth = self.costs.monthly_growth
        indexed = active if growth == 1 else active_pv(n, self.v * growth, deadline, unlet) * growth**(delay-1)
        expenses = self.costs.pv(n, self.v, deadline, unlet, delay, active=active, indexed=indexed)
        factor = self.v**delay
        return (factor*receipts, factor*expenses, factor*active, wait, first, later, unlet, factor*indexed), deadline

    def pricing_cash(self, rents, n, delay, age, occupied, hold):
        return self.cash(rents, n+delay, delay=delay, age=age, occupied=occupied, hold=hold, pricing_window=True)

    def condition_periods(self, horizon):
        if self.outlook is not None:
            return self.outlook.periods(horizon, self.vacancy_demand)
        c = self.costs
        period = ConditionPeriod(0, self.quality, c.fixed, c.surcharge, self.evidence.new_lease_rent or self.rent_anchor,
                                 self.quote_ceiling, self.vacancy_demand)
        if c.review_in < horizon and c.reassessed != c.surcharge:
            updated = replace(period, start=c.review_in, assessment=c.reassessed)
            return (period, updated) if c.review_in > 0 else (updated,)
        return (period,)

    def calendar_costs(self, horizon, delay, deadline, unlet):
        """Real operating bills while listed/occupied, a carrying bill after a forecast withdrawal."""
        pv = fixed_outside = 0.
        growth, v = self.costs.monthly_growth, self.v
        periods = self.condition_periods(horizon)
        one_deadline = np.isscalar(deadline)
        for i, period in enumerate(periods):
            start = max(delay, period.start)-delay
            end = (periods[i+1].start if i+1 < len(periods) else horizon)-delay
            if end <= start:
                continue
            total = annuity(end, v) - annuity(start, v)
            total_indexed = total if growth == 1 else (annuity(end, v*growth) - annuity(start, v*growth))*growth**(delay-1)
            if one_deadline and end <= deadline:
                # All paths still pay operating costs throughout this interval.
                active, indexed = total, total_indexed
            else:
                active = active_pv(end, v, deadline, unlet) - active_pv(start, v, deadline, unlet)
                indexed = active if growth == 1 else (active_pv(end, v*growth, deadline, unlet) -
                                                      active_pv(start, v*growth, deadline, unlet))*growth**(delay-1)
            pv += period.fixed*indexed + period.assessment*active + self.withdrawn_cost*(total-active)
            fixed_outside += period.fixed*(total_indexed-indexed)
        pv, fixed_outside = v**delay*pv, v**delay*fixed_outside
        if np.isscalar(pv) and isinstance(unlet, np.ndarray):
            return np.full(unlet.shape, pv), np.full(unlet.shape, fixed_outside)
        return pv, fixed_outside

    def _tenancy_cash(self, rents, horizon, delay, age, occupied, hold):
        n = max(0,horizon-delay)
        if occupied:
            prices = rents[None,:]
            mass = np.ones_like(prices)
            first = later = mass[0]
            wait = unlet = np.zeros_like(rents)
            deadline, reserved = n, 0.
        else:
            path, deadline, wait = self.path(rents, n, age, hold, delay=delay)
            mass, prices = path.mass, path.prices
            first, later, unlet = path.first, path.later, path.unlet
            reserved = self.vacancy_demand.reserved_share if self.vacancy_demand else 0.
        offers = []
        for period in self.condition_periods(horizon):
            offset = max(0,period.start-delay)
            if offset >= n:
                break
            floor = (period.fixed*self.costs.monthly_growth**max(delay,period.start) + period.assessment) * (
                1. if self.regulated else self.pricing.vacancy_floor_multiple)
            ask = min(max(floor, period.market_rent), period.quote_cap)
            demand = period.demand
            chance = demand.probability if demand else lambda r: self.probability(r, self.model.first)
            offer = RelettingTerms(offset, ask, floor, period.quote_cap, chance, demand.reserved_share if demand else 0.)
            if offers and offers[-1].start == offset:
                offers[-1] = offer
            else:
                offers.append(offer)
        expenses, outside_fixed = self.calendar_costs(horizon, delay, deadline, unlet)
        active = active_pv(n, self.v, deadline, unlet)
        growth = self.costs.monthly_growth
        indexed = active if growth == 1 else active_pv(n,self.v*growth,deadline,unlet)*growth**(delay-1)
        factor = self.v**delay
        if self.pricing.successor_vacancy_rule == "listing_calendar":
            indexed_month = growth ** np.arange(delay, horizon, dtype=float)
            bills = np.empty((n, 4))
            periods = self.condition_periods(horizon)
            for i, period in enumerate(periods):
                lo = max(0, period.start-delay)
                hi = max(0, periods[i+1].start-delay) if i+1 < len(periods) else n
                fixed = period.fixed*indexed_month[lo:hi]
                bills[lo:hi, 0] = 1.
                bills[lo:hi, 1] = indexed_month[lo:hi]
                bills[lo:hi, 2] = fixed
                bills[lo:hi, 3] = fixed + period.assessment - self.withdrawn_cost
            cache = self._successor_calendars.setdefault((horizon, delay), {})
            receipts, closed, indexed_closed, fixed_closed, saved = signed_spell_cash(
                mass, prices, n, self.term, self.retention, self.v, reserved, self.perpetual, offers,
                self.pricing, bills, cache)
            expenses = expenses - factor*saved
            outside_fixed = outside_fixed + factor*fixed_closed
            active = active - closed
            indexed = indexed - indexed_closed
        else:
            receipts = signed_income(mass, prices, n, self.term, self.retention, self.v, reserved, self.perpetual, offers)
        return (factor*receipts, np.broadcast_to(expenses,rents.shape), factor*active, wait, first, later, unlet,
                factor*indexed), deadline, outside_fixed

    def cash(self,rents,horizon,*,delay=0,age=0,occupied=False,hold=None,pricing_window=False):
        return self._cash_with_deadline(rents,horizon,delay=delay,age=age,occupied=occupied,
                                        hold=hold,pricing_window=pricing_window)[0]

    def _cash_with_deadline(self,rents,horizon,*,delay,age,occupied,hold,pricing_window):
        if not self.rentable:
            raise ValueError("A rental forecast requires a habitable target condition")
        if self.pricing.uses_tenancy_calendar:
            return self._tenancy_cash(rents,horizon,delay,age,occupied,hold)
        flows, deadline = self._legacy_cash(rents,horizon,delay=delay,age=age,occupied=occupied,hold=hold,
                                            pricing_window=pricing_window)
        if deadline is not None and self.withdrawn_cost:
            n = max(0,horizon-delay)
            carry = self.v**delay * self.withdrawn_cost * (annuity(n,self.v)-active_pv(n,self.v,deadline,flows[6]))
            flows = (flows[0], flows[1]+carry, *flows[2:])
        return flows, deadline, None

    def _legacy_cash(self,rents,horizon,*,delay,age,occupied,hold,pricing_window):
        n = max(0,horizon-delay)
        if pricing_window:
            return self._pricing_cash(rents, n, delay, age, occupied, hold)
        if self.model.tenancy:
            active_until = None
            if occupied:
                prices=rents[None,:]
                mass=np.ones_like(prices)
                first=later=mass[0]
                wait=unlet=np.zeros_like(rents)
            else:
                path,active_until,wait=self.path(rents,n,age,hold)
                mass,prices=path.mass,path.prices
                first,later,unlet=path.first,path.later,path.unlet
            receipts,expenses,active,indexed=self.signed_cohort(occupied).cash(mass,prices,n,self.v,self.costs,delay,
                                                                       active_until=active_until)
            factor=self.v**delay
            return (factor*receipts,factor*expenses,factor*active,wait,first,later,unlet,factor*indexed), active_until
        if occupied:
            # This branch conditions on an accepted incumbent offer.
            a,b = self.model.incumbent_mature
            following = np.minimum(self.ceiling,a*rents+b*self.rent_anchor)
            if self.regulated and self.flat_cap:
                following = np.minimum(rents,following)
            receipts = rents*annuity(min(n,self.term),self.v) + following*self.v**self.term*annuity(n-self.term,self.v)
            unlet = wait = np.zeros_like(rents,dtype=float)
            first = later = np.ones_like(rents,dtype=float)
            deadline = n
        else:
            path,deadline,wait = self.path(rents,n,age,hold)
            a,b = self.model.mature
            following = np.minimum(self.ceiling,a*rents+b*self.rent_anchor)
            receipts = path.receipts(following,self.perpetual and self.flat_cap)
            unlet,first,later = path.unlet,path.first,path.later
        active = active_pv(n,self.v,deadline,unlet)
        expenses = self.costs.pv(n,self.v,deadline,unlet,delay)
        factor = self.v**delay
        return (factor*receipts,factor*expenses,factor*active,wait,first,later,unlet), deadline

    def withdrawn_exposure(self, horizon, delay, deadline, unlet):
        """PV of outside-use months only if the still-vacant listing actually exits."""
        if deadline is None or delay+deadline >= horizon or unlet == 0:
            return 0.
        growth = self.costs.monthly_growth
        return unlet*(prorated_annuity(horizon,self.v*growth)-annuity(delay+deadline,self.v*growth))/growth

    def lease_outcomes(self,value,age=0, *, unpaid_window=None):
        if self.quote_ceiling < self.floor:
            return (1.,None,None) if unpaid_window is None else (1.,None,None,float(unpaid_window))
        n = self.wait_limit
        delay = self.outlook.start if self.outlook else 0
        path,_,_ = self.path(np.array([value.rent]),n,age,None,delay=delay)
        mass = path.mass[:,0]
        chance = mass.sum()
        result = ((float(path.unlet[0]),float(mass@path.prices[:,0]/chance),
                   float(mass@np.arange(len(mass))/chance)) if chance else (1.,None,None))
        if unpaid_window is None:
            return result
        reserved = self.vacancy_demand.reserved_share if self.vacancy_demand else 0.
        m = min(unpaid_window, len(mass))
        unpaid = unpaid_window - mass[:m] @ (unpaid_window-np.arange(m)-reserved)
        return (*result, float(unpaid))

    def evaluate(self,rents,horizon,*,delay=0,age=0,occupied=False,hold=None,pricing_window=False):
        rents = np.atleast_1d(rents)
        if not occupied and self.quote_ceiling < self.floor:
            months = max(0,horizon-delay)
            if self.pricing.withdrawal_rule == "vacancy_wait_review":
                deadline = min(months,max(0,self.pricing.vacancy_deadline_months-age))
            else:
                deadline = self.listing_window(months,age)
            active = annuity(min(months,deadline),self.v)
            growth = self.costs.monthly_growth
            indexed = annuity(min(months,deadline),self.v*growth)*growth**(delay-1)
            factor = self.v**delay
            if self.pricing.uses_tenancy_calendar:
                expenses, outside_fixed = self.calendar_costs(horizon,delay,deadline,1.)
            else:
                expenses = factor*(self.costs.pv(months,self.v,deadline,1.,delay) +
                                   self.withdrawn_cost*(annuity(months,self.v)-active))
                outside_fixed = None
            return Value(0.,0.,expenses,factor*active,
                         float(min(deadline,self.wait_limit)),0.,0.,1.,factor*indexed,
                         withdrawn_months_pv=self.withdrawn_exposure(horizon,delay,deadline,1.),withdrawn_fixed_pv=outside_fixed)
        flows, deadline, outside_fixed = self._cash_with_deadline(rents,horizon,delay=delay,age=age,occupied=occupied,
                                                                 hold=hold,pricing_window=pricing_window)
        i = int(np.argmax(flows[0]-flows[1]))
        end = deadline[i] if isinstance(deadline,np.ndarray) else deadline
        outside = self.withdrawn_exposure(horizon,delay,end,flows[6][i])
        if self.pricing.successor_vacancy_rule == "listing_calendar":
            growth = self.costs.monthly_growth
            full = self.v**delay * annuity(max(0,horizon-delay), self.v*growth) * growth**(delay-1)
            outside = max(0., full - flows[7][i])
        if outside_fixed is not None:
            outside_fixed = float(outside_fixed[i]) if outside else 0.
        return Value(float(rents[i]),*(float(x[i]) for x in flows),withdrawn_months_pv=float(outside),withdrawn_fixed_pv=outside_fixed)

    def planned_opening(self, floor, rent, delay, age, hold):
        if self.quote_ceiling < floor:
            wait = self.listing_window(self.wait_limit,age)
            return fractional_value(lambda h:self.evaluate(0.,h,delay=delay,age=age,hold=hold),
                                    self.pricing.opening_horizon_months+wait+delay,float(wait))
        if rent is None:
            rents = self.grid(floor,self.quote_ceiling)
        else:
            rents = np.array([min(self.quote_ceiling, max(floor, rent))])
        path,deadline,fixed_wait = self.path(rents,self.wait_limit+self.pricing.opening_horizon_months,age,hold)
        unlet = 1. - np.cumsum(path.mass, axis=0)
        waits = unlet[:self.wait_limit].clip(0.,1.).sum(axis=0)
        if self.pricing.withdrawal_rule == "vacancy_wait_review":
            waits += max(0,self.wait_limit-len(path.mass))*path.unlet
        horizons = self.pricing.opening_horizon_months + waits + delay
        if self.model.tenancy:
            if isinstance(deadline,np.ndarray):
                unlet = np.where(np.arange(len(path.mass))[:,None]<deadline,unlet,0.)
            receipts,expenses,active,indexed = self.signed_cohort(False).cash_by_horizon(
                path.mass,path.prices,horizons-delay,self.v,self.costs,delay,unlet=unlet)
            if self.withdrawn_cost:
                for j, end in enumerate(horizons-delay):
                    stop = deadline[j] if isinstance(deadline,np.ndarray) else deadline
                    if end > stop:
                        expenses[j] += self.withdrawn_cost*path.unlet[j]*(prorated_annuity(end,self.v)-annuity(stop,self.v))
            i = int(np.argmax(receipts-expenses))
            rounds = min(len(path.mass),math.floor(horizons[i])-delay)
            factor = self.v**delay
            stop = deadline[i] if isinstance(deadline,np.ndarray) else deadline
            outside = self.withdrawn_exposure(horizons[i],delay,stop,path.unlet[i])
            return Value(float(rents[i]),float(factor*receipts[i]),float(factor*expenses[i]),
                         float(factor*active[i]),float(fixed_wait[i]),float(path.first[i]) if rounds else 0.,
                         float(path.later[i]) if rounds>1 else 0.,float(path.survival[rounds-1,i]) if rounds else 1.,
                         float(factor*indexed[i]),float(horizons[i]),float(waits[i]),withdrawn_months_pv=float(outside))
        lower = np.floor(horizons).astype(int)
        fraction = horizons-lower
        # Group quotes sharing an integer endpoint to retain the vectorized cash ledger.
        nets = np.zeros(len(rents))
        for endpoint in np.unique(np.r_[lower,lower+1]):
            weight = np.where(lower==endpoint,1.-fraction,np.where(lower+1==endpoint,fraction,0.))
            use = weight>0
            if use.any():
                gross,cost,*_ = self.cash(rents[use],int(endpoint),delay=delay,age=age,hold=hold)
                nets[use] += weight[use]*(gross-cost)
        i = int(np.argmax(nets))
        def at(months):
            return self.evaluate(rents[i],months,delay=delay,age=age,hold=hold)
        return fractional_value(at,float(horizons[i]),float(waits[i]))

    def opening(self,floor,horizon=None,*,rent=None,delay=0,age=0,hold=None):
        if not self.rentable:
            raise ValueError("A rental forecast requires a habitable target condition")
        if self.variable_horizon and (rent is None or horizon is None):
            key = floor, rent, delay, age, hold
            if key not in self.openings:
                self.openings[key] = self.planned_opening(floor,rent,delay,age,hold)
            chosen = self.openings[key]
            if horizon is None:
                return chosen
            rent = chosen.rent
        if horizon is None:
            horizon = self.pricing.opening_horizon_months+delay
        parity = self.pricing.renewal_pricing_rule == "vacancy_parity"
        if rent is None:
            quote_horizon = self.pricing.opening_horizon_months+delay
            selection = floor,delay,age,hold
            chosen = self.openings.get(selection)
            if chosen is None:
                grid = self.grid(floor,self.quote_ceiling)
                if len(grid) == 1 and horizon != quote_horizon:
                    # A single candidate already determines the opening ask. The
                    # investment still needs its full, vacancy-adjusted cash flow.
                    rent = float(grid[0])
                else:
                    chosen = self.evaluate(grid,quote_horizon,age=age,delay=delay,hold=hold,pricing_window=parity)
                    self.openings[selection] = chosen
            if chosen is not None:
                if horizon == quote_horizon:
                    return chosen
                rent = chosen.rent
        if self.pricing.occupied_rent_cap_multiple is not None:
            rent = min(rent,self.quote_ceiling)
        return self.evaluate(rent,horizon,delay=delay,age=age,hold=hold,
                             pricing_window=parity and horizon == self.pricing.opening_horizon_months+delay)

    def after_departure(self,floor,horizon,*,release_in=1):
        # The unit pays routine costs in any known interval before it can be listed.
        parity = self.pricing.renewal_pricing_rule == "vacancy_parity"
        if parity and horizon is None:
            horizon = self.pricing.opening_horizon_months
        key = floor,horizon,release_in
        if key in self.departures:
            return self.departures[key]
        if parity and horizon == self.pricing.opening_horizon_months:
            # Losing the expiry month shortens the available collection window.
            vacant = self.evaluate(self.grid(floor,self.quote_ceiling),horizon,delay=release_in,pricing_window=True)
        else:
            vacant = self.opening(floor,horizon,delay=release_in)
        idle = release_in if horizon is None else min(horizon,release_in)
        expenses = (self.calendar_costs(idle,0,idle,0.)[0] if self.pricing.uses_tenancy_calendar
                    else self.costs.pv(idle,self.v,idle,0.,0))
        indexed = None
        if parity and vacant.indexed_active is not None:
            growth = self.costs.monthly_growth
            indexed = vacant.indexed_active + annuity(idle,self.v*growth)/growth
        result = replace(vacant, expenses=vacant.expenses+expenses,
                         active=vacant.active+annuity(idle,self.v), wait=vacant.wait+idle, first=0.,
                         indexed_active=indexed, planning_wait=(None if vacant.planning_wait is None
                                                            else vacant.planning_wait+idle))
        self.departures[key] = result
        return result

    def parity_renewal(self, old, cap, floor, *, offered=None):
        horizon = self.pricing.opening_horizon_months
        vacancy = self.after_departure(floor, horizon)
        if self.pricing.uses_tenancy_calendar:
            def difference(rent):
                return self.evaluate(rent,horizon,occupied=True).net - vacancy.net
            lower = difference(0.)
            if lower >= 0:
                parity_rent = 0.
            elif not self.perpetual:
                # Future successor terms are independent of this tenant's rent.
                parity_rent = -lower / retained_months(horizon,self.term,self.retention,self.v)[0]
            else:
                # The first contract is guaranteed; even zero successor receipts give an upper bound.
                expenses = self.calendar_costs(horizon,0,horizon,0.)[0]
                upper = max(1., (vacancy.net+expenses)/annuity(min(self.term,horizon), self.v) + 1.)
                parity_rent = brentq(difference,0.,upper,xtol=1e-7)
        else:
            occupied_cost = self.costs.pv(horizon, self.v, horizon, 0., 0)
            parity_rent = (vacancy.net + occupied_cost) / annuity(horizon, self.v)
        if offered is None:
            basis = parity_rent
            if self.pricing.uses_listing_reference:
                basis = min(basis, vacancy.rent) if self.quote_ceiling >= floor else 0.
            offered = min(cap, max(old, (1-self.pricing.risk_discount) * basis))
        accepted = self.evaluate(offered, horizon, occupied=True, pricing_window=True)
        return replace(accepted, valuation_months=horizon, parity_rent=parity_rent,
                       replacement_quote=vacancy.rent if self.quote_ceiling >= floor else None,
                       replacement_profit=vacancy.net)

    def planned_renewal(self, old, cap, floor, *, offered=None):
        lower = min(old,cap)
        replacement = self.opening(floor,None,delay=1)
        wait_if_rejected = 1.+replacement.planning_wait
        def window(rent):
            stay = self.probability(rent,self.model.renewal,old)
            wait = float((1.-stay)*wait_if_rejected)
            return stay,wait,self.pricing.opening_horizon_months+wait
        def at_rent(rent):
            _,wait,months = window(rent)
            return fractional_value(lambda h:self.renewal(old,cap,floor,h,offered=rent),
                                    months,wait)
        if offered is not None:
            return at_rent(offered)
        if lower == cap:
            return at_rent(lower)
        # The weighted horizon changes with the offer. Check endpoints and refine
        # local maxima, including maxima close to the edges of the legal interval.
        prices = np.linspace(lower,cap,max(3,self.pricing.grid_points))
        endpoints = {}
        def net(rent,stay=None):
            if not self.model.tenancy:
                return at_rent(rent).net
            if stay is None:
                stay,_,months = window(rent)
            else:
                months = self.pricing.opening_horizon_months+(1.-stay)*wait_if_rejected
            lo = math.floor(months)
            total = 0.
            for h,weight in ((lo,1.-(months-lo)),(lo+1,months-lo)):
                if not weight:
                    continue
                if h not in endpoints:
                    endpoints[h] = (self.signed_cohort(True).accepted_curve(h,self.v),
                                    self.evaluate(old,h,occupied=True).expenses,self.after_departure(floor,h).net)
                curve,cost,fallback = endpoints[h]
                total += weight*(stay*(curve(rent)[0]-cost)+(1.-stay)*fallback)
            return total
        acceptance = self.probability(prices,self.model.renewal,old)
        values = [net(r,p) for r,p in zip(prices,acceptance,strict=True)]
        best_index = int(np.argmax(values))
        best_price,best_net = prices[best_index],values[best_index]
        for i,value in enumerate(values):
            left,right = max(0,i-1),min(len(prices)-1,i+1)
            if value >= max(values[left],values[right]):
                opt = minimize_scalar(lambda r:-net(r),bounds=(prices[left],prices[right]),method="bounded")
                if -opt.fun > best_net:
                    best_price,best_net = opt.x,-opt.fun
        return at_rent(best_price)

    def renewal_ceiling(self, old, legal):
        multiple = self.pricing.occupied_rent_cap_multiple
        if multiple is None or self.pricing.uses_listing_reference:
            return legal
        mean = self.cap_reference[0]
        return min(legal,max(old,multiple*(old if mean is None else mean)))

    def comparable_audit(self):
        rent, count, source = self.cap_reference
        if self.pricing.uses_listing_reference:
            ref = self.evidence.listing_reference
            details = dict(listing_reference_rent=rent, listing_comparable_count=count,
                           listing_reference_source=source, listing_mean_age=ref.mean_age if ref else None,
                           listing_adjusted_reference=ref.adjusted if ref else None)
            if self.pricing.quote_reference_rule == "listing_price_buckets":
                details.update(listing_price_bucket=ref.bucket_position if ref else None,
                               listing_history_months=self.pricing.listing_history_months)
            if self.pricing.quote_reference_rule == "condition_buckets":
                details.update(getattr(self, "condition_audit", {}))
            return details
        return dict(occupied_reference_rent=rent, occupied_comparable_count=count, occupied_reference_source=source)

    def renewal(self,old,cap,floor,horizon,*,offered=None):
        if self.pricing.renewal_pricing_rule == "vacancy_parity":
            pricing_horizon = self.pricing.opening_horizon_months
            if horizon == pricing_horizon:
                return self.parity_renewal(old,cap,floor,offered=offered)
            if offered is None:
                offered = self.parity_renewal(old,cap,floor).rent
            return self.evaluate(offered,horizon,occupied=True,pricing_window=horizon<pricing_horizon)
        fallback = self.after_departure(floor,horizon)
        if offered is None:
            lower = min(old,cap)
            offered = lower
            if lower < cap:
                # Conditional cash is piecewise-linear and concave in the offer.
                # Logistic demand has an elastic tail. Once its marginal return
                # turns negative it stays negative, including at cap breakpoints.
                first = annuity(min(horizon,self.term),self.v)
                mature = self.v**self.term*annuity(horizon-self.term,self.v)
                elasticity = self.model.renewal[1]+self.model.renewal[-1]
                if self.model.tenancy:
                    curve=self.signed_cohort(True).accepted_curve(horizon,self.v)
                    opex=self.evaluate(old,horizon,occupied=True).expenses
                else:
                    opex=self.costs.pv(horizon,self.v,horizon,0.,0)
                    a,b=self.model.incumbent_mature
                    def curve(r):
                        pieces=[(a*r+b*self.rent_anchor,a),(self.ceiling,0.)]
                        if self.regulated and self.flat_cap:
                            pieces.append((r,1.))
                        continuation,slope=min(pieces)
                        return first*r+mature*continuation,first+mature*slope

                def marginal(r):
                    receipts,slope=curve(r)
                    gain=receipts-opex-fallback.net
                    p = self.probability(r,self.model.renewal,old)
                    local_elasticity=elasticity+sum(self.model.renewal[j] for j,knot in
                        enumerate(self.model.price_knots,len(TENANCY_FEATURES)) if r>=knot*self.evidence.price_index)
                    penalty = local_elasticity*(1-p)*gain/r if r >= .01 else 0.
                    return slope+penalty

                if marginal(lower) > 0:
                    upper = min(cap,max(.01,lower+1.,self.evidence.base))
                    while upper < cap and marginal(upper)>0:
                        upper = min(cap,2*upper)
                    offered = upper if marginal(upper)>=0 else brentq(marginal,lower,upper,xtol=1e-7)
        p = float(self.probability(offered,self.model.renewal,old))
        accepted = self.evaluate(offered,horizon,occupied=True)
        return Value(float(offered),p*accepted.receipts+(1-p)*fallback.receipts,
                     p*accepted.expenses+(1-p)*fallback.expenses,p*accepted.active+(1-p)*fallback.active,
                     (1-p)*fallback.wait,p,fallback.later,(1-p)*fallback.unlet)
