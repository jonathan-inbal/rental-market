# Immigration and information policy sweep

```bash
.venv/bin/python scripts/run_policy_sweep.py --dry-run
.venv/bin/python scripts/run_policy_sweep.py
```

The standard sweep uses the comparison launcher's baseline, including seed 73129, adaptive landlord vacancy beliefs and the 120-month reporting burn-in. It runs 360 months per condition with ten randomly assigned
opening rentals per landlord. The default city has 720 opening households, 100
rentals and 100 reserve units per neighborhood in nine neighborhoods, and
90 landlords. Each landlord receives ten reserve rights. `--units` controls
the opening rental count. The reserve scales with that count.
Other sizes generate a new stock with the selected city’s opening household-to-rental ratio (80% for the standard preset), rounded to the nearest household. Resizing uses the opening city's saved generation parameters when available, including its stock seed, starting qualities and base maintenance. The TOML supplies the model's maintenance and demographic settings. The simulation seed controls ownership and other assignments. A remainder produces one smaller portfolio.

There are 16 five-policy batches and 80 policy runs at the default settings. Each batch fixes the
annual potential immigration rate at one of 1%, 3%, 5%, or 7% and gives all
landlords and tenants, including entrants, the same information score of 25%,
50%, 75%, or 100%. The standard opening matching uses a random sample of up to 40 vacancies per applicant at every score. Information scores govern subsequent tenant discovery and landlord evidence.
For each information score, all batches share the same opening homes, leases,
tenant characteristics, and ownership. The policy determines which units are
regulated from month zero onward. The policies are free market, perpetual stabilization without buyouts at 50% and 100%, and stabilization with buyouts and vacancy resets at 50% and 100%. The model applies each share separately to opening
rentals and reserves. Thus comparisons capture differences in coverage and in
the rules for stabilized tenancies.

The suburbs-to-city rent ratio is set directly from the occupied share of the
original rental stock plus every reserve unit ever admitted, with equal rents
at 70% occupancy. The 100%-stabilized
scenario incorporates freely priced vacancy-reset contracts in the median of currently occupied market-priced leases. A capped renewal ends a lease’s eligibility for the index. Each batch writes matched monthly welfare accounts at common suburban prices and for the shared opening households. The matched-buyout experiment adds a control with the same coverage and vacancy rules. [Economic implementation report](economic-review-implementation.md)

Use `--dry-run` to see the policies, coverages, seed, city size, dimensions and actual worker count before starting. The sweep uses one pool across all policy, immigration and information combinations. It defaults to the smaller of the available CPU count and the number of runs. An explicit `--workers N` can request more processes than cores, up to the number of jobs and the operating system's process-pool limit. Those processes share CPU time. One rate and one score have five independent jobs. With more cells the pool can run jobs from different cells together. Each worker loads a private copy of the opening city for its score. The parent records completed runs in a fixed order and submits each completed cell's matched accounts and comparison plots to the same pool.

Options include `--config` for the base TOML, `--units-per-landlord`, `--months`, `--seed`, `--save-dir`, `--scenarios`, `--workers`, `--immigration-rates`, and `--information-scores`. Passing a TOML uses its model settings, including its seed, just as in the comparison launcher. For the previous three-policy grid under the current model, pass `--scenarios free_market stabilized buyout_reset`. The sweep compares each run's archived resolved configuration with its requested settings before counting it as completed. Rates and
information scores are supplied as fractions. Each policy gets a standard
timestamped saved run inside its batch. The experiment's `summary.csv` records
progress and results. Standard reporting uses months 121–360 inclusive under the default 120-month settling period. The `plots/` folder contains PNG and PDF figures for
final mean occupied rent, final mean quality across all admitted rentals, units withdrawn
at the end, cumulative household exits, and final minus first-reporting-month mean base
income among residents. These charts show immigration rates on the x-axis
and use a panel for each information score. Base income excludes buyout payments.

The same command generates `cumulative_surplus.csv` and a PNG and PDF table
for each immigration rate. To regenerate the report from a completed sweep,
run `python scripts/run_policy_sweep.py --report-only <experiment-directory>`.
For an immigration-only sweep with 50% information and a separate table for
settlement months 240 through 360 inclusive, run

```bash
python scripts/run_policy_sweep.py --immigration-rates .01 .03 .05 .07 --information-scores .50 --surplus-window 240 360
```

The window table is saved as `cumulative_surplus_months_240_360.csv` with 121
months per policy and rate. Its figures include the window in the filename.
Each run's `config_resolved.json` and archived source record the actual
selection of utility, budget, suburban pricing, and renovation rules.

## Surplus accounting

Write monthly realized utility as `U(r) = k × ln(Y − r − E) + A`, where
`k = spending_utility_multiplier × (1 − alpha)`, `Y` is monthly income
including any buyout annuity, `E` is the fixed monthly nonhousing expense,
and `A` is the sum of the other utility terms
at the realized home, including quality, neighborhood, commute, attachment,
and coethnic preferences. Those terms are fixed when solving for rent.
Given observed rent `r`, observed utility `U`, and remaining income
`C = Y − r − E`, set utility at the candidate rent equal to the household's
monthly suburban utility `U_s`. This gives
`r* = Y − E − C × exp((U_s − U) / k)`.

Housing consumer surplus is `r* − r` summed over settled resident-months, including
signed negative values. The suburban option uses the household's own income
including active buyout installments, the current suburban quote, the same $300
expense, and its commute, preferences and affinity. This is a one-month
comparison starting with zero suburban tenure.
The separate moving expense applies in choice forecasts. If suburban spending
is nonpositive, the maximum feasible city rent is the upper bound for willingness
to pay. Reports count those household-months and provide the tenant surplus
subtotal for months with affordable suburbs. Month zero has no rent settlement.
The consumer surplus matrices in `surplus/` have immigration rates as rows and
common information scores as columns. From version 0.46 the reported consumer
surplus also includes the full negotiated buyout paid to each household in the
month its deal completes, including a household that moves to the suburbs.
For a window of months, count completions within that window. Monthly and
household ledgers show `housing_consumer_surplus` and `buyout_lump_sums_received`
separately. The affordable-suburbs subtotal refers to housing valuation alone.

Producer surplus equals gross rents minus renovation spending and completed
buyout payments. Social surplus adds consumer and producer surplus over the reporting window,
using undiscounted housing flows and completed transfers. The tenant credit
and owner debit cancel in that month's total. Operating
costs, including the 15% rent-based charge, and the $500 buyout turnover fee enter
landlord cash profit. Active buyout annuities enter resident budgets during the
run and can affect willingness to pay. Their sum is a diagnostic column.
The unit’s reservation profit enters the rental participation decision. It creates no cash payment and contributes no imputed value to the reported welfare accounts.
Each policy folder includes
`tenant_surplus.csv`, `landlord_profit.csv`, and `monthly_surplus.csv`.

The owner, monthly, and sweep reports include a separate `producer_surplus`
column. Regenerating a report from a saved sweep summary uses its
saved accounting basis. Recalculating from the tenant and landlord histories
applies the current definition.

The social surplus CSV for each policy uses immigration rates as columns
and information scores as rows. `plots/social_surplus_matrix.png` and its PDF
show a matrix for each selected policy in millions of model dollars.

### Interpreting the zero-utility totals

Early archived sweeps used `surplus_utility_reference = "zero"`, which sets
`U_s = 0` and uses landlord profit before buyout transfers.

Let `K` be landlord maintenance, renovation, and turnover costs. Because
paid rent equals received rent, the reported combined total reduces to
`sum(Y − E) − K − sum(exp(−A / k))` over the resident-months in the run. In the
archived 900-unit sweep with zero fixed expenses, the median amount a tenant
would retain at zero utility was $0.43 per month. The totals mainly reflect resident
income and costs. Resident income aggregates incorporate occupancy,
which households live in the city, and the buyout annuities residents receive.

The audit in `analysis/social_surplus_diagnostics.csv` for
`save/policy_sweep_900_20261118T084659_225746Z` recomputes this identity and adds
two separate sensitivity checks: the reported surplus per resident-month and
the aggregate using landlord cash profit after buyout payments. The latter
mixes lump sums with the annuity income realized by city residents during
the run. A transfer-neutral comparison would require aligning the timing and
coverage of the payments and receipts.
