# Joint NYC calibration and matched welfare experiment

```bash
python scripts/run_joint_calibration.py
```

The command runs the shared simulation and writes a timestamped folder under
`save/`. Defaults are 900 opening rentals, one reserve per opening rental,
630 opening households, 7% annual potential immigration, 50% information for
both roles, 360 months, and a reporting window from month 241 through month 360
inclusive. The immigration and information settings are experiment parameters.
Each run saves its resolved configuration, source snapshot, full histories and
standard plots. The experiment also writes a summary figure in PNG and PDF.

## Baseline and scoring

Fit the 50%-stabilized, perpetual-cap, no-buyout scenario. Both the coverage
and the cap are stylized policy choices. The default candidates compare spending coefficients 1.5 and 2.0 with the first vacancy markdown supplied by the preset (10%). Use `--vacancy-markdown` to test alternative six-month cuts. The twelve-month cut is 5%. The training seeds are 123 and 124. Select the candidate with the lowest
mean loss across the two training replications. Break ties by spending
coefficient and then markdown. Freeze the candidate for validation on seeds
125 and 126. Each seed gets a different physical city generated from the
configured input recipe. The four generator seeds start at 456. All candidates
share the same generated input for a given training seed. A spending change
can change the resulting opening matches.

| Moment | NYC 2023 target | Scale for the loss |
|---|---:|---:|
| Listed vacancies / (listed vacancies + occupied rentals) | 1.41% | 5 percentage points |
| Current renters with tenure under 12 months | 14.00% | 5 percentage points |
| Median occupied monthly contract rent | $1,641 | $250 |
| Owner operating margin against rent receipts | 30.5% | 10 percentage points |

The joint loss is the mean of the four squared deviations, each divided by its
scale before squaring. The scales express research priorities and can be
changed with `--loss-scales`. They are independent of statistical sampling
errors. Vacancy, recent movers and median rent are means of monthly
observations. Margin is one minus total rental operating costs divided by total
rent receipts across the window. Operating costs include the rent-linked
assessment and costs of vacant active units. Capital spending, financing and
buyouts are outside the operating margin.

The first three benchmarks come from the NYC Housing and Vacancy Survey.
The mover figure is a calendar-year proxy using 325,400 renters who moved in
2022 divided by 2,324,000 renter households observed in 2023. For the owner
target, the Rent Guidelines Board reports adjusted operating costs of 69.5% of
rent collections for buildings containing stabilized units. The model uses
aggregate rental receipts and costs across portfolios and has no building
classification. A selected parameter pair is the best of the tested candidates.
The four reported gaps show how well it actually fits. [2023 NYCHVS](https://www.nyc.gov/assets/hpd/downloads/pdfs/about/2023%20NYCHVS%20Selected%20Initial%20Findings.pdf) · [RGB 2025 Income and Expense Study, 2023 financial data](https://rentguidelinesboard.cityofnewyork.us/wp-content/uploads/2025/03/2025-IE-Study.pdf)

## Policy comparison

Each held-out replication starts all policies from the same matched city,
opening leases, households, owners and reserve rights. Coverage applies to
both the opening rentals and reserve rights. The four arms are free market,
50% perpetual stabilization without buyouts, 100% stabilization with vacancy
resets and no buyouts, and the same 100% reset policy with buyouts. Only buyout
permission differs in the last pair.

- `training_grid.csv`, `fit_by_run.csv` and `held_out_fit.csv` give candidate
  losses, seed-level moments, and held-out deviations for the selected baseline.
- `welfare_side_by_side.csv` averages each policy's window totals across
  validation cities. `welfare_by_seed.csv` keeps the individual replications.
  Dollar columns include tenant surplus, producer surplus, their sum, the
  common-price accounts using the free-market suburban price path, landlord
  cash profit, resource-adjusted surplus, and the opening cohort's
  income-equivalent gain relative to free market. Hardship is a household-month
  count. Cohort gains enter as a separate comparison and are never added to
  citywide surplus. Window sums include only valued cohort months.
- The resource sensitivity deducts fixed upkeep, withdrawn-unit carrying costs, turnover charges and any recorded forgone alternative-use value from headline housing surplus. It treats the rent-based assessment as a transfer. The calculation reads `reserve_value` on active and renovating units. Original and reserve units under the current reservation-profit rule have no such recorded value, so this deduction is zero in the standard city. The original stock’s reservation profit enters owner decisions. Standard conversion reserves have zero dormant value. Older alternative-use-value runs can have a positive deduction. [Resource calculation](../src/rental_abm/joint_calibration.py) · [Reserve initialization](../src/rental_abm/reserve.py)
- `buyout_effect_by_seed.csv` gives buyouts-enabled minus buyouts-disabled
  differences at equal 100% coverage and vacancy rules. For this pair the
  common price and cohort reference come from the no-buyout reset arm. Its
  unvalued count covers households in hardship in either arm. `buyout_effect.csv`
  gives paired means and t intervals across replications. Two held-out cities
  give very limited precision. Counts and per-city totals are averaged across
  replications rather than pooled as one city.

## Landlord evidence

Separate reports score the historical fixed 36-month forecast and each new run’s actual per-offer horizons. In new comparison diagnostics `posted_estimate` is the visible comparable ask and `production_reference` is the owner’s reference rent. The freely priced move-in benchmark below serves a separate diagnostic purpose. [Profit forecast and archived validation](landlord-profit.md)


`forecast_evidence.csv` reports a retrospective comparison for each validation
run. Each neighborhood and month gets equal weight when the script measures
coverage for a reference unit of quality 5. It counts distinct new market-priced
move-ins during the prior configured lookback (24 completed months in the base city),
keeping each unit's latest eligible lease. Rent-capped signings and incumbent
renewals reflect different constraints. Given N prior distinct units, K within
one quality point and a score exposing n of N, the probability of no visible
match is choose(N−K,n)/choose(N,n), interpreted as zero when n exceeds N−K.
An empty neighborhood history always yields no evidence. The calculation
also reports the probability of seeing at most two matches.

For the rent comparison, each actual freely priced new lease gets the achieved
rent, the recorded posted-rent market estimate from its signing month's listing
event, and the mean qualifying rent from the owner's seeded, information-limited
sample of recent move-ins. Both error measures use the same cases with two
available estimates. These errors are conditional on signing. They omit failed
listings and cannot measure investment profitability or estimate demand in a
larger city. `signed_rent_predictions.csv` and `neighborhood_samples.csv`
retain the observations behind these summaries.

Supply `--evidence-sweep <saved-sweep-folder>` to apply the same diagnostics
to historical conditions. Results go in the new experiment's
`historical_evidence/` folder. The forecast diagnostic changes no agent decisions.
Use `--help` for the loss scales, candidate grids, seed lists and window bounds.
