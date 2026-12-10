# Working on this simulation

- Treat user instructions about model behavior, calibration and defaults as lasting
  changes to the source code and checked-in configuration. Use temporary run
  overrides only when the user explicitly requests a one-off experiment.
- The active baseline is
  `configs/city_900_units_540_households_360_months.toml`. Single runs, comparisons
  and sweeps use the shared default path from `rental_abm.config`. Its nine
  neighborhoods each have 100 opening rentals and 100 units initially in an
  alternative use. Its 90 owners each hold ten opening rentals and ten randomly
  assigned reserve rights. A reserve unit joins the rental occupancy denominator
  on its first admission and remains in that denominator thereafter.
- Policy comparisons should use an identical initialized city by default. Save
  resolved settings, initialization diagnostics, data and visualizations with
  every run. Preserve historical run folders rather than rewriting old results.
- The default test is `python scripts/run_experiments.py`. It uses 7% annual
  potential immigration, 360 months, seed 73129, adaptive landlord vacancy
  beliefs, and five policies. They are free market, 50% and 100% perpetual
  stabilization without buyouts, and buyouts with vacancy resets at both 100%
  and 50% coverage. The default runs one independent process per policy, up to
  the available CPU count.
  The standard test folder includes the policy count, immigration rate, duration
  and dashed local date and time.
  Add `--standard-test` to select this preset when supplying other options.
- Standard outcome reporting excludes the first 120 settlement months. Apply
  `run.report_burn_in_months` to tables, plots, welfare and calibration. Retain
  complete raw agent and monthly histories and separately labeled initialization diagnostics.
- Diagnose initialization defects separately from endogenous market adjustments.
  Do not disable migration, price adjustment or other model mechanisms merely to
  obtain a preferred graph. Explain remaining calibration questions explicitly.
- Add regression checks for substantive model corrections and run the relevant
  checks before completing work. Record durable modeling decisions in project
  documentation so later sessions can continue from the same assumptions.
- Run simulations, including replays, comparisons, and sweeps, only when the
  user explicitly requests a run. Answer questions from existing outputs and
  source. For code changes, use focused checks that do not run the simulation.
  When a run is requested, verify its resolved settings through the standard
  run command. Sweeps supply parameters to the shared model, and recurring
  reports belong in the shared reporting code.
- Standard fixed monthly upkeep uses quality bands. With the $200 base it is
  $1,000 at quality 1, $450 in the middle band, and $700 at quality 10.
  The tenant quality term has diminishing returns and a persistent household
  offset. Its neutral quality is 2.5, 4 and 5 at the opening residents’ mean,
  95th and 99th percentile incomes. See [the model equations](docs/model.md#preferences-and-spending).
- The standard city uses `LandlordAppraisal` and `RentForecast` for landlord
  cash flows. Rental and renewal decisions use 12 months plus the expected
  vacant months at each proposed price. Quotes are capped at 120% of current
  neighborhood contract rents within one quality point. Above-cap incumbents
  can renew at their current rent. Infeasible vacancies accumulate vacant
  months without an offer. Opening proposals are twice fixed upkeep. Original
  units draw a reservation profit of 10–40% of fixed upkeep. Reserve units start at
  quality 1 and draw 50–200%. Vacant units in every policy withdraw below their
  hurdle. Each withdrawal draws a uniform 6–18 month cooldown before either
  relisting or renovation (`pricing.withdrawal_cooldown_months`). Dormant stock may enter
  directly or through construction. Ordinary
  projects cost $15,000/$40,000 for +1/+2, take one/three months respectively,
  and have a 120-month valuation. Full renovations have absolute targets 4–10,
  take eight months and have a 240-month valuation. Both include
  construction upkeep and subsequent vacancy. The accompanying archive backtest
  and opening-price audit are described in [the landlord specification](docs/landlord-profit.md).
- The standard forecast uses the signed contract price and observed subsequent
  occupancy. Its fitted inputs ship in `src/rental_abm/tenancy_forecast.json`.
  Reproduce the fit and held-out error tables from completed archives with
  `analysis/local_landlord_forecasts/validate_tenancy_forecast.py`.
