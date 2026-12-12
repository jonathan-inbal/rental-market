# Model specification and implemented conventions

The [mathematical appendix (LaTeX)](mathematical_specification.tex) gives the equations, distributions, parameter values, decision order and welfare definitions for the standard five-policy comparison.

The [annotated diagrams](diagrams/rental-market-model.pdf) trace the active city configuration and the standard five-policy comparison. Individual figures cover the [monthly schedule](diagrams/monthly-clock.png), [landlord decisions](diagrams/landlord-decisions.png), [household choices](diagrams/household-choices.png), and [policy and welfare accounts](diagrams/policy-and-welfare.png). The [figure source](../scripts/draw_model_diagrams.py) regenerates all formats.

[Landlord valuation, forecast validation and opening-city audit](landlord-profit.md) · [Version 0.43 economic review](economic-review-implementation.md)

## Scope

The physical stock is fixed. The rental stock can expand when reserve units enter and available supply can contract through withdrawal or renovation. Each occupied apartment houses one household. Month zero records matching and opening balances. Months 1 through T include settlement. Rent, income and upkeep are monthly amounts in constant model dollars in the standard presets.

Landlords choose feasible offers using local evidence and discounted cash flows. Both standard entry points learn vacancy risk from the current run. The 36-month pricing and longer investment forecasts allow turnover at each annual expiry. Successor rents, lease-up chances and upkeep reflect the decision-date market and the unit’s scheduled condition. [Forecast equations and accuracy](landlord-profit.md)

## Active information, lease expiry, and buyout rules

The active configurations use `tenant_information_rule = "uniform"` and
`landlord_information_rule = "uniform"`. Each role has separate minimum and
maximum settings, 0.25 and 0.75 by default. Each identity receives one stable
seeded draw, including initial prospects and later immigrant candidates.
The sampler registry is in `information.py`; the `legacy` switch disables
score assignment, and legacy tenant search uses `search_limit`.

Opening applicants draw exactly `min(run.initial_listing_limit, available vacancies)` listings uniformly without replacement. The standard limit is 40. Each applicant chooses among that sample and the suburbs. After opening matching, tenants draw their information-score fraction of available vacancies, rounded to the nearest unit with ties up. For example, a score of 0.75 exposes 150 of 200 vacancies. Notice-stage memory still applies at expiry. When the opening limit is omitted, matching uses the prior configuration’s discovery rule. The full-visibility opening diagnostic only evaluates foregone options after allocation and cannot change a lease.

The active `shared_profit` rule uses the 24 preceding months of signed neighborhood rents, including renewals, and visible vacancies and their latest public asks, refreshed before owners reprice. A score determines the fraction of distinct units observed. For an incumbent, take the lower of the replacement listing ask and the level monthly rent that would earn the same discounted profit as reletting. Apply a 5% discount, the current-rent floor and the legal renewal cap. On departure the owner prices the new listing using the evidence then available. The household receives the renewal offer one month before expiry, with the effective date recorded on the offer. Vacancy resets apply when the relevant policy permits a newly signed lease to reset.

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

The standard comparison designates 0%, 50% or 100% of units according to policy. [Preset comparison](../README.md#install-and-run)

## Opening vacancy quotes

For a new vacant listing, the owner samples distinct neighborhood listing spells from the past twelve completed months. Each contributes its lowest observed public ask. Sort these rents into ten equal-frequency price buckets. Quality 1 targets the cheapest bucket's mean, quality 10 the most expensive, and intermediate qualities use the corresponding mean with interpolation for a fractional score. The average age of current competing vacancies adjusts the opening target. Its ceiling is 120% of the unadjusted bucket mean, subject to legal caps. An infeasible offer stays unquoted. When no bucket evidence is visible, the owner searches over feasible rents using the existing 36-month discounted-profit forecast. The owner uses the same pricing rule when considering a replacement tenant or deciding whether a project would pay.

The owner holds the opening ask for six full search rounds, cuts it once by 10% for round seven, then cuts the prevailing rent once by 5% for round thirteen, subject to the price floor and ceilings. After 12 complete vacant months, the owner reviews the expected additional time to first rent payment each month. More than six additional months triggers withdrawal. Original and admitted reserve units follow this schedule in every policy. Month-zero quotes follow the separately configured fixed-maintenance multiple. Historical rent rules remain selectable through their saved configurations. [Equations, estimation sample and limitations](landlord-profit.md)

## State

The single-run city sets `run.initial_stabilized_share = 0.50`. The simulator
ranks unit IDs by a hash of the run seed and assigns the first whole-unit
count (nearest integer, halves round up). This replaces any eligibility flags
from the input CSV without regenerating rents, quality, agents, or RNG streams.
Coverage is assigned separately to opening stock and reserve stock. The free market treats every lease as unregulated. A shared comparison copies the same initialized city into each
scenario. The special value `"input"` retains supplied CSV flags. Loading a
saved city uses its saved flags, including older archives.

`City.leases`, keyed by apartment ID, is the authoritative occupancy/contract registry.
`Tenant.apartment_id` is an index verified against it every month. Apartments keep
their last rent when empty to enforce regulation across turnover. A landlord may own
several apartments. Active households are prospect or resident (displaced only transiently). Emigrants
are archived as migrated_out and rejected candidates as entry_rejected; no finite
outside population is modeled.

An advance move reservation blocks the destination until the move executes. The standard expiry buyout completes at agreement and debits owner cash. The legacy delayed buyout uses escrow. [Transaction implementation](../src/rental_abm/transactions.py)

## Initialization and initial lease terms

The active city presets use willing-resident selection. All units start vacant. In the standard opening city, each applicant samples up to 40 available listings. They compare an affordable city home with the suburbs at the prevailing opening quotes. The model recomputes neighborhood income, group composition, the income reference, and the suburban quote as households settle. It replaces households whose suburban option then dominates until it reaches the requested resident count and every selected household passes the final comparison. Opening discounts and forced initial placement belong to the optional fixed-population clearing mode.

Each matched initial lease draws L uniformly from the integers {1,...,12}. Start
month is 0 and next_review_month is L, with the apartment and lease clocks agreeing.
Later renewals advance the clock by 12; every later new lease starts a new 12-month
clock. Perpetual stabilization carries the cap across turnover. Vacancy reset permits a new market-priced contract. Both start a fresh review clock. An initial lease expiring in month 1 can receive its notice in month zero. The first expiry and any resulting buyout occur in month 1.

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
The grid defines the commute network described below.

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

A buyout executed in month m pays at the end of each month m through
m+M-1, inclusive; its income increase is zero in month m+M. Discounting those M
payments to the beginning of month m gives B. Each further buyout creates a separate
stream. Overlapping active payments add; streams expire independently. Expired
stream records remain in agent state for audit, but contribute zero income.

The owner pays the settlement and turnover charge once when the buyout executes. The household’s subsequent installments represent the annuitized lump sum.

The tenant discounts monthly utility as `sum(u[k] / (1+r)^(k+1), k=0,...,H-1)`. Each option holds its rent, quality and neighborhood snapshot fixed. The forecast uses known retirement dates, accrues attachment, and accounts for the expiry of moving costs and buyout income. A hypothetical payment stream starts in the month of the proposed move. Future unannounced rent reviews, buyouts and income shocks are outside the forecast. [Household forecasts](../src/rental_abm/decisions/valuation.py)

The standard run lasts 360 months. Ordinary household choices use 36 forecast months. The landlord’s buyout differential and the tenant's buyout valuation and annuity each use 240 months in the standard city. Streams can continue beyond the last simulation month.

Scheduled income multipliers apply only to base income. Each buyout's monthly
payment remains fixed until expiration. Tenant logs report base_income,
annuity_income (sum currently active), and income (their sum). All are currency
units per month.

The log utility requires c>0 at either location.
Prospects are not settled before their scheduled arrival. Departures are frozen in
the archive; their stream schedules remain historical data and are not simulated
after exit. There are no active outside households or outside-population counter.

## Constant dollars and income

The standard city sets inflation and stabilized annual increases to zero and disables automatic base-income indexing. Households still age, can retire, receive buyout installments or experience a configured income shock. Periodic assessments and changes in apartment quality can change upkeep at zero inflation. [Active settings](../configs/city_900_units_720_households_360_months.toml)

## Outside reservation and migration

Each tenant has a fixed personal suburbs affinity drawn at creation from a
normal distribution with configurable mean (default 0) and standard deviation
(default 0.35). This is added to each month's suburbs utility before discounting.
Negative affinity favors city living and positive affinity favors the suburbs.
About 95% of candidates draw between −0.69 and +0.69 monthly utility points.
Affordability requires income to cover rent and fixed nonhousing expenses.
Entrants receive fresh draws and archived emigrants keep their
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

The standard lifecycle schedules retirement at age 65 and applies a 0.70 income multiplier at retirement for households reaching that age during the simulation. Households already retired when drawn start with their age-conditioned income. A separate demographic exit can dissolve a household and freeze its record as `demographic_exit`. [Lifecycle rules](../src/rental_abm/lifecycle.py)

The five-policy test sets the annual potential immigration rate `m` to 0.07. The base city TOML sets it to 0.10.
Let N0 be the number of initial housed (arrival_month=0) households. Each month:

    accumulator += N0 * m / 12
    arrivals = floor(accumulator)
    accumulator -= arrivals

The population base is fixed, not compounded or recalculated from occupancy. With 720 opening households, the 7% preset generates 1,512 potential arrivals over 360 months. Each arrival draws its group, adult age and age-shaped lognormal income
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
component. The total sets pricing floors and enters re-entry and renovation forecasts.
The floor constrains future price cuts in the vacancy-wait review. Project appraisal updates the expected surcharge at its scheduled review.
Each withdrawn unit incurs a flat monthly carrying charge, `economy.withdrawn_monthly_cost`, initially $100. Never-admitted reserve rights incur zero cash cost. Fixed-price construction incurs ordinary upkeep.
`apartments.csv` records the surcharge and total potential cost separately.

Vacant unregulated units post at or above the configured ordinary floor of 120% of current operating cost. The incumbent rent and policy rules govern renewals.

## Reserve supply

The standard city starts with 900 rentals and 900 dormant reserve rights, distributed equally across neighborhoods. Each owner holds ten original units and ten randomly allocated rights. A reserve enters the suburban occupancy denominator permanently on first admission, including admission for construction.

Original stock draws a reservation-profit share uniformly between 0.10 and 0.40. Reserve stock draws between 0.50 and 2.00 and starts at quality 1. Each share is drawn once by seed and unit ID. Its dollar value each month equals that share times the unit’s current fixed upkeep. The separate local-rent assessment is an operating expense. With the standard $200 base, the initial reserve therefore requires $500–$2,000 in monthly profit.

For an off-market unit the landlord compares staying in its current use, admission as-is and cash-funded renovation. Direct entry uses a 36-month comparison. Each renovation and its alternatives use a common project horizon. An active listing must complete twelve vacant months before it can withdraw, and then only if the expected additional wait exceeds six months. A forecast that anticipates withdrawal credits the alternative-use income only on paths still vacant at that review. Firm reservations and existing leases are honored. An off-market unit incurs upkeep when it enters rental use or starts construction. [Investment and withdrawal equations](landlord-profit.md#investment-withdrawal-and-re-entry)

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
3. Evaluate re-entry and reserve rights, post available listings, retrieve expiry quotes, send next month’s notices and update the suburban quote.
4. Issue eligible buyout offers and record visible listings for adaptive learning. Shuffle the search pool. After households choose, update owner beliefs from observed commitments and review released units.
5. Archive departures and rejections, refresh neighborhood statistics, then settle actual rents and operating costs.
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
vacancies until occupied. The listed-vacancy statistic used in the seed-sweep housing report counts only available posted vacancies and divides by those listings plus occupied units. The suburban price uses occupied units divided by the entire admitted stock. Occupied-rent means use active leases.

`market_rent` is the simple mean of executed new-lease rents that month. Occupied rent
means use current end-of-month leases; the denominator is occupied units in the given
status. Initial leases are stocks at month zero and never enter the new-lease series.
`new_lease_stabilized_rent` and `new_lease_unregulated_rent` are also saved separately.

Monthly `operating_profit` is rent receipts less upkeep, including construction upkeep, and the withdrawn-unit carrying charge. Unit and owner histories identify carrying charges in `withdrawn_cost_paid` and `withdrawn_costs`. `profit_after_buyouts` deducts completed settlements and turnover charges. `profit_after_investment` also deducts renovation spending. Escrow commitments affect available cash before settlement. The headline welfare producer account deducts renovation spending and completed buyouts from rent. The headline account excludes ordinary upkeep, withdrawal carrying costs and turnover charges. Use the operating ledger to assess a landlord’s rental forecast. [Accounts and units](landlord-profit.md#forecast-versus-realized-operating-profit)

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
occupancy denominator used in suburban pricing. Construction incurs ordinary operating costs. A withdrawn unit costs $100 per month until it relists or starts construction. A never-admitted reserve right costs zero.

An owner can start an eligible vacant-unit project immediately. For an occupied
unit, the owner decides one month before lease expiry. A funded renovation
notice gives the incumbent the construction start date and a chance to reserve a
replacement home. The landlord sets the project cost aside on the notice date. The old
lease runs through the notice month. At expiry, reserved moves execute first,
construction starts, and the project expense is recorded once. Any resident
still in the unit searches again that month. The `vacant_only` protection permits
projects only after a unit is vacant. Stabilization rules still govern the rent
after construction.

Minor and intermediate projects add one and two quality points for $15,000 and $40,000. They take one and three months respectively and share a 120-month cooldown. A full renovation sets the completed apartment to a chosen higher integer quality from 4 through 10. It takes eight months for every target and has independent eligibility, including for a quality-1 reserve. A project starting in month $m$ returns to the market in $m+1$, $m+3$ or $m+8$, respectively. Full renovation leaves the ordinary-project clock intact.

For a full target `q = 4 + n`, the fixed upfront cost is

    K(q) = 100,000 + 10,000 n + 5,000 n(n+1)/2

Targets 4 through 10 therefore cost $100,000, $115,000, $135,000, $160,000, $190,000, $225,000 and $265,000. Costs are specified in model dollars. The landlord must have the cash at commitment. An occupied unit still requires a lawful lease ending and, under the standard rule, a funded advance notice.

The ordinary-project horizon is 120 months from the decision and the full-project horizon is 240. Each project must beat the landlord’s best available alternative over its own horizon. The landlord values continuing the tenancy or listing with its actual asking price and vacancy age. Staying off market or withdrawing now enters the comparison when available. The current apartment’s own failed rounds update its as-is forecast. For a renovation, neighborhood comparables at the target quality and feasible price inform the expected vacancy after construction. Both paths advance the same wear clock, reprice upkeep as quality changes, and account for repeated lease expiries and vacancies. Withdrawn months incur the carrying charge and can have a separate outside-use value. Landlords rank affordable improvements by incremental PV per discounted month. The highest gain is funded first and available cash is rechecked for each subsequent commitment. [Forecast and valuation rules](landlord-profit.md#investment-withdrawal-and-re-entry)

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
showing quality, rental-market states and renovation spending. State snapshots
preserve timing and cooldowns for replay; old saved configurations disable these
new mechanisms unless explicitly overridden.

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
An intrinsic affinity of magnitude 1 is about 2.86 standard deviations from the default mean.
Relative willingness-to-pay and migration-share
targets should guide calibration, rather than equalizing absolute term levels.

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

Opening rentals draw quality uniformly from 3 to 7 and carry a $200 maintenance base. Opening asks equal twice fixed upkeep. Almost every original apartment therefore starts at $900 before the first rent-based assessment. Dormant reserves start at quality 1. Each neighborhood has 100 of each. Each of 90 owners receives ten opening units and ten reserve rights. The city admits 720 willing residents at the posted prices. Each applicant searches once. The standard preset disables both incumbent shopping rounds and additional vacancy markdowns during initialization. It rechecks affordability and suburban utility under the populated city's conditions and replaces applicants who decline. The first monthly decisions start with contract and inventory evidence from the matched city. [Opening allocation](#initialization-and-initial-lease-terms) · [Initialization settings and older price-discovery experiments](landlord-profit.md#opening-stock-reserve-values-and-price-discovery)

### Apartment and neighborhood attachment

The standard city adds two terms to monthly utility. With age measured in years and tenure in months, the defaults are

    age_weight = 0.5 + 0.5 * clip((age - 18) / 62, 0, 1)
    home_bonus = 0.50 * age_weight * (1 - exp(-apartment_months / 60))
    neighborhood_bonus = 0.50 * age_weight * (1 - exp(-neighborhood_months / 60))

A renewal preserves both clocks. Moving within a neighborhood starts a new apartment clock and carries forward the neighborhood clock, including moves after displacement or a buyout. Moving across a neighborhood boundary resets both. Returning after living elsewhere starts a new spell. A suburban move also starts both clocks at zero in the forecast. Each candidate accrues its own future attachment over the decision horizon. Actual rent and spending determine affordability.

The maxima are `attachment_max_bonus` and `neighborhood_attachment_max_bonus`. A new configuration that omits the neighborhood maximum uses its apartment maximum. Each component has its own `*_tenure_scale_months` and can be disabled with a zero maximum. Both use the configured attachment age anchors and young-age factor. Missing ages use the midpoint age weight.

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

## Demographic preferences

In the city the neighborhood-composition term is `eta_i × (s* − |s − s*|)`, where `s` is the share of other neighborhood residents in the household’s group, `s* = 2/3`, and the mean household weight is 0.3. The suburban calculation uses the configured source group shares. The four synthetic groups have equal probabilities among applicants. Willing-resident selection, income and subsequent migration affect the groups and ages actually observed in the city. [Demographic inputs and age bands](demographics.md)
