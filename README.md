# Rental housing agent-based model

A runnable, modular Python research prototype for monthly landlord–tenant interactions.
The city and its housing contracts are synthetic. The model uses published demographic inputs and compares simulated outcomes with NYC renter-household survey estimates.

The [illustrated model walkthrough](docs/diagrams/rental-market-model.pdf) follows the monthly schedule, landlord decisions, household search and bargaining, and the welfare accounts for the four policy settings.

[Current landlord decisions, forecast validation and opening-city audit](docs/landlord-profit.md) · [Historical version 0.43 economic review](docs/economic-review-implementation.md)

## Install and run

The current baseline starts listings at five times quality-scaled base
maintenance, using a $200 base parameter. Month-zero initialization selects 540 households that choose the city over the
suburbs, using the same candidate distributions as later immigration. Opening
quotes stay fixed while willing residents are selected. Price markdowns occur
during simulated months. The current baseline uses constant dollars: maintenance inflation, automatic base
income growth and stabilized annual rent increases are all zero. It starts with
900 opening rentals plus 900 units in an alternative use, with 100 of each in
each of nine neighborhoods, 90 landlords and a 360-month horizon.
The seeded initialization randomly assigns ten units per landlord through
`run.units_per_landlord`. If needed, a final landlord holds the leftover units.
Each landlord also holds ten randomly assigned reserve rights. A unit first enters
when its estimated 240-month discounted rental profit exceeds the value of keeping it in its alternative use. Potential immigration remains 10% of the initial
household count per year. [Reserve supply](docs/model.md#reserve-supply)

`economy.monthly_nonhousing_expenses = 300.0` sets the fixed monthly expense
per household. Spending utility uses the income left after paying rent and
that expense, and affordability requires positive spending.

After initial matching, maintenance adds 15% of the mean rent on active leases
in the same neighborhood within one quality point. Both stabilized and
unregulated rents enter this mean. Set `economy.maintenance_rent_share` for
the percentage and `economy.maintenance_rent_review_years` for the interval
(default one year). The surcharge stays fixed between reviews. A unit without
comparable leases retains its previous surcharge, or starts at zero.

Run the three policies from one identical matched month-zero city:

```bash
python scripts/run_experiments.py
```

For one comparison with the sweep's policy shares and the usual individual information scores, use `python scripts/run_experiments.py --sweep-coverage --immigration-rate 0.05`. This sets annual potential immigration to 5% and stabilization to 100% with buyouts, 50% with perpetual stabilization, and 0% under the free market.

The comparison runner uses up to three policy workers per seed by default. Each worker receives its own copy of the opening city. Use `--workers 1` for serial execution, or `--workers 2` to limit concurrent memory and disk use.

Use `python scripts/run_experiments.py --four-policies --immigration-rate 0.09 --workers 4` for one matched four-policy comparison at 9% annual potential immigration. It includes the free market, 50% perpetual stabilization, 100% stabilization with buyouts and vacancy resets, and 100% perpetual stabilization without buyouts. The last policy is also available to individual runs as `--scenario stabilized_full`. Its rent cap follows the unit across tenant turnover, including reserve units after their first lease.

Standard reports exclude the first 120 settlement months. In a 360-month run, welfare, event counts and period averages use months 121–360 inclusive. Final outcomes use month 360. A final-120-month table uses months 241–360. The setting is `run.report_burn_in_months`. A run that ends during settling has no reportable outcomes. Raw monthly, agent and event histories retain the complete trajectory for replay and audit. Opening counts and diagnostics describe initialization separately.

To rebuild a saved seed sweep’s reports from its histories, use `python scripts/refresh_seed_reports.py SWEEP_FOLDER`.

For a comparison of two independently drawn populations across immigration rates, run

```sh
python scripts/run_seed_sweep.py --seeds 73129 95843 --immigration-rates .03 .05 .07 .09 .11 .13 --months 360
```

Each seed redraws the opening applicant demographics and incomes and controls simulation randomness. All rates and policies for that seed use the same opening households and leases. Each four-policy batch saves the standard histories, welfare accounts, and graphs. The timestamped sweep folder adds a 48-run summary for this grid and a paired CSV showing both outcomes and their difference. The CSV reports occupancy differences in percentage points. The chart shows the percentage change in each outcome relative to the first seed, with N/A for a zero baseline. Occupancy uses admitted rental stock. Welfare sums the reporting period.

For variation across 15 random seeds at 7% immigration, use `python scripts/run_seed_sweep.py --random-seeds 15 --buyout-vs-market --months 360 --immigration-rates .07 --parallel-batches 3 --workers 2`. This pairs the free-market and 100%-stabilized buyout policies within each seed. The seed list is saved in `sweep.json` and can be supplied again with `--seeds`. The seed comparison figures use one grid with policies on rows and outcomes on columns. When a sweep includes multiple immigration rates, each policy has one row per rate. Each cell in `seed_variation.png` shows 100 times the sample standard deviation divided by the arithmetic mean across seeds for that policy and rate. The companion CSV includes the mean, sample standard deviation, seed count, and percentage for all four metrics.

Two-seed four-policy sweeps also save two CSVs for the final 120 months, restricted to months after the settling period. Each has one row per policy and immigration rate, with both seeds and their equal-weight average. The welfare table sums monthly consumer surplus, producer surplus, and their total. The housing table averages monthly occupied contract rent, available listings as a percentage of occupied units plus available listings, and the mean quality of all admitted rental units. Each month has equal weight.

The sweep also saves a stacked surplus chart in PNG and PDF. Each policy has one bar per annual immigration rate. The two colors show consumer and producer surplus averaged across seeds, and the labels give their sum in millions of dollars. To redraw the chart from a saved table, run `python scripts/plot_sweep_surplus.py path/to/welfare_months_241_360.csv`.

The same folder contains `average_rent_months_FIRST_LAST.png` and its PDF. Each line shows one policy’s mean monthly rent on occupied leases across immigration rates, averaged over the final 120 months and both seeds. The free-market scatter plot (`free_market_rent_vs_vacancy_months_FIRST_LAST.png` and PDF) shows one rent–vacancy pair per seed-month and a diamond at the mean for each immigration rate. Vacancy counts unoccupied units currently offered at a posted asking rent. Withdrawn, renovating, reserved and otherwise unavailable units are excluded. Its companion CSV contains the plotted monthly observations.

For a single-policy 3D welfare surface, run `python scripts/run_welfare_surface.py --scenario buyout_reset --seed 73129 --information-scores .2 .4 .6 .8 --immigration-rates .05 .07 .09 .11 --surplus-window 241 360`. Use `--config` to select the applicant population. The runner sets landlord and tenant information to the same fixed value before matching and reuses that opening city at all immigration rates for that score. Each point sums the standard consumer and producer surplus accounts over the selected months. A timestamped folder contains the full runs, plotted values in `welfare_surface.csv`, and the surface in PNG and PDF. Use `--report-only FOLDER` to regenerate it from the saved runs.

To run the immigration and information sweep, use
`python scripts/run_policy_sweep.py --units 900`. It runs all three policies
for every combination of 1%, 3%, 5%, and 7% annual potential immigration
and 25%, 50%, 75%, and 100% tenant and landlord information. It writes
individual runs, five comparison figures, consumer surplus tables, and
social surplus matrices into one timestamped experiment folder. See
[the sweep settings and accounting](docs/policy-sweep.md).

To fit one baseline to NYC vacancy, mobility, rent and owner operating margin,
then compare welfare under four policies on held-out cities, run
`python scripts/run_joint_calibration.py`. The experiment includes the matched
100% vacancy-reset control with buyouts disabled. [Experiment design and outputs](docs/joint-calibration.md)

The optional listing-price experiment estimates a landlord's vacancy wait from
local inventory, current and prior prices, and listing ages. It tests opening
markups and delayed markdowns on matched cities.
[Forecast regression and quote schedules](analysis/local_landlord_forecasts/README.md#listing-pressure-regression-and-quote-schedules)

For each completed buyout, the welfare ledger credits the household with the
full settlement and debits its landlord in the same month. The tenant's
housing valuation and buyout receipt are available as separate columns in
`tenant_surplus.csv` and `monthly_surplus.csv`.

By default, `run.initial_stabilized_share = 0.50` designates exactly 450 of the
900 opening rentals and 450 of the 900 reserve units to be stabilized. In the ordinary comparison both stabilized policies use the same seeded
subset; the free-market policy regulates none. Use `--initial-stabilized-share`
to change the fraction, or set the TOML value to `"input"` to keep the flags
from a supplied city. With buyouts, stabilized rent can reset on a new lease;
without buyouts, the zero cap also applies across turnover. The 7% discount
rate is a real discount rate, not price or wage inflation.

Each experiment creates a timestamped folder containing the three standard run
folders, `summary.csv`, `experiment.json`, rent comparison graphs and population/
transaction/withdrawal comparison graphs. The manifest records shared initialization,
policy timing and total runtime. The summary records the initial eligible and
regulated unit counts for each scenario. Each run still includes its full data
and graphs.


Python **3.11 or newer** is required. Unzip this folder, then open a terminal inside it.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python scripts/run_simulation.py
```

On Windows PowerShell, use `py -3 -m venv .venv`, then
`.venv\Scripts\Activate.ps1` in place of the first two commands.

Compare all three policies using the larger example:

```bash
python scripts/run_experiments.py --config configs/demo.toml
```

This creates a new `save/comparison_<timestamp>/` folder containing a separate run
for each policy, individual plots, and a combined comparison. Existing runs are never
overwritten. The exact folder is printed in the terminal.

For multiple independent replications:

```bash
python scripts/run_experiments.py --config configs/demo.toml --replications 10
```

Seeds are `base_seed + replication_index`, with the same seed and input population
used across all policies within a replication. Policy divergence can change which
draw is consumed by which agent; this is matched seeding, not fully coupled random events.

## Configurable buyout income

The simulator does not track tenant savings or wealth drawdown.
Buyouts purchase equal monthly income payments for a configurable duration.
The active baseline uses a 7% effective annual discount rate and 20 years
(240 payments). Landlords independently value 20 years of additional rent.
The same discount rate is used by tenants and landlords.

```bash
python scripts/run_simulation.py --buyout-landlord-years 20 --buyout-payout-years 20
python scripts/run_experiments.py --buyout-landlord-years 20 --buyout-payout-years 20
```

The flags override TOML. The exact effective settings are saved in every run.
At the active defaults, a 10,000 buyout adds 76.24 per month for 240 months.
See [docs/income_revision.md](docs/income_revision.md) for equations, timing,
configuration migration and the separate decision-forecast horizon.

Standard initialization draws A–D with equal probabilities, adult ages from
Census 2024 population shares, and lognormal income weights shaped by ACS age
medians. Group-specific means and dispersions remain configurable synthetic values.
Each nonempty demographic's generated base-income mean matches its configured
income_means value. Parameters remain illustrative until calibrated; see
[docs/demographics.md](docs/demographics.md).
Do not apply the previous demographic add-on over this revised full project.

## Neighborhood grid and income-sensitive preferences

The working 1,000-unit configuration now uses nine square cells in a 3-by-3 grid:
N1 N2 N3 on the first row, N4 N5 N6 on the second, and N7 N8 N9 on the third.
All nine cells start with base desirability 5. N5 at (1,1) remains the job core. New city
generation defaults to this layout. Existing small example/demo inputs are retained
as legacy fixtures; the working configuration points to the new grid9 input folder.
The center uses the configured maximum input reference rent (1,100 by default),
and all peripheral cells use the configured minimum (1,000). Subsequent estimates
still come from each neighborhood's completed leases.

For populated neighborhood n, current desirability is:

    base_desirability[n] + neighborhood_income_effect *
        log(current_neighborhood_mean_income / inflation_adjusted_opening_city_mean_income)

The neighborhood mean uses current residents' total monthly income, including buyout
streams. The reference uses the month-zero city residents' mean income and compounds
with global inflation. At zero inflation it stays at the opening value. Empty cells
retain their base score.
The active coefficient is 2.0. The final month-zero selection checks each household against the populated neighborhood scores and saves those scores in the initialization data.
Scores and reference weights refresh before decisions and after moves for settlement
and output, with one frozen snapshot within each search/negotiation round.

The income_sensitive utility component multiplies quality and neighborhood
coefficients by (tenant_total_income / inflation_adjusted_opening_city_mean_income) raised to
income_preference_sensitivity (1.0 in the active baseline).
Setting either income effect to 0 disables that effect. At average income, coefficients equal
the household's reference alpha/theta. Buyout payments affect the numerator too.
Common nonnegative quality/desirability premiums preserve monotone buyout utility;
see docs/model.md for the exact utility equation and normalization.

neighborhoods.csv records every cell's coordinates, base/current score, resident
count, local/city income means and rent each month. Automatic neighborhoods.png/PDF
maps compare neighborhood scores and incomes in the first and last reporting months.

Every run also saves `plots/neighborhood_composition.png` and `.pdf`: two maps
with one fixed-size pie per neighborhood for first-reporting-month and final ethnic
composition. Groups A–D keep the same colors across dates and scenarios. Each
cell shows its resident household count; empty cells are marked explicitly and
missing legacy group labels appear as Unspecified. Counts use actual leases,
excluding vacancies, prospective entrants and archived departures. The companion
`plots/neighborhood_composition.csv` contains exact counts and shares for both
dates. Existing saved runs can generate these maps with `scripts/plot_results.py`.
The companion `neighborhood_age_composition` figure and CSV use the adult age
bands and each resident household head's age at the date shown.

`plots/commute_map.png` and PDF show workplace commute times on one grid per
home neighborhood. `plots/renovations_by_unit_type.png` and PDF compare starts
and cumulative starts per 100 units by effective regulation status.
`plots/quality_by_unit_type.png` and PDF show average quality by effective
regulation status throughout the reporting window. The comparison runner creates
`plots/quality_comparison.png` and PDF with overall and type-specific averages
by scenario. Both figures have companion CSVs and include all unit states.
`plots/resident_income.png` and PDF show mean monthly income over time by group
A–D and by the unit the household currently occupies. Income includes active
buyout payments; the companion CSV also records base-income means and household
counts. Months without residents in a subgroup have no plotted mean.

## Maintenance inflation, immigration and the outside reservation

The current main configuration has inflation_rate = 0.0,
income_inflation_enabled = false, annual_cap = 0.0, stabilized_cap_mode = "fixed"
and immigration_rate = 0.10. The general immigration default is 0.005;
legacy demonstration configs can retain explicit nonzero rates. The outside mode is
outside_option_mode = "initial_average". Rates are fractions: 0.03 means 3%, and
0.005 means 0.5%. CLI --inflation-rate and --immigration-rate override TOML in both
single runs and experiments.

Maintenance compounds monthly by (1 + inflation_rate)^(1/12), including on vacant active units. Withdrawn units pay nothing; their potential
re-entry cost uses the same price level. At the current zero rate this factor is 1
at every horizon. At an explicitly configured 3% rate it would be 1.03 after a year.
When income_inflation_enabled is true, the same global rate indexes active base
incomes. The current baseline disables this indexing.
New candidates are drawn in initial-price units and indexed to their arrival month.
Buyout annuities remain fixed nominal contracts; archived departures remain frozen.
Market rents still arise from pricing decisions rather than automatic indexing.

Suburban housing starts from month-zero averages of apartment input rents and
quality and apartment-weighted neighborhood attributes. The suburbs rent then
responds to current city occupancy. For both locations, each household's spending
is its own income, including active buyout installments, minus the location's
rent and the fixed nonhousing expense. An option is affordable when that spending
is positive. The suburban housing reference is recorded in the initial state.
Legacy outside_option_mode = "fixed" starts from configured outside inputs;
no mode keeps emigrants as evolving outside agents.

Monthly potential arrivals add initial_household_count * immigration_rate / 12 to
a fractional accumulator. Whole households are spawned and the fraction carries
forward. Thus 900 initial households generate nine potential arrivals over 24 months,
or 135 over 360 months, at the default rate. The base is the requested initial housed population and excludes explicitly
scheduled future entrants; it remains fixed. The outside source is unbounded and
has no stored population count.
New households draw groups with equal A–D probabilities and ages from Census adult
age shares. Age-shaped lognormal incomes use the configured group means and
dispersions, indexed to arrival-month prices. Raw preference templates remain
sampled with replacement, followed by fresh individual taste perturbations.
Legacy immigration_sampling_mode = "bootstrap" preserves the older full-record sampling.
They inherit no housing, buyout income, later income shocks or landlord resources.
Their sampled age is age on arrival, and they age normally after arrival.

New potential renters join the normal randomized pool in their arrival month.
Entry requires a feasible option with utility above the reservation benchmark.
Emigrants are removed from active agents with terminal status migrated_out;
rejected candidates are archived as entry_rejected. Each has one frozen terminal
record, with no further age, income, utility or annuity updates. Archived people do
not re-enter; future arrivals are new IDs drawn from the unbounded outside source.
Scheduled CSV arrivals remain additional to automatic immigration. monthly.csv
separates potential arrivals, successful immigrant entry, rejected immigrants and
exits; tenants.csv records immigration_source_id. Every run also produces
plots/population.png and population.pdf with household stocks, migration flows and
rental receipts versus maintenance costs.

## Shared search and buyout sequence

In the city presets, `renewal_timing = "notice_and_expiry"` gives an incumbent a
private renewal quote or a funded renovation notice one month before expiry. The current lease and rent continue
through the notice month. With `notice_search_rule = "rent_margin_recall"`, the tenant reserves a favorite if it would still beat every other visible apartment, the renewal and the suburbs at `notice_rent_margin` above its quote ($50 per month by default). A sole feasible city option qualifies at its actual rent. The reservation locks in the actual quote. At expiry, an uncommitted tenant compares the fresh information-limited sample with remembered listings that are still available, at their current prices, and the renewal and suburban options. Both cohorts share the usual randomized queue
with entrants and households unable to pay. Buyout negotiations take place at
expiry. The search-pool event records notice and expiry participants separately.

Tenant and landlord information scores are independently drawn once from
Uniform(0.25, 0.75). Separate `tenant_information_rule` and
`landlord_information_rule` switches and min/max settings are under
`[economy]`. A tenant sees a random sample of the available market proportional
to their score, without replacement. There is no fixed listing cap in this mode.
Landlords sample signed rents from the preceding 24 months and current vacancies, asks and listing ages in their own neighborhood. For each candidate rent they value 12 months plus the predicted vacancy at that price. Quotes are capped at 120% of the mean current rent of occupied neighborhood units within one quality point, subject to legal restrictions. An above-cap incumbent can renew at the current rent. Information scores appear in agent histories and snapshots. [Pricing rules and exceptions](docs/landlord-profit.md)

The funded buyout ceiling uses the difference in discounted operating profits between releasing the apartment and the no-deal alternative. The owner must have enough cash to cover the payment and turnover fee. The tenant evaluates destinations at the maximum offer, calculates the
minimum acceptable payment for the chosen destination, and settles halfway by
default. Stay and move are evaluated over the 20-year tenant payout term during
bargaining; ordinary decisions retain their separate horizon.

See [docs/model.md](docs/model.md) for pricing parameters, timing, and legacy
switches. Bundled example/demo configurations and archived runs retain their
original assumptions.

## Month-zero initialization

The active city presets use willing-resident selection. All units start vacant. Households see their information-score fraction of available listings. They compare an affordable city home with the suburbs at the prevailing opening quotes. The model recomputes neighborhood income, group composition, the income reference, and the suburban quote as households settle. It replaces households whose suburban option then dominates until it reaches the requested resident count and every selected household passes the final comparison. Opening discounts and forced initial placement belong to the optional fixed-population clearing mode.

Each successfully matched initial lease receives an independent, discrete uniform
term from 1 through 12 months. Its first review is at month 0 + that term. Renewals
and all subsequent leases run for 12 months, including new stabilized tenancies;
perpetual stabilization carries the cap through turnover, and vacancy-reset policies establish a new cap at signing.

Month zero does not charge rent or maintenance, apply income shocks, or negotiate
buyouts. Matching events and initial lease terms are saved in events.jsonl; the
post-matching state is initial_state.json. Initial leases remain excluded from
new_leases.csv and market-rent estimates. The configured run length counts monthly
steps 1 through T in addition to initialization. Separate initialization randomness
keeps saved-state replays reproducible without matching households twice.

`run.initialization = "assigned"` retains legacy CSV-based occupancy for controlled
fixtures. Programmatically supplied cities and archived initial states are preserved.

## Included examples

- `configs/example.toml`: six apartments in two neighborhoods, three initial households seeking housing in month 0,
  and five prospective entrants. Buyouts occur only when the calculated Bid exceeds Ask.
- `configs/demo.toml`: 120 apartments in three neighborhoods, 96 initial households seeking housing in month 0,
  and two prospective entrants per month for 36 months; 70% eligibility probability
  in the synthetic generator, rather than an exact regulated share.
- `save/bundled_demo/`: a completed three-policy demo, with the complete saved data
  and plots from version 0.2.0. These are historical outputs; rerun experiments
  to use the revised search pool and vacancy discounts.

## The three requested rent plots

Every completed saved run automatically produces PNG and PDF graphs, including
single-policy runs, replay and calls to Simulation.run() from Python. Experiments
also produce combined comparison graphs and rent_comparison.csv automatically.
The old --plot flag is accepted for compatibility; it is no longer required.
The standard figure contains the three rent panels described below.

To regenerate graphs from saved data without rerunning the simulation:

```bash
python scripts/plot_results.py save/bundled_demo
```

Pass a run folder, an experiment folder, a `monthly.csv`, or multiple such paths.

1. **Market rent:** arithmetic mean of rents on new leases signed in that month,
   across all regulation statuses. Excludes renewals and initial leases at month zero.
   This is not a quality-adjusted price index or an unrestricted-only rent measure.
2. **Average rent by regulation status:** mean current contract rent of occupied
   stabilized units and occupied unregulated units, separately.
3. **Overall average rent:** mean current contract rent across all occupied apartments.

Vacancies never contribute zero rent to these means. Months without new leases have
blank CSV entries and gaps in the market-rent plot. Under the free-market scenario,
all units are unregulated regardless of their eligibility flag. Vacancy-reset leases
on eligible units count as stabilized once signed.

Comparison plots use an equal-weight mean of the available run means at each month.
`plots/rent_comparison.csv` includes the number of contributing runs for each metric.
These are descriptive means, not confidence intervals. Only combine comparable runs.

## What every run saves

Standard city runs include opening rent and reserve-value distributions in `initialization_diagnostics.json`. They also score each fully observed rental forecast against subsequent unit cash flows in `landlord_profit_forecast_errors.csv`.

Landlords value rent from the lease that signs, possible future tenants and upkeep in active months. The standard model ships the fitted probabilities and tenancy histories with its source and records them in each resolved run configuration. [Cash-flow formulas and archived accuracy checks](docs/landlord-profit.md)

Every run creates a fresh folder named `<UTC timestamp>_<scenario>_seed<seed>`.
The timestamp includes the run start time down to microseconds, for example
`20261114T233537_330681Z_buyout_reset_seed123`. `Z` denotes UTC.
`run.save_dir`, CLI `--save-dir`, and Python `Simulation.run(output_dir=...)` specify
the parent directory, never an exact folder to reuse. The returned/printed path is
the actual new run folder. Replays and individual experiment runs follow the same
rule. If timestamps collide, an incrementing suffix keeps both runs separate.
The manifest records the start timestamp and absolute output directory. Each run
folder contains its data, logs, configuration, states and PNG/PDF graphs together.

```text
save/<timestamp>_<scenario>_seed<seed>/
├── manifest.json          # status, seed, versions, last completed month
├── config_resolved.json   # exact effective parameters, including CLI overrides
├── config_source.toml     # source file, if supplied
├── inputs/                # exact four CSV inputs used
├── initial_state.json
├── final_state.json       # includes any unexecuted agreements and escrow
├── monthly.csv            # aggregate metrics and all requested rent series
├── new_leases.csv         # one row per executed new lease, never a renewal
├── tenants.csv            # month-zero residents, monthly residences and one terminal row
├── apartments.csv         # every unit from month 0, with rents, occupancy and renovation status
├── neighborhoods.csv      # monthly grid scores, income means and resident counts
├── landlords.csv          # every owner from month 0, receipts, expenses, cash and escrow
├── renovation_starts.csv  # every project start, construction cost, gain and completion date
├── events.jsonl           # decisions, quotes, reviews, moves, buyouts, cash flows
├── run.log
└── plots/                 # generated automatically for every completed run
    ├── rents.png
    ├── rents.pdf
    ├── population.png
    ├── population.pdf
    ├── neighborhoods.png  # for spatial input files
    ├── neighborhoods.pdf
    ├── neighborhood_composition.png
    ├── neighborhood_composition.pdf
    ├── neighborhood_composition.csv  # exact starting/final group counts and shares
    ├── neighborhood_age_composition.*  # PNG, PDF, CSV
    ├── commute_map.*                   # PNG, PDF
    ├── renovations_by_unit_type.*      # PNG, PDF, CSV
    └── resident_income.*               # PNG, PDF, CSV
```

Tenant histories distinguish candidate arrival, city entry and city exit and
include the household's utility parameters (`alpha`, `theta`, suburb affinity
and coethnic preference). Future prospects have no resident rows. Landlord
expenses include maintenance, renovations, completed buyout payments and
turnover charges. Escrow is reported separately from expenses. Month 0
records positions and balances; it has no rent receipts or expenses.

The manifest reports completed only after both simulation data and graphs are
saved. If graph rendering fails, the run is marked failed with simulation_status
completed and visualization_status failed; the completed data remain available.
Run timing through Simulation.run() includes graph generation.

Files are flushed after every completed month. Exceptions mark the manifest `failed`
and retain prior data and the error traceback. This supports diagnosis and replay;
it does **not** implement resuming from an interrupted month. A hard process kill can
leave the manifest `running`; `last_completed_month` identifies the last checkpoint.

To reproduce a run from its archived data and effective settings:

```bash
python scripts/run_simulation.py --replay save/bundled_demo/buyout_reset_rep000_seed123
```

Replay restores `initial_state.json`, including programmatically supplied cities,
existing income streams, listing history, and entity iteration order. Archived CSVs
are retained as source material; the saved initial state is authoritative. Older
archives without an initial-state file fall back to their archived CSV inputs.
Replay is a fresh run from month zero, not continuation from a checkpoint.

This starts a new run; it never edits the archived one. For identical numeric results,
use the same package code and dependency versions recorded in its manifest.

## Change the experiment

Edit TOML files in `configs/`. Paths inside TOML are relative to the TOML file.
CLI `--save-dir` paths are relative to the current working directory.

```bash
python scripts/run_simulation.py --config configs/demo.toml --scenario stabilized --seed 42 --months 60
```

Extending months continues automatic immigration and maintenance inflation. Explicit
CSV arrivals and scheduled income shocks occur only at their configured dates; they
do not repeat automatically.

Generate another synthetic city, then point `run.data_dir` in a copied TOML at it:

```bash
python scripts/generate_data.py --output-dir data/my_city --apartments 1000 --neighborhoods 3 --occupancy 0.9 --entries-per-month 5 --months 60 --seed 456
```

For an exact initial population, use `--tenants` instead of `--occupancy`:

```bash
python scripts/generate_data.py --output-dir data/my_city --apartments 100 --tenants 40
python scripts/generate_data.py --output-dir data/empty_city --apartments 100 --tenants 0
```

Apartment counts may be any nonnegative integer, including 0 and 1. Initial tenant
counts range from 0 through the apartment count. Empty CSVs retain their headers,
so empty cities run and replay normally. With no apartments, vacancy rate is missing
rather than dividing by zero. Future entrants default to **zero**; explicitly set
`--entries-per-month` to add them beyond the initial population. The default number of initial
households is 80% of the apartment count when neither population flag is supplied;
actual occupancy is determined by month-zero matching.

After month zero, landlords choose each new listing's opening quote to maximize
forecast discounted net income over 12 months plus the expected fully vacant months under the planned markdowns
(`pricing.opening_horizon_months`, or `--opening-horizon-months`, sets the base term).
They hold that quote for the predicted vacancy period, rounded up to a whole
search round, then reduce it by 2% each additional vacant month. A 2.4-month
forecast at $1,000 gives three offers at $1,000 followed by $980 and $960.40,
subject to the legal ceiling and cost floor. Each new vacancy gets its own
quote and clock. [Opening quote calculation](docs/model.md#opening-vacancy-quotes)

`--help` lists all generator parameters. It refuses to overwrite a nonempty folder.
`--min-quality` and `--max-quality` set the uniform quality draw bounds (default
3–7). For generated cities, monthly fixed maintenance is affine in quality.
`operating_cost = base * (0.75 + maintenance_quality_sensitivity * 0.5 * quality)`.
The generator defaults to a $200 base and sensitivity 1. Qualities 3, 5 and 7
cost $450, $650 and $850 per month. With the standard month-zero multiplier
of five, their opening asks are $2,250, $3,250 and $4,250. The generator saves
the initial legal-price anchor in `last_rent`. The later market-rent surcharge
is excluded from the month-zero multiplier.
The generator writes maintenance_base_cost so changing the run sensitivity also
changes initial costs. Older CSVs without a base retain their recorded initial
costs; quality changes use the configured factor ratio. Saved legacy runs use
maintenance_cost_model = "input_linear" and retain linear quality scaling.
Existing input CSVs and saved runs retain their recorded per-apartment quality
and operating costs. New cities contain no random initial assignments: households
choose affordable housing during month-zero matching, without changing their incomes
or the quoted rents to force a match.

Unregulated vacant units have a listing floor of 120% of current operating cost. Protected vacancies have a cost floor subject to their legal ceiling. An unregulated listing withdraws after 24 completed, continuously vacant rental months at any price. Upkeep stops while it is withdrawn. Re-entry requires observed local evidence, a positive discounted gain and a recovery from the unsuccessful forecast. A reserve unit's alternative-use income enters the admission and re-entry comparisons. An admitted unit uses the same listing floor as comparable original stock. [Decision rules and equations](docs/landlord-profit.md)

`monthly.csv` reports withdrawn_count, active_apartment_count, market_vacancy_count
and market_vacancy_rate separately. The original apartment_count, vacancy_count and
vacancy_rate describe admitted rental stock, including withdrawn empty apartments.
physical_apartment_count also includes units that have never entered the rental market.
Apartment logs and state snapshots preserve the withdrawn flag.
The generator uses illustrative distributions, recorded in `generation_parameters.json`.
Very large cities produce correspondingly large monthly state logs; this prototype
has not been optimized or benchmarked for 100,000 households.

## Extend the economics

See [docs/model.md](docs/model.md) for equations and event order, and
[docs/extending.md](docs/extending.md) for component interfaces. Tenant utility,
spending, search, price setting, forecasting, landlord valuation, bargaining, and rent
policy can be replaced separately. Neighborhood attributes are arbitrary named values.

## Verify

```bash
python -m unittest discover -s tests -v
```

Tests cover budgets and utility, annual caps, vacancy resets, annuities, tenant Ask,
cash/escrow accounting, transaction atomicity, reservations, reproducibility, log
consistency, replay, and failed-run retention. See [docs/validation.md](docs/validation.md)
for the delivered validation results and limits.

### Individual tastes and suburbs

New tenants, including scheduled prospects and immigration candidates, receive
one reproducible preference draw per identity. `preference_noise_std` (default
0.1) perturbs alpha's odds and each theta weight multiplicatively with independent
lognormal factors (log standard deviation sigma, factor mean 1). This preserves
0 < alpha < 1 and nonnegative theta. Immigration uses unperturbed initial
population templates, so noise does not accumulate across generations.

`suburbs_affinity_mean` (default 0) and `suburbs_affinity_std` (default 1.0)
control a normal draw of intrinsic suburbs affinity. An optional `suburbs_affinity`
input CSV column supplies a personal baseline before that draw. Positive affinity
adds monthly utility to the suburbs option; negative affinity favors city life.
The adjustment is discounted over the same forecast horizon as other utility.
Thus it affects both residents' departure decisions and candidates' entry choices.
With the default normal spread, roughly 16% draw affinity below -1 and 16%
above +1. These are strong preferences on the model's utility scale. For example,
holding income, quality, neighborhood and commute equal, a household earning
6,000 monthly with alpha 0.4 and affinity -1 prefers city rent of 5,000 to suburbs
rent of 1,500. Affinity +1 reverses the analogous comparison when the suburbs
are the expensive option. Preferences can justify large rent premiums while
actual income-minus-rent affordability constraints still apply.
Initial month-zero clearing still houses the requested initial city population.
Set both spreads to zero and affinity mean to zero to disable the new variation.

Income-sensitive weights scale with household income including active buyout
payments, relative to the inflation-adjusted opening city mean. Tastes and affinity are saved in tenant records
and state snapshots, remain fixed over time, and replay without rerandomization.
Tenants who take the suburban option are recorded as `migrated_out`. If an
incumbent cannot stay or find an affordable city home in their search and cannot
afford the suburban quote, their final status is `priced_out`. Both exits freeze
the tenant's record. Population plots and monthly counts show the two outcomes.

## Renovation, unit states and quality degradation

An apartment has one of four states, `reserve`, `on_market`, `withdrawn`, or
`renovating`. A reserve unit stays in its alternative use until first entry.
An occupied apartment counts as on market. Withdrawn and renovating apartments
cannot accept leases or reservations. They remain in the rental-stock occupancy
denominator used in suburban pricing. Their actual routine
maintenance charge is zero, while latent potential maintenance continues inflating.

An owner can start an eligible vacant-unit project immediately. For an occupied
unit, the owner decides one month before lease expiry. A funded renovation
notice gives the incumbent the construction start date and a chance to reserve a
replacement home. The landlord sets the project cost aside on that date. The old
lease runs through the notice month. At expiry, reserved moves execute first,
construction starts, and the project expense is recorded once. Any resident
still in the unit searches again that month. The `vacant_only` protection permits
projects only after a unit is vacant. Stabilization rules still govern the rent
after construction.

Defaults under `[economy]`:

```toml
renovation_enabled = true
renovation_valuation_mode = "incremental"
renovation_horizon_months = 120
renovation_quality_gains = [1.0, 2.0, 3.0]
renovation_rent_multipliers = [4.0, 10.0, 20.0]
renovation_durations = [2, 4, 6]
renovation_cooldown_months = 120
randomize_initial_renovation_timing = true
renovation_evidence = "shared_profit"
degradation_enabled = true
randomize_initial_degradation_timing = true
degradation_interval_months = 120
degradation_quality_loss = 1.0
minimum_quality = 1.0
maximum_quality = 10.0
```

Project cost equals its multiplier times the unit's last contracted rent, including
its input rent if it has never been leased. Generated landlords start with zero cash by default (`--landlord-cash` can override
this). The standard city uses the zero-cash input dataset. The owner must have the full cost
available at commitment. An occupied project's reserved funds pay for construction at expiry. Each unit qualifies
again 120 months after its previous project started. A project starting in month t
with duration d is unavailable in months t through t+d-1 and returns in t+d. Its
quality gain is applied on completion. A project is eligible only if its full gain
fits at or below maximum_quality (default 10); gains are not clipped.

Owners compare rental profits with and without the project over the same 120 calendar months starting at the investment decision. The project needs a positive incremental NPV and sufficient cash on hand. Both paths include quality-dependent upkeep, periodic assessments and lease-up risk. Construction consumes part of the 120-month window. [Renovation appraisal](docs/landlord-profit.md)

At initialization, each unit independently draws its first renovation-eligibility
month uniformly from integers 1 through `renovation_cooldown_months` (1–120 by
default). This is permission to consider a project, not a scheduled renovation:
cash in hand, lease expiry/vacancy, comparable rents and positive NPV are still
required. After a real renovation starts, the full 120-month cooldown runs from
that start date. The initial timer is separate from actual renovation history.
Draws depend on the run seed and unit ID, are shared across comparison scenarios,
and are saved rather than redrawn on replay. Setting
`randomize_initial_renovation_timing = false` restores immediate initial eligibility.

Each unit independently starts at a random age within its 120-month wear cycle
(0–119 months). Its first quality loss falls in months 1–120, then recurs every
120 months. Quality falls by one point down to the configured floor, including
for withdrawn and renovating units. Renovation does not reset the wear clock.
`randomize_initial_degradation_timing = false` restores the common schedule.
The wear-age draw is independent of renovation eligibility. Both degradation and renovation preserve the unit's
inflation-adjusted base maintenance under the configured quality factor. A construction project
straddling a degradation date adds its gain to the degraded quality on completion.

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

Current generated cities start with Uniform(3, 7) quality, with expected
mean 5. Override the opening bounds using `--min-quality` and `--max-quality`.
Wear and renovation can still take quality outside those starting bounds, within
the 1–10 scale. In the earlier conversion from 0.5–5 to 1–10, qualities doubled while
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
    ratio = personal_total_income / utility_income_reference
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
income after actual rent and fixed nonhousing expenses. Commuting enters as a
separate utility penalty. Nonpositive actual consumption remains infeasible under
the housing utility function; the separate commute penalty does not alter that
domain. The previous monetary conversion and its work-hours multiplier are no
longer used.

`commute_times.csv` saves the full home/work matrix. Tenant records save workplace,
commute minutes and commute_utility_penalty in utility units; utility_consumption
now equals actual consumption. Landlord records save workplace. Monthly logs
include resident mean commute minutes and mean_commute_utility_penalty. State
snapshots preserve workplaces and network draws. Old saved configurations disable
commuting unless explicitly enabled.

### Spending sensitivity

`spending_utility_multiplier` defaults to 2.0. The consumption contribution is
beta_c * (1-alpha_i) * log(actual_income - actual_rent - fixed_expenses), with beta_c equal to this
parameter, in both log_housing and income_sensitive utility. Relative to beta_c=1,
the rent-saving incentive doubles while quality, neighborhood, commuting and
city/suburbs affinity contributions retain their coefficients. Affordability,
actual consumption and rent payments are unchanged. The multiplier applies to
city and suburbs valuations, including forecasts with buyout installments.
Old saved configurations missing the field replay with beta_c=1.

### Suburban rent and city occupancy

Standard runs set suburban monthly rent to the city rent reference multiplied by
a nonlinear occupancy ratio. Occupancy is the number of occupied city units
divided by the original rentals plus all reserve units ever admitted, including
currently withdrawn and renovating rentals. The
ratio is 5× at 0% occupancy, 1× at 70%, 0.7× at 95%, and 0.5× at 100%. A higher
occupancy lowers the ratio. If occupancy and the city reference stay constant,
the suburban quote stays constant.

The city reference uses the trailing 12 months of freely priced signed contracts, including vacancy resets, standardized to quality 5. The opening leases seed the index. An empty window carries forward the last index. Each monthly record identifies the source of the price reference. [Index formula](docs/economic-review-implementation.md#suburban-rent)

### Current initial-city configuration and price discovery

The standard CLI uses `configs/city_900_units_540_households_360_months.toml`.
It starts with 900 rental apartments, 900 reserve units, 540 households and
90 landlords with ten rentals and ten reserve rights each, over 360 months
with zero opening landlord cash. Each neighborhood has 100 opening rentals
and 100 reserve units
and base desirability 5. Resident incomes modify desirability at opening.
The default 10% annual potential immigration rate yields 54 candidates per year.
Older 900-household inputs and configurations are retained as previous scenarios.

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

An incumbent household comparing a different city home or the suburbs treats
the rent as higher for the first 24 forecast months. By default the monthly
addition is 20% of one month's base income divided by 24; $5,000 in base income
gives a $41.67 monthly addition. Renewal and month-zero matching carry no
addition. The same rule applies to buyout decisions without counting the
hypothetical offer toward the moving cost. Set
`tenant_moving_cost_income_share = 0` to turn off the adjustment.
The addition changes the utility of moving; the actual contract rent still
determines affordability, rent receipts, and recorded spending.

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
latent cost continues to inflate. Stabilized withdrawal exemptions remain in force.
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
[demographic documentation](docs/demographics.md).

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


### Maintenance-based initial rents (historical v0.26)

The v0.26 input city was `data/city_1000_units_600_households_maintenance100_rent10x`.
The base monthly maintenance parameter was 100 with affine quality scaling
`100 * (0.75 + 0.5 * quality)`. First asking rents were ten times each unit's
maintenance. These are opening offers, not guaranteed contract rents: vacancies
can discount by 5% per initialization round until everyone has an affordable home.

That configuration set initial_rent_maintenance_multiplier=10 and
initial_price_discovery=false. Matching stops when all 600 initial households are
housed. It does not continue reducing every vacancy to maintenance cost afterward.
Month-zero matched leases seed initial market estimates and renovation comparables.
No cash flows, migration, aging or inflation occur during initialization; starting
lease terms remain uniformly drawn from 1–12 months.

The reference mode retains the old reference-rent generation rule. Saved runs
retain their specific generator inputs and resolved run settings.
Changing the rent rule uses the same apartment, group and raw preference random draws.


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


### Persistent initialization and resident selection in version 0.27

Model and calibration instructions change the checked-in code and baseline settings
by default. The shared DEFAULT_CONFIG_PATH in rental_abm.config is used by both
run scripts. `AGENTS.md` records this development policy for subsequent sessions.
Normal `python scripts/run_experiments.py` now runs all three policies from one
shared initial city without requiring a temporary --shared-initialization override.

The version 0.27 configuration used initial_population_mode="city_choice", with
initial_matching_reconsideration=true and comparison_shared_initialization=true.
That run had 1,000 apartments, 600 starting residents, and zero price-level growth.
The 600 input household rows define source-population templates and the initial
resident target. Candidates compare available city homes with the actual suburban
reservation utility. Rejected candidates are archived as entry_rejected in month
zero; replacements are drawn independently from the same outside distribution
until 600 households choose city homes. There is no active outside population.

Opening quotes remain fixed while these residents are selected. Tentative matches
can reconsider other current city listings without additional markdowns, preserving
1–12 month lease terms and zero opening cash flows. After suburb prices, local
composition and current city income references refresh, households that prefer the
suburbs are replaced before month 1. Completion requires both the requested resident
count and utility-consistent choices. A finite configurable selection-round limit
raises an explicit error if this cannot be achieved.

Candidate probabilities remain equally weighted A–D with the configured Census
age/income distributions. Accepted residents need not retain those sample shares
or income means: selection is part of the model. The initialization diagnostics
record the source-population mean of $4,875 per month under the current parameters.
The fixed immigration base remains 600. Candidate draws during initialization use
an independent initialization stream; later immigration keeps its separate stream.

Each run writes initial_tenants.csv and initialization_diagnostics.json. They show
actual starting residents and incomes, city/suburban continuation values, any better
vacant city options, and rejected-candidate counts. Resolved settings and exact
initial_state.json remain the replay source. Legacy saved configurations retain
initial_population_mode="fixed" and their historical initialization assumptions.

`save/latest_comparison.json` points to the most recent completed comparison;
each run parent also gets latest_run.json. Old timestamped outputs are immutable.
Previously opened PDFs therefore show their historical results. New plots include
the source folder and model version in their footer to distinguish them.

Resident selection removes forced initial migration. Subsequent exits and rent
changes remain possible as prices, vacancies, neighborhoods and preferences interact;
these are calibrated model outcomes rather than conditions to suppress in a plot.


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


### Supported-market withdrawal rule and plot palette (v0.28)

The saved default is pricing.withdrawal_rule="market_support" and the monthly
vacancy discount is 0.02, in the baseline and all current example configurations.
A below-cost proposed quote alone no longer triggers withdrawal. For an
unregulated unit, a below-cost proposal must also have a unit-specific local market
estimate below maintenance. A cost-covering current tenancy receives a viable
renewal offer instead of being terminated because the algorithm suggested a lower
rent. At-market/break-even units remain listed; markdowns clamp at the maintenance
floor. Stabilized legal-cap exceptions and withdrawal exemptions remain unchanged.

The same decision applies to due reviews, vacancy quotes and anticipated renewal
quotes used in tenant/buyout choices. Transaction validation independently requires
market evidence and rejects withdrawal of a profitable current tenancy. Every
withdrawal event records market_estimate, market_minus_maintenance, previous asking
and contract rents, the proposed quote, maintenance and the applied rule. Thus a
local low-quality/low-rent unit can still withdraw below cost even if a citywide
average is higher; the decision uses that unit's neighborhood/quality estimate.

The preceding market run had 995 withdrawal events, including 824 with market
estimates covering maintenance. These were mechanical quote/markdown artifacts.
Old saved configurations retain legacy_quote behavior when the field is absent,
so historical replay assumptions are explicit rather than silently rewritten.

Comparison breakdowns use five distinct colors for the five scenario/unit-type
series. Unregulated series also use dashed lines. Scenario colors remain stable
in panels that compare overall policy results. Tests inspect the rendered lines
for distinct colors and verify high-market-rent units cannot be withdrawn merely
because repeated monthly discounts reach their maintenance floor.


### Current competitive-contract evidence (v0.28.1)

Withdrawal support now also checks currently occupied unregulated leases in the
same neighborhood. If at least pricing.minimum_observations such leases exist,
their median rent/quality ratio supplies an independent unit-specific estimate.
The support estimate is the higher of this estimate and the recent-transaction
estimate; protected contract rents are excluded from the current-lease check.
This conservative check prevents stale or capped transaction prices from declaring
a supported unit uneconomic. It is configurable through
withdrawal_use_current_unregulated_leases (default true) and is also used for
market re-entry. The quote-pricing estimator remains unchanged.

For a withdrawal, proposed_rent and market_estimate must both be below maintenance,
and any current tenancy must also fail to cover maintenance. The event separately
records pricing_market_estimate so the transaction-based reference can be compared
with the stronger support evidence. If a below-cost proposed renewal has a
cost-covering existing tenant, preserve that viable rent and let the tenant choose.
Regression checks cover supported units, genuine below-cost markets, current versus
controlled contracts, re-entry, costs at equality and distinct comparison colors.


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
