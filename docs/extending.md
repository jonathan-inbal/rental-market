# Extension guide

The city presets use `LandlordAppraisal` to form feasible alternatives and `RentForecast` to discount them. Change the shared forecast there when a decision should apply to listings, renewals, investments and reserve entry. Select the incumbent rule with `pricing.renewal_pricing_rule`. The standard `vacancy_parity` rule uses `opening_horizon_months` and `risk_discount`. The independent `pricing.cash_flow_rule` switch selects the current `tenancy_calendar` or archived `legacy` calculation. The lease calendar and owner-visible expiry evidence live in `landlord_calendar.py`. Archived shared-profit configurations retain `acceptance_model`. The funded-profit bid component receives two already-discounted operating values. [Landlord equations and fitting procedure](landlord-profit.md)


## Where to change a decision

| Decision | Active city rule | Implementation and alternatives |
|---|---|---|
| Monthly preference | `income_sensitive` | Both `income_sensitive` and `log_housing` use the spending, quality and amenity terms in [utility.py](../src/rental_abm/decisions/utility.py). |
| Spendable income | `income_budget` | Income minus rent and configured fixed expenses. The same callable reaches input validation, binding leases and settlement. [Utility and budget](../src/rental_abm/decisions/utility.py) |
| Attachment, moving, commute and composition | Additive attachment to home and neighborhood, temporary moving surcharge, commute penalty and target group share | Each has a single module with configurable coefficients. [Attachment](../src/rental_abm/attachment.py) · [Moving cost](../src/rental_abm/moving_cost.py) · [Commuting](../src/rental_abm/commuting.py) · [Composition](../src/rental_abm/social_preferences.py) |
| Discovery and reservation | Uniform information-limited draw, `rent_margin_recall` at notice | The search module contains the draw, listing recall and early reservation test. `best_visible` selects historical behavior. The event loop supplies live availability and executes commitments. [Search](../src/rental_abm/decisions/search.py) |
| Tenant forecasts and bargaining | `frozen` and `split_surplus` | Forecasts discount monthly utility and handle payment dates. Bargaining splits the feasible interval. [Valuation](../src/rental_abm/decisions/valuation.py) · [Bargaining](../src/rental_abm/decisions/bargaining.py) |
| Landlord evidence and decisions | `pricing.opening_rent_rule = "shared_profit"`, `economy.renovation_evidence = "shared_profit"` | The appraisal combines owner-visible evidence, costs and legal constraints. The price forecast is shared across actions. Selecting only `components.pricing` does not replace the active appraisal. [Appraisal](../src/rental_abm/landlord_appraisal.py) · [Market evidence](../src/rental_abm/landlord_market.py) · [Price and cash forecast](../src/rental_abm/landlord_profit.py) |
| Landlord vacancy beliefs | `pricing.vacancy_belief_rule` | Select the archive fit, a fixed heuristic or an owner-specific adaptive heuristic. Both heuristics use the same relative-rent and vacancy inputs and feed the same discounted valuation. [Learning rule and output](landlord-profit.md#switchable-landlord-beliefs-about-vacancy) · [Implementation](../src/rental_abm/vacancy_beliefs.py) |
| Vacancy evidence at a given price and quality | `pricing.vacancy_forecast_rule = "unit_history"` | Register an estimator in `VACANCY_FORECASTS`. It receives the prior, visible neighborhood outcomes, applicable own outcomes, target quality and feasible prices. Its match probabilities feed listing, renewal and investment forecasts. `opening_decision_rule` independently selects the prices to try. [Forecast interface](../src/rental_abm/listing_outcomes.py) |
| Investment valuation | `economy.renovation_valuation_rule = "discounted_cash_flow"` | Register a valuation factory in `INVESTMENT_VALUATIONS`. It prices operating cash, construction, outside use and subsequent vacancy for each action. [Valuation](../src/rental_abm/investment.py) |
| Investment decisions | `economy.renovation_decision_rule = "feasible_alternatives"` | Register project and entry comparison functions together in `INVESTMENT_DECISIONS`. They select which actions to compare and receive the configured valuation. Both ordinary runs and policy sweeps call this shared appraisal. [Decision rules](../src/rental_abm/investment.py) · [Independent substitution test](../tests/test_investment_choices.py) |
| Monthly capital funding | `economy.capital_allocation_rule = "negotiated_npv"` | Appraise post-buyout uses in `investment.buyout_uses`. The funding rule takes each negotiated transfer, the expected incremental gains and spendable cash for each owner. The historical `projects_first` setting is available for replay. [Portfolio selection](../src/rental_abm/capital_allocation.py) |
| Rent regulation | Selected by `run.scenario` | Legal ceilings, eligibility and the persistence of a cap belong to the policy. Coverage belongs to initialization. [Policies](../src/rental_abm/policies/__init__.py) |
| Welfare | Willingness to pay against the configured reference | Resident welfare uses settled utility, and transfer accounting uses completed transactions. Matched-household income compensation is a separate calculation. [Rent inversion](../src/rental_abm/welfare.py) · [Matched accounts](../src/rental_abm/policy_comparison.py) |

The monthly clock in `simulation.py` sequences observations, offers, searches, commitments and settlement. `transactions.py` owns lease mutations and most related transfers. Valuations read the city through `DecisionContext`. Keep a hypothetical rent or buyout evaluation free of balance changes, reservations and random draws. Explicit generators supply randomness to discovery and queue order. [Component protocols](../src/rental_abm/decisions/interfaces.py)

## Select or replace a utility

For a different strength of the existing preference, set `spending_utility_multiplier`, `income_preference_sensitivity`, or the relevant attachment and commute parameters under `[economy]`. For a different built-in preference family, set `utility = "income_sensitive"` or `utility = "log_housing"` under `[components]`. With `income_sensitive`, `income_reference_mode = "initial"` uses the indexed opening mean. The `"current"` setting uses the resident mean. Hypothetical buyout income enters preferences during bargaining.

To try a different functional form in Python, supply it when constructing the rules. This example uses a square-root spending term and the household's existing quality preference.

```python
from math import inf, log, sqrt

from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.decisions import make_rules
from rental_abm.simulation import Simulation


def alternative_utility(tenant, consumption, quality, attributes):
    if consumption <= 0 or quality <= 0:
        return -inf
    amenity = sum(w * attributes.get(k, 0.) for k, w in tenant.theta.items())
    return (1 - tenant.alpha) * sqrt(consumption) + tenant.alpha * log(quality) + amenity


cfg = load_config(DEFAULT_CONFIG_PATH)
rules = make_rules(cfg, utility=alternative_utility)
model = Simulation(cfg, rules=rules)
```

`make_rules(cfg, utility=..., consumption=...)` binds the callables to the forecast at construction. Rebuild the rules to swap either later. A callable can also implement `with_income(tenant, consumption, quality, attributes, total_income)` to receive base income plus active and hypothetical buyout payments. The built-in array optimization applies to known implementations. Custom callables follow the month-by-month valuation.

For a reusable TOML choice, add a named factory to the relevant [component registry](../src/rental_abm/decisions/__init__.py). Utility and budget factories receive the resolved config. Valuation factories also receive the selected utility and budget. A new spending functional form needs a corresponding willingness-to-pay inverse before it can produce the standard welfare table. The centered rule supplies income thresholds and turning points to the [payment solver](../src/rental_abm/decisions/income_paths.py). A custom nonmonotone utility needs its own payment boundaries for menu screening, bargaining and matched welfare. Without them a custom valuation uses the monotone path.

For a new legal regime, implement the [policy interface](../src/rental_abm/policies/base.py). A programmatically supplied policy can specify `cap_survives_turnover`, `annual_cap` and `review_interval` for forecasting successor contracts. Older policies without the first two attributes use the scenario convention and configured cap. Register a new scenario for TOML and sweep selection. [Review findings and verification](code-review.md)

## Data schema

All four input files have CSV headers and unique nonempty string IDs.

| File | Columns |
|---|---|
| neighborhoods.csv | id, reference_rent, attributes; optional grid_x, grid_y, base_desirability |
| landlords.csv | id, cash |
| apartments.csv | id, owner_id, neighborhood_id, quality, operating_cost, stabilized, last_rent, next_review_month |
| tenants.csv | id, income, alpha, theta, apartment_id, arrival_month; optional demographic_group, head_age |

`attributes` and `theta` contain JSON objects in properly quoted CSV cells. Add new
named attributes without changing the utility code. `stabilized` accepts true/false
or 1/0. Blank `apartment_id` means no city residence; `arrival_month > 0` schedules
one entry attempt. Under default matching initialization, apartment pointers are
ignored, every unit starts vacant, and arrival_month = 0 households search in month
zero. Initial matched terms are uniform integers 1–12; later leases use 12 months.
Under legacy assigned initialization, initial occupants must have arrival_month = 0
and initially unhoused month-zero households remain outside. Explicit custom cities
and replay snapshots preserve their actual state.

`last_rent` is mandatory even for initially vacant units, because stabilization needs
a starting regulatory rent history. `next_review_month` is at least 1. `quality` and
reference rent must be positive. Alpha is strictly between zero and one.

## Planned economic extensions

Possible extensions include an explicit time cost per search round and tenant information arriving through social networks. The current model already includes evolving neighborhood attributes, incomplete information and probabilistic replacement occupancy.

## Buyout income streams

`tenant.income` stores monthly base income before lifecycle adjustment. Use `tenant.base_income_at(month)` for the retirement-adjusted amount, `tenant.annuity_income_at(month)` for active installments, and `tenant.income_at(month)` for their sum.
BuyoutIncomeStream stores monthly_amount, start_month (inclusive) and end_month
(exclusive). Do not multiply buyout payments by exogenous base-income growth.
Use economy.monthly_discount_rate and economy.buyout_payout_months rather than
hard-coded rates or durations. FrozenForecast accepts start_month for proposed
next-month execution; leaving it unset starts at DecisionContext.city.month.
