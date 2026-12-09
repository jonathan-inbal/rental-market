# Local rent and vacancy forecasts

The standard forecast is fitted and checked with `.venv/bin/python analysis/local_landlord_forecasts/validate_tenancy_forecast.py`. It reads completed archives and compares each offer with the following 36 months of operating cash. The fitted inputs are packaged with the model and saved in each resolved configuration. `audit_opening.py` evaluates offers for a fixed saved city. The earlier `fit_landlord_profit.py` reproduces the version 0.48 specification. [Current specification](../../docs/landlord-profit.md) · [Forecast scores](tenancy_backtest.json) · [Opening audit](tenancy_opening_audit.json)


From the project root, pass a completed joint calibration experiment to the rolling backtest.

```sh
.venv/bin/python analysis/local_landlord_forecasts/backtest.py save/joint_calibration_20261123T152352_376950Z
```

The script reads archived listing events, leases and unit accounts. It writes a timestamped folder under `save/`. The opening month and apartment identify each decision within a given policy and seed. Each new, freely priced listing spell is evaluated once at its first quote. Re-listing after an interruption, or after a lease, begins a new spell. A unit can contribute multiple spells over its lifetime. Only openings with a full subsequent twelve months are scored. For the original validation runs, openings span months 240–349. Each of the eight policy and seed combinations supplies its own market history.

## Information and rent

Every lookback uses only completed prior months in the same neighborhood. Eligible rents are freely priced new leases, including vacancy resets. Each apartment contributes its latest eligible rent. The backtest uses the model's information sample size and reproducible owner-specific rent sampling. It averages visible contracts within one quality point. If all visible contracts fall outside that band, the model's continuous quality adjustment applies to their mean. When there are zero visible signed rents we use the owner's opening ask as a stated fallback. A separate benchmark uses the archived six-month posted-rent estimate known at the listing decision.

Comparable availability is evaluated for quality 5 across all neighborhood-months, including neighborhoods with no history, and averages over owner information scores. The actual pricing and cash forecasts use each offered unit's quality. Conditional rent error compares the estimate at the start of the spell with the first rent signed during that spell within the following twelve months.

## Vacancy exposure and collections

The owner observes a separate reproducible information-score fraction of distinct locally advertised, freely priced units. Each visible unit contributes all its advertising months within the lookback, whether it subsequently rents, disappears or remains vacant. No other neighborhood supplies a prior. An owner with no visible exposure abstains on the duration forecast.

The model estimates two monthly probabilities for listing ages of 1, 2–3, 4–6 and 7 or more months. The first is signing in that month given the unit is still advertised. The second is disappearance before the next month given no signing this month. A still-open spell contributes exposure. Disappearance is inferred only when both relevant months precede the forecast. This avoids using future delistings at the edge of the window.

Within each age group, similar properties are within one configured quality band and had an opening ask between the subject's opening ask divided by 1.25 and multiplied by 1.25. Six synthetic listing-months at the broader *same-neighborhood, same-age* rate stabilize each small cell. If that age has no history, the broader same-neighborhood rate uses all listing ages. Conditioning on the **opening** ask captures subsequent markdowns in the historical experience of listings that began near that price. The probabilities describe the observed pricing strategies. They do not identify what a particular unit would fetch under a different price path.

If a listing is still active with probability S at the start of a month, its probability of signing in that month is S times the signing rate. Its probability of being advertised next month is S times one minus the signing rate times one minus the conditional disappearance rate. Accumulating signing probabilities gives F(t), the probability of leasing by month t of this spell. Gross first-year receipts are forecast as the estimated signed rent times the sum of F(t) over the twelve months, counting the signing month. The benchmark assumes twelve months of uninterrupted payments at the same estimated rent. The forecast holds rent and occupancy fixed after initial lease-up and assigns no further income after disappearance of the spell. Actual receipts include all rent the apartment collected over the year, including any later relisting or turnover. Unit receipts reconcile to the archived citywide rent ledger for every month.

## Outputs

- `comparable_availability.csv` gives the probability of seeing zero comparable signed rents by policy and window.
- `scores.csv` gives pricing, leasing and cash errors pooled by opening, by policy, by seed, and by policy and seed. All forecasts are scored on the same openings across lookbacks. Leasing probability scores include openings that never lease. Rent error averages over realized first contracts.
- `rent_and_vacancy_windows.csv` varies the two lookbacks independently. It includes a short-to-long local fallback and a comparison restricted to spells with visible direct rent comparables at every horizon.
- `listing_forecasts.csv.gz` retains the individual decisions and forecasts, including abstentions. `experiment.json` records the source archive, evaluation window, settings and eligible and scored counts.

## Listing pressure regression and quote schedules

Run the following command from the project root to fit the regression, compare it with the 12-month exposure forecast, and run the sixteen quote schedules and four additional vacancy-age sensitivity simulations. The archived cities use 900 opening rentals, 7% potential immigration and a 50% individual information score. The optional exposure comparison requires the previous backtest for the same source archive.

```sh
.venv/bin/python analysis/local_landlord_forecasts/regression.py \
  save/joint_calibration_20261123T152352_376950Z \
  --past-forecasts save/local_forecasts_20261123T160638_082620Z
```

The training outcome at each monthly posting is the number of remaining months to the first freely priced lease in its current posting spell, capped at twelve. An immediate signing yields zero. A spell that disappears or remains unlet for the next twelve months receives twelve. The time model estimates the conditional mean of this bounded quantity using a fractional logistic regression. It retains unsuccessful offers and uses every eligible advertised month. Opening-rent fits use the first signed rent within twelve months among successful spells. Realized first-year cash includes all rent actually collected on the unit, even if it disappears and later returns.

The reference rent B is the owner's ordinary quality-adjusted price from six completed months of local postings, with the existing information sampling and fallback rules. Each neighborhood publishes the number and mean elapsed listing age of all currently offered rivals, including capped vacancies, plus the mean last posted price among continuing rivals. A new listing has zero months of completed exposure. A landlord sees these aggregates before quoting and its individual unit is excluded. Competing landlords' new prices that month are unavailable. Where no rival has a previous quote the peer-price term is neutral. Historical owner-specific comparables retain the configured information score.

The time forecast W is twelve times the logistic function of the weighted sum of eight terms in the order specified in `src/rental_abm/listing_pressure.py`. They are a constant, log(ask/B), log(1 + own listing age), log(1 + rivals' average age), log(1 + rival count), log(B / rivals' mean prior ask), log(B / $1,500) and log(quality / 5). The directional fit constrains the coefficients of terms two through six to be nonnegative. Reduced regressions and an unrestricted fit give comparisons. The price and quality normalizations use the constant-dollar scale of these cities. The inventory term counts actual units, so its calibration is specific to neighborhoods of this size.

The conditional signed-rent regression estimates log(signed rent/B) as a constant minus a nonnegative slope times W at an ask of B. A fresh opening applies the configured markup to this predicted rent. The first cut after g unsuccessful months applies to quote number g+1, then cuts compound each subsequent month. All offers pass through the policy cap and the standard cost floors. Initialization still uses its own price discovery. The experimental pressure forecast applies to vacancies; renewal and buyout valuation retain their own rules. The mechanism can be enabled for standard runs with `vacancy_wait_weights`, `vacancy_rent_intercept`, `vacancy_rent_wait_discount`, `opening_listing_markup`, `vacancy_markdown_after_months` and the existing `vacancy_discount_rate` in the pricing configuration. An empty coefficient vector uses the existing pricing rule.

All four policy archives of city 125 supply training postings from months 120–227. Later city-125 openings and a separate city 126 supply forecast evaluation months 240–349, with twelve months of realized outcomes available through month 360. `forecast_weights.csv` and `forecast_scores.csv` give the coefficients and errors overall and by policy. `opening_forecast_comparison.csv` compares the historical exposure method, the regression trained on the stock of listings, a regression on new listings alone, and a regression using historical exposure as its starting forecast. The last two opening regressions train on city 125 months 240–289. Cash-error selection uses months 302–349 of that city. The twelve-month buffers separate training outcomes from selection dates. `matched_forecast_comparison.csv` also tests mixtures of complete forecasts on identical listings. Error scores pool observations. Overlapping monthly forecasts within the same city are dependent.

The schedule experiment fixes the directional coefficients before running a two-by-two-by-two grid of markup, grace period and monthly cut. It uses the two archived 100%-stabilized, vacancy-reset, buyout-allowed opening cities. Each city is replayed from the same initial households, physical stock, rents, landlord portfolios and seed across all eight schedules. Both archived controls keep their original posting rule. Forecast errors compare predictions with realized outcomes. Portfolio cash profit is the sum of landlords' rental receipts minus operating, renovation, buyout and turnover expenses over months 240–360. Those are separate criteria for comparing schedules. `schedule_by_city.csv` and `schedule_means.csv` retain both, as well as all run directories in the former.

The four additional runs keep the opening markup at zero and the monthly cut at 2% after one vacant month. They refit the remaining coefficients while requiring the rival-age weight to be at least 0.20 or 0.50. The unconstrained-in-magnitude directional weight is available in the corresponding main-grid arm. Compare `positive_age_sensitivity.csv`, `positive_age_weights.csv` and `positive_age_schedule_by_city.csv` for forecast and owner outcomes.

## Opening quote lease hazard

Refit the coefficient vector supplied by the standard city presets with

```sh
.venv/bin/python analysis/local_landlord_forecasts/fit_opening_hazard.py save/joint_calibration_20261123T152352_376950Z
```

Each training row is a freely priced listing-month. The binary outcome is
whether the first freely priced lease started in that month. Fits include
unsuccessful offers and use the same pre-decision inventory signals as the
simulation. Monthly exposures provide a one-month outcome across different
listing ages. The existing 12-month restricted-mean regression estimates a
different quantity and retains its separate coefficients. The hazard fit uses
the existing constrained logistic estimator with a 0.20 lower bound on the
coefficient of log(1 + mean rival age). This directional assumption was also
examined in the earlier age-sensitivity experiment.

Training used 106,841 postings across the four policies in seed 125, months
120–227. Testing used 93,862 postings in seed 126, months 240–349. The predicted
monthly signing rate was 4.02% in the held-out city, versus 3.36% realized.
The mean squared probability error (Brier score) was 0.02773. A constant
probability equal to the training signing rate scored 0.03245. These scores
measure performance under the archived posting rules. They do not establish a
causal effect of a price change, or validate the choice of a constant hazard
over the life of a new listing.

## Pricing from current asking rents and competing vacancies

Reproduce the backtest on the two-seed immigration sweep from the repository root.

```sh
.venv/bin/python analysis/local_landlord_forecasts/listing_vacancy_heuristic.py \
  save/seed_sweep_20261130T130750_197488Z --train-seed 73129 --test-seed 95843
```

The candidate is an opening-price heuristic. For each unit, take the median asking rent
`M` among visible competing listings within one quality point in the same neighborhood.
Fall back to all visible local rivals if none meet the quality band. Exclude the subject
unit and sample without replacement using its owner's information score. Estimate the
local count of competing vacancies `V` by dividing the sampled count by that score.
A listing must be on market, available, unoccupied, unreserved and carry a positive ask.
Each forecast uses the previous month's closing snapshot, including the subject's quality.
Cases without a visible rival or a previous quality have no forecast. Previously reserved
units are excluded because their prices have already been agreed.

The outcome is the subsequent month's freely priced new contract rent. Both seeds cover
the free market and stabilized buyout/reset policies at 3, 5, 7, 9, 11 and 13% potential
immigration. Seed 73129 supplies 18,565 scored signings in months 121–240. Seed 95843
supplies 21,021 of 21,479 eligible signings in months 241–360. Each contract counts
once. A least-squares fit predicts log(signed rent / M) from an intercept and the
estimated number of rival listings above the training median of 13.68. The vacancy slope
is constrained to zero or below. Forecast accuracy is measured in dollars per month.

| Quote rule | Held-out mean absolute error | Mean prediction minus signed rent |
|---|---:|---:|
| Median asking rent | $383.03 | +$288.44 |
| Median with a constant fitted adjustment | $308.55 | −$95.69 |
| Median with a vacancy adjustment, equal to the median at 13.68 rivals | $383.82 | +$292.72 |
| Median with both fitted adjustments | $307.34 | −$93.79 |

The combined estimate is `M × exp(−0.151249 − 0.000450 × (V − 13.6825))`.
Ten additional rivals reduce it by 0.45%. Training used one seed and validation used
one later-period seed. The printed output shows errors separately by policy and rate.

Among 89,128 held-out free-market listing-months with visible rivals, the following
fractions leased in the next month. Below means under 90% of the comparable median,
near means 90% to under 110%, and above means at least 110%. High competition begins
at the training median of 13.68 estimated rivals.

| Asking rent relative to comparable listings | Low competition | High competition |
|---|---:|---:|
| Below | 26.6% | 26.0% |
| Near | 11.9% | 5.9% |
| Above | 6.5% | 4.0% |

These frequencies describe available units left at month end. Within each price band,
units can differ in quality, vacancy duration, demand and later markdowns. A later
lease can sign at a different rent. The archive observes only the price path chosen by
the incumbent pricing rule, so it cannot establish the profit from switching rules.

### Sensitivity to the settlement period

Append `--after-months 120 240` to the backtest command above. The first window
covers months 121–360 and contains the second, months 241–360. Both score seed
95843. The original coefficients use seed 73129 in months 121–240. The optional
window refits train on seed 73129 over the same calendar months being scored on
seed 95843. Occupancy is the average of monthly occupied / on-market units with
equal weight per policy, immigration rate and month.

| Held-out outcome | Months 121–360 | Months 241–360 |
|---|---:|---:|
| Occupancy across the two policies | 79.8% | 81.3% |
| Scored freely priced move-ins | 40,086 | 21,021 |
| Median asking rent, MAE | $356.39 | $383.03 |
| Vacancy adjustment only, original fit, MAE | $356.65 | $383.82 |
| Constant discount, original fit, MAE | $295.00 | $308.55 |
| Constant discount and vacancy adjustment, original fit, MAE | $293.79 | $307.34 |
| Constant discount, window refit, MAE | $295.33 | $309.22 |
| Constant discount and vacancy adjustment, window refit, MAE | $294.20 | $308.16 |

For continuing free-market offers within 10% of the comparable median, the
next-month signing rate with low versus high local competition was 11.8% versus
5.5% in months 121–360 and 11.9% versus 5.9% in months 241–360. Both use the
same cutoff of 13.68 estimated rivals. The two-seed comparison reuses the
archived policy and price paths.
