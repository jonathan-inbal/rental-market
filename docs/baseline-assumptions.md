# Baseline assumptions to review

This records what the **v0.30.1** simulation did before the information and
expiry changes. It is not
evidence that every choice was requested or approved. The available conversation
does not establish the origin of every setting. The old 20-listing search limit,
for example, is already present in the earliest saved run in this workspace.

The [active TOML](../configs/city_900_units_540_households_360_months.toml)
now includes the new mechanics. Each run saves its resolved settings,
inputs, initial state, and source code. Generated parameters and hardcoded
rules matter in addition to the TOML.

| Area | Current assumption | Why it matters |
| --- | --- | --- |
| Search and timing | A search exposes at most 20 random vacancies. During month-zero reconsideration, households can see every available vacancy. The recurring pool is shuffled; ordinary and buyout moves agreed ahead of review reserve a unit until next month. | The same 20 listings give a larger fraction of the market when vacancy is low. Full initial reconsideration can concentrate households by group before any scenario policy takes effect. |
| Landlord information and asking rent | Landlords share neighborhood median new-lease rent divided by quality over a 12-month lookback, pooled across regulation types. If there are fewer than 3 observations, use the neighborhood reference rent. A fixed logistic acceptance curve sets the asking price on a 41-point grid; it is not fitted to observed search outcomes. | These are modeled pricing beliefs and fallbacks. They can push rents independently of the current search pool. Paid renewals do not enter this estimate. |
| Forecasts and funding | Households and landlords use a 36-month decision horizon and 7% effective annual discount rate. The tenant forecast freezes rents and neighborhood conditions, but accounts for known income stream changes and attachment. The buyout payout lasts 120 months; the turnover charge is $500 and the bargaining split is half. Cash is enforced when committing the deal. | The decision horizon, discount rate, and charge are calibration choices separate from payout duration. A profitable projected buyout can fail to fund. |
| Stabilized stock | The generator gives each unit a 70% chance of stabilization eligibility. The saved stock has 680 eligible units out of 1,000. In the free-market scenario none are regulated. | This is a stock-generation choice, not a simulated market result. |
| Taste and income calibration | Base quality and neighborhood weights are drawn from ranges 0.25–0.45 and 0.25–0.65. Taste perturbations use log-space spread 0.1. Suburb affinity is normal with mean 0 and SD 1, coethnic preference is centered at 0.3, and the spending multiplier is 2. Source group means are $5,000/$4,000/$6,000/$4,500 per month with group-specific income spread and a $900 floor. | The direction of preferences can be specified without pinning down their sizes. These values drive migration, sorting and effective rent budgets. Group labels and income differences are synthetic. |
| Attachments and commute | Home attachment has a 0.2 cap and a 60-month tenure scale. Commute enters utility with a bounded time penalty; it never reduces the actual rent budget. | The functional forms and strength affect mobility even with unchanged bids and prices. |
| Suburbs | The model uses the source population's average monthly income ($4,875) as the common outside spending benchmark, plus active buyout payments where applicable. The price curve presently uses on-market occupancy and the city median occupied unregulated rent; it holds the last observed median when that market is empty. | A unit closure can move suburban prices without anyone moving. The benchmark is a reservation utility, not the household's actual suburban budget. |
| Renovations and wear | Projects use local comparables from the previous three months and are evaluated against total post-project income. First renovation eligibility is staggered. Physical wear still reduces quality on common 120-month dates. | Comparing total project income can approve upgrades that destroy incremental value. Shared wear dates can create synchronized incentives. |
| Starting city | All policies use the same 600 willing residents and opening leases by default. Quotes start at 10 times maintenance. Initial matching runs until the requested population is housed, with no passage of time or cash flows. | Selection changes the opening income and group composition relative to the underlying source population. The quality draw is Uniform(1, 10), and initial landlord cash is zero. |

## Mechanics decisions after the audit

- Tenant information is a score in [0, 1]. It sets the fraction of units
  currently available to the tenant, sampled without replacement. For example,
  0.5 exposes 15 of 30 vacancies. The old fixed 20-listing limit is not part of
  this rule.
- Under the revised pricing rule, a landlord sees its information-score fraction
  of distinct apartments advertised in the neighborhood in the six preceding
  months. Use each apartment's latest ask and its quality when advertised.
  Average the asks within one quality point or apply the continuous 10%-per-point
  quality adjustment to the sample mean. Vacancies list at the resulting estimate.
  Incumbents receive a 2% discount from that estimate with their contract rent
  as a floor, subject to the cost floor and legal ceiling. [Current pricing rules](model.md#active-information-lease-expiry-and-buyout-rules)
- The city presets issue a renewal quote or a funded renovation notice one month
  before expiry. The tenant reserves a clear favorite using a configurable $50
  monthly rent-equivalent margin over all alternatives. At expiry, the tenant
  adds remembered, still-available listings to a fresh draw and uses current
  asking rents. An outstanding renewal quote is binding on the landlord. A buyout offer
  is evaluated once at expiry for an eligible tenant still in place.
- The active city adds a 0.125 maximum neighborhood attachment bonus to the
  0.50 apartment bonus. A within-neighborhood move preserves neighborhood tenure.
  Both tenure scales default to 60 months.
- Value buyouts on the rent **increase** over renewal, discounted over the
  decision horizon and bounded by funds available. Search at the maximum
  fundable offer, solve for the selected option's minimum acceptable payment,
  then split the bargaining interval. Value renovation on incremental rent
  less incremental maintenance and the net income lost during construction.
- Use full-stock occupancy for suburban pricing, a six-month vacancy clock
  at a 120%-of-maintenance listing floor for withdrawal, and separate initial
  timers for physical wear. Add month-zero resident rows and explicit entry and
  exit dates to the monthly tenant history.

Version 0.31 implements the information scores, comparable pricing, expiry
offers and differential buyout steps, using separately configurable uniform
scores of 0.25–0.75 and landlord/tenant terms of 20 years apiece. Sample counts
round to the nearest unit (ties up). Incremental renovation valuation, the
suburbs denominator, the withdrawal clock, staggered wear, and expanded tenant
history remain separate changes.

### Implementation status in v0.39.0

The saved source for standard sweeps used total renovation valuation through
v0.37.0 and on-market occupancy through v0.38.0. Incremental renovation
valuation became the standard in v0.38.0. Full-stock suburban occupancy became
the standard in v0.39.0 and is explicit in the active city configurations.
Use each run's archived settings and source for its original calculations.

Version 0.40 removes the common suburban income from the simulation.
Households use their own income, including buyout installments, and the same
fixed expenses at both locations. Incumbents with no affordable option leave
as `priced_out`. The standard suburban quote applies the full-stock occupancy
ratio directly to the city rent reference. The shared income and market-stock
denominator in the audit table describe earlier runs.

Version 0.43 activates the six-month clock at 120% of upkeep and adds an equal-coverage vacancy-reset control. [Implemented economic rules](economic-review-implementation.md)
