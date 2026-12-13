"""Cash-funded renovation options using trailing neighborhood lease evidence."""
from dataclasses import dataclass
from typing import NamedTuple
from statistics import median, mean
from .decisions.pricing import NeighborhoodPricing
from .decisions.valuation import annuity_factor
import hashlib
import math
import numpy as np
from .maintenance import cost_at_quality, cost_with_inflated_base, expected_construction_tax


def initialize_renovation_timing(city, economy, seed):
    """Give new units a staggered first eligibility date, preserving saved dates.

    Identity-specific draws leave matching and migration RNG streams unchanged
    and give policy scenarios the same dates regardless of iteration order.
    """
    for apartment in city.physical_units():
        if apartment.initial_renovation_eligible_month is None:
            month = 0
            if (economy.randomize_initial_renovation_timing and city.month == 0
                    and apartment.last_renovation_month is None):
                digest = hashlib.sha256(f"renovation-timing:{seed}:{apartment.id}".encode()).digest()
                rng = np.random.default_rng(int.from_bytes(digest[:16], "big"))
                month = int(rng.integers(1, economy.renovation_cooldown_months+1))
            apartment.initial_renovation_eligible_month = month
        month = apartment.initial_renovation_eligible_month
        if not isinstance(month, int) or isinstance(month, bool) or month < 0:
            raise ValueError(f"Invalid initial renovation eligibility month: {apartment.id}")


def renovation_eligible_month(apartment, cooldown):
    """Earliest permitted start under both the opening timer and actual history."""
    first = apartment.initial_renovation_eligible_month or 0
    ordinary = apartment.last_ordinary_renovation_month
    if ordinary is None and not apartment.has_fixed_renovation_history:
        ordinary = apartment.last_renovation_month
    return first if ordinary is None else max(first, ordinary + cooldown)


def initialize_degradation_timing(city, economy, seed):
    """Draw an initial age within the wear cycle, independently of renovations."""
    interval = economy.degradation_interval_months
    for apartment in city.physical_units():
        if apartment.initial_wear_age_months is None:
            age = 0
            if economy.randomize_initial_degradation_timing and city.month == 0 and apartment.last_degradation_month == 0:
                digest = hashlib.sha256(f"wear-timing:{seed}:{apartment.id}".encode()).digest()
                rng = np.random.default_rng(int.from_bytes(digest[:16], "big"))
                age = int(rng.integers(interval))
            apartment.initial_wear_age_months = age
        age = apartment.initial_wear_age_months
        if type(age) is not int or not 0 <= age < interval:
            raise ValueError(f"Initial wear age must be between 0 and {interval-1} months: {apartment.id}")


def wear_clock_origin(apartment):
    """Use the initial age until an actual degradation sets the clock."""
    return apartment.last_degradation_month or -(apartment.initial_wear_age_months or 0)


def worn_quality(quality, ticks, economy):
    """The same physical loss applies in the city and in a decision-date forecast."""
    return min(quality, max(economy.minimum_quality, quality - ticks * economy.degradation_quality_loss))


@dataclass(frozen=True)
class RenovationOption:
    gain: float
    duration: int
    cost: float
    expected_rent: float | None
    expected_maintenance: float
    comparison_monthly_net_rent: float
    monthly_gain: float
    present_value: float
    foregone_rent_pv: float
    net_present_value: float
    expected_relet_months: float | None = 0
    baseline_relet_months: float = 0
    baseline_operating_pv: float | None = None
    project_operating_pv: float | None = None
    valuation_months: int | None = None
    project_opening_quote: float | None = None
    probability_unlet_at_pricing_cutoff: float | None = None
    full_target: float | None = None
    equivalent_monthly_gain: float | None = None
    construction_upkeep_pv: float = 0.
    reservation_profit_pv: float = 0.
    comparison_alternative: str | None = None
    baseline_outside_use_pv: float = 0.
    project_outside_use_pv: float = 0.
    pre_renovation_ask: float | None = None
    construction_tax_pv: float = 0.
    expected_move_in_months: float | None = None
    relet_forecast_rounds: int | None = None


def full_renovation_cost(target, economy):
    n = target - economy.full_renovation_min_quality
    return (economy.full_renovation_base_cost + n*economy.full_renovation_increment
            + n*(n+1)/2*economy.full_renovation_increment_step)


class Project(NamedTuple):
    gain: float
    cost: float
    duration: int
    horizon: int
    full_target: int | None


def possible_projects(unit, economy):
    """Physical improvements only. Affordability and timing are separate decisions."""
    fixed = economy.renovation_cost_rule == "fixed"
    costs = (economy.renovation_fixed_costs if fixed else
             [multiple * unit.last_rent for multiple in economy.renovation_rent_multipliers])
    if not unit.requires_full_renovation and not (economy.conversion_only_reserves and unit.state == "reserve"):
        for gain, cost, duration in zip(economy.renovation_quality_gains, costs, economy.renovation_durations, strict=True):
            if economy.maximum_quality is None or unit.quality + gain <= economy.maximum_quality:
                yield Project(gain, cost, duration, economy.renovation_horizon_months, None)
    if fixed:
        for target in range(economy.full_renovation_min_quality, economy.full_renovation_max_quality + 1):
            if target <= unit.quality or not unit.rentable_at(target) or (economy.maximum_quality is not None and target > economy.maximum_quality):
                continue
            cost = full_renovation_cost(target, economy)
            yield Project(target-unit.quality, cost, economy.full_renovation_duration, economy.full_renovation_horizon_months, target)


def project_constraint(project, start, eligible_from, cash):
    if project.full_target is None and start < eligible_from:
        return "ordinary_renovation_cooldown"
    if project.cost > cash:
        return "insufficient_cash"
    return None


def project_menu(unit, economy, start, cash):
    eligible_from = renovation_eligible_month(unit, economy.renovation_cooldown_months)
    return (p for p in possible_projects(unit, economy) if project_constraint(p, start, eligible_from, cash) is None)


def _discounted_margin(margin, rate, delay, months):
    """Value a constant monthly margin with the first payment at delay + 1."""
    if months == 0 or margin == 0:
        return 0.
    if months is None:  # Archived appraisals treated the margin as a perpetuity.
        if rate == 0:
            return math.copysign(math.inf, margin)
        value = margin / rate
    else:
        value = margin * annuity_factor(months, rate)
    return value / (1 + rate)**delay


def _construction_bills(city, unit, economy, duration, notice, *, assessment=None, review=None):
    """Fixed upkeep and tax PV for the simpler comparable-rent appraisal rules."""
    rule = economy.renovation_operating_cost_rule
    if rule == "none":
        return 0., 0.
    if rule == "tax_only":
        tax = expected_construction_tax(city, unit, economy.tax_rate, notice)
        return 0., _discounted_margin(tax, economy.monthly_discount_rate, notice, duration)
    v, growth = economy.monthly_discount_factor, 1 + economy.monthly_inflation_rate
    base = unit.operating_cost - unit.maintenance_rent_surcharge
    fixed = tax = 0.
    for t in range(duration):
        discount = v**(1 + notice + t)
        fixed += discount * base * growth**(notice + t)
        tax += discount * (assessment if review is not None and t >= review else unit.maintenance_rent_surcharge)
    return fixed, tax


def renovation_reference_rents(city, economy):
    samples = {}
    for record in [*city.initial_market_rents,*city.rental_history]:
        if (city.month-economy.renovation_lookback_months <= record.month < city.month
                and record.rent > 0 and record.quality > 0):
            samples.setdefault(record.neighborhood_id, []).append(record.rent/record.quality)
    # Initial matching creates actual leases, logged separately from recurring
    # market history so standard new-lease statistics continue to start in month 1.
    for event in ([] if city.initial_market_rents else city.initialization_events):
        if (event["event"] == "initial_lease_started" and
                city.month-economy.renovation_lookback_months <= event["month"] < city.month and
                event["rent"] > 0 and event["quality"] > 0):
            samples.setdefault(event["neighborhood_id"], []).append(event["rent"]/event["quality"])
    return {nid: median(values) for nid, values in samples.items()}


def renovation_options(city, apartment, economy, policy, references=None, *, renewal_quote=None, stays_withdrawn=False,
                       appraisal=None, committed_units=None, audit=None, portfolio=None):
    """Value cash-funded improvements against the alternatives available in the unit's current state."""
    a, e = apartment, economy
    if a.is_reserve and not a.on_market and e.renovation_cost_rule != "fixed":
        return []
    if not e.renovation_enabled or a.renovation_end_month is not None:
        return []
    if a.requires_full_renovation and e.renovation_cost_rule != "fixed":
        return []  # The historical rent-multiple menu contains only incremental repairs.
    occupied = a.id in city.leases
    notice = int(occupied and e.renewal_timing == "notice_and_expiry")
    if a.id in city.renovation_notices or (e.renovation_cost_rule != "fixed" and
            city.month + notice < renovation_eligible_month(a, e.renovation_cooldown_months)):
        return []
    if a.id in (city.committed_unit_ids() if committed_units is None else committed_units):
        return []
    if occupied:
        lease = city.leases[a.id]
        if e.renovation_tenancy == "vacant_only" or lease.renewal_notice_month is not None:
            return []
        if (notice and lease.next_review_month != city.month + 1) or city.month + notice < lease.next_review_month:
            return []
    if a.last_rent < 0:
        return []
    if e.renovation_evidence == "shared_profit":
        if a.withdrawn_month == city.month and e.renovation_cost_rule != "fixed":
            return []
        if portfolio is not None:
            portfolio.append((a, notice))
            return []
        return appraisal.projects(a, notice=notice, audit=audit)
    if e.renovation_evidence == "owner_comparables":
        if not isinstance(references, NeighborhoodPricing) or not references.new_leases_only:
            raise ValueError("Owner appraisal requires the configured new-lease comparable sample")
        if a.id in city.leases and renewal_quote is None:
            raise ValueError("Owner appraisal of an occupied unit requires its renewal offer")
        return owner_project_values(city, a, e, policy, references, renewal_quote, stays_withdrawn, notice=notice)
    if references is None:
        references = renovation_reference_rents(city, e)
    reference = references.get(a.neighborhood_id)
    if reference is None:
        return []
    owner = city.landlords[a.owner_id]
    rate = e.monthly_discount_rate
    inflation = 1 + e.monthly_inflation_rate
    incremental = e.renovation_valuation_mode == "incremental"
    may_withdraw = not policy.regulated(a)

    def net_rent_without_renovation(offset):
        offset += notice
        ceiling = policy.maximum_legal_rent(a, city.month + offset, new_lease=True)
        rent = min(reference*a.quality, ceiling)
        maintenance = cost_with_inflated_base(a.operating_cost, a.maintenance_rent_surcharge, inflation**offset)
        net = rent-maintenance
        return max(0., net) if may_withdraw else net

    options = []
    for gain, multiple, duration in zip(e.renovation_quality_gains,
                                        e.renovation_rent_multipliers, e.renovation_durations):
        cost = multiple*a.last_rent
        if cost > owner.cash:
            continue
        quality = a.quality+gain
        if e.maximum_quality is not None and quality > e.maximum_quality:
            continue
        rent = min(reference*quality, policy.maximum_legal_rent(a, city.month+notice+duration, new_lease=True))
        maintenance = cost_with_inflated_base(cost_at_quality(a, quality, e), a.maintenance_rent_surcharge,
                                             inflation**(notice+duration))
        baseline = net_rent_without_renovation(duration) if incremental else 0.
        monthly_gain = rent-maintenance-baseline
        if monthly_gain <= 0:
            continue
        pv = _discounted_margin(monthly_gain, rate, duration, e.renovation_horizon_months)
        if incremental:
            foregone_rent_pv = sum(net_rent_without_renovation(k)/(1+rate)**(k+1) for k in range(duration))
        else:
            factor = -math.expm1(-duration*math.log1p(rate))/rate if rate > 0 else duration
            foregone_rent_pv = a.last_rent*factor
        pv /= (1+rate)**notice
        foregone_rent_pv /= (1+rate)**notice
        construction_upkeep, construction_tax = _construction_bills(city, a, e, duration, notice)
        pv -= construction_upkeep + construction_tax
        npv = pv-cost/(1+rate)**notice-foregone_rent_pv
        if npv > 0:
            options.append(RenovationOption(gain, duration, cost, rent, maintenance,
                                            baseline, monthly_gain, pv, foregone_rent_pv, npv,
                                            construction_upkeep_pv=construction_upkeep, construction_tax_pv=construction_tax))
    return options


def owner_project_values(city, unit, economy, policy, pricing, renewal_quote, stays_withdrawn, *, notice=0):
    # Public asks forecast rents. Completed listing spells forecast time to let.
    signed_sample = pricing.observations(city, unit)
    sample = pricing.rent_pricing.observations(city, unit) if pricing.rent_pricing else signed_sample
    if not sample:
        return []
    rate = economy.monthly_discount_rate
    cash = city.landlords[unit.owner_id].cash
    occupied = unit.id in city.leases
    old_surcharge = unit.maintenance_rent_surcharge
    review = max(0, max(1, (city.last_maintenance_rent_review_month or 0) +
                 economy.maintenance_rent_review_months - city.month) - notice)

    def forecasts(quality):
        rent = pricing.comparable_rent(sample, quality)
        waits = [record.listing_wait for record in signed_sample if record.listing_wait is not None
                 and abs(record.quality - quality) <= pricing.config.comparable_quality_band]
        lag = math.floor(mean(waits) + .5) if waits else economy.renovation_relet_prior_months
        fixed = cost_at_quality(unit, quality, economy) - old_surcharge
        tax = pricing.expected_assessment(city, unit, quality, economy.tax_rate)
        return rent, lag, fixed, tax

    base_rent, base_wait, base_cost, base_tax = forecasts(unit.quality)
    if occupied:
        base_wait = 0
        base_rent = renewal_quote
    else:
        base_rent = min(base_rent, policy.maximum_legal_rent(unit, city.month, new_lease=True))

    def flow(t, construction, lag, rent, fixed, tax):
        if t < construction:
            return 0.
        assessment = old_surcharge
        if t >= review:
            last_review = review + ((t-review)//economy.maintenance_rent_review_months)*economy.maintenance_rent_review_months
            assessment = tax if last_review >= construction else base_tax
        return (rent if t >= construction + lag else 0.) - fixed - assessment

    projects = []
    for gain, multiple, duration in zip(economy.renovation_quality_gains, economy.renovation_rent_multipliers,
                                        economy.renovation_durations):
        quality = unit.quality + gain
        cost = multiple * unit.last_rent
        if cost > cash or (economy.maximum_quality is not None and quality > economy.maximum_quality):
            continue
        rent, lag, fixed, tax = forecasts(quality)
        rent = min(rent, policy.maximum_legal_rent(unit, city.month + notice + duration, new_lease=True))
        baseline = 0. if stays_withdrawn else base_rent - base_cost - base_tax
        gain_net = rent - fixed - tax - baseline
        target_review = review + max(0, math.ceil((duration-review)/economy.maintenance_rent_review_months))*economy.maintenance_rent_review_months
        tail = max(target_review, duration + lag, base_wait)
        remaining_months = None
        if economy.renovation_horizon_months is not None:
            end = duration + economy.renovation_horizon_months
            tail = min(tail, end)
            remaining_months = end - tail

        def no_project_flow(t):
            return 0. if stays_withdrawn else flow(t, 0, base_wait, base_rent, base_cost, base_tax)

        loss = sum(no_project_flow(t) / (1+rate)**(t+1)
                   for t in range(duration))
        transient = sum((flow(t, duration, lag, rent, fixed, tax)
                         - no_project_flow(t)) / (1+rate)**(t+1)
                        for t in range(tail))
        terminal = _discounted_margin(gain_net, rate, tail, remaining_months)
        notice_discount = (1+rate)**-notice
        construction_upkeep, construction_tax = _construction_bills(city, unit, economy, duration, notice,
                                                                     assessment=base_tax, review=review)
        construction_bills = construction_upkeep + construction_tax
        npv = (transient + terminal - cost) * notice_discount - construction_bills
        if npv > 0:
            projects.append(RenovationOption(gain, duration, cost, rent, fixed+tax, baseline,
                            gain_net, (transient+terminal+loss)*notice_discount-construction_bills,
                            loss*notice_discount, npv, lag, base_wait,
                            construction_upkeep_pv=construction_upkeep, construction_tax_pv=construction_tax))
    return projects
