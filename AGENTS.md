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
- The standard city uses `LandlordAppraisal` and `RentForecast` for landlord
  cash flows. Rental and renewal decisions use 12 months plus the expected
  vacant months at each proposed price. Quotes are capped at 120% of current
  neighborhood contract rents within one quality point. Above-cap incumbents
  can renew at their current rent. Infeasible vacancies accumulate vacant
  months without an offer. Renovations use 120
  months from commitment, and reserve admission or re-entry 240 months.
  An admitted reserve uses the ordinary listing floor. Unregulated withdrawal
  uses 24 completed vacant rental months. The accompanying archive backtest
  and opening-price audit are described in [the landlord specification](docs/landlord-profit.md).
- The standard forecast uses the signed contract price and observed subsequent
  occupancy. Its fitted inputs ship in `src/rental_abm/tenancy_forecast.json`.
  Reproduce the fit and held-out error tables from completed archives with
  `analysis/local_landlord_forecasts/validate_tenancy_forecast.py`.
