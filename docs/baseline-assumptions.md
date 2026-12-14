# Baseline assumptions to review

The settings below apply to newly started standard runs. Each saved run carries its own resolved settings and opening state. [City preset](../configs/city_900_units_630_households_360_months.toml) · [Standard comparison](../scripts/run_experiments.py)

| Decision | Current standard |
| --- | --- |
| City and time | 900 opening rentals, 900 reserve rights, 630 willing households, 90 owners, nine neighborhoods. The standard test runs 360 months and reports months 121–360. |
| Presets | The single-run city uses 10% annual potential immigration, adaptive vacancy beliefs, seed 123 and 50% stabilization with buyouts. The five-policy test uses 7%, adaptive beliefs and seed 73129. It includes free market, 50% and 100% perpetual stabilization, and 50% and 100% vacancy reset with buyouts. |
| Discovery | Both roles independently draw information scores from 0.25–0.75. Opening applicants sample up to 40 vacancies. Later searches use the tenant’s information fraction. Landlords sample the last 12 completed months of local listing spells and estimate asking and achieved rents by observed physical condition. The selected quote gets a single ±5% perturbation within the cost and legal bounds and the 120% observed-asking-reference cap. |
| Opening and upkeep | Original rentals draw condition 3–7. The month-zero rent target at mean condition is twice the original stock’s mean fixed upkeep. Each condition point adds $50/month, giving a $200 spread from 3 to 7. At a $200 base, fixed upkeep is $1,631.25 at condition 0, $1,000 at 1 and $495 at 3. It is $450 just above 3 through 4, then falls linearly to $400 at 10. All dwellings share this physical-condition scale. The rent-based tax rate defaults to 0%. With a positive rate, the monthly tax is assessed after matching and reviewed annually. |
| Rental participation | Original units draw a reservation profit of 10–40% of fixed upkeep. Reserves start at condition 0. Remaining dormant is worth $0. In months 1, 13, 25, … each owner appraises all conversion targets using their own information set. Owners consider those NPVs every month alongside other projects in descending incremental dollar NPV, funding from remaining cash. Any unit below 1 requires a cash-funded full renovation to condition 4–10. Admission occurs when construction starts and listing becomes possible eight months later. All policies cut asks once by 10% after six vacant months and once by 5% after twelve, subject to the floor and ceilings. After twelve full vacant months, a wait exceeding six further unpaid months triggers withdrawal unless the owner funds a competing renovation. A withdrawal triggers a 6–18 month cooldown. |
| Owner valuation | Discount collected rent less active upkeep and the $100 withdrawn-unit charge at 7% effective annually. Tenancies can turn over at every annual expiry, and both paths in an investment appraisal advance the unit’s wear and upkeep schedule. Listings, renewals and direct entry with a reservation-profit share use a fixed 36 months, including vacancy. Renewals offer 98% of the lower of the equivalent rent from reletting and the replacement listing ask, subject to current rent and legal bounds. Incremental renovations use 120 months, full renovations and buyouts use 240. During renovation the invoice is charged once, rent and fixed upkeep are zero, and monthly tax is the rate times the unit’s own last rent actually charged (zero if never rented). Ordinary upkeep resumes at handover. |
| Vacancy and investment | An owner learns from up to 36 completed months of outcomes for the current apartment and 12 months of visible neighborhood outcomes. A renovation forecast uses comparables at the target quality and feasible rent. Compare each project with the best feasible alternative over its own horizon. Outside-use income enters only when a unit can actually be withdrawn. The monthly capital budget ranks eligible renovations, reserve conversions and negotiated buyouts by incremental dollar NPV. It finances successive projects using the remaining owner cash. The estimator, valuation and decision rule are independently configurable. |
| Household search | Value and check the budget for the term on offer, 1–12 months at opening and 12 months thereafter. A notice-stage tenant can reserve a clear favorite or revisit surviving listings at expiry. The 20-year buyout installment schedule determines the monthly income in that comparison. |
| Household tastes | The condition weight is three times the household's alpha. The income-dependent neutral point is 2.5, 4 and 5 at the opening mean and 95th and 99th percentiles before the individual offset. Suburban affinity is a persistent normal draw with mean zero and SD 0.35. Apartment and neighborhood attachment each have a 0.50 maximum, scaled by age at entry (fixed by default), and a 60-month tenure scale. A household moving within a neighborhood retains its neighborhood tenure. |
| Suburbs and incomes | Suburban rent is a direct decreasing function of occupancy among all admitted rentals, multiplied by the mean latest public ask per distinct citywide vacancy spell advertised in the trailing twelve months. Each household uses its own income and $300 fixed expenses at either location. Inflation is zero. |

[Full household and supply rules](model.md) · [Owner appraisal and measured accuracy](landlord-profit.md)

## Archived v0.30.1 assumptions

This records what the **v0.30.1** simulation did before the information and
expiry changes. It is not
evidence that every choice was requested or approved. The available conversation
does not establish the origin of every setting. The old 20-listing search limit,
for example, is already present in the earliest saved run in this workspace.

The [single-run TOML](../configs/city_900_units_630_households_360_months.toml)
contains later revisions. Each run saves its resolved settings,
inputs, initial state, and source code. Generated parameters and hardcoded
rules matter in addition to the TOML.

| Area | Assumption in version 0.30.1 | Why it matters |
| --- | --- | --- |
| Search and timing | A search exposes at most 20 random vacancies. During month-zero reconsideration, households can see every available vacancy. The recurring pool is shuffled; ordinary and buyout moves agreed ahead of review reserve a unit until next month. | The same 20 listings give a larger fraction of the market when vacancy is low. Full initial reconsideration can concentrate households by group before any scenario policy takes effect. |
| Landlord information and asking rent | Landlords share neighborhood median new-lease rent divided by quality over a 12-month lookback, pooled across regulation types. If there are fewer than 3 observations, use the neighborhood reference rent. A fixed logistic acceptance curve sets the asking price on a 41-point grid; it is not fitted to observed search outcomes. | These are modeled pricing beliefs and fallbacks. They can push rents independently of the current search pool. Paid renewals do not enter this estimate. |
| Forecasts and funding | Households and landlords use a 36-month decision horizon and 7% effective annual discount rate. The tenant forecast freezes rents and neighborhood conditions, but accounts for known income stream changes and attachment. The buyout payout lasts 120 months; the turnover charge is $500 and the bargaining split is half. Cash is enforced when committing the deal. | The decision horizon, discount rate, and charge are calibration choices separate from payout duration. A profitable projected buyout can fail to fund. |
| Stabilized stock | The generator gives each unit a 70% chance of stabilization eligibility. The saved stock has 680 eligible units out of 1,000. In the free-market scenario none are regulated. | This is a stock-generation choice, not a simulated market result. |
| Taste and income calibration | Base quality and neighborhood weights are drawn from ranges 0.25–0.45 and 0.25–0.65. Taste perturbations use log-space spread 0.1. Suburb affinity is normal with mean 0 and SD 1.0, coethnic preference is centered at 0.3, and the spending multiplier is 2. Source group means are $5,000/$4,000/$6,000/$4,500 per month with group-specific income spread and a $900 floor. | The direction of preferences can be specified without pinning down their sizes. These values drive migration, sorting and effective rent budgets. Group labels and income differences are synthetic. |
| Attachments and commute | Home attachment has a 0.2 cap and a 60-month tenure scale. Commute enters utility with a bounded time penalty; it never reduces the actual rent budget. | The functional forms and strength affect mobility even with unchanged bids and prices. |
| Suburbs | The model uses the source population's average monthly income ($4,875) as the common outside spending benchmark, plus active buyout payments where applicable. The price curve presently uses on-market occupancy and the city median occupied unregulated rent; it holds the last observed median when that market is empty. | A unit closure can move suburban prices without anyone moving. The benchmark is a reservation utility, not the household's actual suburban budget. |
| Renovations and wear | Projects use local comparables from the previous three months and are evaluated against total post-project income. First renovation eligibility is staggered. Physical wear still reduces quality on common 120-month dates. | Comparing total project income can approve upgrades that destroy incremental value. Shared wear dates can create synchronized incentives. |
| Starting city | All policies use the same 600 willing residents and opening leases by default. Quotes start at 10 times maintenance. Initial matching runs until the requested population is housed, with no passage of time or cash flows. | Selection changes the opening income and group composition relative to the underlying source population. The quality draw is Uniform(1, 10), and initial landlord cash is zero. |

## Historical changes between versions 0.30 and 0.43

- Tenant information is a score in [0, 1]. It sets the fraction of units
  currently available to the tenant, sampled without replacement. For example,
  0.5 exposes 15 of 30 vacancies. The old fixed 20-listing limit is not part of
  this rule.
- Under the posting-based rule used in that earlier revision, a landlord saw its information-score fraction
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
