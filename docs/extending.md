# Extension guide

The city presets use `LandlordAppraisal` to form feasible alternatives and `RentForecast` to discount them. Change the shared forecast there when a decision should apply to listings, renewals, investments and reserve entry. Each resolved configuration saves its regression coefficients. The funded-profit bid component receives two already-discounted operating values. [Landlord equations and fitting procedure](landlord-profit.md)


## Separation of responsibilities

- `entities.py`: dataclass state; no economic behavior.
- `policies/`: legal rent ceilings, turnover rules, and buyout eligibility.
- `decisions/`: pure behavioral calculations, with typed protocols in `interfaces.py`.
- `market.py`: estimate market rents from completed transactions.
- `transactions.py`: validate and apply moves/buyouts; reject before mutating state.
- `simulation.py`: event order, renewals, exogenous shocks, and monthly settlement.
- `metrics.py`, `storage.py`, `plotting.py`: measurement, persistence, visualization.

Decisions must not mutate city state. `DecisionContext` provides the current city and
the relevant tenant/apartment IDs so extensions can use household history, networks,
jobs, or neighborhood conditions without rewriting the event loop. The context's
reference to City is read-only by convention; Python does not enforce deep immutability.

## Replace a component programmatically

```python
from rental_abm.config import load_config
from rental_abm.decisions import make_rules
from rental_abm.simulation import Simulation

cfg = load_config("configs/example.toml")
rules = make_rules(cfg)

def alternative_search(apartments, limit, rng, *, context=None):
    # For example, filter by context.city.tenants[context.tenant_id].
    # Return only a subset of the available apartments passed in.
    return sorted(apartments, key=lambda apartment: apartment.id)

rules.search = alternative_search
path = Simulation(cfg, rules=rules).run()
```

For TOML selection, register a factory in the appropriate dictionary in
`decisions/__init__.py` and put its key in `[components]`. Factories receive the full
Config. For a custom valuation, the factory also receives the selected utility and
consumption rules. If replacing those rules programmatically after `make_rules`,
rebuild the valuation too, because it retains the references supplied at construction.

To add a policy, implement `RentPolicy`, then either pass it via `Simulation(...,
policy=my_policy)` or register it in the policy factory and scenario validation.

The optional income_sensitive utility implements with_income in addition to the
legacy callable signature. Forecasts pass actual total income (including proposed
buyouts) through evaluate_utility; outside budget proxies retain actual preference
income separately. Simulation refreshes set_reference with current resident income
and common housing-premium anchors. Legacy four-argument utility functions remain
supported without this optional method.

## Current interfaces

- Utility: `(tenant, consumption, quality, attributes) -> float`
- Consumption: `(total_monthly_income, rent) -> consumption`
- Search: `(available_apartments, limit, rng, *, context) -> list[Apartment]`
- Pricing: `(market_estimate, operating_cost, legal_ceiling, *, context) -> rent`
- Tenant value: `(tenant, rent, quality, attributes, *, transfer, start_month, context) -> discounted_value`
- Landlord value: `(replacement_rent, renewal_rent, horizon, monthly_discount,
  turnover_cost, *, context) -> Bid`
- Bargaining: `(Ask, Bid, tenant_share, *, context) -> payment | None`

The default Ask solver assumes tenant value is nondecreasing in payment and continuous
on its feasible domain. If adding a nonmonotone or discontinuous preference/budget
mechanism, replace that solver as well. Custom prices must be nonnegative and obey the
legal ceiling; custom consumption must preserve the income-minus-rent budget. Keep stochastic draws on explicit generators for reproducibility.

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

Possible separate extensions include evolving neighborhood attributes,
search costs and networks, imperfect-information bargaining, risk-adjusted replacement
occupancy, and market forecasts that anticipate future stabilization increases.
They are not silently approximated as already implemented features.

## Buyout income streams

Tenant.income is base monthly income. Call tenant.income_at(month) for base plus
active buyout income and tenant.annuity_income_at(month) for the buyout portion.
BuyoutIncomeStream stores monthly_amount, start_month (inclusive) and end_month
(exclusive). Do not multiply buyout payments by exogenous base-income growth.
Use economy.monthly_discount_rate and economy.buyout_payout_months rather than
hard-coded rates or durations. FrozenForecast accepts start_month for proposed
next-month execution; leaving it unset starts at DecisionContext.city.month.
