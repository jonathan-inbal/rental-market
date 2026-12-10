"""Expected discounted rental cash flow, measured from the owner's decision month."""
from dataclasses import dataclass, replace
from functools import lru_cache
import math

import numpy as np
from scipy.special import expit
from scipy.optimize import brentq, minimize_scalar

from .opening_rent import grid_multipliers
from .tenancy_cash import SignedTenancy
from .landlord_market import TENANCY_FEATURES


@lru_cache(maxsize=2048)
def annuity(n, v):
    """PV of one dollar at the end of each of n months."""
    if n <= 0:
        return 0.
    return n if v == 1 else v*math.expm1(n*math.log(v))/(v-1)


def active_pv(n, v, deadline, unlet):
    # Complete failures pay upkeep until withdrawal. Successful units remain active.
    return annuity(n,v) - unlet*(annuity(n,v)-annuity(min(n,deadline),v))


@lru_cache(maxsize=1024)
def calendar(n, rounds, term, v):
    delay = np.arange(rounds)[:,None]
    def discounted_sequence(length):
        return length if v == 1 else v*np.expm1(length*math.log(v))/(v-1)
    first_term = v**delay*discounted_sequence(np.minimum(term,n-delay))
    later_terms = v**(delay+term)*discounted_sequence(np.maximum(0,n-delay-term))
    return delay,first_term,later_terms


def price_effect(rents, base, model, weights, price_index):
    safe=np.maximum(.01,rents)
    effect=weights[1]*np.log(safe/base)
    for j,knot in enumerate(model.price_knots,len(TENANCY_FEATURES)):
        effect+=weights[j]*np.maximum(0.,np.log(safe/(knot*price_index)))
    return effect


def hazards(rents, base, first_index, later_index, model, age, offsets, price_index=1., demand=None):
    if demand is not None:
        return np.broadcast_to(demand.probability(rents), (len(offsets), rents.shape[-1]))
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


def lease_path(rents, base, floor, first_index, later_index, model, *,
               horizon, deadline, age, term, v, markdown, hold,price_index=1., demand=None):
    rounds = min(horizon,deadline)
    d,initial,mature = calendar(horizon,rounds,term,v)
    prices = np.maximum(np.minimum(rents,floor),rents*(1-markdown)**np.maximum(0,d-hold+1))
    h = hazards(prices,base,first_index,later_index,model,age,d,price_index,demand)
    survival = np.cumprod(1-h,axis=0)
    before = np.ones_like(h)
    before[1:] = survival[:-1]
    zeros = np.zeros_like(rents,dtype=float)
    return LeasePath(before*h,prices,initial,mature,survival[-1] if rounds else 1.+zeros,
                     h[0] if rounds else zeros,h[1] if rounds>1 else zeros,survival)


@dataclass(frozen=True)
class Costs:
    fixed: float
    surcharge: float
    reassessed: float
    review_in: int
    monthly_growth: float = 1.

    def pv(self, n, v, deadline, unlet, offset):
        active = active_pv(n,v,deadline,unlet)
        fixed = active if self.monthly_growth == 1 else (
            active_pv(n,v*self.monthly_growth,deadline,unlet)*self.monthly_growth**(offset-1))
        before = active_pv(min(n,max(0,self.review_in-offset)),v,deadline,unlet)
        return self.fixed*fixed + self.reassessed*active + (self.surcharge-self.reassessed)*before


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
        for name in ("receipts","expenses","active","indexed_active"):
            a,b = getattr(start,name),getattr(end,name)
            if a is not None:
                changes[name] = a+fraction*(b-a)
    return replace(start,valuation_months=months,planning_wait=wait,**changes)


class RentForecast:
    def __init__(self, evidence, quality, regulated, pricing, economy, ceiling, costs, floor=0., perpetual=False,
                 tenure=0, *, contract_cap=None, review_interval=None, vacancy_demand=None):
        self.vacancy_demand = vacancy_demand
        self.evidence = evidence
        self.pricing = pricing
        self.model = pricing.profit_model
        self.tenure=tenure
        self.features = (evidence.tenancy_features(quality,regulated)+(0.,)*len(self.model.price_knots) if self.model.tenancy
                         else evidence.features(quality,regulated))
        self.rent_anchor = evidence.base if evidence.positive_reference else 0.
        self.regulated = regulated
        self.v = economy.monthly_discount_factor
        self.term = economy.review_interval if review_interval is None else review_interval
        self.ceiling = ceiling
        self.costs = costs
        self.floor = floor
        self.perpetual = perpetual
        cap = contract_cap
        if cap is None:
            cap = economy.inflation_rate if economy.stabilized_cap_mode == "inflation" else economy.annual_cap
        self.flat_cap = cap == 0.
        self.signed = {}
        if self.model.tenancy:
            market=(evidence.new_lease_rent or self.rent_anchor)
            for incumbent in (False,True):
                profile=self.model.tenancy.profile(evidence,incumbent,regulated,perpetual,tenure)
                self.signed[incumbent]=SignedTenancy(self.model.tenancy,profile,self.term,market,
                                                     regulated,perpetual,cap)
        self.first_index = self.index(self.model.first)
        self.later_index = self.index(self.model.later)
        self.openings = {}
        self.departures = {}
        self.quote_ceiling = ceiling
        self.cap_reference = (None, 0, "disabled")

    @property
    def variable_horizon(self):
        return self.pricing.rental_horizon_rule == "term_plus_vacancy"

    @property
    def wait_limit(self):
        return self.pricing.vacancy_forecast_limit_months if self.variable_horizon else self.pricing.opening_horizon_months

    def index(self, coefficients):
        return math.fsum(a*b for a,b in zip(self.features,coefficients))

    def grid(self, floor, ceiling):
        if not self.evidence.positive_reference:
            return np.array([min(floor,ceiling)])
        multipliers = grid_multipliers(self.pricing.grid_min_multiplier,self.pricing.grid_max_multiplier,
                                      self.pricing.grid_points)
        grid = np.clip(self.evidence.base*np.asarray(multipliers),min(floor,ceiling),ceiling)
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

    def path(self,rents,n,age,hold):
        remaining = max(0,self.pricing.vacancy_deadline_months-age)
        deadline = n if self.regulated else remaining
        clock = self.wait_limit
        if not self.regulated:
            clock = min(clock,remaining)
        base = self.evidence.base
        wait = frozen_wait(rents,base,self.first_index,self.later_index,self.model,age,clock,self.evidence.price_index,self.vacancy_demand)
        if hold is None:
            hold = hold_rounds(wait)
        path = lease_path(rents,base,self.floor,self.first_index,self.later_index,self.model,
                          horizon=n,deadline=deadline,age=age,term=self.term,v=self.v,
                          markdown=self.pricing.vacancy_discount_rate,hold=hold,price_index=self.evidence.price_index,demand=self.vacancy_demand)
        return path,deadline,wait

    def cash(self,rents,horizon,*,delay=0,age=0,occupied=False,hold=None):
        n = max(0,horizon-delay)
        if self.signed:
            if occupied:
                prices=rents[None,:]
                mass=np.ones_like(prices)
                first=later=mass[0]
                wait=unlet=np.zeros_like(rents)
            else:
                path,_,wait=self.path(rents,n,age,hold)
                mass,prices=path.mass,path.prices
                first,later,unlet=path.first,path.later,path.unlet
            receipts,expenses,active,indexed=self.signed[occupied].cash(mass,prices,n,self.v,self.costs,delay)
            factor=self.v**delay
            return factor*receipts,factor*expenses,factor*active,wait,first,later,unlet,factor*indexed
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
        return factor*receipts,factor*expenses,factor*active,wait,first,later,unlet

    def lease_outcomes(self,value,age=0):
        if self.quote_ceiling < self.floor:
            return 1.,None,None
        n = self.wait_limit
        path,_,_ = self.path(np.array([value.rent]),n,age,None)
        mass = path.mass[:,0]
        chance = mass.sum()
        if chance == 0:
            return 1.,None,None
        return (float(path.unlet[0]),float(mass@path.prices[:,0]/chance),
                float(mass@np.arange(len(mass))/chance))

    def evaluate(self,rents,horizon,*,delay=0,age=0,occupied=False,hold=None):
        rents = np.atleast_1d(rents)
        if not occupied and self.quote_ceiling < self.floor:
            months = max(0,horizon-delay)
            deadline = months if self.regulated else max(0,self.pricing.vacancy_deadline_months-age)
            active = annuity(min(months,deadline),self.v)
            growth = self.costs.monthly_growth
            indexed = annuity(min(months,deadline),self.v*growth)*growth**(delay-1)
            factor = self.v**delay
            return Value(0.,0.,factor*self.costs.pv(months,self.v,deadline,1.,delay),factor*active,
                         float(min(deadline,self.wait_limit)),0.,0.,1.,factor*indexed)
        flows = self.cash(rents,horizon,delay=delay,age=age,occupied=occupied,hold=hold)
        i = int(np.argmax(flows[0]-flows[1]))
        return Value(float(rents[i]),*(float(x[i]) for x in flows))

    def planned_opening(self, floor, rent, delay, age, hold):
        if self.quote_ceiling < floor:
            wait = self.wait_limit if self.regulated else min(self.wait_limit,max(0,self.pricing.vacancy_deadline_months-age))
            return fractional_value(lambda h:self.evaluate(0.,h,delay=delay,age=age,hold=hold),
                                    self.pricing.opening_horizon_months+wait+delay,float(wait))
        if rent is None:
            rents = self.grid(floor,self.quote_ceiling)
        else:
            rents = np.array([min(self.quote_ceiling, max(floor, rent))])
        path,_,fixed_wait = self.path(rents,self.wait_limit+self.pricing.opening_horizon_months,age,hold)
        unlet = 1. - np.cumsum(path.mass, axis=0)
        waits = unlet[:self.wait_limit].clip(0.,1.).sum(axis=0)
        horizons = self.pricing.opening_horizon_months + waits + delay
        if self.signed:
            receipts,expenses,active,indexed = self.signed[False].cash_by_horizon(
                path.mass,path.prices,horizons-delay,self.v,self.costs,delay,unlet=unlet)
            i = int(np.argmax(receipts-expenses))
            rounds = min(len(path.mass),math.floor(horizons[i])-delay)
            factor = self.v**delay
            return Value(float(rents[i]),float(factor*receipts[i]),float(factor*expenses[i]),
                         float(factor*active[i]),float(fixed_wait[i]),float(path.first[i]) if rounds else 0.,
                         float(path.later[i]) if rounds>1 else 0.,float(path.survival[rounds-1,i]) if rounds else 1.,
                         float(factor*indexed[i]),float(horizons[i]),float(waits[i]))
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
        if rent is None:
            # Fixed-window historical mode uses the ordinary desk's selected quote.
            selection = floor,delay,age
            if selection not in self.openings:
                grid = self.grid(floor,self.quote_ceiling)
                self.openings[selection] = self.evaluate(grid,self.pricing.opening_horizon_months+delay,age=age,delay=delay)
            chosen = self.openings[selection]
            if horizon == self.pricing.opening_horizon_months+delay:
                return chosen
            rent = chosen.rent
        if self.pricing.occupied_rent_cap_multiple is not None:
            rent = min(rent,self.quote_ceiling)
        return self.evaluate(rent,horizon,delay=delay,age=age,hold=hold)

    def after_departure(self,floor,horizon,*,release_in=1):
        # The unit pays routine costs in any known interval before it can be listed.
        key = floor,horizon,release_in
        if key in self.departures:
            return self.departures[key]
        vacant = self.opening(floor,horizon,delay=release_in)
        idle = release_in if horizon is None else min(horizon,release_in)
        expenses = self.costs.pv(idle,self.v,idle,0.,0)
        result = replace(vacant, expenses=vacant.expenses+expenses,
                         active=vacant.active+annuity(idle,self.v), wait=vacant.wait+idle, first=0.,
                         indexed_active=None, planning_wait=(None if vacant.planning_wait is None
                                                            else vacant.planning_wait+idle))
        self.departures[key] = result
        return result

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
            if not self.signed:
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
                    endpoints[h] = (self.signed[True].accepted_curve(h,self.v),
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
        if multiple is None:
            return legal
        mean = self.cap_reference[0]
        return min(legal,max(old,multiple*(old if mean is None else mean)))

    def renewal(self,old,cap,floor,horizon,*,offered=None):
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
                if self.signed:
                    curve=self.signed[True].accepted_curve(horizon,self.v)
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
