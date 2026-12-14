"""Tenant flow utility. Forecasts and settlement share these preference terms."""
from dataclasses import dataclass
from functools import partial
from math import isfinite, log
from typing import NamedTuple

import numpy as np


def supports_log_rent_inverse(components):
    """The analytic WTP inverse holds for these configured preference/budget pairs."""
    return components.consumption == "income_budget" and components.utility in ("income_sensitive", "log_housing")


def spending_weight(alpha, multiplier):
    """Coefficient on log discretionary spending, also used in its welfare inverse."""
    return multiplier * (1 - alpha)


def centered_quality(quality, center, softness):
    """A signed, concave quality score. Accepts both scalars and arrays."""
    return (quality - center) / (quality + softness)


def quality_center(intercept, lower_slope, upper_slope, log_knot, income_ratio):
    """Interpolate in log income, with a change of slope at the 95th percentile."""
    if np.isscalar(income_ratio) and np.isscalar(intercept):
        x = log(max(income_ratio, 1e-300))
        return min(10., max(1., intercept + lower_slope * min(x, log_knot) + upper_slope * max(0., x-log_knot)))
    x = np.log(np.maximum(income_ratio, 1e-300))
    return np.clip(intercept + lower_slope*np.minimum(x, log_knot) + upper_slope*np.maximum(0., x-log_knot), 1., 10.)


def opening_income_ratios(incomes):
    """Ratios to the opening mean. Tied or missing knots use the default spacing."""
    if len(incomes) and np.mean(incomes) > 0:
        p95, p99 = np.quantile(incomes, [.95, .99]) / np.mean(incomes)
        if 1. < p95 < p99:
            return float(p95), float(p99)
    return 2., 3.


@dataclass(frozen=True)
class QualityCurve:
    base: float
    strength: float
    softness: float
    log_knot: float
    lower_slope: float
    upper_slope: float

    @classmethod
    def from_settings(cls, settings, ratios=None, commutes=None):
        if settings.get("quality_utility_rule", "log_premium") != "centered":
            return None
        base, p95, p99 = (settings[key] for key in ("quality_center_base", "quality_center_p95", "quality_center_p99"))
        r95, r99 = ratios or (2., 3.)
        args = (base, settings["quality_utility_strength"], settings["quality_utility_softness"],
                log(r95), (p95-base)/log(r95), (p99-p95)/log(r99/r95))
        if settings.get("quality_weight_rule") != "archived_bound":
            return cls(*args)
        # Reconstruct old, already recorded utilities only for pre-change archives.
        commute_bound = 0.
        if settings["commuting_enabled"] and settings["commute_income_sensitivity"] > 0:
            minutes = (max((v for row in commutes.values() for v in row.values()), default=0.) if commutes is not None
                       else max(2*settings["core_commute_max"], settings["adjacent_commute_max"],
                                settings["same_neighborhood_commute"], settings["suburbs_peripheral_commute"],
                                settings["suburbs_core_commute"]))
            x = settings["commute_utility_strength"] * minutes / 60.
            commute_bound = x / (1+x)
        return _ArchivedCurve(*args, max(0., settings["spending_utility_multiplier"] - commute_bound))

    @classmethod
    def from_archive(cls, settings, initial):
        settings = {"quality_weight_rule": "archived_bound", **settings}
        return cls.from_settings(settings, initial.get("quality_income_ratios"), initial["commute_times"])

    def amplitude(self, alpha):
        return self.strength * alpha

    def center(self, offset, income_ratio):
        return quality_center(self.base + offset, self.lower_slope, self.upper_slope, self.log_knot, income_ratio)

    def contribution(self, quality, alpha, offset, income_ratio):
        return self.amplitude(alpha) * centered_quality(quality, self.center(offset, income_ratio), self.softness)


@dataclass(frozen=True)
class _ArchivedCurve(QualityCurve):
    """Reproduce historical reports without changing new households' preferences."""
    spending_margin: float

    def amplitude(self, alpha):
        nominal = super().amplitude(alpha)
        slope = max(self.lower_slope, self.upper_slope)
        if slope <= 0 or self.spending_margin <= 0:
            return nominal
        limit = self.spending_margin * (1-alpha) * self.softness / slope
        return min(nominal, limit) if np.isscalar(alpha) else np.minimum(nominal, limit)


class HousingTerms(NamedTuple):
    """Weights for one tenant at one income, reusable across candidate homes."""
    spending: float
    quality: float
    attributes: dict
    quality_floor: float | None
    attribute_floors: dict | None
    quality_center: float | None = None
    quality_softness: float = 0.

    def amenity(self, attributes):
        if self.attribute_floors is None:
            return sum(w * attributes.get(k, 0.) for k, w in self.attributes.items())
        return sum(w * max(0., attributes.get(k, 0.) - self.attribute_floors.get(k, 0.))
                   for k, w in self.attributes.items())

    def score(self, consumption, quality, amenity, *, logarithm=log, maximum=max):
        """Evaluate feasible scalar inputs or arrays using the same formula."""
        if self.quality_center is not None:
            premium = centered_quality(quality, self.quality_center, self.quality_softness)
        else:
            premium = (logarithm(quality) if self.quality_floor is None else
                       maximum(0., logarithm(quality / self.quality_floor)))
        return self.spending * logarithm(consumption) + self.quality * premium + amenity

    def score_options(self, spending, quality, amenity):
        feasible = np.isfinite(spending) & (spending > 0) & (quality > 0)
        # Substitute only in infeasible positions so even subnormal positive
        # spending gets the same log as in the scalar decision.
        score = self.score(np.where(feasible, spending, 1.), np.where(feasible, quality, 1.),
                           amenity, logarithm=np.log, maximum=np.maximum)
        return np.where(feasible, score, -np.inf)


def _log_terms(tenant, multiplier):
    return HousingTerms(spending_weight(tenant.alpha, multiplier), tenant.alpha, tenant.theta, None, None)


def log_housing_utility(tenant, consumption, quality, attributes, *, spending_multiplier=1.0):
    if not isfinite(consumption) or consumption <= 0 or quality <= 0:
        return float("-inf")
    terms = _log_terms(tenant, spending_multiplier)
    return terms.score(consumption, quality, terms.amenity(attributes))


def income_budget(total_income, rent, *, fixed_expenses=0.0):
    """Discretionary spending after rent and fixed household expenses."""
    return total_income - rent - fixed_expenses


def is_income_budget(rule):
    return rule is income_budget or (type(rule) is partial and rule.func is income_budget and not rule.args)


class IncomeSensitiveUtility:
    """Income-dependent preferences over apartment quality and neighborhood amenities."""
    quality_curve = None  # Archived checkpoints predate the centered quality rule.
    income_ratios = None

    def __init__(self, sensitivity, spending_multiplier=1.0, quality_curve=None):
        self.quality_curve = quality_curve
        self.sensitivity = sensitivity
        self.spending_multiplier = spending_multiplier
        self.income_reference = None
        self.quality_floor = 1.0
        self.attribute_floors = {}

    def set_reference(self, income, quality_floor, attribute_floors):
        self.income_reference = income
        self.quality_floor = quality_floor
        self.attribute_floors = dict(attribute_floors)

    def weights(self, tenant, total_income):
        reference = self.income_reference
        if self.sensitivity == 0 or reference is None or reference <= 0:
            scale = 1.0
        else:
            scale = (max(0.0, total_income) / reference) ** self.sensitivity
        quality = self.quality_curve.amplitude(tenant.alpha) if self.quality_curve else tenant.alpha * scale
        return quality, {key: weight * scale for key, weight in tenant.theta.items()}

    def terms(self, tenant, total_income):
        if any(weight < 0 for weight in tenant.theta.values()):
            raise ValueError('income_sensitive utility requires nonnegative desirability weights')
        quality, attributes = self.weights(tenant, total_income)
        curve = self.quality_curve
        ratio = total_income / self.income_reference if self.income_reference else 1.
        center = curve.center(tenant.quality_center_offset or 0., ratio) if curve else None
        return HousingTerms(spending_weight(tenant.alpha, self.spending_multiplier), quality, attributes,
                            self.quality_floor, self.attribute_floors, center, curve.softness if curve else 0.)

    def with_income(self, tenant, consumption, quality, attributes, total_income):
        if not isfinite(consumption) or consumption <= 0 or quality <= 0:
            return float('-inf')
        terms = self.terms(tenant, total_income)
        return terms.score(consumption, quality, terms.amenity(attributes))

    def __call__(self, tenant, consumption, quality, attributes):
        return self.with_income(tenant, consumption, quality, attributes, tenant.income)


def supports_prepared_utility(rule):
    # A subclass can override with_income or __call__; let its own implementation run.
    return (type(rule) is IncomeSensitiveUtility or rule is log_housing_utility
            or (type(rule) is partial and rule.func is log_housing_utility and not rule.args))


def prepared_terms(rule, tenant, income):
    if type(rule) is IncomeSensitiveUtility:
        return rule.terms(tenant, income)
    multiplier = rule.keywords.get("spending_multiplier", 1.) if type(rule) is partial else 1.
    return _log_terms(tenant, multiplier)


def evaluate_utility(utility, tenant, consumption, quality, attributes, total_income):
    if hasattr(utility, 'with_income'):
        return utility.with_income(tenant, consumption, quality, attributes, total_income)
    return utility(tenant, consumption, quality, attributes)
