from functools import partial
from math import log, isfinite


def log_housing_utility(tenant, consumption, quality, attributes, *, spending_multiplier=1.0):
    if not isfinite(consumption) or consumption <= 0 or quality <= 0:
        return float("-inf")
    amenity = sum(weight * attributes.get(name, 0.0) for name, weight in tenant.theta.items())
    return spending_multiplier * (1 - tenant.alpha) * log(consumption) + tenant.alpha * log(quality) + amenity


def income_budget(total_income, rent, *, fixed_expenses=0.0):
    """Discretionary spending after rent and fixed household expenses."""
    return total_income - rent - fixed_expenses


def is_income_budget(rule):
    return rule is income_budget or (type(rule) is partial and rule.func is income_budget)


class IncomeSensitiveUtility:
    """Income increases housing premiums; nonnegative premiums preserve monotone Ask."""
    def __init__(self, sensitivity, spending_multiplier=1.0):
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
        return tenant.alpha * scale, {key: weight * scale for key, weight in tenant.theta.items()}

    def with_income(self, tenant, consumption, quality, attributes, total_income):
        if not isfinite(consumption) or consumption <= 0 or quality <= 0:
            return float('-inf')
        if any(weight < 0 for weight in tenant.theta.values()):
            raise ValueError('income_sensitive utility requires nonnegative desirability weights')
        quality_weight, attribute_weights = self.weights(tenant, total_income)
        quality_premium = max(0.0, log(quality / self.quality_floor))
        desirability_premium = sum(weight * max(0.0, attributes.get(key, 0.0)-self.attribute_floors.get(key, 0.0))
                                  for key, weight in attribute_weights.items())
        return self.spending_multiplier*(1-tenant.alpha)*log(consumption) + quality_weight*quality_premium + desirability_premium

    def __call__(self, tenant, consumption, quality, attributes):
        return self.with_income(tenant, consumption, quality, attributes, tenant.income)


def evaluate_utility(utility, tenant, consumption, quality, attributes, total_income):
    if hasattr(utility, 'with_income'):
        return utility.with_income(tenant, consumption, quality, attributes, total_income)
    return utility(tenant, consumption, quality, attributes)
