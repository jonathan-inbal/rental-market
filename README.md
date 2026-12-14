# Rental housing agent-based model

A runnable, modular Python research prototype for monthly landlord–tenant interactions.
The city and its housing contracts are synthetic. The model uses published demographic inputs and compares simulated outcomes with NYC renter-household survey estimates.

The [illustrated model walkthrough](docs/diagrams/rental-market-model.pdf) follows the monthly schedule, landlord decisions, household search and bargaining, and the welfare accounts for the five standard policy settings.

[Current landlord decisions, forecast validation and opening-city audit](docs/landlord-profit.md) · [Historical version 0.43 economic review](docs/economic-review-implementation.md)

[Code review and performance measurements](docs/code-review.md) · [Guide to configuring and replacing model rules](docs/extending.md)

The [computational performance audit](docs/performance.md) traces the monthly call sequence, reports before-and-after benchmarks, and explains the optional per-worker profiler.

## Install and run

Month-zero asking targets start at twice the original stock’s mean fixed upkeep, plus $50 per condition point above or below its mean condition. The upkeep schedule uses a $200 base parameter. Month-zero initialization selects 630 households that choose the city over the
suburbs, using the same candidate distributions as later immigration. Opening quotes stay fixed. Each applicant sees 40 randomly sampled vacancies, or all vacancies if fewer remain. The city fills 70% of its 900 opening rentals. After initialization, searches use the tenant’s information-score fraction of available listings, which can exceed 40. Price markdowns occur
during simulated months. The current baseline uses constant dollars: maintenance inflation, automatic base
income growth and stabilized annual rent increases are all zero. It starts with
900 opening rentals plus 900 dormant condition-0 units, with 100 of each in
each of nine neighborhoods, 90 landlords and a 360-month horizon.
The seeded initialization randomly assigns ten units per landlord through
`run.units_per_landlord`. If needed, a final landlord holds the leftover units.
Each landlord also holds ten randomly assigned reserve rights. A condition-0 reserve first enters through a cash-funded full renovation with positive net present value over 240 months. Remaining dormant is worth $0. The single-run TOML uses 10% annual potential immigration and adaptive vacancy beliefs. [Reserve supply](docs/model.md#reserve-supply)

`economy.monthly_nonhousing_expenses = 300.0` sets the fixed monthly expense
per household. Spending utility uses the income left after paying rent and
that expense, and affordability requires positive spending.

The optional rent-based tax defaults to `economy.tax_rate = 0.0`. For active rentals at a positive rate,
monthly tax equals the rate times the mean monthly rent on active leases in the
same neighborhood within one condition point. Both stabilized and unregulated
rents enter the mean. The tax is assessed after initial matching and every
`economy.maintenance_rent_review_years` thereafter (default one year). Between
reviews the bill is fixed. If comparable leases are unavailable at review, the
previous assessment carries forward, initially zero. During renovation, fixed upkeep is zero and the monthly tax is the rate times that unit’s last rent actually charged. A never-let reserve owes zero.

Run the default five-policy comparison from the repository root using the project environment.

```bash
.venv/bin/python scripts/run_experiments.py
```

The default test uses 900 opening rentals, 900 reserves, 630 resident households, 90 landlords, 7% annual potential immigration and 360 months. It uses seed 73129 and the adaptive landlord vacancy rule.

| Scenario ID | Initially stabilized | Buyouts | At vacancy |
|---|---:|---|---|
| `free_market` | 0% | No | Market rent |
| `stabilized` | 50% | No | Cap carries over |
| `buyout_reset` | 100% | Yes | Rent resets |
| `buyout_reset_half` | 50% | Yes | Rent resets |
| `stabilized_full` | 100% | No | Cap carries over |

Both 50% policies designate the same 450 opening rentals and the same 450 reserve units. Ordinary model overrides keep all five policies and their coverage. For example, the following runs the same comparison at 11% annual potential immigration.

```bash
.venv/bin/python scripts/run_experiments.py --immigration-rate 0.11
```

The launcher prints the policy IDs, coverage, immigration rate, duration, seed and worker count before initialization. Add `--dry-run` to preview them. A supplied `--config FILE` provides the model settings from that TOML with the same five policies. If you also pass `--standard-test`, the comparison's rate, duration, seed and vacancy rule override those four TOML settings. Explicit parameter flags take precedence.

Each default comparison creates a folder under `save/` with a name such as `standard_test_5policies_11pct_immigration_360months_2026-12-10--09-15-00`. The date and time use the machine’s local clock.

To explicitly select the historical three-policy comparison, use `python scripts/run_experiments.py --sweep-coverage --immigration-rate 0.05`.

The comparison runner initializes the city once per seed and runs one independent process per policy, up to the available CPU count. The default comparison can run all five policies concurrently. Each worker receives its own copy of the opening city, keeps the monthly search order and saves its own histories. Spawned workers default to one numerical-library thread each and honor explicit thread settings in the environment. Use `--workers 1` for serial execution or `--workers 2` to limit concurrent memory and disk use.

Use `python scripts/run_experiments.py --four-policies --immigration-rate 0.09 --workers 4` for one matched four-policy comparison at 9% annual potential immigration. It includes the free market, 50% perpetual stabilization, 100% stabilization with buyouts and vacancy resets, and 100% perpetual stabilization without buyouts. The last policy is also available to individual runs as `--scenario stabilized_full`. Its rent cap follows the unit across tenant turnover, including reserve units after their first lease.

Time-series plots cover every recorded settlement month, including the settling period. Neighborhood maps compare the opening and final populations. In a standard 360-month run, summary welfare totals, event counts and period averages use months 121–360 inclusive. Final outcomes use month 360. A final-120-month table uses months 241–360. The setting for summary statistics is `run.report_burn_in_months`. Runs ending during settling still produce time-series plots. Raw monthly, agent and event histories retain the complete trajectory for replay and audit.

To rebuild a saved seed sweep’s reports from its histories, use `python scripts/refresh_seed_reports.py SWEEP_FOLDER`.

For a comparison of two independently drawn populations across immigration rates, run

```sh
python scripts/run_seed_sweep.py --seeds 73129 95843 --immigration-rates .03 .05 .07 .09 .11 .13 --months 360
```

Each seed redraws the opening applicant demographics and incomes and controls simulation randomness. All rates and policies for that seed use the same opening households and leases. Each default five-policy batch saves the standard histories, welfare accounts, and graphs. The timestamped sweep folder adds a 60-run summary for the default two-seed, six-rate grid and a paired CSV showing both outcomes and their difference. The CSV reports occupancy differences in percentage points. The chart shows the percentage change in each outcome relative to the first seed, with N/A for a zero baseline. Occupancy uses admitted rental stock. Welfare sums the reporting period.

For variation across 15 random seeds at 7% immigration, use `python scripts/run_seed_sweep.py --random-seeds 15 --buyout-vs-market --months 360 --immigration-rates .07 --parallel-batches 3 --workers 2`. This pairs the free-market and 100%-stabilized buyout policies within each seed. The seed list is saved in `sweep.json` and can be supplied again with `--seeds`. The seed comparison figures use one grid with policies on rows and outcomes on columns. When a sweep includes multiple immigration rates, each policy has one row per rate. Each cell in `seed_variation.png` shows 100 times the sample standard deviation divided by the arithmetic mean across seeds for that policy and rate. The companion CSV includes the mean, sample standard deviation, seed count, and percentage for all four metrics.

Two-seed policy sweeps also save two CSVs for the final 120 months, restricted to months after the settling period. Each has one row per policy and immigration rate, with both seeds and their equal-weight average. The welfare table sums monthly consumer surplus, producer surplus, and their total. The housing table averages monthly occupied contract rent, available listings as a percentage of occupied units plus available listings, and the mean quality of all admitted rental units. Each month has equal weight.

The sweep also saves a stacked surplus chart in PNG and PDF. Each policy has one bar per annual immigration rate. The two colors show consumer and producer surplus averaged across seeds, and the labels give their sum in millions of dollars. To redraw the chart from a saved table, run `python scripts/plot_sweep_surplus.py path/to/welfare_months_241_360.csv`.

The same folder contains `average_rent_months_FIRST_LAST.png` and its PDF. Each line shows one policy’s mean monthly rent on occupied leases across immigration rates, averaged over the final 120 months and both seeds. The free-market scatter plot (`free_market_rent_vs_vacancy_months_FIRST_LAST.png` and PDF) shows one rent–vacancy pair per seed-month and a diamond at the mean for each immigration rate. Vacancy counts unoccupied units currently offered at a posted asking rent. Withdrawn, renovating, reserved and otherwise unavailable units are excluded. Its companion CSV contains the plotted monthly observations.

For a single-policy 3D welfare surface, run `python scripts/run_welfare_surface.py --scenario buyout_reset --seed 73129 --information-scores .2 .4 .6 .8 --immigration-rates .05 .07 .09 .11 --surplus-window 241 360`. Use `--config` to select the applicant population. The runner assigns the same fixed information score to both roles and reuses the opening city at all immigration rates for that score. Each point sums the standard consumer and producer surplus accounts over the selected months. A timestamped folder contains the full runs, plotted values in `welfare_surface.csv`, and the surface in PNG and PDF. Use `--report-only FOLDER` to regenerate it from the saved runs.

For the three-policy welfare response surface, use `python scripts/run_parametric_study.py --workers 10`. Add `--dry-run` to preview its 60 conditions. The preset crosses 5–9% immigration with four shared information scores and plots one surface per policy for months 121–360. [Study settings and outputs](docs/policy-sweep.md#three-policy-welfare-response-surface)

The immigration and information sweep uses the same five policies, coverage, city and seed as the standard comparison. The default grid contains 80 runs across four annual immigration rates (1%, 3%, 5%, 7%) and four common tenant and landlord information scores (25%, 50%, 75%, 100%).

```bash
.venv/bin/python scripts/run_policy_sweep.py --dry-run
.venv/bin/python scripts/run_policy_sweep.py
```

One process pool takes jobs across the grid. It defaults to one worker per available CPU, up to the number of runs. Use `--workers 6` to limit concurrency. Each rate and information pair gets the standard comparison plots and matched welfare accounts. The sweep also saves welfare matrices and figures across rates. [Sweep settings and accounting](docs/policy-sweep.md)

To fit one baseline to NYC vacancy, mobility, rent and owner operating margin,
then compare welfare under four policies on held-out cities, run
`python scripts/run_joint_calibration.py`. The experiment includes the matched
100% vacancy-reset control with buyouts disabled. [Experiment design and outputs](docs/joint-calibration.md)


For each completed buyout, the welfare ledger credits the household with the
full settlement and debits its landlord in the same month. The tenant's
housing valuation and buyout receipt are available as separate columns in
`tenant_surplus.csv` and `monthly_surplus.csv`.

The single-run TOML uses `run.initial_stabilized_share = 0.50`. The comparison preset overrides coverage by policy as shown above. Each comparison saves a settings manifest, one run folder per policy and replication, a summary and comparison plots. Discounting uses a 7% effective annual real rate.

The standard comparison saves `plots/condition_by_stock_comparison` as a PNG,
PDF and CSV. It shows physical condition across policies for the original rental
stock, occupied homes and admitted reserves. Each policy folder also reports
renovation starts and spending by regulation status across the admitted stock.
The reserve admissions figure shows new admissions each month, total admissions
since the start, and the current physical condition of those apartments together.
The rent-by-quality figure shows the mean monthly contract rent tenants paid at
each condition level over the reporting period. Both figures appear for each
policy and for the combined comparison.
[Reporting definitions](docs/model.md#longitudinal-reporting)

Python **3.11 or newer** is required. Unzip this folder, then open a terminal inside it.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python scripts/run_experiments.py
```

On Windows PowerShell, use `py -3 -m venv .venv`, then
`.venv\Scripts\Activate.ps1` in place of the first two commands.

On an Apple silicon Mac, `python -m pip install -e '.[metal]'` also enables GPU assistance for large matched-household welfare reports. The standard comparison and sweep select it automatically. Set `RENTAL_ABM_METAL=off` to use CPU reporting. The ordinary installation builds the double-precision landlord lease calendar when a C compiler is available and uses Python and NumPy otherwise. [Performance measurements](docs/performance.md)

To compare all five policies using the demonstration city's parameters, run

```bash
python scripts/run_experiments.py --config configs/demo.toml
```

This creates a new `save/standard_test_5policies_…/` folder containing a separate run
for each policy, individual plots, and a combined comparison. Existing runs are never
overwritten. The exact folder is printed in the terminal.

For multiple independent replications:

```bash
python scripts/run_experiments.py --config configs/demo.toml --replications 10
```

Seeds are `base_seed + replication_index`, with the same seed and input population
used across all policies within a replication. Policy divergence can change which
draw is consumed by which agent; this is matched seeding, not fully coupled random events.

## Model rules

The [model specification](docs/model.md) covers willing-resident selection, tenant budgets, city and suburban utility, search at notice and expiry, income and demographics, and neighborhood and apartment attachment. The [owner specification](docs/landlord-profit.md) gives the vacancy, price, operating cost, project and participation equations. The [forecast audit](docs/landlord-profit.md#forecast-versus-realized-operating-profit) compares predictions made by owners in the five-policy test with the cash flows subsequently recorded for the same units. The [baseline reference](docs/baseline-assumptions.md) distinguishes the single-run settings from the comparison overrides.

## Included examples

- `configs/example.toml`: six apartments in two neighborhoods, three initial households seeking housing in month 0,
  and five prospective entrants. Buyouts occur only when the calculated Bid exceeds Ask.
- `configs/demo.toml`: 120 apartments in three neighborhoods, 96 initial households seeking housing in month 0,
  and two prospective entrants per month for 36 months; 70% eligibility probability
  in the synthetic generator, rather than an exact regulated share.

## Reading the rent plots

Every completed saved run automatically produces PNG and PDF graphs, including
single-policy runs, replay and calls to Simulation.run() from Python. Experiments
also produce combined comparison graphs and rent_comparison.csv automatically.
Each comparison writes `plots/surplus_comparison.png`, a PDF, and a CSV of the plotted
dollar amounts. One bar per policy stacks consumer and producer surplus, with a diamond
marking total social surplus. The chart sums the monthly welfare ledger over the shared
reporting period (normally months 121–360) and weights repeated runs equally within
each policy. Policy sweeps also save the chart in each matched batch’s `plots/` folder.
The displacement comparison shows cumulative renovation displacements, priced-out exits and moves to the suburbs in separate panels from the first recorded month. It averages each run’s cumulative counts within policy. The accompanying CSV includes both the monthly counts and the cumulative series.
The old --plot flag is accepted for compatibility; it is no longer required.
The standard figure contains the three rent panels described below.

To regenerate graphs from saved data without rerunning the simulation:

```bash
python scripts/plot_results.py PATH_TO_SAVED_RUN_OR_COMPARISON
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

Landlords forecast receipts and upkeep for each feasible quote. The standard comparison learns vacancy probabilities and uses shipped tenancy histories to project occupancy after signing. [Cash-flow formulas and archived accuracy checks](docs/landlord-profit.md)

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
├── monthly_surplus.csv    # household surplus, producer surplus and cash-profit accounts
├── landlord_profit_forecast_errors.csv  # opening and renewal forecasts vs realized operating profit
├── landlord_learning.csv  # owner beliefs and observed take-up in heuristic runs
├── renovation_starts.csv  # every project start, construction cost, gain and completion date
├── renovation_decisions.csv.gz  # each candidate at decision time, its alternatives, funding and outcome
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
    ├── condition_by_stock.*            # original rentals, occupied homes, admitted reserves
    ├── reserve_admissions_and_condition.*  # monthly and cumulative admissions, current condition
    ├── rent_by_quality.*               # occupied contract rent by condition band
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

To run the current implementation with a saved opening city and its settings, use the replay command.

```bash
python scripts/run_simulation.py --replay PATH_TO_SAVED_POLICY_RUN
```

Replay restores `initial_state.json`, including programmatically supplied cities,
existing income streams, listing history, and entity iteration order. Archived CSVs
are retained as source material; the saved initial state is authoritative. Older
archives without an initial-state file fall back to their archived CSV inputs.
Replay is a fresh run from month zero, not continuation from a checkpoint.

Replay writes a fresh run folder. Current code clears the superseded profit share when loading a condition-0 conversion reserve. To reproduce historical decisions exactly, use the archived source in `source_code/` and the dependencies recorded in the run manifest.

## Change the experiment

Edit TOML files in `configs/`. Paths inside TOML are relative to the TOML file.
CLI `--save-dir` paths are relative to the current working directory.

```bash
python scripts/run_simulation.py --config configs/demo.toml --scenario stabilized --seed 42 --months 60
```

Extending the horizon continues the configured arrival and expense rules. The standard city has zero inflation. Explicit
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
households is 70% of the apartment count when neither population flag is supplied;
actual occupancy is determined by month-zero matching.

After month zero, landlords build asking and achieved-rent curves from local apartments grouped by observed physical condition. They compare feasible quotes by expected 36-month operating profit, including later vacancy spells, markdowns and withdrawal. Investment forecasts use the unit’s scheduled wear and the resulting upkeep and successor rent. Withdrawn units cost $100 a month. Never-admitted reserve rights carry no cash charge. A $1,000 ask stays at $1,000 for rounds 1–6, falls to $900 for rounds 7–12 and to $855 from round 13, if feasible. On renewal, discount the lower of the replacement ask and its equivalent monthly rent by the risk discount (`pricing.risk_discount`, default 2%), then apply the current-rent floor and legal cap. [Opening quote calculation](docs/model.md#opening-vacancy-quotes)

`--help` lists all generator parameters. It refuses to overwrite a nonempty folder.
`--min-quality` and `--max-quality` set the uniform quality draw bounds (default
3–7). Quality measures physical condition from 0 to 10. A condition below 1 requires a full renovation before anyone can rent the unit. With the standard $200 base, monthly fixed upkeep is $1,631.25 at condition 0, $1,000 at 1, $495 at 3, and $450 just above 3 through 4. From 4 through 10 it falls linearly to $400. Month-zero rents start from twice the original stock’s mean fixed upkeep. Each condition point above or below the stock’s mean adds or subtracts $50 per month (`run.initial_rent_condition_premium`). In the standard city the targets at conditions 3 and 7 are $775.66 and $975.66. Every fresh listing draws its posted ask uniformly within ±5% of its target, subject to its floor and cap. Set `pricing.opening_listing_error_rate` to control the spread. Inputs with a maintenance base are repriced for the configured rule at initialization. Inputs without a base anchor upkeep at their supplied quality and cost.

The standard tenant quality term has diminishing returns and a household-specific neutral point. The central quality is 2.5 at the opening mean income, 4 at the 95th percentile and 5 at the 99th percentile, before adding the household’s persistent taste offset. [Quality preferences and cost equations](docs/model.md#preferences-and-spending)

New cities contain no random initial assignments. Households
choose affordable housing during month-zero matching, without changing their incomes
or the quoted rents to force a match.

Dormant reserves are appraised in a single batch in months 1, 13, 25 and so on. Each owner uses their private local evidence to price the renovation targets. Each month they fund the highest incremental-NPV projects their cash can cover, using the saved reserve estimates, current appraisals for admitted stock and actual negotiated buyout payments for reletting or renovation. One owner can fund several projects in a month. [Reserve appraisal and funding](docs/landlord-profit.md#annual-reserve-appraisals-and-monthly-capital-allocation)

After twelve complete vacant months, landlords in every policy review the expected time to first rent payment each month. They withdraw if the expected additional wait exceeds six months. The default forecast uses up to 36 completed months of the apartment’s own listing outcomes at its current quality and 12 months of visible neighborhood outcomes. Renovation uses comparable outcomes at the proposed quality and feasible rent. Landlords compare the discounted value of each project with their best available alternative. The forecast, valuation and decision rules each have a configuration switch. [Decision rules](docs/landlord-profit.md#investment-withdrawal-and-re-entry) · [Extension guide](docs/extending.md)

Each withdrawal draws a cooldown uniformly from 6 through 18 whole months, set by `pricing.withdrawal_cooldown_months = [6, 18]`. A unit withdrawn in month 20 can first qualify for relisting or renovation in its assigned month between 26 and 38. The 900 standard reserves start at condition 0. Owners compare keeping a reserve dormant with paying for a full renovation to condition 4–10. At construction start the unit joins admitted stock. All renovations suspend fixed upkeep for the construction months. A converted reserve becomes eligible for listing eight months later, when upkeep resumes at its completed condition. A later withdrawal starts the usual cooldown.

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
