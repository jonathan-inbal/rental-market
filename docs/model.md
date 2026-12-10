# Model specification and implemented conventions

The [annotated diagrams](diagrams/rental-market-model.pdf) trace the active city configuration and the four-policy comparison. Individual figures cover the [monthly schedule](diagrams/monthly-clock.png), [landlord decisions](diagrams/landlord-decisions.png), [household choices](diagrams/household-choices.png), and [policy and welfare accounts](diagrams/policy-and-welfare.png). The [figure source](../scripts/draw_model_diagrams.py) regenerates all formats.

[Landlord valuation, forecast validation and opening-city audit](landlord-profit.md) · [Version 0.43 economic review](economic-review-implementation.md)

## Scope

Monthly time; fixed apartment stock; one household per apartment; exogenous monthly
income; no default, credit, construction, demolition, or landlord bankruptcy. Month
zero is the initial condition; histories include month 0 and settlement observations
cover months 1 through T. All monetary
quantities use the same nominal currency units; income and rent are monthly.

Households maximize their evaluated utility over visible choices. Landlords forecast discounted cash receipts and operating expenses from their own local market evidence. The forecast is fitted to historical simulation ledgers. Prices and matches arise from individual offers and tenant search.

## Active information, lease expiry, and buyout rules

The active configurations use `tenant_information_rule = "uniform"` and
`landlord_information_rule = "uniform"`. Each role has separate minimum and
maximum settings, 0.25 and 0.75 by default. Each identity receives one stable
seeded draw, including initial prospects and later immigrant candidates.
The sampler registry is in `information.py`; the `legacy` switch disables
score assignment, and legacy tenant search uses `search_limit`.

At each search the tenant samples without replacement from units currently
available to them, using their information fraction rounded to the nearest
whole unit (ties round up). This applies at initial matching and reconsideration
as well as in simulated months. Initialization diagnostics still compute whether
better options exist under full visibility.

The active `shared_profit` rule uses the 24 preceding months of signed neighborhood rents, including renewals, and a start-of-month snapshot of vacancies and their latest public asks. A score determines the fraction of distinct units observed. The incumbent offer maximizes expected discounted profit subject to the current contract rent, legal cap and occupied-rent cap. The household receives the renewal offer one month before expiry, with the effective date recorded on the offer. Vacancy resets apply when the relevant policy permits a newly signed lease to reset.

The `funded_profit` buyout rule compares the 20-year discounted release and no-deal paths. Owner cash is checked before making an offer and again when the household reaches its place in the queue. [Evidence, feasible offers and marginal bid](landlord-profit.md)

The tenant looks at visible choices assuming the maximum offer, solves for
the minimum acceptable payment for the best destination, and settles at the
configured bargaining split (halfway by default). `buyout_payout_years`
(20 years) sets the annuity length. With `buyout_tenant_forecast = "payout"`,
the built-in valuation compares both staying and moving over this same term.
The `standard` switch uses the ordinary decision horizon instead. A completed
deal converts the settlement into a payment stream with the same present value.
Both terms are independently configurable and can extend past the simulation's
last month.

Later sections describe earlier experiment conventions where they differ from
these active defaults.

## Opening vacancy quotes

Owners choose a feasible opening quote that maximizes expected discounted rental receipts less operating costs over 12 months plus the expected fully vacant months at that quote. The standard ceiling is 120% of the mean rent currently paid in the same neighborhood within one quality point, subject to legal caps. A cost floor above the ceiling leaves the unit unquoted with its vacancy clock running. An incumbent already above the ceiling can renew at the current rent. The first signing probability depends on the proposed price. Later signing probabilities use the ask after scheduled markdowns and the age of the listing.

The owner holds the opening ask for the forecast vacancy period, rounded up to at least one search round. Thereafter an unlet unit marks down 2% each month to its ordinary floor. An unregulated vacancy also has a 24-month deadline. All vacant listings withdraw when expected discounted operating profit falls below their reservation profit. This test applies from the first vacant month to original and admitted reserve units. Month-zero quotes follow the separately configured fixed-maintenance multiple. Historical rent rules remain selectable through their saved configurations. [Equations, estimation sample and limitations](landlord-profit.md)

## State

For fresh runs, `run.initial_stabilized_share` defaults to 0.50. The simulator
ranks unit IDs by a hash of the run seed and assigns the first whole-unit
count (nearest integer, halves round up). This replaces any eligibility flags
from the input CSV without regenerating rents, quality, agents, or RNG streams.
Both stabilization policies regulate the selected units; free market ignores
the flags. A shared comparison copies the same initialized city into each
scenario. The special value `"input"` retains supplied CSV flags. Loading a
saved city uses its saved flags, including older archives.

`City.leases`, keyed by apartment ID, is the authoritative occupancy/contract registry.
`Tenant.apartment_id` is an index verified against it every month. Apartments keep
their last rent when empty to enforce regulation across turnover. A landlord may own
several apartments. Active households are prospect or resident (displaced only transiently). Emigrants
are archived as migrated_out and rejected candidates as entry_rejected; no finite
outside population is modeled.

Each pending buyout reserves one destination (or the outside-city option) and holds
payment plus turnover cost in escrow. The escrow is deducted from available landlord
cash when scheduled, and released when completed or refunded if cancelled.

## Initialization and initial lease terms

The active city presets use willing-resident selection. All units start vacant. Households see their information-score fraction of available listings. They compare an affordable city home with the suburbs at the prevailing opening quotes. The model recomputes neighborhood income, group composition, the income reference, and the suburban quote as households settle. It replaces households whose suburban option then dominates until it reaches the requested resident count and every selected household passes the final comparison. Opening discounts and forced initial placement belong to the optional fixed-population clearing mode.

Each matched initial lease draws L uniformly from the integers {1,...,12}. Start
month is 0 and next_review_month is L, with the apartment and lease clocks agreeing.
Later renewals advance the clock by 12; every later new lease starts a new 12-month
clock. For stabilized units, turnover retains the rent ceiling/history but not the
previous tenancy's review date. A first review due in month 1 occurs in month 1;
month-zero matching itself does not negotiate buyouts or run a second search round.

No rent, maintenance, scheduled income shock or buyout payment is settled in month
0. Initialization uses a separate RNG stream, so restoring the post-matching initial
state leaves monthly random sequences unchanged. initial_state.json stores the
post-matching state and initialization events; events.jsonl emits those month-zero
events once on each saved run. Initial matches use initial_lease_started events and
seed the opening contract history and are excluded from monthly new-lease counts. The run
still records exactly T monthly observations, covering 1 through T.

The assigned initialization option retains validated legacy CSV assignments and
outside households. Explicit custom cities and saved initial snapshots preserve
the supplied state instead of being rematched. Replay does not repeat initialization.

## Preferences and spending

Legacy log_housing utility retains:

    u_i(c,j) = beta_c*(1-alpha_i)*log(c) + alpha_i*log(q_j) + theta_i dot z_j

The working grid configuration selects income_sensitive. Let Y_i(t) be total
household income including active buyout streams and Y_ref(t) the income
reference. The default `income_reference_mode = "initial"` uses the mean
income of the households housed at month zero, multiplied by
`(1 + annual_inflation_rate)^(t/12)`. The initial search can use the source roster mean. Final opening selection uses the provisional residents' mean. The source mean supplies the reference for a city with no opening residents. The same reference is used
for income-dependent housing preferences, commute penalties, and neighborhood
desirability. Archived settings without this option replay with the current
resident mean. Monthly logs record both the reference and the observed city mean.

In the standard city let `r = total household income / indexed opening mean income`.
The housing and spending terms of monthly utility are

    beta_c (1-alpha) log(discretionary spending)
      + A (q-c) / (q+s)
      + r^gamma sum_k theta_k max(0, z_k - z_min,k)

Commute, home and neighborhood attachment, neighborhood composition and suburban affinity enter separately.
The standard quality rule is `quality_utility_rule = "centered"`. Its neutral point is 2.5 at the opening residents’ mean income, 4 at their 95th percentile and 5 at their 99th percentile. These are configurable population centers. Each household adds one persistent draw from Normal(0, 0.6²) in quality points, and the final center is clipped to [1, 10].

Let `x = log(Y / Y_ref)`, `h = log(P95 / mean)`, and `j = log(P99 / mean)`, using opening household incomes for the percentile ratios. The standard center is

    b1 = (4 - 2.5) / h
    b2 = (5 - 4) / (j - h)
    c = clip(2.5 + offset + b1 min(x,h) + b2 max(0,x-h), 1, 10)

This interpolates in log income and extends the outer segments beyond the anchors. The initial search uses source incomes, then checks the provisional residents. The completed opening city saves the two percentile ratios in its state. With the standard indexed reference income, this keeps the calibration fixed in real terms. An empty or tied sample without three distinct ordered income knots uses ratios of 1, 2 and 3. Active buyout payments count toward income when evaluating city and suburban options.

The default softness `s` is 2. The nominal weight is `quality_utility_strength × alpha` with strength 3. To keep compensation valuable even for a low-quality home, the effective weight `A` is capped at `max(0, beta_c - J) (1-alpha) s / max(b1,b2)` when the spending margin and at least one slope are positive. Experimental settings with a spending coefficient below the commute bound lack the income-monotonicity guarantee and retain the nominal quality weight. Here `J = x_max / (1 + x_max)` for an income-sensitive commute penalty, where `x_max` is the longest modeled commute in hours times its disutility strength. Otherwise `J = 0`. This cap preserves the three income anchors. The quality slope is `A(c+s)/(q+s)²`. The same quality gain matters more at the bottom, and a higher center increases its value. The attribute origin is zero in the standard city and its income exponent defaults to one.

The earlier `log_premium` rule remains available for replay. Its quality contribution is `r^gamma alpha max(0, log(q/q_min))`. Saved tenant histories for the centered rule include the household's offset and its apartment quality for each resident month.

With no residents, neighborhood income feedback is neutral.

## Spatial neighborhoods and current-income feedback

Generated neighborhoods occupy square cells. The default nine cells are row-major
on x,y in {0,1,2}; N5=(1,1) is the central job location; every neighborhood has base Bn=5. The initial
reference rent is max_reference_rent for the center and min_reference_rent in the
periphery. Arbitrary smaller generated layouts remain supported for fixtures.
The cells define layout, not a commute penalty, adjacency preference or diffusion.

Let Y_n(t) be the mean total income of current resident households in n. Then:

    D_n(t) = B_n + beta*log(Y_n(t)/Y_ref(t))

beta = neighborhood_income_effect, 2 in the active baseline. An empty cell has zero adjustment,
not zero income in the logarithm. Empty cities also have neutral adjustment.
Only active leases enter means: immigrants enter the statistic after successful
entry, and emigrants leave it. Landlord income is excluded. A uniform increase
in incomes changes the adjustment relative to the opening reference if incomes
grow faster than the price index.

Snapshots refresh after due relocations/income changes before monthly decisions,
and again after the monthly search pool for realized utilities and saved state.
They do not update after each individual tenant within the same queue. Initial
clearing refreshes between rounds. In the active baseline,
`neighborhood_income_feedback_after_matching = true` holds desirability at
its base during initial matching. With `neighborhood_income_feedback_start_month
= 0`, the settled residents' incomes then determine the saved month-zero
desirability and all subsequent adjustments. Outside benchmark attributes remain the frozen
initial benchmark from the earlier specification. neighborhoods.csv and initial/
final state snapshots preserve geometry, base scores, income adjustments and means;
plots/neighborhoods.png and PDF show initial/final maps.

`plots/neighborhood_composition.png` and PDF show starting and final group A–D
composition as pies in the same grid cells, with fixed group colors and resident
household counts. Shares are calculated from each snapshot's lease registry and
tenant group labels, not all candidate draws or archived residents. Empty cells
have no composition; unspecified legacy labels use a separate gray category.
The companion CSV records exact counts and shares, including empty cells, at
month zero and the final completed month. These maps supplement the desirability
and mean-income maps and are included in the standard run manifest.
The second map, `neighborhood_age_composition`, uses the adult age bands with age
evaluated at each snapshot, including for households entering after month zero.

## Longitudinal reporting

The standard histories `apartments.csv`, `tenants.csv`, `landlords.csv`, and
`neighborhoods.csv` start at the completed month-zero allocation. Later records
describe the state after that month's decisions and settlement. An apartment
row records its lease rent or vacant ask, occupancy, quality and renovation
state. Tenant rows contain apartment ID, entry/exit dates and individual
preference parameters. Rejected entrants have a terminal record with an
arrival date and no city entry; migrants have one final exit row and no later
observations. Landlord rows distinguish gross rental receipts, maintenance,
construction, buyout payments, turnover costs, and net income after expenses.
Changes in cash plus escrow reconcile to net income. Initial receipts and
expenses are zero.

`commute_map` means one grid per city home neighborhood, using saved minutes
for each possible workplace. `renovations_by_unit_type` groups project starts by
actual regulation status and provides unscaled counts and per-100-unit
cumulative rates. `resident_income` uses current resident households' total
monthly income, including buyouts, grouped separately by demographic group
and their current unit's regulation status. Its CSV includes base income as
well as total income. The free-market policy treats all units as unregulated.

## Consumption and buyout income

Monthly other spending is:

    c_i(t) = base_income_i(t) + sum(active_buyout_payments_i(t)) - rent_i(t) - fixed_expenses

`economy.monthly_nonhousing_expenses` controls the fixed monthly amount per
household. It defaults to $300 and stays fixed in dollars. The city and
suburban budgets both deduct it before evaluating utility. A lease is
affordable when discretionary spending remains strictly positive. Tenant
consumption includes the deduction and landlords receive the contracted rent.
Older archived configurations that omit the setting replay with zero expenses.

The model settles the rent and represents a completed buyout B as a dated monthly
income stream. For the shared
effective annual discount rate R and payout duration N years:

    r = (1 + R)^(1/12) - 1
    M = 12*N
    A(M,r) = sum((1+r)^(-k), k=1,...,M)
    monthly_payment = B / A(M,r)

For r=0, the monthly payment is B/M. R must be finite and >=0. N must represent
at least one whole month (e.g. N=0.5 means 6 months). The active baseline uses
R=0.07 and N=20, so r=0.005654145387405277 and M=240. A 10,000 buyout adds
76.24 per month.

A buyout executed at the start of month m pays at the end of each month m through
m+M-1, inclusive; its income increase is zero in month m+M. Discounting those M
payments to the beginning of month m gives B. Each further buyout creates a separate
stream. Overlapping active payments add; streams expire independently. Expired
stream records remain in agent state for audit, but contribute zero income.

The landlord pays B once at execution via the escrow mechanism. Subsequent annuity
income is not charged to that landlord again. This is the requested conversion of
the lump sum into income, not a simulated investment account or annuity-provider
balance sheet. No principal balance is added to tenant state.

Tenants and landlords use the SAME r. The monthly discount factor is 1/(1+r).
Tenant value is sum(u_k/(1+r)^(k+1), k=0,...,H-1). Rent, base income, quality and
location attributes stay fixed in the forecast. Dated buyout streams activate and
expire at their actual months within that forecast. A hypothetical buyout adds a
new stream beginning at the evaluated move month. No payment is counted before
execution or after the stream's end month. Future unknown buyouts and rent reviews
are not anticipated. Exogenous income shocks are applied when scheduled; baseline
forecasts still freeze current base income rather than anticipating those shocks.

**Three different durations:** run.months controls simulation length;
economy.horizon controls the utility/rent-differential forecast H (unchanged default
36 months); economy.buyout_payout_years controls income-stream duration N (default
10 years). Streams do not end when the forecast or run ends. With H=36 and N=10,
tenants evaluate the next 36 payments, while a purchased stream still runs for 120
months. Set horizon explicitly in TOML to change that decision horizon. Landlord
Bid still uses H discounted rent differences; the new payout duration does not
silently change H. This distinction can affect whether a deal is feasible.

Scheduled income multipliers apply only to base income. Each buyout's monthly
payment remains fixed until expiration. Tenant logs report base_income,
annuity_income (sum currently active), and income (their sum). All are currency
units per month.

The log utility requires c>0 at either location.
Prospects are not settled before their scheduled arrival. Departures are frozen in
the archive; their stream schedules remain historical data and are not simulated
after exit. There are no active outside households or outside-population counter.

## Maintenance inflation

Let i = economy.inflation_rate, default 0.03 effective annually. Each month before
rent reviews, vacancy withdrawal and settlement:

    C_j(t) = C_j(t-1) * (1+i)^(1/12)
           = C_j(0) * (1+i)^(t/12)

No inflation is applied during initialization. All units retain an inflation-adjusted potential maintenance
cost, including withdrawn units. Only active occupied or vacant units are charged;
withdrawn units have zero actual maintenance expense. When income indexing is
enabled, active household base incomes use this same index. New candidate
incomes are drawn in initial-price units and indexed to their
arrival date. Fixed nominal buyout annuities and archived departures do not inflate.
Rents remain determined by market decisions and legal renewal caps. Current costs are used in all accounting and
withdrawal comparisons and recorded in apartment/landlord/aggregate logs.

## Outside reservation and migration

Each tenant has a fixed personal suburbs affinity drawn at creation from a
normal distribution with configurable mean (default 0) and standard deviation
(default 1). This is added to each month's suburbs utility before discounting.
Negative affinity favors city living; positive affinity favors the suburbs.
Approximately 16% lie below -1 and 16% above +1. For equal housing and commuting,
income 6,000, alpha 0.4 and affinity -1, city rent 5,000 beats suburbs rent 1,500;
the reverse premium is acceptable with affinity +1. Affordability requires income
to cover rent and fixed nonhousing expenses. Entrants receive fresh draws; archived emigrants keep their
frozen preferences. Neither income growth nor simulation age redraws affinity.

Before initial matching, average the input rents, quality Q0 and neighborhood
attributes Z0 across all starting apartments. For household i, Y_i(t) is its own
base income plus active and, in buyout forecasts, hypothetical buyout payments.
Monthly suburban utility uses:

    u_out_i(t) = u_i(Y_i(t) - P_suburbs(t) - fixed_expenses, Q0, Z0; Y_i(t), Y_ref(t))
                 + suburbs_affinity_i + same_group_bonus_i - suburbs_commute_penalty_i

Discount the same H months as for city housing, with actual stream expirations.
Reference quality and attributes remain fixed, while suburbs rent follows the
configured pricing rule. A quote with nonpositive spending after rent and fixed
expenses has utility minus infinity. Empty cities use the configured suburban
housing inputs.

Version 0.40 removed the shared suburban budget from the model. The current
runner drops the obsolete income fields when loading an older initial snapshot.
Use the run's archived source code to reproduce results under the old budget.

Suburban utility informs choices and supplies the reservation value for
suburb-relative consumer surplus. Departing households receive a frozen terminal
record and leave the simulation.

If an incumbent cannot stay, the shared search checks the city options available
to that household and the suburban option. An exit with an affordable suburban
quote is recorded as `migrated_out`. If no city option is feasible and the
household cannot afford the suburban quote, it exits with status `priced_out`,
with no rent or housing utility recorded for the departure month. Both outcomes
count toward total exits. Monthly data additionally report `suburbs_exits`,
`priced_out_exits`, and cumulative counts. Candidates who never moved into the
city remain `entry_rejected` when they decline or cannot enter.

Immigration is an annual flow fraction m = economy.immigration_rate, default 0.005.
Let N0 be the number of initial housed (arrival_month=0) households. Each month:

    accumulator += N0 * m / 12
    arrivals = floor(accumulator)
    accumulator -= arrivals

The population base is fixed, not compounded or recalculated from occupancy. At
N0=900, 360 months produces 135 potential arrivals. Each arrival draws its group, adult age and age-shaped lognormal income
independently from the configured Census profile. Income is indexed to current
prices. Raw preferences are sampled from initial templates and then perturbed.
Legacy bootstrap mode instead copies the original demographic record. Housing, buyout streams and
later changes are not inherited. Age is measured from arrival for these households.
Immigration occurs before scheduled income changes, so a same-month global shock
also applies to newcomers. Scheduled CSV arrivals are separate additional entrants.

New arrivals seek housing once that month in the common pool. Actual immigration
into city housing is successful entry, not the candidate count; exits record actual
outmigration. An emigrant is removed from city.tenants after its exit-month transactions and
retained under city.archived_tenants with status migrated_out. Rejected candidates
are archived as entry_rejected. Their last_record contains departure-time age,
income, streams and value; it is emitted once and never updated. Existing stream
schedules remain historical data, with no future simulation of their payments or
expiration after departure. Income shocks and age updates affect active agents only.
The outside source is unbounded; archived records are not its population.
Templates, benchmark, accumulator and ID counter are saved in state snapshots for
reproducibility. Replays of older archives missing these settings retain zero inflation,
zero immigration and the old fixed outside mode rather than adding mechanisms silently.

## Search and relocation

The standard tenant draws an information-score fraction of the available listings without replacement. At expiry the tenant can also revisit units seen at notice if they are still listed and available when their turn arrives. Each appears once at its current quote. Earlier vacancies that have since been leased, reserved or withdrawn are unavailable. A fresh draw can discover a newly listed unit, including a new vacancy at a familiar address.

The shared randomized queue includes notice and expiry cohorts, prospective entrants, buyout recipients, and tenants who must move. At notice, the rent-margin rule determines whether a city choice merits immediate reservation. At expiry the tenant chooses among feasible current options at actual prices. The current lease can be renewed at its outstanding quote. A renovation notice removes the renewal option. A tenant who cannot afford either an available city option or the suburbs can be priced out. [Reservation and renewal rules](#regulation-and-renewals)

## Legacy logistic market information and pricing

This section describes the optional logistic component used in the small demonstrations. The city presets use the [posted-rent rule](#active-information-lease-expiry-and-buyout-rules).

The internal market estimate differs from the plotted market-rent series. For each
neighborhood, take the median rent/quality among completed new leases with month in
`[current_month - lookback_months, current_month]`. Multiply by the unit's quality.
This includes all regulation statuses; renewals and initial leases are excluded.
Zero-rent leases are excluded from this positive estimate but retained in output data.
Use the neighborhood's initial reference rent/quality when there are fewer than
`minimum_observations`. Estimates are not adjusted for composition beyond quality.

Evaluate the configured evenly spaced grid of multiples of the market estimate.
Clip candidates to the legal ceiling and remove duplicates. For candidate rent r:

    p(r) = logistic(a - b log(r / estimated_market_rent))
    expected_profit(r) = p(r) * r - operating_cost

Choose the maximizer, breaking ties toward the lower rent. Operating costs are paid
for every unit, occupied or vacant, so this constant does not affect the price argmax.
The acceptance curve is a pricing belief, not the actual tenant-matching probability.
It is not estimated or updated from failed listings in this version.

The pricing optimizer sets the initial quote for each new vacancy. After a full
unlet listing month, the next quote is the previous asking rent times
`1 - pricing.vacancy_discount_rate`, subject to the legal ceiling. The default
monthly reduction in the active city presets is 0.02. Further unlet months compound this reduction; market
estimate updates and annual reviews do not restart the listing. Occupancy ends
the listing spell, so a later vacancy starts a fresh quote. Reserved destinations
retain their agreed quote. The discount changes the listing, not a current lease.

Feedback from capped new leases can lower the market estimate. The mix of housing
leased also affects plotted averages. Neither series should be interpreted as a pure
constant-quality policy effect without further analysis.

## Quality, maintenance and withdrawal

The city generator draws starting quality uniformly from 3 to 7 by default,
with configurable `--min-quality` and `--max-quality`. The banded maintenance
rule uses the resulting quality and the base operating cost.
Existing CSVs retain their supplied starting qualities. Generated cities
start vacant; affordable assignments emerge from matching without changing incomes
or rents to force occupancy.

For a unit with base input $200, the default middle-band fixed upkeep is $450 per month. The standard `banded` rule uses the following premium:

    q ≤ 3      premium = 0.10 + (101/360) (3-q)²
    3 < q ≤ 7  premium = 0
    q > 7      premium = (5/81) (q-7)²
    fixed upkeep = base input × maintenance_middle_factor × (1 + maintenance_quality_sensitivity × premium)

The default middle factor is 2.25 and sensitivity is 1. Thresholds, entry premium and curvatures are configurable. The 10% step applies at exactly quality 3. Upkeep is $1,000 at quality 1, $495 at 3, $450 at 5 and 7, and $700 at 10. A repair from 2 to 4 cuts fixed monthly costs by $171.25 even with no rent increase. An upgrade from 7 to 9 adds $111.11. For custom inputs without a base cost, the supplied upkeep anchors the curve at that unit’s starting quality.

Opening asks are twice the fixed component, subject to the
initialization policy's legal ceiling. After initial leases are signed and
before monthly settlement starts, each unit is assessed a surcharge of
`maintenance_rent_share × mean comparable active contract rent`. A comparable
is any active lease in that neighborhood whose unit's current quality is within
one point, inclusive. The sample includes both regulated and unregulated
contracts of any age and includes the unit's own lease if occupied.

`maintenance_rent_review_years` defaults to one and must specify a positive
whole number of months. Each review uses a common snapshot taken after wear and
renovation completions, before that month's lease decisions. When there are no
comparables, carry the previous surcharge forward (zero if never assessed).
Between reviews, quality changes and optional inflation change only the base
component. The total applies to pricing floors, withdrawal and reentry tests,
and renovation forecasts. Project appraisal updates the expected surcharge at its scheduled review.
Withdrawn units have no upkeep charge. The landlord pays operating costs during fixed-price construction.
`apartments.csv` records the surcharge and total potential cost separately.

Vacant unregulated units post at or above the configured ordinary floor of 120% of current operating cost. The incumbent rent and policy rules govern renewals.

## Reserve supply

The standard city starts with 900 rentals and 900 dormant reserve rights, distributed equally across neighborhoods. Each owner holds ten original units and ten randomly allocated rights. A reserve enters the suburban occupancy denominator permanently on first admission, including admission for construction.

Original stock draws a reservation-profit share uniformly between 0.10 and 0.40. Reserve stock draws between 0.50 and 2.00 and starts at quality 1. Each share is drawn once by seed and unit ID. Its dollar value each month equals that share times the unit’s current fixed upkeep. The separate local-rent assessment is an operating expense. With the standard $200 base, the initial reserve therefore requires $500–$2,000 in monthly profit.

Owners use their usual price-dependent vacancy and rent forecast when comparing immediate listing with keeping a unit off market. The hurdle is discounted over the expected months of rental operation, including vacancies while offered. A vacant listing with forecast operating profit below the hurdle withdraws even when its profit is positive. This applies to every policy and both stock origins. Unregulated listings also retain the 24-month deadline. Firm reservations and existing leases are honored. A withdrawn unit or dormant reserve can enter as-is or via a cash-funded profitable renovation. An unactivated or withdrawn unit incurs no upkeep until it enters or construction begins. The reservation profit is a decision threshold. It is recorded separately from cash expenses.

After withdrawal in month $w$, the unit can next qualify for direct re-entry or start a renovation in month $w+C$. Each withdrawal draws $C$ uniformly from the integers 6 through 18. Set the inclusive bounds with `pricing.withdrawal_cooldown_months = [6, 18]`, or supply one integer for a fixed delay. The model saves the eligibility month and uses the run seed, apartment ID and withdrawal month to reproduce the draw across policies. The usual profitability and funding checks apply once the delay expires. The clock applies to original rentals and previously admitted reserves. A never-admitted reserve remains eligible for its first investment decision. An opening snapshot with an undated withdrawal counts from month zero.

## Regulation and renewals

- Free market: unrestricted proposed rent at each annual review; rent is fixed between
  reviews by the baseline annual contract convention.
- Stabilized: eligible units have a 12-month review schedule and a maximum increase
  of `annual_cap`. Turnover does not reset the rent ceiling/history; a new lease begins a new
  12-month review schedule.
- Buyout/reset: eligible occupied units have the same cap. New leases may reset to an
  unrestricted quote; their next review is 12 months after entry. Only this policy
  enables buyouts on eligible units.
- Ineligible units follow free-market rules under all scenarios.
- At notice the incumbent values all visible listings, the renewal and the suburbs over the same prospective term. Under `notice_search_rule = "rent_margin_recall"`, the tenant reserves a city favorite at the posted price if it would still beat the next-best alternative at a hypothetical extra `notice_rent_margin` ($50/month by default). A tenant with only one feasible option can reserve it at the posted price. Otherwise the tenant waits. At expiry the usual information-limited fresh draw is augmented by still-available listings from the same listing spell, once each at their current asks. This combined set also applies to buyout bargaining. Final choices use actual prices. The `notice_search_decided` event records the margin test, and `tenant_choice.added_from_recall` identifies remembered listings added to a fresh draw. The historical `best_visible` rule uses two independent searches and accepts a preferred city option immediately.
- An initial one-month lease receives notice after month-zero matching. The vacancy floor applies once a unit is empty.
- An owner choosing an eligible occupied-unit renovation issues a funded nonrenewal notice at the same deadline. The tenant gets the same two search opportunities. The vacant-only protection keeps occupied units eligible for renewal.

If a reserved destination's review date is its arrival date, honor the reserved rent
and advance that review date; do not raise the rent immediately on arrival.

## Buyouts

The default offers buyouts at expiry. With the ordinary-choice no-deal rule, the tenant may already prefer to leave for no payment. If a payment is needed, the owner offers its funded maximum, the household searches its visible destinations at that maximum, and bargaining splits the interval between its minimum acceptable transfer and the maximum. A completed deal pays the agreed transfer plus the turnover cost from current landlord cash. The replacement tenant can lease the source unit starting the following month. [Landlord bid and lease timing](landlord-profit.md) · [Household negotiation](economic-review-implementation.md#buyout-bargaining)

## Monthly event order

1. Freeze owners' local information. Apply stream expirations, maintenance and income updates, demographic exits, wear, completed projects, periodic assessments and arrivals.
2. Execute reserved moves. Withdraw eligible vacancies. Start previously announced construction, then evaluate vacant projects and next month's occupied projects. Set aside the construction cost for each new notice.
3. Evaluate withdrawn units and reserve rights, then post available listings. Send renewal notices for next month, retrieve the outstanding quotes for expiring tenants, and update the suburban alternative.
4. Issue funded buyout offers. Shuffle the shared search pool. Each tenant compares its own alternatives at its turn.
5. Archive departures and rejections, then settle actual rents and operating costs.
6. Check invariants and write event, agent, and aggregate observations.

Apartments released by ordinary moves become available next month; a tenant moves at
most once per month. Vacancies reserved for a future move remain vacant in occupancy
statistics and appear in the separate `reserved_vacancy_count`.

## Metrics and welfare

Rental apartment_count and vacancy_count include withdrawn units. The full
physical_apartment_count also includes never-admitted reserve units. Active supply
is active_apartment_count = apartment_count - withdrawn_count - renovating_count. Market vacancies
are active_apartment_count - occupied_count; market_vacancy_rate divides that count
by active supply, or is missing if active supply is zero. Reservations remain active
vacancies until occupied. No rent mean includes an unoccupied or withdrawn unit.

`market_rent` is the simple mean of executed new-lease rents that month. Occupied rent
means use current end-of-month leases; the denominator is occupied units in the given
status. Initial leases are stocks at month zero and never enter the new-lease series.
`new_lease_stabilized_rent` and `new_lease_unregulated_rent` are also saved separately.

`operating_profit` = rent receipts minus charged maintenance on active units.
Apartment operating_cost is the potential cost; maintenance_paid is zero while
withdrawn. potential_maintenance_cost logs the all-stock notional total separately.
Population logs have no outside_count: migrated_out_count is cumulative archived
exit records, not an outside population. Re-entry events and reentries are logged.

`operating_profit` = rent receipts minus charged operating costs. `profit_after_buyouts`
also subtracts payments and turnover costs at execution. Landlord available-cash
changes additionally reflect escrow deposits/refunds; these are not expenses.

Tenant logs contain realized consumption, utility, post-spending continuation value,
and its change from the household's initial value (arrival baseline for entrants).
That change is descriptive and mixes base income, buyout income, location, and policy changes.
The monetary housing measure in the active model values each resident's apartment
relative to the suburban alternative. At completion, a buyout enters tenant
consumer surplus as a positive lump sum and owner producer surplus as an equal
debit. Housing willingness to pay uses the resident's actual income, including
active annuity installments. Each completed transfer is credited once, even for
a tenant who leaves the city that month. Under
`economy.buyout_surplus_accounting = "lump_sum_at_completion"` the tenant and
monthly ledgers expose both components. Replaying older saved settings uses
`"housing_only"` for the former consumer account. [Surplus equations and reports](policy-sweep.md#surplus-accounting)

## Theoretical references

The historical log consumption/quality rule has a Cobb–Douglas interpretation. The current signed quality curve, banded upkeep and their coefficients are modeling assumptions for calibration.

- Mc Breen, Goffette-Nagot and Jensen (2009), *An Agent-Based Simulation of Rental
  Housing Markets*, GATE Working Paper 09-08: https://doi.org/10.2139/ssrn.1405296
- Bradburd et al. (2006), *The Impact of Rent Controls in Non-Walrasian Markets:
  An Agent-Based Modeling Approach*: https://doi.org/10.1111/j.1467-9787.2006.00481.x
- Favilukis, Mabille and Van Nieuwerburgh (2023), *Affordable Housing and City Welfare*:
  https://doi.org/10.1093/restud/rdac024 (a heterogeneous-agent equilibrium model,
  not the transaction-based implementation used here).

This package is an original prototype inspired by the discussed mechanisms, not a
replication of any of these papers.

## Renovation, unit states and quality degradation

An apartment has one of four states, `reserve`, `on_market`, `withdrawn`, or
`renovating`. An occupied apartment counts as on market. Withdrawn and
renovating rentals cannot accept leases or reservations. They remain in the
occupancy denominator used in suburban pricing. Construction incurs operating costs. Dormant and withdrawn units have zero cash upkeep.

An owner can start an eligible vacant-unit project immediately. For an occupied
unit, the owner decides one month before lease expiry. A funded renovation
notice gives the incumbent the construction start date and a chance to reserve a
replacement home. The landlord sets the project cost aside on that date. The old
lease runs through the notice month. At expiry, reserved moves execute first,
construction starts, and the project expense is recorded once. Any resident
still in the unit searches again that month. The `vacant_only` protection permits
projects only after a unit is vacant. Stabilization rules still govern the rent
after construction.

Minor and intermediate projects add one and two quality points for $15,000 and $40,000. They take one and three months respectively and share a 120-month cooldown. A full renovation sets the completed apartment to a chosen higher integer quality from 4 through 10. It takes eight months for every target and has independent eligibility, including for a quality-1 reserve. A project starting in month $m$ returns to the market in $m+1$, $m+3$ or $m+8$, respectively. Full renovation leaves the ordinary-project clock intact.

For a full target `q = 4 + n`, the fixed upfront cost is

    K(q) = 100,000 + 10,000 n + 5,000 n(n+1)/2

Targets 4 through 10 therefore cost $100,000, $115,000, $135,000, $160,000, $190,000, $225,000 and $265,000. Costs are specified in model dollars. The landlord must have the cash at commitment. An occupied unit still requires a lawful lease ending and, under the standard rule, a funded advance notice.

The ordinary-project horizon is 120 months from the decision and the full-project horizon is 240. Both include construction, vacancy after handover, quality-specific operating costs, periodic rent assessments, legal rent caps and discounted receipts. Continuing the tenancy, listing as-is or leaving the unit dormant provides the applicable baseline. A positive project NPV must also cover the unit’s reservation-profit stream after paying the upfront bill and upkeep. Landlords rank affordable improvements by incremental NPV divided by the discounted annuity factor for that project’s horizon. The highest monthly-equivalent gain is funded first and available cash is rechecked for each subsequent commitment.

Each unit draws its first ordinary-project eligibility month uniformly from 1–120 by default. The seed and unit ID reproduce the draw.

Initial wear age is an independent uniform integer draw over
`[0, degradation_interval_months - 1]`. This is the age within a wear cycle,
not a building's calendar age. The first wear date is the interval minus the
initial age. Subsequent losses occur at that same interval, including for
withdrawn and renovating units, down to the configured quality floor.
Renovation does not reset the wear clock. The seed and apartment ID determine
the draw independently of the renovation timer. Setting
`randomize_initial_degradation_timing = false` restores the common month-zero
origin. Replays keep their saved phases, including the common origin in older
archives. Both degradation and renovation preserve the unit's
inflation-adjusted base maintenance under the configured quality factor. A construction project
straddling a degradation date applies its incremental gain to the degraded quality, or delivers the absolute target of a full project.

`apartments.csv` records state, construction completion, upgrade amount, last
renovation and degradation dates, initial wear age and next wear month,
initial and next renovation-eligibility months,
quality, latent cost and actual maintenance paid.
`monthly.csv` records each state count, average quality, project counts, renovation
costs and profit_after_investment. `landlords.csv` records owner-level renovation
spending. Cash conservation includes renovation costs in addition to maintenance,
buyout and turnover flows. Every run creates `plots/renovations.png` and `.pdf`
showing quality, all three unit states and renovation spending. State snapshots
preserve timing and cooldowns for replay; old saved configurations disable these
new mechanisms unless explicitly overridden.

Current generated cities start with Uniform(3, 7) quality, with expected mean 5.
The full quality scale remains 1–10. In the earlier conversion from 0.5–5 to
1–10, qualities doubled while
maintenance-per-point and reference rent-per-point halve (175 maintenance;
500 peripheral and 1,100 central reference rent). That earlier linear-cost conversion preserved initial monetary costs and rents.
The v0.24 affine maintenance rule supersedes its cost equivalence; quality remains
on the same 1–10 scale. Renovation gains remain +1/+2/+3;
decennial degradation remains -1 point. The main city dataset is regenerated in
`data/city_1000_units_900_households_grid9_quality10`; previous inputs and saved
runs remain available. Old saved configurations retain their recorded floor and
an unlimited ceiling when no maximum_quality was recorded.

## Workplaces and commuting

With `commuting_enabled = true`, initial tenants and landlords receive fixed city
workplaces. The nearest grid cell to the center is the core (N5 in the 3x3 city);
`core_neighborhood_id` can override this. Initially `core_workplace_share = 0.75`
works in the core, rounded to the nearest person in each population. Remaining
jobs are balanced uniformly across peripheral neighborhoods. Existing explicit
`work_neighborhood_id` input CSV values are preserved. Scheduled prospects receive
workplaces during initialization; new immigration candidates receive fresh fixed
workplace draws with the same 75% core probability and uniform peripheral choices.
Exiting tenants retain their workplace in their frozen terminal record.

All travel times are sampled once from a dedicated seeded network draw, symmetric
between origin and destination, and saved for replay:

- Same neighborhood: 10 minutes.
- Each peripheral neighborhood to core: Uniform(20,40) minutes.
- Peripheral cells sharing an edge: Uniform(25,35) minutes.
- Other peripheral pairs: origin-to-core plus core-to-destination time.
- Suburbs to peripheral workplaces: 60 minutes; suburbs to core: 90 minutes.

Adjacency defaults to sharing an edge only. `commute_diagonal_adjacency = true`
optionally enables corner adjacency. Direct pair times follow these rules without
shortest-path optimization. All time bounds, workplace share, utility penalty strength, income sensitivity
and adjacency setting are configurable. For custom smaller
cities, use their available peripheral cells; a one-neighborhood city has all jobs
in that cell. Legacy geometry-free inputs choose the highest base-desirability /
reference-rent neighborhood as core and route other pairs through it.

Commuting reduces utility directly and never enters the budget calculation:

    consumption = actual_income - actual_rent - fixed_expenses
    x = commute_utility_strength * (minutes / 60)
    ratio = personal_total_income / Y_ref(t)
    penalty = (1 - alpha) * (x / (1 + x))
              * log(1 + commute_income_sensitivity * ratio)
    utility = housing_utility(consumption, quality, neighborhood) - penalty

`commute_utility_strength` defaults to 1.5 and `commute_income_sensitivity` to 1.0.
Set either to zero to disable the penalty. Longer commutes reduce utility;
otherwise-identical higher-income households have a greater disutility relative
to the inflation-adjusted opening city mean. The time response saturates
smoothly to keep the income effect controlled and avoid a large time coefficient
making extra income systematically harmful in ordinary city valuations. At mean
income and alpha 0.4, a 60-minute commute subtracts about 0.250 utility units;
a 90-minute commute subtracts about 0.288. All commute durations remain finite
utility penalties, even when undesirable; negative utility is a valid score.

Monthly total income includes active and hypothetical buyout installments.
Forecasts recompute the penalty as installments expire. With no positive resident income
reference, the ratio defaults to one for a positive-income person (neutral
relative-income effect), rather than falling back to initial city income.

Affordability, distress searches, executed leases and actual consumption use
income after actual rent and fixed nonhousing expenses. Commuting contributes a
separate utility penalty.

`commute_times.csv` saves the full home/work matrix. Tenant records save workplace,
commute minutes and commute_utility_penalty in utility units; utility_consumption
now equals actual consumption. Landlord records save workplace. Monthly logs
include resident mean commute minutes and mean_commute_utility_penalty. State
snapshots preserve workplaces and network draws. Old saved configurations disable
commuting unless explicitly enabled.

### Utility form versus calibration

Logarithmic consumption and Cobb–Douglas housing preferences are established
modeling choices. Sinha and Cropper's household location model derives indirect
utility from Cobb–Douglas consumption/housing preferences:
https://www.rff.org/documents/1625/RFF-DP-13-01.pdf . Bayer, Ferreira and McMillan
estimate heterogeneous housing/neighborhood preferences and willingness to pay:
https://matthewturner.org/ec1410/readings/Bayer_Ferreira_Mcmillan_JPE_2007.pdf .
These support the model family and empirical calibration approach, not this
project's particular coefficients, income interactions or custom commute penalty.

At fixed income and housing attributes, the marginal utility of rent is
`-beta_c*(1-alpha)/(income-rent-fixed_expenses)`. Log consumption penalizes rent
more strongly when disposable income is small. At income $6,000, fixed expenses
of $300 and alpha .35, a rent drop from $3,000 to zero raises utility by
`2*.65*log(5700/2700)`, about 0.97 at the current default beta_c=2.
An intrinsic affinity of magnitude 1 therefore remains significant; that spread was chosen
to permit large location premia. Relative willingness-to-pay and migration-share
targets should guide calibration, rather than equalizing absolute term levels.

The static initial-population check found that 618 of 900 households prefer
free suburbs, and 571 prefer suburbs at the inferred maintenance floor. This
does not imply corresponding realized migration: initial clearing, lease timing,
subsequent housing changes and selection into the remaining resident population
matter. The frozen average-income proxy for suburbs is a separate assumption
from using actual household income in the city and can distort comparisons.
The new floor addresses the price minimum; it does not resolve this income
proxy or estimate preferences from data. Utility coefficients were left unchanged.

### Spending sensitivity

`spending_utility_multiplier` defaults to 2.0. The consumption contribution is
beta_c * (1-alpha_i) * log(actual_income - actual_rent - fixed_expenses), with beta_c equal to this
parameter, in both log_housing and income_sensitive utility. Relative to beta_c=1,
the rent-saving incentive doubles while quality, neighborhood, commuting and
city/suburbs affinity contributions retain their coefficients. Affordability,
actual consumption and rent payments are unchanged. The multiplier applies to
city and suburbs valuations, including forecasts with buyout installments.
Old saved configurations missing the field replay with beta_c=1.

### Nonlinear suburbs/city rent ratio

In standard runs, city occupancy o is occupied units divided by all admitted
rentals, including withdrawn and renovating units. With `suburbs_rent_index = "active_market_rents"`, M is the median monthly contract rent across all currently occupied units whose last signing or renewal was market-priced. Each lease contributes once, at its actual rent and regardless of its age or quality. Vacancy-reset signings and freely priced first reserve leases qualify. A capped renewal ends eligibility even when the rent stays the same. The model measures both inputs after
pending moves, renovation starts, re-entry and expiry offers, before the shared
search pool. Each household sees the same quote for that search.

    ratio(o) = 0.5 + 4.5 / (1 + 8 * ((o/(1-o))/(0.7/0.3))^k)
    k = log(21.5/8) / log(57/7)
    suburbs_rent = M * ratio(o)

| City occupancy | Suburban rent ÷ city rent reference |
| --- | --- |
| 0% | 5.0 |
| 70% | 1.0 |
| 95% | 0.7 |
| 100% | 0.5 |

The curve declines monotonically and uses the finite limits at 0% and 100%.
Its bounds and interior anchors are configurable. Constant occupancy and a
constant reference imply a constant quote. Standard configs set
`suburbs_maintenance_floor_enabled = false` so the effective ratio follows
the curve throughout.

If no active lease qualifies, the model carries forward the last observed median. Before the first observation it uses the opening rent reference. The monthly source flag identifies which value was used. The earlier trailing, quality-adjusted index remains available as `market_signings`.

The monthly log records the pricing-time reference, its source, occupancy,
and the ratio. Closing `median_rent_unregulated` can differ from the median used
for that month's decisions. The suburban rent chart reads the configured ratio
anchors and labels the actual occupancy denominator. Archived configurations
can retain their historical pricing settings.

### Current initial-city configuration and price discovery

The standard CLI uses `configs/city_900_units_540_households_360_months.toml`.
It starts with 900 rentals, 900 reserve units, 540 households, 90 landlords,
360 months, and zero opening landlord cash. Each neighborhood has 100 opening
rentals, 100 reserve units and base
desirability 5. Resident incomes modify desirability at opening. With 540
initial households, 10% annual potential immigration generates 54 candidates per year.
Older 900-household inputs and configurations are retained as previous scenarios.

`run.units_per_landlord` assigns portfolios at initialization. A seeded random
ordering of apartments is divided into groups of ten in the baseline. For a city
with a remainder, one final landlord owns the leftover units. Existing landlord
IDs and starting cash are taken in ID order, with zero-cash owners added if
needed. Omit the setting to use the ownership in the input CSVs. Saved snapshots
retain the realized portfolios.

`run.initial_price_discovery = true` extends month-zero matching. Once every
initial household is housed, discount vacant listings and let every initial
resident compare staying with all vacant alternatives using their utility,
including commute, affordability and personal preferences. The outside option
remains disabled during this initial clearing under the existing initial-resident
constraint. Reassign only when utility improves; vacated homes become available
immediately for the next person. Repeat until vacancy quotes stop falling at
maintenance/legal floors and nobody wants to switch. There are no rent receipts,
maintenance charges, inflation steps, renovations or elapsed months during this
process. Original uniformly drawn 1–12 month lease terms are preserved through
reassignments; subsequent leases are 12 months.

Final month-zero leases populate the `initial_market_rents` contract history.
The active landlord estimator uses the last public opening ask for every unit
advertised in month zero, including units still vacant after matching. Final neighborhood
reference rents also update to the observed rent/quality medians; neighborhoods
with no occupied sample use their final vacant quotes. Standard new-lease flow
counts continue to start in month 1. Custom valuation rules are supported, with
an exact vectorized shortcut for the standard stationary city utility forecast.
`run.initial_price_discovery_max_rounds` defaults to 240 and fails explicitly if
convergence is not reached. Older configurations retain the original matching mode.

`economy.stabilized_cap_mode = "inflation"` links the continuing-tenancy annual
rent cap to global inflation (currently 3%). `fixed` preserves the configurable
`annual_cap` rule for previous experiments. In the buyout_reset scenario, a new
tenancy still permits a market reset; renovation alone does not override legal
caps. Aggregate stabilized average rents mix renewals, new leases, quality and
population composition, so their growth is not itself capped at 3%. Individual
occupied-unit review events log the old rent, new rent and legal ceiling.
Monthly data record the effective stabilized_annual_cap.

Competitive price discovery removes dependence on arbitrary high starting quotes;
it is not empirical calibration or a guarantee of unchanged rents/population
after month zero. Initial residents are still forced to begin in the city, while
normal city/suburbs utility comparisons resume in month 1.

### Apartment and neighborhood attachment

The standard city adds two terms to monthly utility. With age measured in years and tenure in months, the defaults are

    age_weight = 0.5 + 0.5 * clip((age - 18) / 62, 0, 1)
    home_bonus = 0.50 * age_weight * (1 - exp(-apartment_months / 60))
    neighborhood_bonus = 0.125 * age_weight * (1 - exp(-neighborhood_months / 60))

A renewal preserves both clocks. Moving within a neighborhood starts a new apartment clock and carries forward the neighborhood clock, including moves after displacement or a buyout. Moving across a neighborhood boundary resets both. Returning after living elsewhere starts a new spell. A suburban move also starts both clocks at zero in the forecast. Each candidate accrues its own future attachment over the decision horizon. Actual rent and spending determine affordability.

The maxima are `attachment_max_bonus` and `neighborhood_attachment_max_bonus`. Each component has its own `*_tenure_scale_months` and can be disabled with a zero maximum. Both use the configured attachment age anchors and young-age factor. Missing ages use the midpoint age weight.

### Estimated moving cost

The active baseline uses `tenant_moving_cost_income_share = 0.20` and
`tenant_moving_cost_months = 24`. An incumbent forecasts a moving expense of
20% of one month's base income, spread evenly over the first 24 months in the
destination. Only the forecast of the destination includes the expense.
The current home's renewal forecast, initial matching and candidate entry
carry no surcharge. Displaced residents retain their original home as the
reference when evaluating new places. Moving costs use the resident's own base
income for city and suburban moves.

During the amortization window, utility uses other spending after subtracting
the surcharge. If actual spending is positive but the imputed expense would
make it nonpositive, use a small positive fraction of the actual spending so
the forecast remains finite. Rent affordability, cash settlement and recorded
spending use actual rent and the fixed nonhousing expense. The same surcharge applies to the destination in
buyout bargaining, with existing or hypothetical buyout installments left out
of the moving-cost base. After the first 24 forecast months the surcharge ends,
including in the 240-month buyout forecast. Setting the income share to zero
disables it; saved configurations without the field retain the earlier rules.

`initialize_missing_tenant_ages = true` fills absent ages from the existing
synthetic adult demographic age sampler on an independent seeded stream. It
also fills missing group labels in Census mode, preserving input incomes and
preferences. Explicit ages and groups are
preserved. Immigration templates carry initial adult ages; newcomers measure
age from arrival. Old saved configurations disable new age filling and attachment
unless enabled explicitly. Tenants' terminal archived records remain frozen.

Tenant histories record `tenure_months`, `neighborhood_tenure_months`, `attachment_utility_bonus` (apartment) and `neighborhood_attachment_utility_bonus`. Monthly histories record the two mean bonuses. Month-zero matching occupies no calendar time.


### Shared inflation, affine maintenance and coethnic utility (v0.24)

The main run uses `data/city_1000_units_600_households_census_affine`. It retains
600 initial households, 1,000 units/landlords, 360 months and 10% annual potential
immigration. Initial input preferences and apartment qualities use the existing
seed; demographic draws use a separate stream.

Global `inflation_rate` indexes maintenance, active base incomes, arriving candidate
income levels and suburban benchmark income monthly. At 3%, all four price levels
rise by exactly 1.03 over twelve months. Archived departures and nominal buyout
annuity contracts stay frozen. The main run's former isolated 4% income shocks
at months 13 and 25 are removed. Uniform income growth leaves income ratios to
current city mean unchanged, apart from buyout streams and population changes.

Maintenance now uses `factor(q) = 0.75 + 0.5 * maintenance_quality_sensitivity * q`,
with sensitivity 1. Base cost 175 yields 218.75 at quality 1, 568.75 at quality 5,
and 1,006.25 at quality 10 before inflation. Quality changes multiply current
nominal maintenance by `factor(new_q)/factor(old_q)` in both realized accounting
and renovation forecasts. Withdrawn/renovating units pay no maintenance, but their
latent cost continues to inflate. This historical version exempted stabilized units. The current rule is documented in [Landlord valuation](landlord-profit.md).
New generated inputs record the base; custom inputs without it retain their
specified initial cost. Legacy saved configurations use `input_linear` scaling,
bootstrap immigration, and disabled income indexing/social preferences unless
those fields were explicitly saved.

Monthly utility includes `coethnic_preference * (target - abs(coethnic_neighbor_share - target))`. The default target is two-thirds.
The coefficient mean is 0.3, with the existing 0.1 preference-noise setting.
Shares use resident households in the destination neighborhood, exclude the
evaluating household, and use the configured population prior for empty cells
and the suburbs. The same term enters staying, move and buyout forecasts and
realized utility. It does not enter the budget. Full demographic definitions,
Census sources, age probabilities and income interpretation are in
[demographics.md](demographics.md).

Every run now includes `plots/market_activity.png` and `.pdf`, separating new
lease counts, nominal income/rent/maintenance and unit states. `market_rent` is
missing when there are no new leases; a missing transaction observation is not
a zero rent. Other saved tables include composition, coethnic bonuses, the income
price index, indexed suburban benchmark income and below-maintenance occupied
lease counts. CSVs and graphs preserve missing observations.


Validation run: `save/20261116T165953_650858Z_buyout_reset_seed123` completed
360 months in 106.06 seconds including initialization, saving and plots. All
173 regression tests passed. The run executed 3,205 new leases, with at least one
in every month; final state was 964 occupied, 17 vacant on market, 19 renovating
and zero withdrawn units. Initial group counts were A=141, B=155, C=150, D=154,
with exact configured initial income means. There were 1,800 potential immigrants.
The first renovation began in month 17 with sufficient saved cash.

The saved-data audit found no unregulated new-lease maintenance-floor violations;
affine maintenance and original base-income inflation agree with the formulas to
relative error below 4e-14. The utility audit reconstructs all 273,346 resident-month
utilities to error below 9e-15, including social preferences. Its snapshot rankings
are diagnostic counterfactuals rather than observed choice replays.

Compared with the prior run's 182 months without new transactions, the freeze is
absent in this run. Several mechanisms changed together, so this comparison does
not isolate causality. Early outmigration, subsequent recovery, strong demographic
clustering and rising late rents remain model outcomes requiring calibration.
The verification JSON and utility audit are saved under the run's `analysis/`.


### Constant-dollar policy comparison (v0.25, current baseline)

The main configuration now sets inflation_rate=0, income_inflation_enabled=false,
annual_cap=0 and stabilized_cap_mode="fixed", with no scheduled income_changes.
There is no exogenous price-level or base-income growth in these runs. Maintenance
can still change with actual quality changes; rents can change through market
pricing, stabilized turnover rules and changes in who occupies a unit. Aggregate
income can change through entry/exit and fixed nominal buyout annuities, even
though an individual household's base income is constant. The 7% real discount
rate remains in utility and renovation valuations.

The comparison retains 1,000 units, 600 initial households, 1,000 initially cashless
landlords, 360 months, seed 123 and 10% annual potential immigration. The input
stock has 680 stabilization-eligible units; free_market ignores every eligibility
flag. buyout_reset permits negotiated buyouts and new-lease rent resets, whereas
stabilized disallows buyouts and retains the zero cap across turnover.

`scripts/run_experiments.py --shared-initialization` clears month zero once under
the configured baseline scenario, then copies its complete city into every policy.
Treatments apply from month 1. The same renters, incomes, preferences, rents,
placements, opening cash, random seeds and potential immigration draws therefore
start every arm. Month-zero historical events retain their common initialization
policy. Search paths can diverge later as policy decisions change RNG consumption;
this is a matched experiment rather than a fully coupled random-choice replay.

The runner saves per-policy data/graphs plus summary.csv, experiment timing and
rent/activity comparisons. Tests verify identical initial snapshots and arrival
profiles, zero price-level and base-income drift, the zero stabilized cap, and
absence of stabilized leases under free_market.


Constant-dollar comparison validation: `save/comparison_20261116T175958_886284Z`
completed all three 360-month scenarios in 264.17 seconds including the common
initialization and plots. Final household counts / mean occupied monthly rent /
withdrawn units were buyout_reset: 956 / 1,661.12 / 8; stabilized: 959 / 882.04 / 32;
free_market: 905 / 2,257.42 / 0. Final average qualities were 4.366, 3.858 and 5.374,
respectively. Buyout_reset completed 200 buyouts; the other scenarios completed none.

All 175 tests passed. The full-data audit verified identical initial-state hashes
and identical 1,800 potential-arrival profiles across all scenarios, constant
individual base incomes and suburban benchmark income, no inflation/growth events,
zero stabilized review increases, affine maintenance with no price-level drift,
no below-cost unregulated new leases, and cash-funded renovations. The stabilized
scenarios had new leases every month; free_market had none in month 1 and trades
in every later month. There was no sustained transaction freeze. All scenarios
still had initial outmigration, reaching their population minima in month 13,
followed by recovery. These are single-seed outcomes with different resulting
quality and tenant compositions, rather than a calibrated policy ranking.

See the experiment's `summary.csv`, `plots/rents_comparison.png`,
`plots/activity_comparison.png` and `analysis/constant_dollar_checks.json`.


### Maintenance-based initial quotes (v0.26)

The v0.26 base maintenance parameter was 100, with the existing affine quality
factor. Every opening month-zero asking rent was 10 times the unit's maintenance,
subject to legal caps for the selected initialization policy. The generated input
legal anchor uses the same ten-times rule. Initial quotes range from 1,250 to
5,750 across the 1–10 quality range. Population counts, demographic draws and
other constant-dollar settings retain their preceding values.

Initial matching may discount remaining vacant units by 5% per round to house all
600 households without advancing time. The standard initial_price_discovery setting
is now false: after the population is housed, remaining listings do not undergo
additional rounds designed to reduce every vacancy to its maintenance floor.
Actual initial matched leases seed market estimates and renovation comparables
when using maintenance-multiple initialization, even without the extra discovery
phase. Configurations that omit initial_rent_maintenance_multiplier retain their
previous pricing-rule initialization and replay behavior.


Maintenance-100 / rent-10x validation: the three-policy experiment is saved at
`save/comparison_20261116T192620_350792Z`. All 179 tests passed. Initial matching
housed 600 households in 24 rounds, with mean occupied rent 2,572.69, mean
maintenance 358.38 across all apartments, and no remaining vacancy at its cost
floor. The base is 100, not a flat per-unit cost. The complete comparison took
248.34 seconds. All scenarios had zero withdrawals in month 1 and at month 360.
buyout_reset: final residents 953, mean occupied rent 1833.26.
stabilized: final residents 982, mean occupied rent 773.59.
free_market: final residents 943, mean occupied rent 2244.28.
Opening offers were exactly ten times maintenance; accepted rents could be
lower after affordability discounts. Rents still fall during the early simulated
months as vacancies discount. Saved initial snapshots match across policies, and
all costs retain the affine quality formula without inflation. Full data, graphs
and initialization_checks.json are in the experiment folder.


### Utility-consistent initial city (v0.27)

The saved default initial_population_mode is now city_choice. The initial count
sets a target of 600 resident households, not an unconditional forced assignment
of exactly the 600 source-template rows. Potential initial residents use the same
unconditional group/age/income/taste distribution as later entrants. The initializer
accepts a city match only if it is feasible and better than the suburban option.
Opening asking rents remain 10 times quality-scaled maintenance during this process.
There are no month-zero rent discounts in city_choice mode; candidate selection
replaces the earlier need to force every poor candidate into an affordable home.

After each candidate batch, tentative residents reconsider available city options
at current quotes. These moves preserve their initial lease terms. The model then
updates neighborhood composition, current-city income references and suburban
pricing, removes candidates who now prefer suburbs, and draws replacements until
600 residents remain with no city or suburban improvement available. Rejections
are frozen entry_rejected records at month zero, not simulated suburban residents.
No rent, maintenance, buyout or migration flow is settled during this initialization.

The original templates still define the fixed immigration flow base and raw
preference distribution. Acceptance changes realized city demographics and
incomes. Population distributions specify candidates.

The fixed mode preserves the earlier forced assignment for explicit experiments
and legacy saved configurations. initial_matching_reconsideration controls whether
earlier matches can use quotes discovered later; it operates without lowering the
remaining vacancies to maintenance. comparison_shared_initialization is a saved
setting and defaults to true. Both run scripts import one DEFAULT_CONFIG_PATH.

Normal runs save initial_tenants.csv and initialization_diagnostics.json, including
starting city/suburban values, remaining city-choice gaps and population selection
mode. New plot footers identify source folders and package versions, and stable
latest_run.json/latest_comparison.json pointers identify completed outputs without
rewriting any historical data or PDFs. Changes are persistent code/configuration
changes unless explicitly requested as a one-off.


### v0.27.1 validation and remaining price calibration

The final default-command comparison is saved at
`save/comparison_20261116T201848_222137Z`. All 187 tests passed, including the
smaller legacy demo, source-copy checks, identical shared initialization and
future arrivals, selected residents, zero inflation, and exact replay.
The comparison took 281.73 seconds. Every run has model-source SHA256
`f55a2620d2472635a7ffdfbde8dd4664c83434c7d1ccdeaecb32b95a5c60d623`.
The complete source hash is authoritative in the experiment's verification.json
and each run's source_code_manifest.json.

All three begin with 600 willing city residents, average rent 2,822.59, no better
vacant city choices and no household preferring the then-current suburban option.
The initializer considered 1,330 candidates, rejecting 730; rejected records are
not an active suburban population. Every starting lease is ten times maintenance.
free_market: month-12 residents 591, mean rent 2983.45; month-360 residents 889, mean rent 1624.44.
stabilized: month-12 residents 597, mean rent 2878.40; month-360 residents 948, mean rent 1501.66.
buyout_reset: month-12 residents 594, mean rent 2936.14; month-360 residents 949, mean rent 1589.66.

The forced first-year exodus and unfinished city matching are corrected. The
longer downward rent transition remains: starting occupancy is 60%, vacancies
mark down by 5% each month, and ten times maintenance is an opening-price rule,
not an estimated equilibrium price. These facts can drive later price declines
even when every starting resident prefers the city. Resident selection does not
silently disable vacancy discounts or calibrate an equilibrium starting price.
The full 360-month graphs preserve this transition; they are not cropped to hide it.

Every run now archives source_code/ and source_code_manifest.json in addition
to the resolved configuration, inputs, exact initial state and initialization
CSV/diagnostics. Plot footers identify the immutable source run and model version.
The current completed comparison is discoverable through save/latest_comparison.json.


### Cost-covering quotes with market-supported withdrawals (v0.28)

Monthly vacancy markdowns now use 2%, with first quotes unchanged and reductions
compounded by elapsed vacant months. When a proposed quote falls below maintenance,
a supported unit posts the cost floor instead. Withdrawal requires both a below-cost
proposal and a below-cost neighborhood/quality-specific market estimate. A current
contract covering maintenance is retained as a viable renewal offer even if local
comparables are weaker; the tenant can accept or choose another home. Version 0.28 protected unexpired tenancies and binding reservations and exempted stabilized units from withdrawal. A vacant unit with a below-cost proposal and genuinely below-cost
market estimate can still withdraw, ceases paying maintenance, and can re-enter when
its market estimate rises above cost.

The quote check is shared by review, vacancy and forward renewal stages, and the
transaction boundary enforces the same evidence. Withdrawal events contain the
market estimate and margin as well as the hypothetical proposal and previous rents.
The new pricing.withdrawal_rule default is market_support; legacy_quote exists only
for explicit legacy experiments and loading earlier saved assumptions. The public
comparison plots now assign distinct colors to every scenario/unit-type curve.


### Independent market-support check (v0.28.1)

With withdrawal_use_current_unregulated_leases=true, compare recent-transaction
estimates with the median rent/quality of current unregulated contracts in the same
neighborhood, requiring the configured minimum_observations. Use the higher
unit-specific estimate for withdrawal and re-entry decisions. This is a conservative
profitability check, not a replacement of the quote-pricing rule. Current stabilized
contracts do not count as competitive evidence. Withdrawal requires both market
support and the proposed quote to be below maintenance, and no current cost-covering
tenancy. Transactions enforce these conditions independently of the caller.
Both pricing_market_estimate and market_estimate are recorded in withdrawal events.
The current vacancy markdown remains 2% monthly with a maintenance floor on viable
listings, and comparison unit-type curves have five distinct colors.


v0.28.1 validation: normal `python scripts/run_experiments.py` saved the comparison
at `save/comparison_20261116T211957_741331Z`, completing three 360-month runs in
288.22 seconds. All 196 tests passed. Every scenario uses the saved 2% monthly
vacancy markdown and market_support rule with current competitive-contract checks.
free_market: 0 withdrawal events, 0 distinct units, peak 0 withdrawn units, final 0.
stabilized: 6 withdrawal events, 5 distinct units, peak 3 withdrawn units, final 0.
buyout_reset: 0 withdrawal events, 0 distinct units, peak 0 withdrawn units, final 0.

The data audit found zero withdrawals with supporting market estimates at or above
maintenance and zero withdrawals of cost-covering current tenancies. The six
remaining strict-stabilization events involve vacant units with support estimates
286.54–325.32 and quality-scaled maintenance 291.04–326.13. These are marginal
model-estimate cases, not withdrawals at thousand-dollar market estimates. They
are recorded with full decision evidence in analysis/withdrawal_audit.csv; the
verification JSON also checks costs, zero inflation, lease floors, funding and
identical model/initial state hashes across scenarios. The comparison breakdown
renders five distinct scenario/unit-type colors. Historical outputs are preserved.
