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

The active `shared_profit` rule estimates rent from local condition-specific asking and achieved rents and values vacancy and operating expenses. For an incumbent, the owner takes the lower of the replacement ask and the rent with equivalent operating value, applies the risk discount (2% by default), and applies the current-rent floor and legal ceiling. Notice is binding for one month. On departure the owner prices the publicly listed vacancy using the latest available evidence.

At expiry the owner values a buyout followed by reletting or a feasible renovation against keeping the incumbent. The largest bid must leave cash for the turnover fee and the invoice for the proposed use. After tenants negotiate, each landlord ranks the alternatives at the actual agreed payments alongside renovations on existing units and reserve conversions. The landlord funds as many positive incremental NPVs as remaining cash and available properties allow, in descending order. [Equations and monthly funding sequence](landlord-profit.md#annual-reserve-appraisals-and-monthly-capital-allocation)

The tenant first ranks visible destinations at the funded maximum and normally settles halfway between the lowest acceptable payment and that maximum. The [buyout rule](#buyouts) also checks for smaller acceptable offers when utility reverses. Both sides of the tenant’s comparison use the offered lease term under `housing_forecast_rule = "lease_term"` and `buyout_tenant_forecast = "standard"`. The monthly installment is the lump sum divided by the 240-month annuity factor. It continues for 20 years and affects subsequent decisions as income.

The standard comparison designates 0%, 50% or 100% of units according to policy. [Preset comparison](../README.md#install-and-run)

## Opening vacancy quotes

Owners group observed apartments by physical condition in their own neighborhood, using the preceding twelve completed months. They fit two nondecreasing curves to grade medians, one for advertised rents and one for agreed new-lease rents. Each observed vacancy spell supplies its lowest uncapped ask and, if it lets on uncapped terms, its agreed rent. An owner sees their own spells and an information-score sample of peers. They compare the asking reference and 95%, 100% and 105% of the agreed-rent reference using expected 36-month operating profit. The conditions of previously unsuccessful listings inform vacancy risk. With less than one effective trial at every candidate, the owner uses the lower reference within feasible bounds. An observed asking curve caps offers at 120% of its estimate. Legal ceilings and the upkeep floor also apply. [Condition curves, sparse evidence and price selection](landlord-quality-pricing-proposal.md)

For every new listing, the owner draws the posted ask uniformly from the part of the ±5% range around the calculated target that falls within the feasible floor and ceiling. The setting is `pricing.opening_listing_error_rate`. The draw is keyed to the seed, apartment and vacancy start month. The owner holds the posted ask for six full search rounds, cuts it once by 10% for round seven, then cuts the prevailing rent once by 5% for round thirteen, subject to the price floor and ceilings. After 12 complete vacant months, the owner reviews the expected additional time to first rent payment each month. More than six additional months triggers withdrawal. Original and admitted reserve units follow this schedule in every policy. At month zero the target is twice the original stock’s mean fixed upkeep plus $50 for each point the unit’s condition exceeds the stock’s mean condition. Historical rent rules remain selectable through their saved configurations. [Equations, estimation sample and limitations](landlord-profit.md)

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

An advance move reservation blocks the destination until the move executes. A standard expiry buyout completes when its negotiated agreement is funded. The owner pays the transfer and turnover fee, plus the invoice if construction starts. The legacy delayed buyout uses escrow. [Transaction implementation](../src/rental_abm/transactions.py)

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

The default softness `s` is 2. For `quality_weight_rule = "preference"`, the effective weight is exactly `A = quality_utility_strength × alpha`, with strength 3. Its ratio to the spending weight is `3α / [2(1−α)]`. The quality slope is `A(c+s)/(q+s)²`. The same quality gain matters more at the bottom, and a higher center increases its value. The attribute origin is zero in the standard city and its income exponent defaults to one.

A household with α = 0.35 and 2,000 dollars left after expenses and rent would pay about 552 dollars more per month to improve condition from 3 to 7 at a neutral point of 2.5, holding other terms fixed. Historical results recorded before this change use their [archived coefficient](vacancy-and-condition-review.md) when read back.

The earlier `log_premium` rule remains available for replay. Its quality contribution is `r^gamma alpha max(0, log(q/q_min))`. Saved tenant histories for the centered rule include the household's offset and its apartment quality for each resident month.

With no residents, neighborhood income feedback is neutral.

## Neighborhood desirability

Generated neighborhoods occupy square cells. The default nine cells are row-major
on x,y in {0,1,2}; N5=(1,1) is the central job location; every neighborhood has base Bn=5. The initial
reference rent is max_reference_rent for the center and min_reference_rent in the
periphery. Arbitrary smaller generated layouts remain supported for fixtures.
The grid defines the commute network described below.

Let Y_n(t) be mean monthly income among residents and Q_n(t) the mean current physical condition of admitted apartments in neighborhood n.

    D_n(t) = B_n + beta*log(Y_n(t)/Y_ref(t)) + k*(Q_n(t) - Q_ref)

The standard settings are `neighborhood_income_effect = 2`, `neighborhood_condition_effect = 0.25` and `neighborhood_condition_reference = 5`.
An average condition of 7 adds 0.50 points. Every original rental and admitted reserve counts once at its present condition, including vacant, withdrawn and renovating stock. A dormant reserve enters the mean at admission and its completed condition enters at handover. With no admitted units the condition contribution is zero. With no residents the income contribution is zero.
The income mean uses resident households on active leases. Immigrants enter the statistic after successful
entry, and emigrants leave it. Landlord income is excluded. A uniform increase
in incomes changes the adjustment relative to the opening reference if incomes
grow faster than the price index.

Snapshots refresh after due relocations/income changes before monthly decisions,
and again after the monthly search pool for realized utilities and saved state.
They do not update after each individual tenant within the same queue. Initial
clearing refreshes between rounds. In the active baseline,
`neighborhood_income_feedback_after_matching = true` delays the income contribution until the opening population has matched. Initial renters can already observe the physical condition of the neighborhood. With `neighborhood_income_feedback_start_month = 0`, the saved month-zero score uses both contributions. The suburban benchmark retains its opening attributes. `neighborhoods.csv` and the state snapshots record both means, both adjustments and the resulting score. The beginning and ending maps appear in `plots/neighborhoods.png` and its PDF.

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

Time-series figures and their source tables use the complete recorded monthly history, starting at month 1 for standard settlement data. Neighborhood maps include the opening allocation at month 0. Summary figures such as cumulative surplus by policy and mean rent by condition use the configured reporting window.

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
for each possible workplace. `renovations_by_unit_type` counts every project
start and its invoice under the unit's effective regulation status. This includes
construction that first brings a reserve unit into the rental stock. In month
`t`, the rate for a type is `100 × starts[t] / admitted_units[t]`. The denominator
includes vacant, withdrawn and renovating units of that type. The cumulative
line sums the monthly rates from the first reported month. A type with zero
admitted units has a blank rate for that month.

`condition_by_stock` and the combined `condition_by_stock_comparison` show
mean physical condition for three groups. Original rental stock follows all
non-reserve units through withdrawal and construction. Occupied homes are
units with a current lease in either stock group. Admitted reserves enter on
first admission, including admission through construction, and stay in that
group thereafter. Groups with no units have a count of zero and a blank mean.
The companion CSVs give monthly means and group sizes. Comparisons give each
run equal weight, average the sizes across runs, and report how many runs
contributed a condition observation. The existing quality-by-regulation
reports continue to show the mean across all admitted units and by regulation.

`reserve_admissions_and_condition` puts each month's first admissions, the total
number of distinct reserves admitted since simulation start, and the mean current
condition of that stock in one figure. Admissions before the reporting window
contribute to the total. In the standard model a reserve enters this count at
condition 0 when its funded full renovation starts. It receives its chosen
condition of 4–10 upon completion eight months later. The mean continues to
track its physical condition through subsequent wear, renovations and withdrawal.

`rent_by_quality` groups occupied apartment-months in the reporting window by
current condition rounded to the nearest integer (half points round up). Each
lease contributes its monthly contract rent, including renewals and stabilized
contracts. The figure plots the mean against condition and leaves empty bands
blank. Both figures have a combined `_comparison` version. Each run contributes
equally to its policy's mean wherever it has observations.

`resident_income` uses current resident households' total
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

The tenant discounts monthly utility as `sum(u[k] / (1+r)^(k+1), k=0,...,H-1)`. The comparison holds decision-date rents, condition and neighborhood attributes fixed, tracks both tenure clocks and known buyout installments, and checks that every month of the offered term is affordable. [Household forecasts](../src/rental_abm/decisions/valuation.py)

The standard run lasts 360 months. Households compare the opening lease over its prespecified 1–12 months and subsequent leases over 12 months. The owner’s buyout appraisal and the household’s installment schedule each span 240 months.

Scheduled income multipliers apply only to base income. Each buyout's monthly
payment remains fixed until expiration. Tenant logs report base_income,
annuity_income (sum currently active), and income (their sum). All are currency
units per month.

The log utility requires c>0 at either location.
Prospects are not settled before their scheduled arrival. Departures are frozen in
the archive; their stream schedules remain historical data and are not simulated
after exit. There are no active outside households or outside-population counter.

## Constant dollars and income

The standard city sets inflation and stabilized annual increases to zero and disables automatic base-income indexing. Households can receive buyout installments or experience a configured income shock. Periodic assessments and changes in apartment quality can change upkeep at zero inflation. [Active settings](../configs/city_900_units_630_households_360_months.toml)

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
`priced_out_exits`, and cumulative counts. After initialization, a potential entrant unable to afford either a visible city lease or the suburbs is recorded as `priced_out`. An entrant who chooses the suburbs is `entry_rejected`. The monthly ledger separates financially excluded applicants from resident exits.

Each household keeps its age at entry. Age still affects the initial income draw and the strength of attachment. Tenure advances monthly. Set `economy.tenant_aging_enabled = true` to advance age by one year per twelve months. Aging alone leaves income, commuting and household survival unchanged. The separate historical retirement and mortality switch, `economy.lifecycle_enabled`, defaults to false. [Household lifecycle](../src/rental_abm/lifecycle.py)

The five-policy test sets the annual potential immigration rate `m` to 0.07. The base city TOML sets it to 0.10.
Let N0 be the number of initial housed (arrival_month=0) households. Each month:

    accumulator += N0 * m / 12
    arrivals = floor(accumulator)
    accumulator -= arrivals

The population base is fixed, not compounded or recalculated from occupancy. With 630 opening households, the 7% preset generates 1,323 potential arrivals over 360 months. Each arrival draws its group, adult age and age-shaped lognormal income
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
with configurable `--min-quality` and `--max-quality`. There is one dwelling class. Quality measures physical condition on a common 0–10 scale, with 1 the minimum habitable condition. Wear lowers condition and renovation improves it.
Existing CSVs retain their supplied starting qualities. Generated cities
start vacant; affordable assignments emerge from matching without changing incomes
or rents to force occupancy.

For a unit with base input $200, the standard `condition` rule anchors fixed upkeep at $450 per month at condition 4. Its fractional adjustment is

    q ≤ 3      premium = 0.10 + (101/360) (3-q)²
    3 < q ≤ 4  premium = 0
    4 < q ≤ 10 premium = −(q−4)/54
    fixed upkeep = base input × maintenance_middle_factor × (1 + maintenance_quality_sensitivity × premium)

The middle factor is 2.25 and sensitivity defaults to 1. The 10% poor-condition premium applies at exactly 3. Upkeep is $1,000 at 1, $495 at 3, $450 at 4, $425 at 7 and $400 at 10. The linear segment starts at `maintenance_discount_start_quality` (4). Its total discount at 10 is `maintenance_discount_at_ten` (1/9 of the $450 anchor at sensitivity 1). A repair from 2 to 4 saves $171.25 per month. An improvement from 7 to 9 saves $16.67 before any change in the assessment. For custom inputs without a base cost, the supplied upkeep anchors the curve at that unit’s starting quality.

At month zero, let `mean_upkeep` and `mean_condition` be the means across original rentals. The target before price limits is `initial_rent_maintenance_multiplier × mean_upkeep + initial_rent_condition_premium × (condition − mean_condition)`. The defaults are 2 and $50 per point. The target is floored at the unit’s fixed upkeep. Opening asks vary by up to 5% around the feasible target. The optional rent-based tax defaults to `economy.tax_rate = 0.0`. At a positive rate, the first active-rental assessment follows initial lease signing. Monthly tax on an active unit equals
`tax_rate × mean comparable monthly contract rent`. A comparable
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
Each withdrawn unit incurs a flat monthly carrying charge, `economy.withdrawn_monthly_cost`, initially $100. Never-admitted reserve rights incur zero cash cost. Fixed upkeep pauses when construction starts and resumes in the handover month, even if the unit is vacant. During the work the monthly tax is `economy.tax_rate × last_charged_rent` for that unit. A never-let unit owes zero. After handover the active rental assessment applies again.
`apartments.csv` records the surcharge and total potential cost separately.

Vacant unregulated units post at or above the configured ordinary floor of 120% of current operating cost. The incumbent rent and policy rules govern renewals.

## Reserve supply

The standard city starts with 900 rentals and 900 dormant reserve rights, distributed equally across neighborhoods. Each owner holds ten original units and ten randomly allocated rights. A reserve enters the suburban occupancy denominator permanently on first admission, including admission for construction.

Each original unit draws a permanent reservation-profit share uniformly from 10% to 40% of its fixed upkeep. A standard reserve starts at condition 0 with a dormant value of $0. The $1,631.25 condition-0 upkeep figure is a cost-schedule entry. The owner pays the full renovation invoice at commitment and starts paying fixed upkeep at handover, eight months later. The never-let unit incurs zero tax during construction. A converted reserve retains zero imputed outside-use income throughout its life. If later withdrawn, it incurs the same $100 monthly carrying charge as other admitted units.

For a never-admitted standard reserve the landlord compares affordable full renovations against a $0 dormant baseline. Previously admitted, habitable units can also re-enter as-is after their cooldown. A standard reserve can first reach tenants at condition 4 or higher, after a full renovation. Direct entry uses a 36-month comparison. Each renovation and its alternatives use a common project horizon. An active listing must complete twelve vacant months before it can withdraw, and then only if the expected additional wait exceeds six months. A forecast that anticipates withdrawal credits the alternative-use income only on paths still vacant at that review. Firm reservations and existing leases are honored. An off-market unit begins paying ordinary upkeep when it returns to rental use, directly or at renovation handover. [Investment and withdrawal equations](landlord-profit.md#investment-withdrawal-and-re-entry)

After withdrawal in month $w$, the unit can next qualify for direct re-entry or start a renovation in month $w+C$. Each withdrawal draws $C$ uniformly from the integers 6 through 18. Set the inclusive bounds with `pricing.withdrawal_cooldown_months = [6, 18]`, or supply one integer for a fixed delay. The model saves the eligibility month and uses the run seed, apartment ID and withdrawal month to reproduce the draw across policies. The usual profitability and funding checks apply once the delay expires. The clock applies to original rentals and previously admitted reserves. A never-admitted reserve remains eligible for its first investment decision. An opening snapshot with an undated withdrawal counts from month zero.

## Regulation and renewals

A newly matched original and a converted reserve both have one market-priced first letting. A synthetic opening estimate, a posted price or an abandoned tentative month-zero assignment cannot set the legal ceiling. Under perpetual stabilization, the first signed rent establishes the ceiling and later signed rents carry the protection through turnover. A binding future reservation holds its agreed price until execution. The ordinary condition-based pricing rules apply on the first letting. The apartment history records `awaiting_first_lease` separately from the last rent charged. Assigned incumbents and supplied contract histories retain their existing rent.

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

At expiry the household first tests the ordinary decision at zero payment. A household that would leave anyway moves without a buyout. Otherwise the same visible homes and the suburbs compete at the owner's funded maximum. If none improves on the zero-payment choice, check smaller payments at each destination's utility peaks and income thresholds. Select the highest improving value, using the same tie order as the ordinary menu. A home unaffordable even at the maximum can be skipped.

A larger installment raises both spending and the household’s expected standard of condition. Utility can fall, then recover. The [income calculation](../src/rental_abm/decisions/income_paths.py) divides the payment range at the moving-cost threshold, condition-center limits, income knot and stationary points. It allows for expiring income streams within the lease. Scan the resulting intervals in increasing payment order for the earliest acceptable amount. Try the configured split (default 50%) between that ask and the actual maximum. If this split misses an improving range, apply the same share within the first continuous interval that beats the fallback by the utility tolerance. Verify the final payment using the original forecast. The bid, ask and cash commitment retain their distinct meanings. The buyout event records any interior offer or fallback bargaining interval.

A funded deal pays the agreed transfer plus turnover cost from owner cash and releases the source for reletting or renovation. The household receives an installment over 240 months. The [owner bid](landlord-profit.md) and the [household calculation](../src/rental_abm/decisions/bargaining.py) use their own horizons.

In matched welfare comparisons, start at the household's actual spending. If utility exceeds the reference, reduce spending until the first equality. If it falls short, increase spending until the first equality. Equal outcomes require zero compensation. This convention avoids jumping across another crossing. The rent-based surplus inverse continues to hold income fixed.

## Monthly event order

1. Freeze owners' local information. Apply stream expirations, maintenance and income updates, demographic exits, wear, completed projects, periodic assessments and arrivals.
2. Execute reserved moves. Start work already announced and evaluate eligible projects, including renovations of vacancies under review.
3. Evaluate re-entry and reserve rights, post listings, retrieve expiry quotes, prepare notices and update the suburban quote. A vacancy pending withdrawal stays out of the search menu.
4. Issue buyout offers and clear provisional choices in randomized order. Rank projects with the negotiated payments, fund commitments and withdraw pending units that received no work. Issue confirmed notices, complete the remaining searches, update owner beliefs and review released homes.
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

Monthly `operating_profit` is rent receipts less active rental upkeep, applicable rent-based tax and the withdrawn-unit carrying charge. The apartment history records `last_charged_rent`, `fixed_upkeep_paid` and `rent_tax_paid`. Its `operating_cost` column gives the nominal bill for an active rental. Custom apartment inputs can supply prior paid rent in `last_charged_rent`. A blank field indicates no prior charge. The existing `maintenance_paid` column is the sum of the latter two. Unit and owner histories identify carrying charges in `withdrawn_cost_paid` and `withdrawn_costs`. `profit_after_buyouts` deducts completed settlements and turnover charges. `profit_after_investment` also deducts renovation spending. Escrow commitments affect available cash before settlement. The headline welfare producer account deducts renovations of previously admitted units and completed buyouts from rent. The initial conversion of each dormant reserve enters landlord cash profit only. The headline account excludes ordinary upkeep, withdrawal carrying costs and turnover charges. Use the operating ledger to assess a landlord’s rental forecast. [Accounts and units](landlord-profit.md#forecast-versus-realized-operating-profit)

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

The historical log consumption/quality rule has a Cobb–Douglas interpretation. The current signed quality curve, condition-based upkeep and their coefficients are modeling assumptions for calibration.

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
occupancy denominator used in suburban pricing. The unit earns zero rent and pays zero fixed upkeep during construction. A withdrawn unit costs $100 per month until it relists or starts construction. A never-admitted reserve right costs zero.

An owner can start an eligible vacant-unit project immediately. For an occupied
unit, the owner decides one month before lease expiry. A funded renovation
notice gives the incumbent the construction start date and a chance to reserve a
replacement home. The landlord sets the project cost aside on the notice date. The old
lease runs through the notice month. At expiry, reserved moves execute first,
construction starts, and the project expense is recorded once. Any resident
still in the unit searches again that month. The `vacant_only` protection permits
projects only after a unit is vacant. Stabilization rules still govern the rent
after construction.

Count one displacement at the start of work if the project ended an incumbent lease or the occupant already completed a forced move under that funded notice in the same month. The construction record separates physical occupancy at the start from an advance move. Negotiated buyouts, unrelated departures and projects on empty homes create no renovation displacement.

Minor and intermediate projects add one and two quality points for $15,000 and $40,000. They take one and three months respectively and share a 120-month cooldown. A full renovation sets the completed apartment to a chosen higher integer quality from 4 through 10. It takes eight months for every target and has independent eligibility. Any unit below condition 1 requires a full renovation before listing. At exactly 1, direct rental and ordinary projects are physically eligible. A project starting in month $m$ returns to the market in $m+1$, $m+3$ or $m+8$, respectively. Full renovation leaves the ordinary-project clock intact.

For a full target `q = 4 + n`, the fixed upfront cost is

    K(q) = 100,000 + 10,000 n + 5,000 n(n+1)/2

Targets 4 through 10 therefore cost $100,000, $115,000, $135,000, $160,000, $190,000, $225,000 and $265,000. Costs are specified in model dollars. The landlord must have the cash at commitment. An occupied unit still requires a lawful lease ending and, under the standard rule, a funded advance notice.

The ordinary-project horizon is 120 months from the decision and the full-project horizon is 240. Each project must beat the landlord’s best available alternative over its own horizon. The landlord values continuing the tenancy or listing with its actual asking price and vacancy age. Staying off market or withdrawing now enters the comparison when available. The current apartment’s own failed rounds update its as-is forecast. For a renovation, neighborhood comparables at the target quality and feasible price inform the expected vacancy after construction. Both paths advance the same wear clock, reprice upkeep as quality changes, and account for repeated lease expiries and vacancies. Withdrawn months incur the carrying charge and can have a separate outside-use value. At the start of each model year, each owner values all target conditions for their dormant reserves using their private market information. Every month the landlord ranks those stored options and current eligible projects on admitted units by incremental dollar NPV, funding the highest affordable project and then checking the remaining cash. [Forecast and valuation rules](landlord-profit.md#investment-withdrawal-and-re-entry)

Each unit draws its first ordinary-project eligibility month uniformly from 1–120 by default. The seed and unit ID reproduce the draw.

Initial wear age is an independent uniform integer draw over
`[0, degradation_interval_months - 1]`. This is the age within a wear cycle,
not a building's calendar age. The first wear date is the interval minus the
initial age. Subsequent losses occur at that same interval, including for
withdrawn and renovating units. Wear stops at the configured quality floor for habitable units. A unit already below the floor keeps its condition until full renovation.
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
rentals, including withdrawn and renovating units. With `suburbs_rent_index = "vacancy_listings"`, M is the mean latest advertised rent per distinct public vacancy spell in the trailing year, across all unit types. The model measures both inputs after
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

The city reference is the arithmetic mean of the latest public asking rent of each distinct vacancy spell advertised during the trailing twelve months, including the current month. It covers all neighborhoods and both regulated and unregulated units. A spell advertised at $1,000 and later $900 contributes one $900 observation. A new spell after a tenancy counts separately. If the entire window is empty, carry forward the latest available reference, using the opening rent until the first observation. The monthly ledger records the number of contributing spells and the age of the latest observation.

The monthly log records the pricing-time reference, its source, occupancy,
and the ratio. The reference is recorded as `suburbs_city_rent_reference`. The suburban rent chart reads the configured ratio
anchors and labels the actual occupancy denominator. Archived configurations
can retain their historical pricing settings.

### Current initial-city configuration and price discovery

Opening rentals draw quality uniformly from 3 to 7 and carry a $200 maintenance base. The packaged stock has mean condition 5.09 and a mean opening target of $880.17. At exact conditions 3 and 7 the formula gives $775.66 and $975.66 before listing-price variation. Dormant reserves start at condition 0. Each neighborhood has 100 of each. Each of 90 owners receives ten opening units and ten reserve rights. The city admits 630 willing residents at the posted prices. Each applicant searches once. The standard preset disables both incumbent shopping rounds and additional vacancy markdowns during initialization. It rechecks affordability and suburban utility under the populated city's conditions and replaces applicants who decline. The first monthly decisions start with contract and inventory evidence from the matched city. [Opening allocation](#initialization-and-initial-lease-terms) · [Initialization settings and older price-discovery experiments](landlord-profit.md#opening-stock-reserve-values-and-price-discovery)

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
of the moving-cost base. The move surcharge applies for up to 24 months, including every month of a standard annual lease. Setting the income share to zero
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
