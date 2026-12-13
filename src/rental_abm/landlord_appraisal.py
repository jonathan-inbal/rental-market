"""Apply one discounted operating account to the alternatives actually available to an owner."""
import math
from typing import NamedTuple

from .landlord_market import MarketMonth, Observation
from .landlord_calendar import ConditionOutlook, RenewalEvidence
from .config import PERPETUAL_STABILIZATION
from .landlord_profit import Costs, RentForecast, annuity, markdown_factor
from .listing_pressure import discounted_months
from .listing_outcomes import ObservedRounds
from .maintenance import cost_at_quality, expected_construction_tax
from .opening_rent import opening_hold_months
from .reserve import prepare_conversion_reserves
from .vacancy_beliefs import VacancyBeliefs
from .renovations import wear_clock_origin, worn_quality
from .investment import Entry as Entry  # Preserve the public type and older checkpoint imports.
from .investment import INVESTMENT_DECISIONS, INVESTMENT_VALUATIONS, investment_options


class ConstructionCosts(NamedTuple):
    operating: float
    profit_hurdle: float
    tax: float


class LandlordAppraisal:
    def __init__(self, config, city, policy):
        self.city, self.policy = city, policy
        # Older programmatic policies supplied ceilings only. Use the configured
        # turnover law for both their comparable prices and their future rents.
        self.cap_survives_turnover = getattr(policy, "cap_survives_turnover",
                                             config.run.scenario in PERPETUAL_STABILIZATION)
        prepare_conversion_reserves(city, config)
        self.pricing, self.economy = config.pricing, config.economy
        self.config = config
        self.market = None
        self.beliefs = None
        self.outcome_evidence = None
        self.decision_month = None
        self.forecasts = {}
        self.renewals = {}
        self.entries = {}
        self.reserve_project_rents = {}
        self.occupied = {}
        self.occupied_references = {}

    def begin_month(self, *, evidence_month=None):
        self.market = MarketMonth.from_city(self.city, self.config, as_of=evidence_month,
                                           regulated=self.policy.regulated, cap_survives_turnover=self.cap_survives_turnover)
        self.expiries = RenewalEvidence(self.city,self.market.month,self.pricing,self.config.run.seed) if self.pricing.uses_tenancy_calendar else None
        self.outcome_evidence = None
        if self.pricing.uses_listing_outcomes and self.market.condition is None:
            self.outcome_evidence = ObservedRounds(self.city, self.market.month, self.pricing.listing_history_months,
                                                   self.config.run.seed, self.pricing.own_listing_memory_months)
        if self.pricing.vacancy_belief_rule != "fitted":
            self.beliefs = VacancyBeliefs(self.city, self.market, self.pricing)
        self.decision_month = self.city.month
        self.forecasts.clear()
        self.renewals.clear()
        self.entries.clear()
        self.reserve_project_rents.clear()
        self.occupied = self.market.contracts
        self.occupied_references.clear()

    def refresh_occupied(self, *, after_projects=False):
        """Refresh pricing evidence after moves and construction, before owners post asks."""
        listings = self.pricing.uses_listing_reference
        if self.pricing.occupied_rent_cap_multiple is None and not listings:
            return
        if self.decision_month != self.city.month:
            self.begin_month()
        inventory_changed = listings and self.market.refresh_listing_inventory(self.city)
        if inventory_changed and self.beliefs is not None:
            self.beliefs = VacancyBeliefs(self.city, self.market, self.pricing)
        occupied = {}
        for aid, lease in self.city.leases.items():
            u = self.city.apartments[aid]
            occupied.setdefault(u.neighborhood_id, []).append(Observation(aid,u.quality,lease.rent))
        if after_projects and not inventory_changed and occupied == self.occupied:
            # A vacant construction start or a future notice leaves the cap
            # samples intact. A displacement or a changed comparable does not.
            return
        self.occupied = occupied
        self.occupied_references.clear()
        self.forecasts.clear()
        self.renewals.clear()
        self.entries.clear()
        self.reserve_project_rents.clear()

    def evidence(self, unit, quality):
        """The same owner-visible comparables feed cash forecasts and saved estimates."""
        if self.decision_month != self.city.month:
            self.begin_month()
        owner = self.city.landlords[unit.owner_id]
        return self.market.evidence(owner.id, unit.neighborhood_id, owner.information_score, unit.id, quality, unit.last_rent)

    def forecast(self, unit, quality=None, delay=0, *, rent_month=None, after_renovation=False, curve_batch=None):
        if self.decision_month != self.city.month:
            self.begin_month()
        q = unit.quality if quality is None else quality
        ceiling = self.policy.maximum_legal_rent(unit,self.city.month+delay if rent_month is None else rent_month,new_lease=True)
        lease=self.city.leases.get(unit.id)
        start_offset = (max(0, rent_month-self.city.month)
                        if rent_month is not None and self.pricing.renewal_pricing_rule == "vacancy_parity" else 0)
        if start_offset and self.pricing.uses_tenancy_calendar and self.economy.degradation_enabled:
            age = self.city.month-wear_clock_origin(unit)
            interval = self.economy.degradation_interval_months
            q = worn_quality(q,(age+start_offset)//interval-age//interval,self.economy)
        include_own = not after_renovation and q == unit.quality
        key = (unit.id,q,ceiling,start_offset,unit.operating_cost,unit.maintenance_rent_surcharge,
               unit.last_rent,delay,lease.start_month if lease else None,include_own,after_renovation,unit.pre_renovation_ask)
        if key not in self.forecasts:
            owner, area = self.city.landlords[unit.owner_id],unit.neighborhood_id
            ev = self.evidence(unit, q)
            e = self.economy
            surcharge = unit.maintenance_rent_surcharge
            reassessed = self.market.assessment(owner.id,area,owner.information_score,unit.id,q,
                                                e.tax_rate,surcharge)
            cost = cost_at_quality(unit,q,e)
            review = max(0,(self.city.last_maintenance_rent_review_month or 0)+e.maintenance_rent_review_months-self.city.month)
            growth = 1+e.monthly_inflation_rate
            # During construction, assessments use the existing quality until completion.
            # The first review at or after handover can reflect the new quality.
            if delay and (q != unit.quality or after_renovation) and review < delay:
                if self.pricing.uses_tenancy_calendar and after_renovation:
                    # The bill in force at handover may have been assessed after a wear
                    # event during construction, before the target quality existed.
                    surcharge = self.forecast(unit).condition_periods(delay)[-1].assessment
                else:
                    surcharge = self.market.assessment(owner.id,area,owner.information_score,unit.id,
                                                       unit.quality,e.tax_rate,surcharge)
                review += math.ceil((delay-review)/e.maintenance_rent_review_months)*e.maintenance_rent_review_months
            fixed = cost-unit.maintenance_rent_surcharge
            fixed *= growth**start_offset
            review = max(0, review-start_offset)
            costs = Costs(fixed,surcharge,reassessed,review,growth)
            regulated = self.policy.regulated(unit)
            outlook = (ConditionOutlook(unit,q,self,owner,costs,as_of=self.city.month+start_offset,
                                        handover=delay if after_renovation else 0, include_own=include_own) if self.expiries else None)
            future_cost = fixed*growth**delay+(reassessed if review <= delay else surcharge)
            floor = min(ceiling,future_cost*(1 if regulated else self.pricing.vacancy_floor_multiple))
            rentable = unit.rentable_at(q)
            self.forecasts[key] = RentForecast(ev,q,regulated,self.pricing,e,ceiling,costs,floor,
                                               perpetual=regulated and self.cap_survives_turnover, rentable=rentable,
                                               tenure=max(0,self.city.month-lease.start_month) if lease else 0,
                                               contract_cap=getattr(self.policy, "annual_cap", None),
                                               review_interval=self.policy.review_interval,
                                               outlook=outlook, retention=self.expiries.retention(owner,area,regulated) if self.expiries else None,
                                               vacancy_demand=(self.beliefs.demand(owner, unit, q, unit.last_rent)
                                                               if rentable and self.beliefs else None))
            if not rentable:
                return self.forecasts[key]
            multiple = self.pricing.occupied_rent_cap_multiple
            if self.pricing.uses_listing_reference:
                f = self.forecasts[key]
                reference = ev.listing_reference
                f.cap_reference = reference[:3] if reference is not None else (None, 0, "no_visible_listings")
                if multiple is not None and reference is not None:
                    f.quote_ceiling = min(ceiling, multiple*reference.rent)
            elif multiple is not None:
                f = self.forecasts[key]
                # All owners use the same occupied contracts for this cap at this point in the month.
                reference_key = area, q
                if reference_key not in self.occupied_references:
                    self.occupied_references[reference_key] = self.market.occupied_reference(self.occupied.get(area,()),q)
                f.cap_reference = self.occupied_references[reference_key]
                mean = f.cap_reference[0]
                if mean is not None:
                    f.quote_ceiling = min(ceiling,multiple*mean)
            if self.outcome_evidence is not None:
                self.outcome_evidence.configure(self.forecasts[key], unit, q, owner, include_own=include_own)
            extra = None
            if self.pricing.renovation_quote_rule == "compare_as_is":
                f = self.forecasts[key]
                if after_renovation:
                    extra = self.forecast(unit).fresh_asking_rent
                elif unit.pre_renovation_ask is not None and unit.on_market and lease is None and unit.last_listing_month is None:
                    extra = unit.pre_renovation_ask
                if extra is not None and self.market.condition is None:
                    f.compare_pre_renovation_ask(extra)
            if self.market.condition is not None:
                self.market.condition.configure(self.forecasts[key], unit, q, owner, include_own, extra, curve_batch)
        return self.forecasts[key]

    def opening(self,unit,*,rent=None,age=0):
        f = self.forecast(unit)
        return f.opening(f.floor,None,rent=rent,age=age)

    def vacant_operation(self, unit, *, release_in=0):
        """Value staying on the rental market from today, excluding reserve opportunity income."""
        if release_in:
            f = self.forecast(unit, delay=release_in)
            return f.after_departure(f.floor, None, release_in=release_in)
        if unit.last_listing_month is None or unit.withdrawn:
            start = unit.listing_start_month
            age = 0 if start is None else max(0, self.city.month-max(1, start))
            return self.opening(unit, age=age)
        rent, age, hold = self.continuing_quote(unit)
        f = self.forecast(unit)
        return f.opening(f.floor, None, rent=rent, age=age, hold=hold)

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

    def requires_conversion(self, unit):
        return unit.requires_full_renovation or (self.economy.conversion_only_reserves
                                                 and unit.id in self.city.reserve_apartments)

    def entry(self,unit):
        if self.decision_month != self.city.month:
            self.begin_month()
        if unit.id not in self.entries:
            e = self.economy
            values = INVESTMENT_VALUATIONS[e.renovation_valuation_rule](self, unit, notice=0)
            if self.requires_conversion(unit):
                self.entries[unit.id] = Entry(None, None, values.observed, feasible=False)
                return self.entries[unit.id]
            f = self.forecast(unit)
            reserve = unit.is_reserve
            h = None if f.variable_horizon else self.pricing.opening_horizon_months
            if reserve and e.reservation_share_for(unit) is None:
                h = self.pricing.reserve_horizon_months
            self.entries[unit.id] = INVESTMENT_DECISIONS[e.renovation_decision_rule].entry(values, h)
        return self.entries[unit.id]

    def _project_rental(self, unit, target, quality, horizon, delay):
        if unit.id not in self.city.reserve_apartments:
            return target.opening(target.floor, horizon, delay=delay)
        # Never-admitted units have no incumbent. Some yield identical owner
        # evidence, legal limits and costs at the target quality. Only the
        # rental cash flows are interchangeable: each project's hurdle, wear,
        # construction bill and available funds still belong to that unit.
        calendar = target.condition_periods(horizon) if self.pricing.uses_tenancy_calendar else None
        key = (unit.owner_id, unit.neighborhood_id, quality, horizon, delay, target.evidence, target.vacancy_demand,
               target.costs, calendar, target.retention,
               target.regulated, target.perpetual, target.ceiling, target.quote_ceiling, target.floor, target.opening_candidates)
        if key not in self.reserve_project_rents:
            self.reserve_project_rents[key] = target.opening(target.floor, horizon, delay=delay)
            # The per-target operating value is now cached. Release its cap-by-month
            # working arrays before valuing the rest of the annual reserve portfolio.
            target._successor_calendars.clear()
        return self.reserve_project_rents[key]

    def required_profit(self, unit, rental, fixed_upkeep=None):
        """Required profit for each discounted month the unit is committed to renting."""
        share = self.economy.reservation_share_for(unit)
        if not share:
            return 0.
        fixed = unit.operating_cost-unit.maintenance_rent_surcharge if fixed_upkeep is None else fixed_upkeep
        months = rental.active if rental.indexed_active is None else rental.indexed_active
        return share * fixed * months

    def opening_hold(self, unit):
        if self.pricing.vacancy_markdown_rule in ("fixed", "milestones"):
            return self.pricing.vacancy_markdown_after_months
        wait = unit.opening_expected_wait
        if wait is None:
            wait = self.opening(unit,rent=unit.asking_rent).wait
        return opening_hold_months(wait)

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
        hold = self.opening_hold(unit)
        p = self.pricing
        if p.markdown_milestones:
            last_age = max(0, unit.last_listing_month-start)
            factor = float(markdown_factor(p.vacancy_discount_rate, hold, age-last_age,
                                           age=last_age, milestones=p.markdown_milestones))
        else:
            elapsed = discounted_months(self.city.month,unit.last_listing_month,start,hold)
            factor = (1-p.vacancy_discount_rate)**elapsed
        f = self.forecast(unit)
        quote = min(f.quote_ceiling,max(f.floor,unit.asking_rent*factor))
        return quote,age,max(1,hold-age)

    def withdrawal_wait(self, unit):
        """Conditional time to the first rent payment if today's listing continues."""
        f = self.forecast(unit)
        if f.quote_ceiling < f.floor:
            return 0., math.inf
        quote, age, hold = self.continuing_quote(unit)
        if hold is None:
            hold = (max(1,self.pricing.vacancy_markdown_after_months-age)
                    if self.pricing.vacancy_markdown_rule in ("fixed", "milestones") else opening_hold_months(self.opening(unit,age=age).wait))
        return quote, float(f.additional_unpaid_wait(quote,age,hold)[0])

    def projects(self, unit, *, notice=0, audit=None):
        return investment_options(self, unit, notice, audit)

    def _construction_flows(self, unit, notice, duration):
        """Discount construction bills separately from imputed outside-use profit."""
        e = self.economy
        v = e.monthly_discount_factor
        rule = e.renovation_operating_cost_rule
        # The alternative-use hurdle is independent of whether the unit pays upkeep.
        share = ((e.reservation_share_for(unit) or 0.) if e.renovation_decision_rule == "reservation_hurdle"
                 and e.renovation_cost_rule == "fixed" else 0.)
        tax = 0.
        if rule == "tax_only" and e.tax_rate:
            tax = expected_construction_tax(self.city, unit, e.tax_rate, notice) * v**notice * annuity(duration, v)
        if rule != "full" and not share:
            return ConstructionCosts(tax, 0., tax)

        bill, basis = tax, 0.
        if self.pricing.uses_tenancy_calendar:
            f = self.forecast(unit)
            horizon = notice + duration
            if rule == "full":
                bill = f.calendar_costs(horizon,notice,duration,0.)[0]
                periods = f.condition_periods(horizon)
                for i, period in enumerate(periods):
                    start = max(notice, period.start)
                    end = periods[i+1].start if i+1 < len(periods) else horizon
                    if end > start:
                        tax += period.assessment * (annuity(end, v) - annuity(start, v))
            if share:
                basis = f.calendar_costs(horizon,notice,0,1.)[1]
            return ConstructionCosts(bill, share*basis, tax)
        age = self.city.month - wear_clock_origin(unit)
        required = 0.
        for offset in range(notice, notice+duration):
            ticks = (age+offset)//e.degradation_interval_months-age//e.degradation_interval_months if e.degradation_enabled else 0
            quality = worn_quality(unit.quality,ticks,e)
            forecast = self.forecast(unit,quality)
            costs, v = forecast.costs, forecast.v
            if rule == "full":
                bill += v**offset * costs.pv(1,v,1,0.,offset)
                tax += v**(1+offset) * (costs.surcharge if offset < costs.review_in else costs.reassessed)
            required += share*costs.fixed*costs.monthly_growth**offset*v**(1+offset)
        return ConstructionCosts(bill, required, tax)

    def buyout_alternatives(self,unit,renewal):
        h,e = self.economy.buyout_landlord_months,self.economy
        f = self.forecast(unit)
        replacement = f.after_departure(f.floor,h)
        # A successful paid agreement in the ordinary-choice protocol is conditional
        # on the tenant staying without payment. The probability of reaching that
        # branch multiplies both the gain and the payment, and cancels from the bid.
        stay = f.evaluate(renewal,h,occupied=True)
        return replacement,stay
