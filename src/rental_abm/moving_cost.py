"""A household's estimated moving expense, used only in choice forecasts."""
import numpy as np

MINIMUM_SPENDING_SHARE = 1e-9


def move_surcharge(city, tenant, economy):
    """Return the current home and the estimated monthly cost of leaving it."""
    if city is None or city.month == 0 or not economy.tenant_moving_cost_income_share:
        return None, 0.0
    home = tenant.apartment_id or city.displaced_sources.get(tenant.id)
    if home is None:
        return None, 0.0
    return home, tenant.base_income_at(city.month) * economy.tenant_moving_cost_income_share / economy.tenant_moving_cost_months


def moving_utility_consumption(consumption, surcharge):
    """Subtract the imputed expense while preserving the actual rent budget."""
    if not surcharge:
        return consumption
    if isinstance(consumption, np.ndarray):
        return np.where(consumption > 0, np.maximum(consumption - surcharge, consumption * MINIMUM_SPENDING_SHARE), consumption)
    return max(consumption - surcharge, consumption * MINIMUM_SPENDING_SHARE) if consumption > 0 else consumption
