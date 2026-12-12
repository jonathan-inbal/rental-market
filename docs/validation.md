# Validation history

These dated results describe the versions and saved cities named in each section. The [five-policy forecast audit](landlord-profit.md#forecast-versus-realized-operating-profit) compares historical opening and renewal predictions with realized operating income.

## Rental pricing horizon, November 30, 2026

Version 0.50 added expected vacancy to a 12-month term. The current default fixes the window at 36 months and prices incumbent renewals by the discounted value of reletting. [Active pricing specification](landlord-profit.md)

The earlier test
compared the old 240-month horizon with 24, 30 and 36 months. Each standard
buyout/reset run used seed 123, 36 simulated months, 900 opening units and
540 initial households. The archived initial states were byte-identical.
The single-run command used the then-standard configuration for the 30-month case
and `--opening-horizon-months` for the two endpoints.

| Rental pricing horizon | Optimized openings | Median forecast vacancy (months) | Leased by third search round | Leased by twelfth search round |
|---:|---:|---:|---:|---:|
| 240 months (prior) | 1,415 | 13.18 | 60.1% | 64.0% |
| 24 months | 1,339 | 2.13 | 86.0% | 90.5% |
| 30 months | 1,325 | 2.64 | 85.8% | 90.9% |
| 36 months | 1,350 | 3.11 | 83.3% | 89.0% |

Forecast medians cover all newly optimized openings. For actual leasing shares
each spell's opening month is its first search round. Openings through month
25 have twelve full rounds of follow-up. Their counts were 892, 886, 897 and
906 in table order. Signings were matched by apartment and opening month using
the lease's recorded vacancy duration. Withdrawals and other spells without
a signing count in the denominator. Month-zero carryovers are excluded.
In every case more than half of the eligible openings leased in the opening
month. Policy outcomes and the set of future vacancies can diverge after the
shared initialization.

In the 30-month case, all 1,325 opening net present values reconciled to the
30 monthly cash flows. Nine waits exceeded the planning horizon. Seven were
at the alternative-use floor and two at ordinary maintenance-based floors.
The longest forecast was 73.88 months. That reserve unit was withdrawn after
six months. At the 24-month sensitivity endpoint the largest raw forecast
exceeded 51,000 months and the unit was also withdrawn after six. These
figures expose extrapolation in the lease probability model. A shorter
valuation horizon improves typical vacancy predictions without bounding the
raw forecast at an expensive mandatory ask.

The archived 240-month run replayed with identical events, monthly results,
new leases and final state. New runs (archived `save/rental_horizon_verification`) ·
Original run (archived `save/opening_quote_verification/20261130T090540_394535Z_buyout_reset_seed123`)

## Opening quote optimization and vacancy markdowns, November 30, 2026

The standard 900-unit buyout/reset command ran 36 months from seed 123 with
540 opening households. It produced 1,415 optimized openings and 15,477
continuing postings. Every continuing quote matched the stored deadline, the
2% reduction after that deadline, and its applicable floor and ceiling.
Apartment A00004 held $3,373.55 from month 2 through 15 after a forecast of
13.26 months. Its month 16 and 17 asks were $3,306.08 and $3,239.96.
The median forecast on optimized openings was 13.18 months. Eight openings
forecast no receipts within 240 months. All eight were reserve units whose
alternative-use floor bound the ask. This illustrates the risk of extrapolating
a monthly lease probability over many years.

All 280 tests passed. A standard CLI replay reproduced the initial and final
states, events, monthly ledger, apartment and owner histories, and new leases
byte for byte. The working model sources matched the hashes in the run archive.
Verified run (archived `save/opening_quote_verification/20261130T090540_394535Z_buyout_reset_seed123`) · [Pricing specification](model.md#opening-vacancy-quotes)

## Landlord listing pressure and markdown timing, November 23, 2026

The local inventory regression fit four policies in city 125 and was evaluated
on city 126. The test set had 93,862 monthly advertising observations and 5,181
new postings. The full directional regression had mean absolute errors of 1.93
months for the twelve-month restricted wait and $66.52 for monthly rent among
successful new postings. At opening, the prior twelve-month method using local
signings and listing exposure had a first-year receipts error of $3,202 versus
$4,576 for the regression. A positive 0.20 minimum weight on rivals' mean age
gave wait errors of 1.90 months in absolute terms and 3.01 months in root mean
square terms, versus 1.93 and 3.01 with a fitted weight of zero.

Twenty 360-month simulations tested eight quote schedules and two additional
positive-age specifications on matched opening cities. Under the directional fit,
zero opening markup and a 4% monthly cut after one month minimized the two-city
average first-year receipts error at $2,346 per opening. A 5% markup and a 2%
monthly cut after one month generated $29.88 million in average portfolio cash
profit over months 240–360. The standard posting rule generated $19.74 million.
The profit-maximizing schedule differed by city. Initial quotes without a stored
listing-start date count toward the first grace period. The full test suite
passed (273 tests), and a 360-month standard CLI replay reproduced the event log
and the monthly, owner, unit and new-lease outputs byte for byte.
[Regression and quote schedules](../analysis/local_landlord_forecasts/README.md#listing-pressure-regression-and-quote-schedules) · Archived results (archived `save/listing_pressure_20261123T190448_296040Z/schedule_by_city.csv`)

## Joint NYC baseline and matched buyout experiment, November 23, 2026

The joint experiment ran 16 simulations of 360 months at 7% potential
immigration and 50% information. The training grid used four combinations of
tenant spending weight and vacancy markdown on two generated cities. The
selected values were 1.5 and 2% per month. On two new cities the baseline
averaged 17.58% listed vacancy, 11.20% recent movers, $1,042 median contract
rent and a 37.70% operating margin over months 240–360. The corresponding
NYC targets were 1.41%, 14.00%, $1,641 and 30.50%. The vacancy and contract
rent gaps persist in both validation cities.

The two 100% vacancy-reset policies shared each opening city. Enabling
buyouts changed housing surplus by +$2.29 million in one city and +$0.25
million in the other. The average household lump-sum credit of $4.14 million
matched owner payments. Recorded source hashes matched across all 16 runs,
the saved ledgers reconciled, and all 269 regression tests passed.
[Experiment design](joint-calibration.md) · Held-out fit (archived `save/joint_calibration_20261123T152352_376950Z/held_out_fit.csv`) · Paired results (archived `save/joint_calibration_20261123T152352_376950Z/buyout_effect_by_seed.csv`)

## Version 0.47 reserve supply

The 12-condition sweep used 360 settlement months, a common seed of 123,
50% information, and annual potential immigration of 1%, 3%, 5% and 7%.
The opening residents, signed rents, unit qualities, activation rights,
alternative-use values and age clocks matched across all twelve conditions.
Each neighborhood had 100 opening rentals and 100 reserve units. Each landlord
held ten of each. The realized reserve values averaged $3,319 per unit per
month, with a median of $3,076 in opening dollars.

Across all 4,320 simulated months, the suburban pricing denominator equaled
the 900 opening rentals plus cumulative first admissions. Every admission
cleared the strict net-rent threshold. The monthly household buyout credits
equaled landlord payments. Consumer and producer accounts reconciled to the
reported window and full-run totals. At 7% immigration, the free market
admitted 146 units and 36 ever signed a lease. Perpetual stabilization admitted
144 and leased 96. Stabilization with buyouts admitted and leased 81. These
are first admissions and first leases over the entire 360 months.

The standard single-run command also loaded the reserve preset. The 267
regression tests passed, including entry at a strict threshold, post-entry
withdrawal and recovery, first-lease rent caps, and snapshot replay.
Months 240–360 (archived `save/policy_sweep_900_20261119T002516_546864Z/cumulative_surplus_months_240_360.csv`) · Full-run totals (archived `save/policy_sweep_900_20261119T002516_546864Z/cumulative_surplus.csv`)

## Version 0.46 completed buyout transfers

In the 15-condition immigration sweep, all 5,400 settlement months reconcile
after crediting households with completed buyouts. Individual credits match
all 3,138 transactions, including 129 moves to the suburbs. The corresponding
owner debits already used the execution month. A 12-month standard run
completed 65 buyouts totaling $1,520,731.72 and reproduced its event log
and welfare ledgers byte for byte on replay. Regression checks cover payment
timing, departures, cohort allocation, unaccepted offers, signed negative
housing surplus, archived reporting and the zero-unit city.
Recalculated sweep (archived `save/buyout_surplus_restatement_20261118T223353_068912Z/cumulative_surplus_months_240_360.csv`) · Standard run (archived `save/buyout_credit_check/20261118T223335_766761Z_buyout_reset_seed123/welfare_totals.json`)

## Version 0.45.1 standard city and immigration sweep

The default single-run command initialized 540 resident households, exactly
100 apartments in each of nine neighborhoods, and 90 owners with ten units
each. All 264 tests passed. A 360-month sweep at 1%, 3%, 5%, 7% and 9%
potential immigration ran all three policies at 50% information and seed 123
in 295.8 seconds. The 15 runs shared opening leases, portfolios and unit
qualities. Their saved settings applied 0%, 50% or 100% stabilization according
to policy. Independent sums from tenant and landlord histories reproduced both
the full-run and months 240–360 surplus tables within one cent on every row.
Sweep settings (archived `save/policy_sweep_900_20261118T204121_566450Z/experiment.json`) · Months 240–360 (archived `save/policy_sweep_900_20261118T204121_566450Z/cumulative_surplus_months_240_360.csv`) · Full-run totals (archived `save/policy_sweep_900_20261118T204121_566450Z/cumulative_surplus.csv`)

## Version 0.45.0 posted rents and incumbent renewals

All 263 tests passed. A 12-month run of the default 1,000-unit city produced
586 renewal offers. Of those, 462 held the contract rent and 124 increased it.
An independent reconstruction from public posting events, unit quality and
owner information scores verified the market estimates and all 586 renewal
quotes and 240 fresh vacancy asks. A replay of the version 0.44 verification
run reproduced all 27,337 monthly events under its archived pricing settings.
Version 0.45 verification run (archived `save/posted_rent_verification/20261118T203145_730085Z_buyout_reset_seed123/config_resolved.json`)

## Version 0.44.0 renovation horizon

All 257 tests passed. A standard 1,000-unit run saved a 240-month post-construction horizon and started 41 projects in 12 simulated months. Tests reconciled the appraisal to monthly discounted cash-flow differences, including vacancy after completion and zero-interest cases. Replaying a saved 0.43 comparison arm reproduced its event log, monthly metrics, surplus and final state byte for byte. Verification run settings (archived `save/renovation_horizon_check/20261118T201034_416449Z_buyout_reset_seed123/config_resolved.json`)

## Version 0.43.0 economic review

All 256 tests passed. Sixteen runs from the production entry points used the same archived source hash. The matched reset policies isolated buyout permission, and both protected arms recorded zero occupied renovations. Owner ledgers reconciled across all runs. The held-out calibration measured 29.33% available vacancy and a 79.52% recent-mover share. The implementation report gives survey targets, model definitions and the comparison data. [Economic review and verification](economic-review-implementation.md#verification-results)

## Version 0.42.0 — surplus accounting

Producer surplus deducts renovation costs and buyout payments. The 15%
immigration comparison was recalculated from the saved 600-month ledgers.
All three policies' monthly producer and social surplus matched independent
ledger sums, and the recalculated consumer surplus and landlord cash profit
matched the archived values. Eight accounting and reporting tests passed.

## Version 0.41.0 — producer surplus

Producer surplus deducts maintenance and renovations. Buyouts and their turnover
charges appear in the separate cash-profit measure. Recalculating the archived
15% immigration sweep from its histories added $13,638,496.13 to the buyout
scenario's producer and social surplus. The ledger reconciled this amount to
$12,923,996.13 in payments and $714,500.00 in turnover charges. A new standard
900-unit, 24-month sweep independently reconciled all three policies' results.
All 247 tests passed.

## Version 0.40.0 — suburban quotes and household exits

All 246 tests passed. A standard 900-unit, 12-month sweep completed all three
policies at 9% potential immigration and 50% information. All 36 monthly quotes
matched the nonlinear curve using occupancy out of the full 900-unit stock.
Across 19,359 resident-months, recorded suburban spending matched total
household income minus the suburban quote and $300.
All 4,717 suburban quotes at or below the resident's city rent were affordable.
The histories recorded 41 priced-out households, with no subsequent tenant
records or rent and consumption in the terminal row. Monthly departure totals
reconciled to moves to the suburbs and priced-out exits.
Reconstructing willingness to pay from the logged utilities reproduced each
monthly consumer surplus. Regression checks cover active and hypothetical buyout
installments, genuine unaffordability, and loading older snapshots that stored a
shared income.

## Version 0.39.0: full-stock suburban pricing and standard sweep reports

All 244 tests passed. Suburban pricing now divides occupied homes by every unit, including withdrawn
and renovating units, in the active city presets. The regression uses both
off-market states. A 900-unit standard batch at 9% potential immigration
recorded a pricing stock of 900 in all 36 monthly updates across the three
policies. The sweep's shared reporting module exports cumulative surplus tables
for each rate and supports regenerating them from resolved saved results. A
command-line regression checks the active utility and renovation settings,
logged household spending, the opening income reference, suburban occupancy,
and regeneration of the cumulative reports from a completed sweep.

## Version 0.38.0: incremental renovation valuation

All 241 tests passed. The regression verifies that a $4,000 project adding
$10 per month to a $900 net rental margin fails at the standard discount
rate once two months of downtime are included. A 900-unit, 120-month batch
completed all three policies. An audit verified positive incremental monthly
net rent and positive NPV after cost and downtime for every renovation,
together with sufficient cash at each start. Archived runs missing the
valuation setting retain their original calculation on replay.

## Version 0.37.0: opening income reference and suburban surplus

All 240 tests passed. The matched 900-unit batch at 5% potential immigration
and 50% information completed three 360-month runs in 51.7 seconds.
All policies used an opening city reference of $6,885.50 throughout the
constant-dollar runs. An independent reconstruction verified suburban utility,
tenant willingness to pay, and owner cash profit across 763,235 household-months.
Suburban spending was positive in each of those comparisons. The audit also
revalues each household's outside option at the common opening suburbs quote
as a sensitivity check. Outputs are in `save/policy_sweep_900_20261118T161658_189577Z`.

## Version 0.36.0: fixed monthly nonhousing expenses

All 236 tests passed. A 900-unit, 12-month batch completed under all three
policies with the $300 expense. All 19,372 resident-month records reconciled
to income minus rent minus $300, with positive remaining spending. An
independent inversion of logged utility reproduced every run's tenant surplus.
The first 12 months of an archived buyout run also matched its recorded
outcomes with the zero-expense replay default.

## Immigration and information sweep

All 230 tests passed. The 900-unit sweep at seed 123 completed all 48
conditions, each for 360 months, in 775 seconds. The audit verified
the complete grid, stabilization shares, ten-unit random portfolios,
matched opening leases, fixed information scores for incumbents and entrants,
arrival totals, and all three surplus matrices. An independent calculation
reconstructed tenant willingness to pay from 11,595,550 settled
resident-months and reconciled owner profit to the cash histories.
The outputs are in `save/policy_sweep_900_20261118T084659_225746Z`.

## Version 0.35.0: portfolio size, maintenance reviews and quality plots

All 228 tests passed. The shared 900-unit comparison completed all three
360-month scenarios in 118.19 seconds. It started with 540 households and
90 landlords with ten units each. Opening asks equal five times the
quality-scaled base maintenance. The audit reconstructed all assessments
from the standing leases at months 0, 12, …, 360, using the newly observed
quality at each review. Surcharges changed only at those reviews. The
reported quality series and landlord maintenance charges matched all
974,700 apartment-month records. A preceding saved run also produced the
new figures from its apartment histories. The comparison is in
`save/comparison_20261118T081254_958112Z`.

## Version 0.34.0: starting quality and staggered deterioration

All 225 tests passed. The standard 900-unit comparison completed all three
360-month scenarios in 129 seconds with the same starting city. Starting
quality averaged 5.09 on the new 3–7 range. The audit checked each unit's
scheduled deterioration events and confirmed that its renovation eligibility
date matched the previous comparison. In each scenario, units came due for
deterioration every month, with a maximum of 15 in any month. Previously, all
900 units came due in months 120, 240, and 360. The data, audit, and plots are
in `save/comparison_20261118T075228_641903Z`.

## Version 0.33.0: tenant moving expense and stronger attachment

All 222 tests passed. Moving-cost checks covered income scaling, the 24-month
cutoff, renewals and candidate entry, suburban benchmarks, and both scalar
and batched forecasts with changing buyout income. The standard 1,000-unit
buyout scenario completed 360 months in memory with the new 0.5 attachment
maximum, with affordable leases and monthly cash plus escrow reconciled.

## Version 0.32.1: large-city performance and scaling

All 217 tests passed. Batched searches preserve the original utility and monthly
discounting arithmetic. During fixed-desirability month-zero reconsideration,
only the affected composition counts need updating after a relocation; income
and other neighborhood statistics are fully refreshed between passes. A same-seed
1,000-unit check against the saved v0.32.0 buyout run matched the complete initial
state, all 360 months of metrics, and final state exactly.

The [scaling checklist](scaling.md) records fixed quantities and the ratios used
for the 9,000-unit run. All 360 months and 22 PNG/PDF files were saved under
`save/20261118T055136_790137Z_buyout_reset_seed123`. The run took 2,008.01 s
and the outputs occupy 5.01 GB. The accompanying audit verified 5,400 opening
households, 4,500 stabilized units, 16,200 immigrant candidates, unchanged
settings apart from the larger input city, and monthly landlord cash accounting.

## Version 0.32.0: expanded histories and figures

All 216 tests passed.

The standard buyout scenario completed 360 months in
`save/20261118T051802_457000Z_buyout_reset_seed123` and produced both PNG and
PDF for 11 figures. A saved-data audit checked all 361,000 apartment records,
303,596 tenant records, and 361,000 owner records. Resident records matched
the occupied unit, tenant ID, and regulation status by month. Owner cash plus
escrow reconciled to net income after expenses for each landlord-month, and
all opening cash flows were zero. Every emigrant had one terminal record.

Group and unit-type income series matched the resident histories. The
renovation plot's counts and spending matched the individual starts
(1,377 stabilized, 1,382 unregulated). Both age and group composition maps
contained 600 households at month 0 and 920 at month 360; the commute map used
the saved 100-route matrix. Initial neighborhood desirability ranged from
4.354 to 5.532, matching 5 plus twice the log of the current local/city income
ratio. The plotting fallback also reconstructed type-specific renovation
starts and initial income groups from a saved v0.31.1 run.

## Version 0.31.1: matched comparison with 50% stabilization

All 214 tests passed. The standard three-scenario comparison at seed 123
completed in 141.76 seconds and saved its data and plots in
`save/comparison_20261118T045106_282082Z`. The three resolved configurations
matched apart from the scenario selector, and the initial state files were
byte-identical. The comparison used the active 1,000-unit, 600-household city
for 360 months with the information, renewal, and buyout settings of v0.31.0.
The reserved eligibility subset contains exactly 500 unit IDs. All 1,080,000
saved apartment-month rows showed those same units regulated in both
stabilized scenarios and zero units regulated in free market. The detailed
audit is in the experiment's `analysis/config_alignment.json`.

## Version 0.31.0: information scores and 20-year buyout terms

All 213 tests passed. Focused checks cover seeded scores for original agents
and entrants, fractional sampling without replacement, latest signed comparable
selection including renewals, the no-observation fallback, renewal at expiry,
cash-limited differential bids, the tenant's payout-term utility comparison,
and exact replay of the new CSV and event outputs.

All three active scenarios completed 360 months in memory from the same
600-household initial city at seed 123. Monthly landlord cash plus escrow
reconciled with rent receipts, maintenance, renovations, and buyout costs.
The buyout scenario completed 1,822 deals at expiry; each 240-payment stream
had present value equal to its settlement. Neither other policy made buyouts.

## Version 0.30.1: behavior-preserving performance refactor

All 207 tests passed. New tests compare the prepared forecast against the
original monthly evaluator across overlapping income streams, payment
expiration, affordability, and buyout bargaining.

The active configuration and economic rules are unchanged. Prepared tenant
forecasts reuse income and attachment paths within each decision. Built-in
utility and commute costs are constant between known income-stream boundaries;
each month's attachment and discounted sum retain their previous arithmetic.
Custom decision rules continue to use their existing evaluation path.
Neighborhood calculations and owner reporting reuse grouped inputs without
moving any refresh or decision to a different phase.

Three matched 360-month runs at seed 123 used the same initialized 1,000-unit,
600-household city. SHA-256 fingerprints match for the full initial state, every
month's events and metrics, and all three final city states. Wall time in the
simulation loop, excluding report generation and check hashing, was:

| Scenario | Before (s) | After (s) |
| --- | ---: | ---: |
| Free market | 41.72 | 8.96 |
| Stabilized | 31.66 | 8.06 |
| Stabilized with buyouts | 54.24 | 9.61 |

Shared initialization took 8.13 s before and 5.20 s after. A separate shorter
36-month buyout run using the normal save pipeline took 9.52 s before and
4.18 s after, excluding initialization. Data files were byte-identical,
including all CSVs, the event log, and initial/final snapshots. Both produced
the same 14 standard PNG/PDF outputs.

See [Baseline assumptions](baseline-assumptions.md) for inherited choices and
the proposed mechanics changes kept separate from this refactor.

## Version 0.30.0: starting/final neighborhood composition maps

All 204 tests passed (`python -m unittest discover -s tests -q`).

Every standard run adds `plots/neighborhood_composition.png`, PDF and CSV.
Four new regression tests check actual lease-based demographic counts, exclusion
of unleased/archived households, missing group labels, empty neighborhoods,
saved grid locations, wedge proportions, group colors, legacy display grids,
starting/final dates, exact CSV values and agreement with saved neighborhood
metrics. Standard CLI/output tests also require both image formats and manifest
registration, including runs inside policy comparisons.

Maps were rendered from the three existing v0.28.1 scenario histories into
`save/neighborhood_maps_20261116T215512_130794Z`, preserving the archived runs.
No new 360-month simulation was run for these previews. Each has nine starting
and nine final cells. The initial total is 600 households in each scenario;
final totals are 885 free market, 907 stabilized and 830 stabilized with buyouts.
Every final cell's A–D counts and total exactly match `neighborhoods.csv`, and
nonempty cell shares sum to one. The buyout map was visually inspected for
legible percentages, grid alignment and consistent date/group colors.

## Version 0.29.0: staggered initial renovation eligibility

All 200 tests passed (`python -m unittest discover -s tests -q`).

Initial eligibility is independently uniform over months 1–120 by default, with
the range following the configured cooldown. The separate first-eligibility
field leaves actual renovation history empty until work starts. Four new
regression tests cover the distribution, configurable interval, identity/seed
reproducibility, iteration-order independence, saved-date preservation, first
eligibility enforcement, cash constraints, subsequent cooldowns and legacy opt-out.
The existing cash-accounting integration test now enables randomized timing and
checks exact saved-run replay, recorded eligibility and funded starts.

For the active 1,000-unit baseline at seed 123, every month from 1 through 120
has at least one eligible unit; the average initial wait is 60.062 months.
The ten successive 12-month bands contain 101, 111, 96, 96, 108, 106, 86, 97,
86 and 113 units. Opening landlord cash remains zero. Fully initializing the
baseline with randomization enabled and disabled housed the same 600 households
and produced identical city states after excluding the new eligibility field.
These are eligibility dates, not guaranteed renovation dates. Scheduled quality degradation still
occurs every 120 months from month zero and may independently create common
changes in project incentives.

## Version 0.23.0: home attachment and tenant ages

All 167 tests passed. Seven new tests cover bounded age/tenure responses,
preserved tenure through renewal, zero attachment on relocation, future
attachment in city/suburbs and buyout comparisons, unchanged affordability,
synthetic adult-age initialization, arrival-age sampling, validation and replay.
The initial-price vectorization remains equivalent to the full forecast with
attachment enabled.

The standard 600-household, 10% immigration, 360-month run completed in 68.76
seconds in `save/20261116T162633_382697Z_buyout_reset_seed123`. Initial ages
averaged 42.40, using only age draws from the existing synthetic demographic
sampler; incomes and other preferences were preserved. An event-stream audit
verified tenure, age progression and bonus values for all 233,955 resident-month
records. Mean attachment was 0.1242, median 0.1390 and maximum 0.1995, below
the configured 0.2 cap. All 1,038 move-in records had zero immediate attachment.
Consumption and monthly cash/escrow and population identities passed. Utility
reconstruction including attachment matched to within 7.11e-15.

The run finished with 680 residents. A diagnostic monthly snapshot audit found
that removing attachment changed the best option in 11.83% of sampled profiles
and the city/suburbs ranking in 2.17%; these are ranking comparisons, not causal
migration rates. A bounded individual bonus does not guarantee a small aggregate
effect in the interacting model.

## Version 0.22.0: 600-household initial market and inflation caps

All 160 tests passed. The current CLI default is the new 1,000-unit,
600-household configuration with equal neighborhood desirability bases of 5,
income feedback starting in month 1, competitive month-zero price discovery,
and continuing stabilized caps linked to inflation. Tests cover vacancy-driven
repricing, unchanged month-zero cash/time, preserved original lease terms,
final-only comparables, vectorized valuation equivalence, delayed desirability
feedback, inflation-linked policy caps and exact replay.

The standard 360-month run completed in 82.66 seconds and is saved in
`save/20261116T160500_929907Z_buyout_reset_seed123`. All 600 initial households
were housed with zero landlord cash and desirability exactly 5 in every cell.
Discovery converged after 103 rounds. Initial mean rent was 1232.6955, with
stabilized mean 1218.6056 and unregulated mean 1265.0559. Month-one mean rent
was 1237.8708, a 0.42% increase. Month-12 mean rent was 1308.2581.

All 14,467 occupied stabilized review events respected the 3% legal ceiling;
the maximum individual review increase was 3%. There were 2,852 new stabilized
leases, for which buyout_reset still allows a market reset. Aggregate stabilized
mean rent is therefore not an individual renewal-cap statistic. The 600 final
month-zero lease records exactly matched the initial settled registry, original
1–12 month terms were preserved through reassignment, and no intermediate
trial rents entered the new initial comparables. All monthly cash/escrow and
resident-count identities passed. At 10% annual potential immigration the run
generated 1,800 candidates, finished with 880 residents, and had final city mean
rent 2446.00. Audit results are in analysis/initialization/audit.json.

## Version 0.21.0: nonlinear median-rent ratio

All 155 tests passed. New tests cover exact 0%,70%,95%,100% ratio targets,
monotonicity and bounds, actual occupied unregulated medians, exclusion of
vacant/stabilized quotes, absence of cumulative drift, immediate median-rent
response, floor overrides, missing-median fallbacks, parameter validation, output
graphs and exact replay. The default pricing mode is now median_ratio; old
saved configurations without a mode retain feedback mode.

The standard 10% annual potential-immigration scenario completed 360 months in
83.46 seconds in `save/20261116T154410_765041Z_buyout_reset_seed123`, with 900
initial residents. It generated 2,700 candidates, 1,096 entries and 1,051 exits,
finishing with 945 residents and 94.59% closing on-market occupancy. Final city
mean rent was 3614.88; final unregulated median was 3779.30. The pre-search
pricing median was 3779.10 and the curve ratio .71648, producing suburbs rent
2707.64. Differences between pricing and closing medians reflect search/moves
within the month, not a different definition of the pricing reference.

Independent event-stream reconstruction verified every observed pricing-time
unregulated median. Each monthly quote matched max(curve ratio times pricing
median, maintenance), and cash/escrow and resident-count identities passed.
Suburbs rent ranged from 1250.24 to 4374.04; the floor bound in 29 months.
All 301,498 resident-month records had a feasible suburbs benchmark. Pricing
and ratio graphs are saved as plots/suburbs.png and plots/suburbs.pdf, with
audit results in analysis/nonlinear_ratio/audit.json.

## Version 0.20.0: stronger spending sensitivity

All 148 tests passed. `spending_utility_multiplier` now defaults to 2.0, doubling
the coefficient on log(actual income minus actual rent) in both utility variants.
Tests verify doubled rent sensitivity with unchanged quality sensitivity, a
quality/rent ranking reversal, unchanged cash affordability, validation and exact
replay. Saved configurations lacking the field use 1.0. The utility-scale audit
was updated to read the saved spending weight.

The 10% annual potential-immigration run completed 360 months in 75.81 seconds,
saved in `save/20261116T152542_249658Z_buyout_reset_seed123`. It finished with
917 residents and 93.38% on-market occupancy. Final city mean rent was 4765.06;
final suburbs rent was 10241.42, compared with 8395.75 at spending weight 1.
Monthly population, cash/escrow accounting and maintenance floor checks passed.
All 304,333 resident-month utility scores were independently reconstructed with
maximum error 7.11e-15.

This adjustment did not solve excessive suburban rents. The city-occupancy
feedback continues raising them above 85% occupancy; the outside option becomes
infeasible once the quote exceeds its frozen reference-income budget. In this
run no resident had a feasible suburbs benchmark from month 306 onward. Price
and outside-budget assumptions therefore require attention independently of
the spending coefficient. Comparison results are saved under the run's
`analysis/spending_sensitivity` directory.

## Version 0.19.0: suburban maintenance floor and calibration check

All 144 tests passed. Four new tests cover the inferred reference-unit cost,
binding price floor, upward feedback above the floor, exact annual maintenance
inflation, a missing city occupancy signal, avoiding double-counted inflation,
cost overrides, parameter validation and saved-run replay.

The standard 10% annual potential-immigration scenario completed 360 months in
77.28 seconds in `save/20261116T151637_300168Z_buyout_reset_seed123`. Its floor
started at 991.8275 and reached 2407.4256 after 30 years. Every monthly quote
satisfied both the feedback formula and maintenance floor; the floor bound in
50 months. Minimum observed suburban rent was 1097.2274. Final suburbs rent was
8395.7518 and final city residents were 919. Monthly cash/escrow and population
identities passed independent recomputation. The floor prevents collapse toward
zero but does not prevent upper-price drift or fix the frozen income benchmark.

A static comparison of the initial 900 households, holding their actual housing
and all preferences fixed, found that 512 prefer suburbs at rent 2315.1161,
571 at the initial maintenance floor, and 618 at zero rent. These are preference
comparisons, not predicted migration counts. They show that most initial
households already prefer free suburbs under the current logarithmic utility;
remaining long-run residents are a selected population. Utility coefficients
were not retuned on the basis of this check.

## Version 0.18.0: monthly feedback and 10% potential immigration

Suburbs rent now rises above 85% on-market city occupancy, falls below it, and
is stationary at the threshold. The monthly multiplier is
exp(speed * (occupancy - target) / 12). All 140 tests passed, including a
reversibility test showing that equal opposite occupancy gaps cancel. The
direct occupancy-to-price curve was not adopted; the monthly feedback remains.

The 0.5% annual potential-immigration run is
`save/20261116T144332_900746Z_buyout_reset_seed123`, completed in 53.87 seconds.
Its suburbs rent increased in 2 months and decreased in 358, reaching 0.1816
at month 360. All 162,171 resident-month observations had a feasible suburbs
benchmark. Final residents were 424 and on-market occupancy was 53%.

The standard CLI run with `--immigration-rate 0.10` completed 360 months in
78.77 seconds, saved in `save/20261116T144746_030901Z_buyout_reset_seed123`.
Its initial state was byte-identical to the 0.5% run; the immigration-rate
override was the only economy configuration difference. It generated exactly
2,700 candidates, with 994 successful entries, 1,706 rejections and 951 exits.
Final residents were 943 across 992 on-market units (95.06% occupancy).
Final average occupied city rent was 3,816.69; suburbs rent reached a minimum
707.47 and ended at 3,186.04. There were 2,326 renovation starts.

Independent checks verified both runs' monthly feedback formulas, population
identities and landlord cash plus escrow accounting. Comparison CSV/JSON and
PNG/PDF charts are in the 10% run's `analysis/immigration_comparison` folder.
The 85% threshold is a price-change condition, not an enforced equilibrium.

## Utility-scale audit of the repeated 0.17.0 base run

`scripts/audit_utility_scale.py` reconstructed all 191,635 resident-month utility
scores in `save/20261116T041429_801364Z_buyout_reset_seed123`; maximum absolute
error was 3.56e-15. Outputs are in that run's `analysis/utility_scale` directory.
It compared 1,200 sampled resident profiles at months 1,12,60,120,240,360 against
incumbent housing, currently available listings and the suburbs. These are
closing-state monthly ranking counterfactuals, not observed search decisions,
limited-search replays, or full-horizon migration effects.

Removing spending, quality, neighborhood or commuting changed the best feasible
option in 72.7%, 59.8%, 43.9% and 45.8% of sampled profiles respectively. Removing
affinity changed city/suburbs preference in 29.75% of the 400 profiles where the
suburbs were feasible. Typical controlled changes range from +0.064 utility for
quality 5 to 6 to +0.9 for desirability 5 to 7 and +1 for affinity. A 1,000 rent
increase from 3,000 at income 6,000 changes utility by -0.264; commute 30 to 60
minutes changes it by -0.077 (alpha .35, theta .45, income at current city mean).
Large absolute log-consumption levels alone do not imply dominant choice effects.

The audit found an outside-option feasibility problem: the fixed reference
income is 5,754.39, while suburbs rent exceeds it in month 45. By month 47 no
resident's outside consumption is positive even including buyout installments;
at month 360 suburbs rent is 449,008.88. Only 12.2% of resident-month records
have a feasible suburbs option. Once infeasible, affinity cannot influence that
comparison. This concerns the feedback rule and fixed income benchmark, not
merely relative utility coefficients. No model parameters were changed by this
audit.

## Version 0.17.0

Generated landlords now start with zero cash by default, configurable through
`--landlord-cash`. The standard TOML points to the newly generated zero-cash
dataset; apartment, neighborhood and household inputs are byte-identical to
the preceding dataset. Previously each owner had 150,000 of opening funds.
Renovation NPV additionally subtracts discounted rent forgone during construction
at the unit's last contracted rent. This opportunity cost affects selection,
not upfront funding or actual cash accounting. Project events include cash
before and after the construction payment.

All 139 tests were covered by the full suite and focused recheck after updating
the legacy test's expected opening balance from 150,000,000 to zero. New tests
verify that zero cash cannot fund projects or future-rent spending, and that
forgone rent can reject a project whose delayed operating PV exceeds its
construction cost alone.

The corrected standard 360-month run completed in 58.90 seconds with graphs,
saved in `save/20261116T041001_424616Z_buyout_reset_seed123`. All 1,000 landlords
started at zero cash and all 900 initial households were housed. No renovations
started in months 1–5; six started in month 6. The run started 1,085 projects,
spending 22,293,598.39 in model currency units. An independent per-owner event
ledger verified cash availability and cash-after-payment for every project,
all final owner balances, every selected project's forgone-rent-adjusted NPV,
monthly aggregate cash/escrow accounting and resident-count identities.

## Version 0.16.0

All 137 tests passed. The default suburbs affinity standard deviation increased
from 0.2 to 1.0, with mean still zero. A focused economic comparison verifies
that affinity -1 can justify city rent 5,000 over suburbs rent 1,500 at monthly
income 6,000 and alpha 0.4 when quality, neighborhood and commute are equal.
Affinity +1 supports the analogous premium for the suburbs. Even extreme city
affinity cannot make rent equal to income feasible.

The standard seeded city's 900 initial residents had realized affinity mean
-0.01179 and standard deviation 0.97806. There were 134 draws at or below -1
and 130 at or above +1. Initialization housed all 900. These are intrinsic taste
thresholds, not counts of realized location choices. No additional full-length
simulation was required for this distribution-parameter change.

## Version 0.15.0

All 136 tests passed. Commuting is now a separate utility penalty, with actual
consumption and affordability determined solely by actual income and rent.
Coverage verifies finite utility and successful affordability checks even for
extremely long commutes, current-city-income normalization, active buyout income,
uniform income-growth invariance, configurable penalty switches, monotone buyout
valuations in the tested city/suburbs cases, and exact replay with immigration.

The standard 1,000-unit, 900-household, 1,000-landlord configuration successfully
initialized all 900 households and completed 360 months in 49.03 seconds,
including graphs. Output is in
`save/20261116T033830_883584Z_buyout_reset_seed123`. Initial workplace counts were
675 core tenant jobs and 750 core landlord jobs. All 135,913 resident-month
records independently satisfied income minus actual rent equals actual and
utility consumption, and their utility penalty matched the current-city-mean
formula. Monthly landlord cash plus escrow identities passed. The run finished
with 437 residents and a mean resident commute of 19.59 minutes. These are
implementation checks, not calibrated behavioral predictions.

## Version 0.14.0

All 134 tests passed. New coverage checks exact initial core workplace quotas,
balanced peripheral jobs, fixed symmetric network draws, edge-only adjacency,
core routing, suburban travel, the revised monthly commute-cost formula,
buyout-income effects, location utility, perceived affordability, unchanged rent
cash flows, entrant workplaces, parameter validation and replay with immigration.
Flow/replay fixtures use a smaller configurable commute multiplier to isolate
accounting and replay; formula tests use the requested 1.5 multiplier. Unrelated
legacy demographic tests disable the new commute mechanism explicitly.

The requested correction multiplies a 60-minute commute by (2080/12)*1.5 times
hourly salary, equal to 1.5 times monthly income. Applying the default 1.5
multiplier to the standard 1,000-unit, 900-household configuration prevents
month-zero clearing: 213 households have no feasible remaining unit even at the
maintenance/legal floors. No full default run was produced for this version.
The literal penalty is implemented; changing how nonpositive utility consumption
is represented requires a user modeling decision. This limitation is distinct
from the passing implementation and replay checks.

## Version 0.13.0

All 126 tests passed. The generator now defaults to quality Uniform(1,10),
maintenance 175 per quality point, and reference rents 500 peripheral / 1100
central per quality point. A paired seeded generation test verifies that doubling
quality while halving monetary coefficients preserves all initial rents,
maintenance costs and household inputs. Renovation tests verify full upgrades
respect the configurable ceiling and degradation respects the new floor of 1.

The standard 360-month run completed in 37.78 seconds, including graphs, saved in
`save/20261116T030407_995826Z_buyout_reset_seed123`. Initial mean quality was
5.6676 and final mean quality was 5.4866; 1,300 renovations started. All 360,000
apartment-month quality observations stayed within [1,10]. Every renovation
target, degradation decrement and monthly landlord cash/escrow identity was
independently checked. Prior saved cities retain their original quality scale.

## Version 0.12.0

All 123 tests passed. Renovation coverage includes the discounted perpetuity,
three-month local comparables (including completed initial matches), liquidity,
project ranking, exact construction durations, cooldown boundaries, lease-expiry
displacement, protected reservations, legal rent caps, degradation across all
states, maintenance scaling, cash conservation, automatic plots and exact replay.

The standard 1,000-unit, 900-initial-household, 1,000-landlord, 360-month run
completed in 31.60 seconds including graphs, saved in
`save/20261116T025717_072269Z_buyout_reset_seed123`. It started and completed
1,229 renovations: 127 one-point, 98 two-point and 1,004 three-point projects.
Total upfront spending was 68,037,214.46 in model currency units. All 3,000
decennial degradation events matched the configured decrement and floor.
Every apartment-month had a valid state; offline apartments had no tenants,
listings or maintenance payments. Monthly state counts, all completion dates,
120-month cooldowns, renovation spending totals, and landlord cash plus escrow
identities were independently recomputed from the saved outputs. Mean quality
changed from 2.8338 to 3.1700. These are seeded implementation checks, not an
empirically calibrated forecast.

## Version 0.11.0

All 112 tests passed, including suburbs feedback direction, neutral target,
monthly compounding, exclusion of withdrawn stock, missing-market behavior,
duplicate-update prevention, configuration validation, and effects on reservation
utility. The integration replay test enables dynamic suburbs pricing along with
preference variation and immigration and reproduces data, events and snapshots.

A standard CLI run using the 1,000-unit configuration with a 12-month override
saved data and all plots in `save/20261116T022336_278815Z_buyout_reset_seed123`.
Every monthly suburbs rent was independently recomputed from the logged pricing
occupancy and the configured exponential feedback formula. The initial suburbs
rent was 2315.1161 and the final quote was 2679.0435. The feedback is an occupancy
target, not a guarantee of equilibrium or an empirically calibrated supply curve.

## Version 0.10.0

The existing 103 tests and four new suburbs/preference tests passed. Checks cover
fixed, reproducible per-person draws; valid alpha/theta domains; fresh immigrant
tastes from unperturbed templates; configurable zero spreads; invalid parameter
rejection; and affinity reversing the city/suburbs ranking without changing city
utility. The saved-run integration test now enables preference variation and
immigration and verifies identical data, events, and snapshots on replay.

Defaults are preference log-space spread 0.1, suburbs affinity mean 0, and
suburbs affinity standard deviation 0.2. These are provisional behavioral
parameters, not calibrated estimates. Existing saved configurations default to
zero perturbation/affinity spread for compatibility.

## Version 0.9.0

All 103 unittest tests passed. Coverage includes the nine-cell grid, current
resident income references, buyout-inclusive preference weights, neutral empty
neighborhoods, invariance under uniform income growth, monotone buyout valuation,
parameter validation, and saved-run replay of neighborhood data and maps.

The standard 1,000-unit, 900-household, 1,000-landlord CLI run completed 360 months
in 37.26 seconds, including data and graphs. Its output is
`save/20261116T012848_178762Z_buyout_reset_seed123`. All 3,240 neighborhood-month
records were independently checked against the current-city-mean desirability
formula. Population-weighted neighborhood incomes matched city mean income;
resident-count and landlord cash/escrow identities also passed. Initialization
housed all 900 households; final resident count was 445. These seeded results
are implementation checks, not empirical calibration.

## Version 0.8.0

All 94 unittest tests passed. Initialization now clears all requested households
into city apartments through month-zero vacancy discounts bounded by maintenance
and legal floors, without an outside option, extra clock ticks or cash settlement.
Tests verify 900 residents in a 1,000-unit city, no outside cohort or pending moves,
and exact replay. Additional coverage verifies frozen terminal migration records,
no post-exit income/age/annuity updates or events, removal of rejected entrants,
zero maintenance charges while withdrawn, and re-entry strictly above current
potential maintenance cost with a fresh listing/review clock.

The standard 360-month CLI run started with exactly 900 residents and no archived
outside cohort. It finished with 668 residents: 121 successful immigrant entries
and 353 exits. The outside source generated 135 potential arrivals; 14 rejected
candidates were archived. Final archives contained 353 emigrants and 14 rejected
entrants, all absent from the active agent dictionary. No archived household had
CSV rows or events after its terminal month. The run finished with 113 withdrawn
units and recorded 2,032 re-entry events. Every withdrawn apartment-month had zero
maintenance_paid; aggregate and landlord cash accounting and resident-count
identities were independently checked. Runtime was 30.44 seconds including graphs.
Population charts now explicitly include the month-zero resident count and label
cumulative archives as departure records, not as a finite outside population.

## Version 0.7.0

All 89 unittest tests passed. New coverage verifies cost-covering renewal increases,
unregulated nonrenewal at expiry, same-month forced relocation or exit, preservation
of source IDs and population accounting, anticipated nonrenewal reservations, no
early termination, binding stabilized-cap exceptions, rejection of below-floor new
leases, and forward quotes covering known monthly maintenance inflation.

The standard 360-month, 1,000-unit/900-initial-household CLI run completed in 29.78
seconds. An independent audit checked all 145,456 listing/review offers and 3,426
initial/subsequent lease starts. All below-cost actual quotes were protected by
binding stabilized legal caps; every new lease covered contemporaneous maintenance.
Monthly cash-plus-escrow and resident-count identities also passed, and no displaced
household remained unprocessed. The run recorded 34 forced within-city moves,
16 total exits, 123 immigrant entries, 240 withdrawn units and 513 final residents.
Final monthly new-lease average rent was 4,090.35; the minimum monthly average over
the run was 439.37. The initial/subsequent lease audit count includes month-zero
leases; monthly new-lease output continues to exclude those initial matches.

## Version 0.6.0

All 81 unittest tests passed. Added checks cover effective annual maintenance
inflation applied monthly, withdrawn-unit costs, fractional immigration counts,
sampling frozen initial household attributes without buyout streams, correct arrival
ages, a separate immigration RNG, immediate entry-pool participation, the outside
benchmark and affordable reservation utility for poor households, actual outmigration,
CLI rate overrides, legacy archive defaults, dynamic-household replay and automatic
population/migration/cost graphs.

The standard CLI completed a 360-month, 1,000-unit/900-initial-household run with
the new defaults in 28.60 seconds including graphs. The fixed benchmark used mean
starting income 5,726.53, input rent 3,324.78 and quality 2.83379. Initial matching
housed 406 households. Exactly 135 potential immigrants were generated and all
entered; three households emigrated, leaving 538 residents and 497 outside households.
There were 306 withdrawn units. Every unit's month-360 maintenance cost matched its
starting cost times 1.03^30, and monthly cash-plus-escrow balances and population
identities were independently checked. These are seeded model outcomes, not calibration.

## Version 0.5.2

All 73 unittest tests passed. Every run, including explicit output_dir calls and
individual experiment runs, now receives a timestamped child folder. A regression
test freezes the clock, saves twice into the same existing parent, and verifies
distinct folders, collision suffixing, preserved previous data and unrelated files,
and complete data/graphs in both folders. CLI tests verify timestamped single-run
and experiment paths and their manifests.

## Version 0.5.1

All 72 unittest tests passed. Every saved Simulation.run() now renders the standard
three-panel rent figure as PNG and PDF. CLI tests verify that single runs and
experiments produce data and graphs without --plot, including per-run graphs and
combined comparison figures/tables. Replay and empty-city tests also run through
automatic graph generation. An injected rendering failure verifies that completed
simulation data are retained and the manifest reports visualization failure rather
than claiming successful completion. Graphs were also generated for the saved
1,000-unit, 900-household, 120-month initialization-check run.

## Version 0.5.0

All 70 unittest tests passed. Month-zero matching tests cover initially empty inputs,
affordable utility-based choices, randomized ordering, reproducibility, all initial
terms 1–12, subsequent 12-month leases and renewals under all policies, future arrival
dates, unmatched households remaining outside, no initialization cash settlement,
and byte-identical replay of state/events/agent tables without matching twice.
Initial leases are excluded from monthly new-lease series and market estimates.

A 1,000-unit, 900-household, 1,000-landlord city with default qualities 0.5–5.0
completed month-zero matching and 120 later months. Initialization matched 685
households; 215 remained outside under the existing one-attempt search rule. All
initial matches were affordable, all initial review months were 1–12, and landlord
cash was unchanged during matching. Initialization took 0.252 seconds and the saved
120-month run took 10.117 seconds in the local environment. The run finished with
685 occupied units and 69 withdrawn units. Saved monthly cash-plus-escrow balances
were independently checked against operating profit net of buyouts and turnover costs.
These seeded synthetic counts do not imply guaranteed initial occupancy or calibration.

## Version 0.4.0

All 63 unittest tests passed. Added checks cover configurable quality bounds,
maintenance proportional to quality, strict below-cost withdrawal, break-even
listings, protection of occupied/stabilized/reserved units, active versus physical
vacancy metrics, continued ownership costs, blocked leasing of withdrawn units,
and saving/replaying withdrawal state. Population-size regression tests use explicit
income bounds sufficient for the widened quality range; initial affordability
validation remains in place rather than silently changing income or rent draws.

Three additional 120-month checks used a newly generated 50-unit, zero-tenant city
with qualities in the new 0.5–5.0 range. All free-market units eventually withdrew;
under either stabilization policy, only the nine unregulated units withdrew and
41 stabilized units remained active. Monthly landlord cash accounting passed,
including the case of zero active supply and an undefined market vacancy rate.

## Version 0.3.1

All 56 unittest tests passed, including Census B25007 age-band boundaries, exact
realized demographic income means with nonneutral age profiles, preservation of
the income floor, empty/singleton groups, zero-tenant demographic generation,
age-band logging and archiving of age-by-demographic summary tables. Demographic
generation and three policy runs remain covered by the integration tests.
The lognormal shape parameters, existing floor, age shares and neutral age-income
profiles are illustrative rather than newly calibrated Census estimates.

## Version 0.3.0

Validated on 2026-11-14 with Python 3.13.15 in the project environment.
All 52 unittest tests passed. Added regression coverage includes exact initial
population counts, zero/one-apartment cities, header-only agent tables, custom-city
replay without source CSVs, existing income streams and listing state, preservation
of entity iteration order, vacancy markdown compounding and resets, and the shared
search pool with full-Bid destination selection followed by destination-specific Ask.
Tests also cover competition between buyout and ordinary reservations and execution
or cancellation of next-month ordinary moves.

Nine 36-month demo runs completed (all three policies, seeds 123–125), with individual
and comparison PNG/PDF plots. Every run replayed with byte-identical aggregate,
agent, lease, event and state files. Independently recomputed occupied rent averages,
new-lease averages/counts, tenant income/budget identities, and landlord cash plus
escrow balances agreed with the saved tables.

Three additional 180-month small-city runs, one per policy, passed state and cash
accounting checks. With H=120, the buyout/reset run completed two buyouts and both
income-stream expirations. A zero-apartment, zero-tenant city ran and plotted
successfully. These checks verify implementation, not empirical calibration.

The results below and bundled demo folders describe the previous version. Revised
search timing and vacancy markdowns change simulation outcomes; historical counts
are not expected to remain unchanged.

## Version 0.2.0

Validated on 2026-11-14 using Python 3.12.14, NumPy 2.3.5, pandas 2.2.3,
SciPy 1.17.0 and Matplotlib 3.10.8 on Linux. Required Python version: >=3.11.

## Automated tests

`python -m unittest discover -s tests -v`: 36 tests passed.

Tests include:

- Conversion of 7% effective annual rate to its monthly equivalent.
- Present value of all 120 payments independently summed back to the buyout.
- Zero-rate annuity B/M and invalid-rate/duration rejection.
- Tenant Ask checked against closed-form log-utility solutions at H=1,36,240.
- The same rate used for landlord cash-flow PV and tenant utility discounting.
- Execution adds the income stream once; reservation/cancellation adds none.
- Overlapping streams and exact expiration, including after leaving the city.
- Forecasts account for payment expiration and next-month execution.
- Income-minus-rent budget and base-income shocks that leave payments fixed.
- Landlord cash plus escrow conservation, net of rent/operating/buyout/turnover flows.
- Annual caps, turnover resets, reservations, atomic failures, reproducibility,
  saved-run replay, aggregate means, log completeness and failed-run retention.
- Six tests for demographic generation and integration with all three policies.

## End-to-end checks

Three policy runs completed 36 months each with the unchanged 120-apartment demo
inputs, 7% annual discounting and 10-year buyout payouts. Every saved month's
occupied-unit counts and requested rent averages were independently recomputed
from apartment and new-lease records. PNG and PDF plots were generated.

| Scenario | New leases | Completed buyouts |
|---|---:|---:|
| Free market | 115 | 0 |
| Stabilized | 137 | 0 |
| Stabilized with buyouts/reset | 61 | 1 |

These counts describe this seeded synthetic experiment; they are not policy findings.

A separate 130-month small-city integration run with forecast H=120 completed one
buyout and one expiration. All 1,040 tenant-month records were checked against the
executed payment schedules: active annuity income, base+annuity income, and
income-rent=other spending. The expiration occurred at the recorded end month.
The H=120 setting was a test configuration; bundled run TOMLs retain H=36.

A CLI override check used annual rate 0.05 and payout duration 5 years and verified
both effective values in config_resolved.json. Both single-run and experiment
commands accept the new flags. Old 0.1.0 saved runs require their original code;
they are not silently migrated to a different economic specification.

## Limits

These checks verify implementation and outputs. They do not empirically validate
behavior or calibrate demographic/market parameters. Forecasts hold base income,
rent and neighborhood attributes fixed and account for known income-stream dates;
they do not solve a forward-looking equilibrium with future moves. Forecast H,
payout duration N and simulation length are separate configuration parameters.
