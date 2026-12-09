"""Apply one discounted operating account to the alternatives actually available to an owner."""
from dataclasses import dataclass
import math

from .landlord_market import MarketMonth, Observation
from .config import PERPETUAL_STABILIZATION
from .landlord_profit import Costs, RentForecast, Value, annuity, active_pv
from .listing_pressure import discounted_months
from .maintenance import cost_at_quality
from .opening_rent import opening_hold_months
from .renovations import RenovationOption, wear_clock_origin


@dataclass(frozen=True)
class Entry:
    rental: Value
    alternative_pv: float
    observed: bool

    @property
    def gain(self):
        return self.rental.net-self.alternative_pv


class LandlordAppraisal:
    def __init__(self, config, city, policy):
        self.city, self.policy = city, policy
        self.pricing, self.economy = config.pricing, config.economy
        self.config = config
        self.market = None
        self.decision_month = None
        self.forecasts = {}
        self.renewals = {}
        self.entries = {}
        self.occupied = {}

    def begin_month(self, *, evidence_month=None):
        self.market = MarketMonth.from_city(self.city, self.config, as_of=evidence_month)
        self.decision_month = self.city.month
        self.forecasts.clear()
        self.renewals.clear()
        self.entries.clear()
        self.occupied = self.market.contracts

    def refresh_occupied(self):
        """After moves and construction, use the contracts in force when quotes are set."""
        if self.pricing.occupied_rent_cap_multiple is None:
            return
        occupied = {}
        for aid, lease in self.city.leases.items():
            u = self.city.apartments[aid]
            occupied.setdefault(u.neighborhood_id, []).append(Observation(aid,u.quality,lease.rent))
        self.occupied = occupied
        self.forecasts.clear()
        self.renewals.clear()
        self.entries.clear()

    def forecast(self, unit, quality=None, delay=0, *, rent_month=None):
        if self.decision_month != self.city.month:
            self.begin_month()
        q = unit.quality if quality is None else quality
        ceiling = self.policy.maximum_legal_rent(unit,self.city.month+delay if rent_month is None else rent_month,new_lease=True)
        lease=self.city.leases.get(unit.id)
        key = (unit.id,q,ceiling,unit.operating_cost,unit.maintenance_rent_surcharge,
               unit.last_rent,delay,lease.start_month if lease else None)
        if key not in self.forecasts:
            owner, area = self.city.landlords[unit.owner_id],unit.neighborhood_id
            ev = self.market.evidence(owner.id,area,owner.information_score,unit.id,q,unit.last_rent)
            e = self.economy
            surcharge = unit.maintenance_rent_surcharge
            reassessed = self.market.assessment(owner.id,area,owner.information_score,unit.id,q,
                                                e.maintenance_rent_share,surcharge)
            cost = cost_at_quality(unit,q,e)
            review = max(0,(self.city.last_maintenance_rent_review_month or 0)+e.maintenance_rent_review_months-self.city.month)
            growth = 1+e.monthly_inflation_rate
            # During construction, assessments use the existing quality until completion.
            # The first review at or after handover can reflect the new quality.
            if delay and q != unit.quality and review < delay:
                old_estimate = self.market.assessment(owner.id,area,owner.information_score,unit.id,
                                                      unit.quality,e.maintenance_rent_share,surcharge)
                surcharge = old_estimate
                review += math.ceil((delay-review)/e.maintenance_rent_review_months)*e.maintenance_rent_review_months
            fixed = cost-unit.maintenance_rent_surcharge
            costs = Costs(fixed,surcharge,reassessed,review,growth)
            regulated = self.policy.regulated(unit)
            future_cost = fixed*growth**delay+(reassessed if review <= delay else surcharge)
            floor = min(ceiling,future_cost*(1 if regulated else self.pricing.vacancy_floor_multiple))
            self.forecasts[key] = RentForecast(ev,q,regulated,self.pricing,e,ceiling,costs,floor,
                                               perpetual=regulated and self.config.run.scenario in PERPETUAL_STABILIZATION,
                                               tenure=max(0,self.city.month-lease.start_month) if lease else 0)
            multiple = self.pricing.occupied_rent_cap_multiple
            if multiple is not None:
                f = self.forecasts[key]
                f.cap_reference = self.market.occupied_reference(self.occupied.get(area,()),q)
                mean = f.cap_reference[0]
                if mean is not None:
                    f.quote_ceiling = min(ceiling,multiple*mean)
        return self.forecasts[key]

    def opening(self,unit,*,rent=None,age=0):
        f = self.forecast(unit)
        return f.opening(f.floor,None,rent=rent,age=age)

    def renewal(self,unit,horizon=None,*,effective_month=None):
        f = self.forecast(unit,rent_month=effective_month)
        h = self.pricing.opening_horizon_months
        target = horizon if f.variable_horizon else (h if horizon is None else horizon)
        lease = self.city.leases[unit.id]
        promised = lease.offered_renewal_rent if lease.next_review_month <= self.city.month else None
        key = unit.id,target,effective_month,promised
        if key not in self.renewals:
            old = lease.rent
            cap = self.policy.maximum_legal_rent(unit,self.city.month if effective_month is None else effective_month,new_lease=False)
            cap = f.renewal_ceiling(old,cap)
            if target is None:
                self.renewals[key] = f.planned_renewal(old,cap,f.floor,offered=promised)
            else:
                offer = promised
                if offer is None and (f.variable_horizon or h != target):
                    offer = self.renewal(unit,effective_month=effective_month).rent
                self.renewals[key] = f.renewal(old,cap,f.floor,target,offered=offer)
        return self.renewals[key]

    def entry(self,unit):
        f = self.forecast(unit)
        if unit.id not in self.entries:
            reserve = unit.reserve_value is not None
            h = self.pricing.reserve_horizon_months if reserve else (None if f.variable_horizon else self.pricing.opening_horizon_months)
            rental = f.opening(f.floor,h)
            opportunity = 0.
            if reserve:
                growth = 1+self.economy.monthly_inflation_rate
                # Once an unsold unit reaches the deadline it returns to alternative use.
                k = h if f.regulated else self.pricing.vacancy_deadline_months
                indexed_active = rental.indexed_active
                if indexed_active is None:
                    indexed_active = (rental.active if growth == 1. else
                                      active_pv(h,f.v*growth,k,rental.unlet)/growth)
                opportunity = float(indexed_active)*unit.reserve_value*growth**self.city.month
            seen = bool(f.evidence.signed_count or f.evidence.priced_count)
            self.entries[unit.id] = Entry(rental,opportunity,seen)
        return self.entries[unit.id]

    def continuing_quote(self,unit):
        if unit.withdrawn:
            return self.opening(unit).rent,0,None
        start = unit.listing_start_month if unit.listing_start_month is not None else unit.last_listing_month
        if start is None:
            return self.opening(unit).rent,0,None
        start = max(1,start)  # Initial matching takes no calendar time.
        age = max(0,self.city.month-start)
        if unit.last_listing_month is None:
            return self.opening(unit,age=age).rent,age,None
        wait = unit.opening_expected_wait
        if wait is None:
            wait = self.opening(unit,rent=unit.asking_rent).wait
        hold = opening_hold_months(wait)
        elapsed = discounted_months(self.city.month,unit.last_listing_month,start,hold)
        f = self.forecast(unit)
        quote = min(f.quote_ceiling,max(f.floor,unit.asking_rent*(1-self.pricing.vacancy_discount_rate)**elapsed))
        return quote,age,max(1,hold-age)

    def projects(self,unit,*,notice=0):
        e = self.economy
        h = e.renovation_horizon_months
        cash = self.city.landlords[unit.owner_id].cash
        feasible = [(gain,multiple*unit.last_rent,duration) for gain,multiple,duration in
                    zip(e.renovation_quality_gains,e.renovation_rent_multipliers,e.renovation_durations,strict=True)
                    if multiple*unit.last_rent <= cash and (e.maximum_quality is None or unit.quality+gain <= e.maximum_quality)
                    and duration + notice < h]
        if not feasible:
            return []
        f = self.forecast(unit)
        if unit.withdrawn:
            # If it can profitably re-enter now, that alternative is available without renovating.
            decision = self.entry(unit)
            idle = not decision.observed or decision.gain <= max(0.,unit.withdrawn_profit_pv or 0.)
        else:
            idle = False
        if idle:
            def baseline(period):
                return 0.
            base_wait = 0.
        elif unit.id in self.city.leases:
            def baseline(period):
                # Notice-month rent and maintenance are common to both alternatives.
                value = self.renewal(unit,period-notice,effective_month=self.city.month+notice)
                return f.v**notice * value.net
            base_wait = self.renewal(unit,h-notice,effective_month=self.city.month+notice).wait
        elif not unit.withdrawn and unit.available_from > self.city.month:
            release_in = unit.available_from-self.city.month
            def baseline(period):
                return f.after_departure(f.floor,period,release_in=release_in).net
            base_wait = f.after_departure(f.floor,h,release_in=release_in).wait
        else:
            quote,age,hold = self.continuing_quote(unit)
            def baseline(period):
                return f.opening(f.floor,period,rent=quote,age=age,hold=hold).net
            base_wait = f.opening(f.floor,h,rent=quote,age=age,hold=hold).wait
        base = baseline(h)
        a = annuity(h,f.v)
        options = []
        for gain,cost,duration in feasible:
            delay = duration + notice
            handover_quality = unit.quality
            if e.degradation_enabled:
                wear_age = self.city.month-wear_clock_origin(unit)
                ticks = (wear_age+delay)//e.degradation_interval_months-wear_age//e.degradation_interval_months
                handover_quality = min(unit.quality,max(e.minimum_quality,unit.quality-ticks*e.degradation_quality_loss))
            target = self.forecast(unit,handover_quality+gain,delay)
            rental = target.opening(target.floor,h,delay=delay)
            improvement = rental.net-base
            discounted_cost = cost * f.v**notice
            if improvement <= discounted_cost:
                continue
            missed = baseline(delay)
            failure,signed,conditional_wait = target.lease_outcomes(rental)
            options.append(RenovationOption(gain,duration,cost,signed,
                           target.costs.fixed+target.costs.reassessed,base/a,improvement/a,
                           improvement+missed,missed,improvement-discounted_cost,conditional_wait,base_wait,
                           baseline_operating_pv=base,project_operating_pv=rental.net,valuation_months=h,
                           project_opening_quote=rental.rent,probability_unlet_at_pricing_cutoff=failure))
        return options

    def buyout_alternatives(self,unit,renewal):
        h,e = self.economy.buyout_landlord_months,self.economy
        f = self.forecast(unit)
        replacement = f.after_departure(f.floor,h)
        # A successful paid agreement in the ordinary-choice protocol is conditional
        # on the tenant staying without payment. The probability of reaching that
        # branch multiplies both the gain and the payment, and cancels from the bid.
        stay = f.evaluate(renewal,h,occupied=True)
        return replacement,stay
