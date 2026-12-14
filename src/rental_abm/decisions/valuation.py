from dataclasses import dataclass
from functools import lru_cache
import math
import numpy as np
from scipy.optimize import brentq
from .interfaces import DecisionContext
from .utility import IncomeSensitiveUtility, evaluate_utility, is_income_budget, prepared_terms, supports_prepared_utility
from .income_paths import IncomePeriod, income_breakpoints
from ..entities import Tenant
from ..commuting import commute_minutes, commute_penalty, commute_reference, commute_weight
from ..attachment import attachment_age_weights, attachment_path, forecast_attachment, initial_tenures
from ..social_preferences import coethnic_bonus
from ..moving_cost import move_surcharge, moving_utility_consumption


def annuity_factor(horizon: int, monthly_discount: float) -> float:
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon < 1 or not math.isfinite(monthly_discount) or monthly_discount < 0:
        raise ValueError("invalid annuity arguments")
    if monthly_discount == 0:
        return float(horizon)
    return -math.expm1(-horizon * math.log1p(monthly_discount)) / monthly_discount


def annuity_bid(replacement_rent, renewal_rent, horizon, monthly_discount, turnover_cost, *, context=None):
    return max(0.0, (replacement_rent - renewal_rent) * annuity_factor(horizon, monthly_discount)
               - turnover_cost)


def funded_annuity_bid(replacement_rent, renewal_rent, horizon, monthly_discount, turnover_cost, *, context):
    unit = context.city.apartments[context.apartment_id]
    cash = context.city.landlords[unit.owner_id].cash
    value = annuity_bid(replacement_rent, renewal_rent, horizon, monthly_discount, turnover_cost)
    return max(0.0, min(value, cash - turnover_cost))


def funded_profit_bid(replacement_pv, no_deal_pv, horizon, monthly_discount, turnover_cost, *, context):
    """Both alternatives have already been discounted over the configured horizon."""
    unit = context.city.apartments[context.apartment_id]
    cash = context.city.landlords[unit.owner_id].cash
    return max(0., min(replacement_pv-no_deal_pv, cash)-turnover_cost)


@dataclass
class FrozenForecast:
    economy: object
    utility: object
    consumption: object

    def can_prepare(self, tenant):
        return (type(tenant) is Tenant and is_income_budget(self.consumption)
                and supports_prepared_utility(self.utility))

    def prepare(self, tenant, city, start_month):
        return PreparedForecast(self, tenant, city, start_month)

    def __call__(self, tenant, rent, quality, attributes, *, transfer=0.0, start_month=None, context=None):
        start = (context.city.month if context is not None else 0) if start_month is None else start_month
        if self.can_prepare(tenant):
            city = context.city if context is not None else None
            destination = context.apartment_id if context is not None else None
            return self.prepare(tenant, city, start)(rent, quality, attributes, destination, transfer)
        r = self.economy.monthly_discount_rate
        months = self.economy.buyout_payout_months
        extra = annuity_payment(transfer, months, r)
        city = context.city if context is not None else None
        destination = context.apartment_id if context is not None else None
        home, surcharge = move_surcharge(city, tenant, self.economy)
        if destination == home:
            surcharge = 0.0
        value = 0.0
        social = coethnic_bonus(context.city, tenant, context.apartment_id, self.economy) if context is not None else 0.0
        for k in range(self.economy.horizon):
            income = tenant.income_at(start + k) + (extra if k < months else 0.0)
            penalty = commute_penalty(context.city, tenant, context.apartment_id, income, self.economy, start + k) if context is not None else 0.0
            c = self.consumption(income, rent)
            if k < self.economy.tenant_moving_cost_months:
                c = moving_utility_consumption(c, surcharge)
            u = evaluate_utility(self.utility, tenant, c, quality, attributes, income)-penalty+social
            if context is not None:
                u+=forecast_attachment(context.city,tenant,context.apartment_id,start,k,self.economy)
            if not math.isfinite(u):
                return float("-inf")
            value += u / (1 + r)**(k+1)
        return value


@lru_cache(maxsize=32)
def discount_denominators(horizon, monthly_rate):
    return tuple((1 + monthly_rate)**month for month in range(1, horizon + 1))


class PreparedForecast:
    """Reuse inputs while comparing options in one unchanged decision context.

    Retirement, moving-cost expiry and payment boundaries divide the horizon
    into constant-income periods. Attachment still accrues every month.
    """

    def __init__(self, forecast, tenant, city, start_month):
        self.forecast = forecast
        self.tenant = tenant
        self.city = city
        self.start_month = start_month
        self.economy = forecast.economy
        self.uses_builtin_terms = forecast.can_prepare(tenant)
        self.rate = self.economy.monthly_discount_rate
        self.discounts = discount_denominators(self.economy.horizon, self.rate)
        self.attachment_paths = {}
        self.age_weights = None
        self.income_paths = {}
        self.terms_by_income = {}
        self.home, self.move_surcharge = move_surcharge(city, tenant, self.economy)

    def _income_periods(self, transfer, surcharge):
        key = (transfer, surcharge)
        if key in self.income_paths:
            return self.income_paths[key]
        horizon = self.economy.horizon
        payout_months = self.economy.buyout_payout_months
        extra = annuity_payment(transfer, payout_months, self.rate)
        boundaries = {0, horizon}
        if self.tenant.retirement_month is not None:
            offset = self.tenant.retirement_month - self.start_month
            if 0 < offset < horizon:
                boundaries.add(offset)
        if extra and payout_months < horizon:
            boundaries.add(payout_months)
        moving_months = self.economy.tenant_moving_cost_months
        if surcharge and moving_months < horizon:
            boundaries.add(moving_months)
        for stream in self.tenant.buyout_income_streams:
            for boundary in (stream.start_month, stream.end_month):
                offset = boundary - self.start_month
                if 0 < offset < horizon:
                    boundaries.add(offset)
        ordered = sorted(boundaries)
        periods = []
        for lower, upper in zip(ordered, ordered[1:]):
            payment = extra if lower < payout_months else 0.0
            periods.append((lower, upper, self.tenant.income_at(self.start_month + lower) + payment,
                            surcharge if lower < moving_months else 0.0))
        self.income_paths[key] = periods
        return periods

    def _attachment(self, apartment_id):
        tenures = initial_tenures(self.city, self.tenant, apartment_id, self.start_month)
        if tenures not in self.attachment_paths:
            if self.city is None:
                self.attachment_paths[tenures] = [0.] * self.economy.horizon
            else:
                if self.age_weights is None:
                    self.age_weights = attachment_age_weights(self.tenant, self.start_month, self.economy)
                self.attachment_paths[tenures] = attachment_path(tenures, self.age_weights, self.economy)
        return self.attachment_paths[tenures]

    def _terms(self, income):
        if income not in self.terms_by_income:
            self.terms_by_income[income] = prepared_terms(self.forecast.utility, self.tenant, income)
        return self.terms_by_income[income]

    def payment_breakpoints(self, rent, quality, attributes, apartment_id, bid):
        """Partition a buyout offer only when increasing utility is uncertain."""
        utility = self.forecast.utility
        if type(utility) is not IncomeSensitiveUtility or not utility.quality_curve:
            return ()
        tenant, city, e = self.tenant, self.city, self.economy
        curve = utility.quality_curve
        reference = utility.income_reference or 1.
        terms = self._terms(reference)
        scale = terms.quality / (quality + curve.softness) if utility.income_reference else 0.
        adverse = scale * max(curve.lower_slope, curve.upper_slope)
        # The spending derivative w.r.t. log income is at least its weight.
        # Use this fact to skip work, never to change the household's tastes.
        if terms.spending >= adverse + (1 - tenant.alpha):
            return ()
        annuity = annuity_factor(e.buyout_payout_months, self.rate)
        extra = bid / annuity
        bills = -self.forecast.consumption(0., rent)
        moving = self.move_surcharge if apartment_id != self.home else 0.
        commute_ref = commute_reference(city, e) if city is not None and e.commuting_enabled else None
        amenity = terms.amenity(attributes)
        exponent = utility.sensitivity if utility.income_reference else 0.
        periods = []
        increasing = True
        for lo, hi, income, expense in self._income_periods(bid, moving):
            if income <= bills:
                return ()  # Even the maximum is unaffordable in this period.
            if lo >= e.buyout_payout_months:
                break
            month = self.start_month + lo
            base = tenant.income_at(month)
            commute = 0.
            if commute_ref and commute_ref > 0 and e.commute_income_sensitivity:
                commute = commute_weight(commute_minutes(city, tenant, apartment_id, month),
                                         tenant.alpha, e.commute_utility_strength)
            increasing &= terms.spending * income / (income-bills) >= adverse + commute
            periods.append(IncomePeriod(
                base, bills, terms.spending, reference, amenity, exponent, commute,
                e.commute_income_sensitivity / commute_ref if commute else 0.,
                curve.base + (tenant.quality_center_offset or 0.), curve.lower_slope,
                curve.upper_slope, curve.log_knot, scale, expense,
                sum(1 / d for d in self.discounts[lo:hi])))
        if increasing:
            return ()
        points = income_breakpoints(periods, 0., extra, e.root_tolerance / annuity)
        return tuple(x * annuity for x in points if 0 < x * annuity < bid)

    def __call__(self, rent, quality, attributes, apartment_id, transfer=0.0):
        if not self.uses_builtin_terms:
            context = DecisionContext(self.city, self.tenant.id, apartment_id) if self.city is not None else None
            return self.forecast(self.tenant, rent, quality, attributes, transfer=transfer,
                                 start_month=self.start_month, context=context)
        surcharge = self.move_surcharge if apartment_id != self.home else 0.0
        periods = self._income_periods(transfer, surcharge)
        tenant, city, economy = self.tenant, self.city, self.economy
        social = coethnic_bonus(city, tenant, apartment_id, economy) if city is not None else 0.0
        attachment = self._attachment(apartment_id)
        value = 0.0
        for lower, upper, income, expense in periods:
            penalty = commute_penalty(city, tenant, apartment_id, income, economy, self.start_month + lower) if city is not None else 0.0
            consumption = moving_utility_consumption(self.forecast.consumption(income, rent), expense)
            if not math.isfinite(consumption) or consumption <= 0 or quality <= 0:
                return float("-inf")
            terms = self._terms(income)
            utility = terms.score(consumption, quality, terms.amenity(attributes)) - penalty + social
            for offset in range(lower, upper):
                period_utility = utility + attachment[offset]
                if not math.isfinite(period_utility):
                    return float("-inf")
                value += period_utility / self.discounts[offset]
        return value

    def opening_city_values(self, options):
        """Opening menus can include an incumbent with separate home attachment."""
        home = self.tenant.apartment_id
        # Month-zero city generation gives all homes zero tenure. Imported
        # cities can carry older leases and a different attachment to the home.
        if home is None or initial_tenures(self.city, self.tenant, home, self.start_month)[0] == 0:
            return self.vacant_unit_values(options, opening=True)
        result = np.empty(len(options))
        vacancies, positions = [], []
        for pos, (uid, rent) in enumerate(options):
            if uid == home:
                unit = self.city.apartments[uid]
                attrs = self.city.neighborhoods[unit.neighborhood_id].attributes
                result[pos] = self(rent, unit.quality, attrs, uid)
            else:
                vacancies.append((uid, rent))
                positions.append(pos)
        result[positions] = self.vacant_unit_values(vacancies, opening=True)
        return result

    def vacant_unit_values(self, options, transfer=0.0, *, opening=False):
        """Evaluate a menu with common income and neighborhood-specific amenities."""
        if not options:
            return np.empty(0)
        city, tenant, economy = self.city, self.tenant, self.economy
        if not self.uses_builtin_terms:
            # Programmatic callers can request a batch for a custom rule. Only
            # the built-in budgets and preferences support the array formula.
            values = []
            for uid, rent in options:
                unit = city.apartments[uid]
                values.append(self(rent, unit.quality, city.neighborhoods[unit.neighborhood_id].attributes, uid, transfer))
            return np.asarray(values)
        units = [city.apartments[uid] for uid, _ in options]
        rents = np.array([rent for _, rent in options])
        qualities = np.array([unit.quality for unit in units])
        representatives = {unit.neighborhood_id: unit.id for unit in units}
        area_index = {nid: i for i, nid in enumerate(representatives)}
        area = np.array([area_index[unit.neighborhood_id] for unit in units])
        social = np.array([coethnic_bonus(city, tenant, uid, economy) for uid in representatives.values()])
        paths = [self._attachment(uid) for uid in representatives.values()]
        shared_path = all(path is paths[0] for path in paths)
        local_paths = np.asarray(paths[:1] if shared_path else paths)
        discounts = np.asarray(self.discounts)
        # Bound temporary month-by-listing matrices for large custom cities.
        block_months = max(1, 65536 // len(options))
        result = np.zeros(len(options))
        periods = self._income_periods(transfer, self.move_surcharge)
        for lower, upper, income, expense in periods:
            terms = self._terms(income)
            amenities = np.array([terms.amenity(city.neighborhoods[nid].attributes) for nid in representatives])
            penalty = np.array([commute_penalty(city, tenant, uid, income, economy, self.start_month + lower)
                                for uid in representatives.values()])
            spending = moving_utility_consumption(self.forecast.consumption(income, rents), expense)
            flow = terms.score_options(spending, qualities, amenities[area]) - penalty[area] + social[area]
            if opening and len(periods) == 1 and shared_path:
                # All options at city generation share their attachment path.
                # Constant flow can be discounted as an annuity.
                attachment = sum(bonus / discount for bonus, discount in zip(paths[0], self.discounts))
                return flow * annuity_factor(economy.horizon, self.rate) + attachment
            for start in range(lower, upper, block_months):
                end = min(upper, start + block_months)
                bonus = local_paths[:, start:end].T if shared_path else local_paths[area, start:end].T
                terms_by_month = (flow + bonus) / discounts[start:end, None]
                # Seed each block with the previous total and preserve chronological
                # addition, including across changes in income or moving costs.
                terms_by_month[0] += result
                np.add.accumulate(terms_by_month, axis=0, out=terms_by_month)
                result = terms_by_month[-1]
        return np.where(np.isfinite(result), result, -np.inf)


def annuity_payment(payment: float, months: int, monthly_rate: float) -> float:
    """Equal monthly a satisfying payment=sum(a/(1+r)**k, k=1,...,months)."""
    if not math.isfinite(payment) or payment < 0:
        raise ValueError("buyout payment must be finite and nonnegative")
    return payment / annuity_factor(months, monthly_rate)


def minimum_ask(value_of_payment, stay_value, bid, tolerance=1e-7, *, breakpoints=(), lower=0.):
    """Find the first acceptable payment, including inside a bounded window.

    Supply the ordered turning points for a nonmonotone valuation. On each
    resulting interval the endpoints suffice to find the first crossing.
    Affordability, unlike preference, always persists as payment increases.
    """
    # Bracketing and Brent's method revisit the same endpoints. A payment
    # value is deterministic for this tenant, destination and negotiation.
    value_of_payment = lru_cache(maxsize=None)(value_of_payment)
    bid = float(bid)
    if bid < lower:
        return None
    low_value = value_of_payment(lower)
    if low_value >= stay_value and math.isfinite(low_value):
        return lower
    for upper in (*breakpoints, bid):
        high_value = value_of_payment(upper)
        if math.isfinite(high_value) and high_value >= stay_value:
            bid = upper
            break
        lower, low_value = upper, high_value
    else:
        return None
    if not math.isfinite(low_value):
        lo, hi = lower, bid
        for _ in range(100):
            if hi - lo <= tolerance:
                break
            mid = (lo + hi) / 2
            if math.isfinite(value_of_payment(mid)):
                hi = mid
            else:
                lo = mid
        lower = hi
        if value_of_payment(lower) >= stay_value:
            return lower
    root = brentq(lambda payment: value_of_payment(payment) - stay_value,
                  lower, bid, xtol=tolerance, rtol=1e-15)
    if value_of_payment(root) < stay_value:
        root = min(bid, root + max(tolerance, 8 * math.ulp(root)))
        if value_of_payment(root) < stay_value:
            return float(bid)
    return float(root)
