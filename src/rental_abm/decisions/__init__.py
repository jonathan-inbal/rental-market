from functools import partial
from dataclasses import replace
from .interfaces import DecisionRules
from .utility import log_housing_utility, income_budget, IncomeSensitiveUtility, QualityCurve
from .search import uniform_search
from .pricing import LogisticPricing, NeighborhoodPricing
from .valuation import FrozenForecast, annuity_bid, funded_annuity_bid, funded_profit_bid
from .bargaining import split_surplus


# Factories receive Config; register a factory here for a TOML-selectable extension.
UTILITY_RULES = {"log_housing": lambda cfg: partial(log_housing_utility, spending_multiplier=cfg.economy.spending_utility_multiplier),
                 "income_sensitive": lambda cfg: IncomeSensitiveUtility(
                     cfg.economy.income_preference_sensitivity, cfg.economy.spending_utility_multiplier,
                     QualityCurve.from_settings(vars(cfg.economy)))}
CONSUMPTION_RULES = {"income_budget": lambda cfg: partial(
    income_budget, fixed_expenses=cfg.economy.monthly_nonhousing_expenses)}
SEARCH_RULES = {"uniform": lambda cfg: uniform_search}
PRICING_RULES = {"logistic": lambda cfg: LogisticPricing(cfg.pricing),
                 "neighborhood_comparables": lambda cfg: NeighborhoodPricing(cfg.pricing, cfg.run.seed)}
LANDLORD_VALUATIONS = {"annuity": lambda cfg: annuity_bid, "funded_annuity": lambda cfg: funded_annuity_bid,
                       "funded_profit": lambda cfg: funded_profit_bid}
BARGAINING_RULES = {"split_surplus": lambda cfg: split_surplus}
def frozen_housing_forecast(cfg, utility, consumption):
    e = cfg.economy
    if e.housing_forecast_rule == "lease_term":
        e = replace(e, horizon=e.review_interval)
    return FrozenForecast(e, utility, consumption)


VALUATIONS = {"frozen": frozen_housing_forecast}


def make_rules(cfg, *, utility=None, consumption=None):
    """Bind decisions and forecasts to the same utility and budget callables.

    Pass overrides here when testing a new preference or budget in Python.
    Configured single runs and sweeps select from the same factories below.
    """
    c = cfg.components
    try:
        if utility is None:
            utility = UTILITY_RULES[c.utility](cfg)
        if consumption is None:
            consumption = CONSUMPTION_RULES[c.consumption](cfg)
        return DecisionRules(utility, consumption, SEARCH_RULES[c.search](cfg),
                             PRICING_RULES[c.pricing](cfg),
                             VALUATIONS[c.valuation](cfg, utility, consumption),
                             LANDLORD_VALUATIONS[c.landlord_valuation](cfg),
                             BARGAINING_RULES[c.bargaining](cfg))
    except KeyError as exc:
        raise ValueError(f"Unknown decision component: {exc}") from exc
