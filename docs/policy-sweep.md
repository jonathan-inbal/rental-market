# Immigration and information policy sweep

```bash
python scripts/run_policy_sweep.py --units 900
```

The standard sweep runs 360 months per condition with ten randomly assigned
opening rentals per landlord. The default city has 540 opening households, 100
rentals and 100 reserve units per neighborhood in nine neighborhoods, and
90 landlords. Each landlord receives ten reserve rights. `--units` controls
the opening rental count. The reserve scales with that count.
Other sizes generate a new stock with a household target equal to 60% of the
unit count, rounded to the nearest household. The simulation seed controls
ownership and other assignments. A remainder produces one smaller portfolio.

There are 16 three-policy batches at the default settings. Each batch fixes the
annual potential immigration rate at one of 1%, 3%, 5%, or 7% and gives all
landlords and tenants, including entrants, the same information score of 25%,
50%, 75%, or 100%. These scores are also used during month-zero matching.
For each information score, all batches share the same opening homes, leases,
tenant characteristics, and ownership. The policy determines which units are
regulated from month zero onward. The buyout and vacancy-reset scenario
stabilizes 100%, perpetual stabilization without buyouts covers 50%, and the
free market covers 0%. The model applies each share separately to opening
rentals and reserves. Thus comparisons capture differences in coverage and in
the rules for stabilized tenancies.

The suburbs-to-city rent ratio is set directly from the occupied share of the
original rental stock plus every reserve unit ever admitted, with equal rents
at 70% occupancy. The 100%-stabilized
scenario incorporates freely priced vacancy-reset contracts in the rolling city index. Each batch writes matched monthly welfare accounts at common suburban prices and for the shared opening households. The matched-buyout experiment adds a control with the same coverage and vacancy rules. [Economic implementation report](economic-review-implementation.md)

Options include `--config` for the base TOML, `--units-per-landlord`, `--months`, `--seed`, `--save-dir`,
`--workers`, `--immigration-rates`, and `--information-scores`. Rates and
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
The reserve's imputed alternative-use value enters the supply decision. These
rental-market welfare accounts omit the value produced or forgone in that use.
Each policy folder includes
`tenant_surplus.csv`, `landlord_profit.csv`, and `monthly_surplus.csv`.

The owner, monthly, and sweep reports include a separate `producer_surplus`
column. Regenerating a report from a saved sweep summary uses its
saved accounting basis. Recalculating from the tenant and landlord histories
applies the current definition.

The social surplus CSV for each policy uses immigration rates as columns
and information scores as rows. `plots/social_surplus_matrix.png` and its PDF
show all three matrices together in millions of model dollars.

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
