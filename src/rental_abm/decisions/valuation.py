from dataclasses import dataclass
from functools import lru_cache, partial
import math
import numpy as np
from scipy.optimize import brentq
from .utility import evaluate_utility, IncomeSensitiveUtility, is_income_budget, log_housing_utility
from ..entities import Tenant
from ..commuting import commute_penalty
from ..attachment import forecast_attachment, initial_tenures, tenure_bonus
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
                and (type(self.utility) is IncomeSensitiveUtility
                     or (type(self.utility) is partial and self.utility.func is log_housing_utility)))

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

    Income is constant between known payment boundaries. The built-in utility
    and commute terms need evaluating only at those boundaries; attachment and
    the discounted sum still use the original month-by-month arithmetic.
    """

    def __init__(self, forecast, tenant, city, start_month):
        self.forecast = forecast
        self.tenant = tenant
        self.city = city
        self.start_month = start_month
        self.economy = forecast.economy
        self.rate = self.economy.monthly_discount_rate
        self.discounts = discount_denominators(self.economy.horizon, self.rate)
        self.attachment_paths = {}
        self.income_paths = {}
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
            self.attachment_paths[tenures] = tuple(
                tenure_bonus(self.tenant, tenures, self.start_month, offset, self.economy)
                if self.city is not None else 0.0 for offset in range(self.economy.horizon))
        return self.attachment_paths[tenures]

    def __call__(self, rent, quality, attributes, apartment_id, transfer=0.0):
        surcharge = self.move_surcharge if apartment_id != self.home else 0.0
        periods = self._income_periods(transfer, surcharge)
        tenant, city, economy = self.tenant, self.city, self.economy
        social = coethnic_bonus(city, tenant, apartment_id, economy) if city is not None else 0.0
        attachment = self._attachment(apartment_id)
        value = 0.0
        for lower, upper, income, expense in periods:
            penalty = commute_penalty(city, tenant, apartment_id, income, economy, self.start_month + lower) if city is not None else 0.0
            consumption = moving_utility_consumption(self.forecast.consumption(income, rent), expense)
            utility = evaluate_utility(self.forecast.utility, tenant, consumption, quality,
                                       attributes, income) - penalty + social
            for offset in range(lower, upper):
                period_utility = utility + attachment[offset]
                if not math.isfinite(period_utility):
                    return float("-inf")
                value += period_utility / self.discounts[offset]
        return value

    def vacant_unit_values(self, options, transfer=0.0):
        """Batch the discounted sum across visible vacant city units.

        Each option still uses scalar utility and the same arithmetic order
        over months. Vacant destinations all start with zero tenure.
        """
        city, tenant, economy = self.city, self.tenant, self.economy
        units = [city.apartments[unit_id] for unit_id, rent in options]
        representative = {unit.neighborhood_id: unit.id for unit in units}
        social = {key: coethnic_bonus(city, tenant, unit_id, economy)
                  for key, unit_id in representative.items()}
        if not units:
            return np.empty(0)
        attachment = self._attachment(None)
        if economy.neighborhood_attachment_max_bonus:
            paths = {nid: self._attachment(uid) for nid, uid in representative.items()}
            attachment = np.asarray([paths[u.neighborhood_id] for u in units]).T
        attributes = {key: city.neighborhoods[key].attributes for key in representative}
        result = np.zeros(len(options), dtype=float)
        feasible = np.ones(len(options), dtype=bool)
        for lower, upper, income, expense in self._income_periods(transfer, self.move_surcharge):
            penalty = {key: commute_penalty(city, tenant, unit_id, income, economy, self.start_month + lower)
                       for key, unit_id in representative.items()}
            utility = np.fromiter(
                (evaluate_utility(self.forecast.utility, tenant,
                                  moving_utility_consumption(self.forecast.consumption(income, rent), expense), unit.quality,
                                  attributes[unit.neighborhood_id], income)
                 - penalty[unit.neighborhood_id] + social[unit.neighborhood_id]
                 for (_, rent), unit in zip(options, units)), dtype=float, count=len(options))
            feasible &= np.isfinite(utility)
            utility[~feasible] = 0.0
            for offset in range(lower, upper):
                result += (utility + attachment[offset]) / self.discounts[offset]
        return np.where(feasible & np.isfinite(result), result, -np.inf)


def annuity_payment(payment: float, months: int, monthly_rate: float) -> float:
    """Equal monthly a satisfying payment=sum(a/(1+r)**k, k=1,...,months)."""
    if not math.isfinite(payment) or payment < 0:
        raise ValueError("buyout payment must be finite and nonnegative")
    return payment / annuity_factor(months, monthly_rate)


def minimum_ask(value_of_payment, stay_value, bid, tolerance=1e-7):
    """Find the minimum feasible payment for a monotone continuous value function.

    Bisection first locates the finite-valued domain when low offers imply insolvency.
    None means no acceptable payment <= bid. A -inf stay value accepts the first
    feasible offer (used only for forced-move cases).
    """
    lower = 0.0
    if bid < lower or not math.isfinite(value_of_payment(bid)):
        return None
    if value_of_payment(bid) < stay_value:
        return None
    low_value = value_of_payment(lower)
    if low_value >= stay_value and math.isfinite(low_value):
        return lower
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
                  lower, bid, xtol=tolerance, rtol=1e-12)
    # Return an acceptable side of the root rather than an offer just below Ask.
    if value_of_payment(root) < stay_value:
        root = min(bid, root + tolerance)
    return float(root)
