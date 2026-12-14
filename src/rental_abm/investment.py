"""Landlord investment decisions. Value each course of action before comparing it."""
from dataclasses import dataclass
from collections.abc import Callable
from functools import cached_property

from .condition_curves import CurveBatch
from .landlord_profit import RentForecast, Value, active_pv, annuity, prorated_annuity
from .maintenance import cost_at_quality
from .opening_rent import exceeds_wait_limit
from .policies.stabilized import Stabilized
from .renovations import Project, RenovationOption, possible_projects, project_constraint, renovation_eligible_month, wear_clock_origin, worn_quality


@dataclass(frozen=True)
class Alternative:
    name: str
    operating: float
    outside_use: float = 0.
    wait: float = 0.
    rent: float | None = None
    first_match: float | None = None

    @property
    def total(self):
        return self.operating + self.outside_use


@dataclass(frozen=True)
class Entry:
    rental: Value | None
    alternative_pv: float | None
    observed: bool
    rental_outside_pv: float = 0.
    feasible: bool = True

    @property
    def gain(self):
        if self.rental is None:
            return -float("inf")
        return self.rental.net + self.rental_outside_pv - self.alternative_pv


@dataclass(frozen=True)
class ImprovedRental:
    forecast: RentForecast
    rent: Value
    quality: float
    construction: float
    invoice_pv: float
    outside_use: float
    legacy_hurdle: float
    construction_tax: float = 0.

    @property
    def operating(self):
        """Rental profit after construction operating bills and the discounted project invoice."""
        return self.rent.net - self.construction - self.invoice_pv


def monthly_outside_use(unit, economy, month):
    share = economy.reservation_share_for(unit)
    if share is not None:
        return share * (unit.operating_cost - unit.maintenance_rent_surcharge)
    return (unit.reserve_value or 0.) * (1+economy.monthly_inflation_rate)**month


def outside_use_pv(monthly, horizon, discount_factor, growth):
    return monthly * prorated_annuity(horizon, discount_factor*growth)/growth


class DiscountedInvestment:
    """Value actions on the same decision date, with a separate common horizon for each project."""
    def __init__(self, appraisal, unit, notice):
        self.app = appraisal
        self.unit = unit
        self.notice = notice
        self.dormant = unit.state in ("withdrawn", "reserve")
        self.occupied = unit.id in appraisal.city.leases
        self.share = appraisal.economy.reservation_share_for(unit)
        self.outside_rate = monthly_outside_use(unit, appraisal.economy, appraisal.city.month)
        self.as_is_values = {}
        self.outside_values = {}
        self.carrying = {}
        self.prepared_targets = {}

    @cached_property
    def current(self):
        return self.app.forecast(self.unit)

    @cached_property
    def direct_entry(self):
        return self.app.entry(self.unit)

    @cached_property
    def observed(self):
        ev = self.current.evidence
        return bool(ev.signed_count or ev.priced_count or ev.listing_reference)

    @cached_property
    def can_withdraw_now(self):
        if self.occupied or self.dormant or self.unit.available_from > self.app.city.month:
            return False
        p, u = self.app.pricing, self.unit
        if p.withdrawal_rule == "vacancy_wait_review":
            return (u.completed_vacant_months(self.app.city.month) >= p.vacancy_deadline_months and
                    exceeds_wait_limit(self.app.withdrawal_wait(u)[1], p.withdrawal_max_wait_months))
        if u.reservation_profit_share is not None:
            value = self.app.vacant_operation(u)
            return value.net < self.app.required_profit(u, value)
        return False

    def outside(self, horizon):
        if horizon in self.outside_values:
            return self.outside_values[horizon]
        f = self.current
        if self.share == 0.:
            pv = 0.
        elif f.pricing.uses_tenancy_calendar and self.share is not None:
            pv = self.share * f.calendar_costs(horizon,0,0,1.)[1]
        else:
            pv = outside_use_pv(self.outside_rate, horizon, f.v, f.costs.monthly_growth)
        carry = 0. if self.unit.state == "reserve" else f.withdrawn_cost * prorated_annuity(horizon,f.v)
        value = Alternative("stay_off_market" if self.dormant else "withdraw_now", -carry, pv)
        self.outside_values[horizon] = value
        return value

    def exit_use(self, cash):
        if self.share == 0.:
            return 0.
        if cash.withdrawn_fixed_pv is not None and self.share is not None:
            return self.share * cash.withdrawn_fixed_pv
        return self.outside_rate * cash.withdrawn_months_pv

    def direct_rental(self, horizon):
        return self.current.opening(self.current.floor, horizon)

    def as_is(self, horizon):
        if self.app.requires_conversion(self.unit):
            return None
        if horizon in self.as_is_values:
            return self.as_is_values[horizon]
        f, u, month = self.current, self.unit, self.app.city.month
        factor = 1.
        if self.occupied:
            label = "renew"
            if horizon <= self.notice:
                return Alternative(label, 0.)  # Common cash before effective notice.
            cash = self.app.renewal(u, horizon-self.notice, effective_month=month+self.notice)
            factor = f.v**self.notice
        elif self.dormant:
            label = "list_as_is"
            cash = self.direct_rental(horizon)
        elif u.available_from > month:
            label = "list_after_release"
            cash = f.after_departure(f.floor, horizon, release_in=u.available_from-month)
        else:
            label = "continue_listing"
            ask, age, hold = self.app.continuing_quote(u)
            cash = f.opening(f.floor, horizon, rent=ask, age=age, hold=hold)
        choice = Alternative(label, factor*cash.net, factor*self.exit_use(cash),
                             cash.wait, cash.rent, cash.first)
        self.as_is_values[horizon] = choice
        return choice

    def target_forecast(self, project, batch=None):
        u, app, e = self.unit, self.app, self.app.economy
        delay = self.notice + project.duration
        quality = project.full_target
        if quality is None:
            condition = u.quality
            if e.degradation_enabled:
                age = app.city.month-wear_clock_origin(u)
                wear = (age+delay)//e.degradation_interval_months - age//e.degradation_interval_months
                condition = worn_quality(condition, wear, e)
            quality = condition + project.gain
        return app.forecast(u, quality, delay, after_renovation=True, curve_batch=batch)

    def renovated(self, project):
        u, app = self.unit, self.app
        delay = self.notice + project.duration
        target = self.prepared_targets.get(project) or self.target_forecast(project)
        quality = target.quality
        rent = app._project_rental(u, target, quality, project.horizon, delay)
        if project.duration not in self.carrying:
            self.carrying[project.duration] = app._construction_flows(u, self.notice, project.duration)
        bills = self.carrying[project.duration]
        return ImprovedRental(target, rent, quality, bills.operating, project.cost*self.current.v**self.notice,
                              self.exit_use(rent),
                              app.required_profit(u, rent, target.costs.fixed) + bills.profit_hurdle, bills.tax)


@dataclass(frozen=True)
class Comparison:
    as_is: Alternative | None
    outside: Alternative | None
    benchmark: Alternative
    project_total: float
    reason: str | None
    improved: ImprovedRental
    prior_bill_gain: float | None = None

    @property
    def gain(self):
        if self.prior_bill_gain is not None:
            return self.prior_bill_gain - self.improved.invoice_pv
        return self.project_total - self.benchmark.total

    @property
    def gross_gain(self):
        return self.gain + self.improved.invoice_pv if self.prior_bill_gain is None else self.prior_bill_gain


@dataclass(frozen=True)
class UnvaluedProject:
    reason: str


def _alternatives(values, horizon):
    """Both the screen and the full decision must use the same executable benchmark."""
    as_is = values.as_is(horizon)
    outside = values.outside(horizon) if values.dormant or values.can_withdraw_now else None
    best = as_is
    if outside is not None:
        # A direct entry must also pass the ordinary admission review at its own horizon.
        if as_is is None or outside.total >= as_is.total:
            best = outside
        elif values.dormant and (not values.direct_entry.observed or not values.direct_entry.feasible
                                 or values.direct_entry.gain < 0):
            best = outside
    return as_is, outside, best


def feasible_alternatives(values, project):
    """Compare only executable alternatives. A mandatory future review is already in each rental path."""
    if values.dormant and not values.observed:
        return UnvaluedProject("no_market_evidence")
    as_is, outside, best = _alternatives(values, project.horizon)
    improved = values.renovated(project)
    total = improved.operating + improved.outside_use
    reason = None
    if improved.forecast.quote_ceiling < improved.forecast.floor:
        reason = "no_feasible_target_ask"
    elif total <= best.total:
        reason = "does_not_beat_" + best.name
    return Comparison(as_is, outside, best, total, reason, improved)


def reservation_hurdle(values, project):
    """Archived rule, with a separate absolute profit hurdle even on active listings."""
    unit = values.unit
    if values.dormant and unit.reservation_profit_share is not None and not values.direct_entry.observed:
        return UnvaluedProject("no_market_evidence")
    as_is = values.as_is(project.horizon)
    best = Alternative("idle", 0.) if as_is is None else Alternative(as_is.name, as_is.operating, wait=as_is.wait)
    idle = values.can_withdraw_now
    if values.dormant:
        entry = values.direct_entry
        idle = (not entry.feasible or not entry.observed or (entry.gain < 0. if unit.reservation_profit_share is not None
                                       else entry.gain <= max(0., unit.withdrawn_profit_pv or 0.)))
    elif (values.app.pricing.withdrawal_rule != "vacancy_wait_review" and as_is.operating < 0 and
          not values.occupied and values.current.regulated and values.app.pricing.stabilized_withdrawal_rule == "operating_loss"):
        idle = True
    if idle:
        best = Alternative("idle", 0.)
    improved = values.renovated(project)
    # Original archives subtract the baseline before the invoice. Preserve that
    # order to reproduce their exact gains and their decision-event hashes.
    gross = improved.rent.net - improved.construction - best.total
    reason = None
    if gross <= improved.invoice_pv:
        reason = "does_not_beat_" + best.name
    elif unit.reservation_profit_share is not None and improved.operating <= improved.legacy_hurdle:
        reason = "below_reservation_profit"
    return Comparison(as_is, None, best, improved.operating, reason, improved, gross)


def compare_entry(values, horizon):
    cash = values.direct_rental(horizon)
    h = cash.valuation_months if horizon is None else horizon
    return Entry(cash, values.outside(h).total, values.observed,
                 values.exit_use(cash), values.current.quote_ceiling >= values.current.floor)


def hurdle_entry(values, horizon):
    cash = values.direct_rental(horizon)
    unit, f = values.unit, values.current
    if unit.reservation_profit_share is not None:
        hurdle = values.app.required_profit(unit, cash)
    elif unit.is_reserve:
        growth = f.costs.monthly_growth
        indexed = cash.indexed_active
        if indexed is None:
            indexed = cash.active if growth == 1 else active_pv(horizon,f.v*growth,f.listing_window(horizon),cash.unlet)/growth
        hurdle = float(indexed) * values.outside_rate
    else:
        hurdle = 0.
    return Entry(cash, hurdle, values.observed)


@dataclass(frozen=True)
class InvestmentDecision:
    project: Callable
    entry: Callable


INVESTMENT_VALUATIONS = {"discounted_cash_flow": DiscountedInvestment}
INVESTMENT_DECISIONS = {
    "feasible_alternatives": InvestmentDecision(feasible_alternatives, compare_entry),
    "reservation_hurdle": InvestmentDecision(reservation_hurdle, hurdle_entry),
}


@dataclass(frozen=True)
class BuyoutUse:
    """Incremental dollars against renewal, after the invoice but before paying for possession."""
    gain: float
    project: Project | None = None
    pre_renovation_ask: float | None = None
    improved: ImprovedRental | None = None

    @property
    def invoice(self):
        return self.project.cost if self.project else 0.

def buyout_uses(appraisal, unit, renewal):
    """Price one voluntary release and its alternative uses at the same expiry date."""
    e = appraisal.economy
    if e.renovation_enabled:
        values, menu = _investment_menu(appraisal, unit, 0, None)
    else:
        values = INVESTMENT_VALUATIONS[e.renovation_valuation_rule](appraisal, unit, 0)
        menu = ()
    replacement, stay = appraisal.buyout_alternatives(unit, renewal)
    def total(path):
        return path.net + values.exit_use(path)
    release = total(replacement)
    no_deal = total(stay)
    gross = release - no_deal
    options = [BuyoutUse(gross)] if values.current.quote_ceiling >= values.current.floor else []
    # The buyout lasts H months in the appraisal. A shorter repair adds only its
    # own H_j months of improvement over reletting the same released apartment.
    as_is = {e.buyout_landlord_months: release}
    if menu and appraisal.pricing.quote_reference_rule == "condition_buckets" and type(values) is DiscountedInvestment:
        batch = CurveBatch(appraisal.pricing)
        for project, _ in menu:
            values.prepared_targets[project] = values.target_forecast(project, batch)
        batch.finish()
    for project, _ in menu:
        improved = values.renovated(project)
        if improved.forecast.quote_ceiling < improved.forecast.floor:
            continue
        if project.horizon not in as_is:
            as_is[project.horizon] = total(values.current.after_departure(values.current.floor, project.horizon))
        upgrade_gain = improved.operating + improved.outside_use - as_is[project.horizon]
        # The as-is option costs less cash and can deliver at least the same gain.
        if upgrade_gain <= 0 and options and options[0].project is None:
            continue
        options.append(BuyoutUse(gross + upgrade_gain, project, improved.forecast.pre_renovation_ask, improved))
    return options, release, no_deal


def _screen_capped_projects(values, projects):
    """Skip curve fitting only when even the best possible cash stream loses.

    Original stock with a flat inherited ceiling can never collect more than
    that ceiling. The condition schedule attains its cheapest upkeep at 10
    and its largest habitable outside-use basis at the minimum condition.
    Allow the better of these two outcomes every month, with no downtime
    after handover and no construction bills. The invoice is unavoidable.
    """
    app, unit = values.app, values.unit
    e, p = app.economy, app.pricing
    if (type(app.policy) is not Stabilized or not unit.stabilized or unit.is_reserve
            or unit.awaiting_first_lease or app.policy.annual_cap != 0
            or not p.uses_tenancy_calendar or p.successor_vacancy_rule != "listing_calendar"
            or e.inflation_rate != 0 or e.tax_rate != 0 or e.maintenance_cost_model != "condition"
            or e.maintenance_quality_sensitivity < 0 or unit.quality < e.minimum_quality
            or e.minimum_quality < 1 or e.renovation_cost_rule != "fixed"
            or values.share is None or values.share < 0 or (values.dormant and not values.observed)):
        return projects
    minimum_bill = cost_at_quality(unit, 10., e) - unit.maintenance_rent_surcharge
    maximum_basis = cost_at_quality(unit, e.minimum_quality, e) - unit.maintenance_rent_surcharge
    monthly = max(0., unit.last_rent - minimum_bill, values.share*maximum_basis - e.withdrawn_monthly_cost)
    v = e.monthly_discount_factor
    keep = []
    for project, record in projects:
        _, _, best = _alternatives(values, project.horizon)
        delay = values.notice + project.duration
        bound = monthly*(annuity(project.horizon, v) - annuity(delay, v)) - project.cost*v**values.notice
        # Value close calls in full, including ties and floating-point noise.
        if bound < best.total - .01:
            if record is not None:
                record.update(result="dominated_by_npv_bound", project_pv_upper_bound=bound,
                              comparison=best.name, comparison_pv=best.total)
        else:
            keep.append((project, record))
    return keep


def _investment_menu(appraisal, unit, notice, audit, *, screen_cash=True):
    e, month = appraisal.economy, appraisal.city.month
    values = INVESTMENT_VALUATIONS[e.renovation_valuation_rule](appraisal, unit, notice)
    cash = appraisal.city.landlords[unit.owner_id].cash
    eligible = renovation_eligible_month(unit, e.renovation_cooldown_months)
    projects = []
    for project in possible_projects(unit, e):
        reason = project_constraint(project, month+notice, eligible, cash if screen_cash else float("inf"))
        if notice + project.duration >= project.horizon:
            reason = "construction_exceeds_horizon"
        record = None
        if audit is not None:
            record = dict(month=month, apartment_id=unit.id, landlord_id=unit.owner_id, state=unit.state,
                          current_quality=unit.quality, quality_gain=project.gain, full_target=project.full_target,
                          duration=project.duration, horizon=project.horizon, cost=project.cost, available_cash=cash,
                          ordinary_eligible_month=eligible, result=reason)
            audit[unit.id, project.gain, project.full_target] = record
        if not reason:
            projects.append((project, record))
    # Apply before the shared curve batch, and never assume custom rules
    # obey the standard cash-flow bound.
    if (projects and e.renovation_npv_screening and type(values) is DiscountedInvestment
            and INVESTMENT_DECISIONS[e.renovation_decision_rule].project is feasible_alternatives):
        projects = _screen_capped_projects(values, projects)
    return values, projects


def _evaluate_menu(unit, e, notice, values, projects):
    decide = INVESTMENT_DECISIONS[e.renovation_decision_rule].project
    options = []
    for project, record in projects:
        decision = decide(values, project)
        if isinstance(decision, UnvaluedProject):
            if record is not None:
                record["result"] = decision.reason
            continue
        improved = decision.improved
        if record is not None:
            as_is = decision.as_is
            record.update(target_quality=improved.quality, opening_ask=improved.rent.rent,
                          pre_renovation_ask=improved.forecast.pre_renovation_ask,
                          match_probability=improved.rent.first, target_peer_rounds=improved.forecast.observed_rounds,
                          as_is_ask=as_is.rent if as_is else None, as_is_first_probability=as_is.first_match if as_is else None,
                          as_is_own_rounds=values.current.own_rounds, as_is_floor_failures=values.current.own_floor_failures,
                          as_is_peer_rounds=values.current.observed_rounds, as_is_operating_pv=as_is.operating if as_is else None,
                          as_is_exit_pv=as_is.outside_use if as_is else None,
                          immediate_outside_pv=None if decision.outside is None else decision.outside.total,
                          comparison=decision.benchmark.name, comparison_pv=decision.benchmark.total,
                          project_operating_pv_after_bill=improved.operating, project_exit_pv=improved.outside_use,
                          construction_upkeep_pv=improved.construction-improved.construction_tax, construction_tax_pv=improved.construction_tax,
                          project_pv=decision.project_total,
                          incremental_pv=decision.gain, result=decision.reason or "eligible")
            if e.renovation_decision_rule == "reservation_hurdle":
                record["reservation_hurdle_pv"] = improved.legacy_hurdle
        if decision.reason:
            continue
        target, best = improved.forecast, decision.benchmark
        factor = annuity(project.horizon, values.current.v)
        gross_gain = decision.gross_gain
        # Diagnostic decomposition only. The as-is cash displaced during construction
        # is already in the common-horizon difference and is never deducted a second time.
        missed = (0. if best.name in ("stay_off_market", "withdraw_now", "idle")
                  else values.as_is(notice + project.duration).operating)
        failure, signed, wait = target.lease_outcomes(improved.rent)
        reserved_share = target.vacancy_demand.reserved_share if target.vacancy_demand else 0.
        options.append(RenovationOption(project.gain, project.duration, project.cost, signed,
            target.costs.fixed + target.costs.reassessed, best.operating/factor, gross_gain/factor,
            gross_gain+missed, missed, decision.gain, wait, best.wait, baseline_operating_pv=best.operating,
            project_operating_pv=improved.rent.net-improved.construction, valuation_months=project.horizon,
            project_opening_quote=improved.rent.rent, probability_unlet_at_pricing_cutoff=failure,
            pre_renovation_ask=target.pre_renovation_ask,
            expected_move_in_months=None if wait is None else wait + reserved_share,
            relet_forecast_rounds=target.wait_limit,
            full_target=project.full_target, equivalent_monthly_gain=decision.gain/factor,
            construction_upkeep_pv=improved.construction-improved.construction_tax, construction_tax_pv=improved.construction_tax,
            reservation_profit_pv=improved.legacy_hurdle if e.renovation_decision_rule == "reservation_hurdle" else 0.,
            comparison_alternative=best.name, baseline_outside_use_pv=best.outside_use,
            project_outside_use_pv=decision.project_total-improved.operating))
    return options


def investment_options(appraisal, unit, notice, audit=None, *, screen_cash=True):
    menu = _investment_menu(appraisal, unit, notice, audit, screen_cash=screen_cash)
    return _evaluate_menu(unit, appraisal.economy, notice, *menu)


def portfolio_investments(appraisal, eligible, audit, *, screen_cash=True):
    """Batch independent target fits across owners, then value projects in their original order."""
    e = appraisal.economy
    if (INVESTMENT_VALUATIONS[e.renovation_valuation_rule] is not DiscountedInvestment or
            INVESTMENT_DECISIONS[e.renovation_decision_rule].project not in (feasible_alternatives, reservation_hurdle)):
        return [(option, u.id) for u, notice in eligible
                for option in investment_options(appraisal, u, notice, audit, screen_cash=screen_cash)]
    if appraisal.decision_month != appraisal.city.month:
        appraisal.begin_month()
    menus = [_investment_menu(appraisal, u, notice, audit, screen_cash=screen_cash) for u, notice in eligible]
    batch = CurveBatch(appraisal.pricing)
    for values, projects in menus:
        if not projects or (values.dormant and not values.observed):
            continue
        for project, _ in projects:
            values.prepared_targets[project] = values.target_forecast(project, batch)
    batch.finish()
    return [(opt, values.unit.id) for values, projects in menus
            for opt in _evaluate_menu(values.unit, e, values.notice, values, projects)]
