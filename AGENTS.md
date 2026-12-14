# Working on this simulation

- Treat user instructions about model behavior, calibration and defaults as lasting
  changes to the source code and checked-in configuration. Use temporary run
  overrides only when the user explicitly requests a one-off experiment.
- The standard opening target is 630 willing households (70% of 900 opening rentals). Each applicant draws up to 40 vacancies uniformly at month zero. Subsequent searches use the tenant’s information fraction of available listings. The active baseline is
  `configs/city_900_units_630_households_360_months.toml`. Single runs, comparisons
  and sweeps use the shared default path from `rental_abm.config`. Its nine
  neighborhoods each have 100 opening rentals and 100 dormant conversion units. Its 90 owners each hold ten opening rentals and ten randomly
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
  Ordinary flags such as `--immigration-rate`, `--seed` and `--months` override
  only that setting. The five policies and their individual coverage levels
  apply unless a policy set is explicitly selected. `--config` supplies another
  TOML's model settings. Use `--dry-run` to inspect the resolved comparison.
- The immigration/information sweep (`scripts/run_policy_sweep.py`) uses the
  standard comparison resolver and five policy shares. Its two grid axes
  override annual potential immigration and both roles' information scores.
  It shares one opening city per score across all rates and policies, and
  uses a single worker budget across the grid. `--dry-run` previews the sweep.
- Plot time series from the first recorded month through the last. Show the
  opening and final populations on neighborhood maps. Apply the standard 120-month
  `run.report_burn_in_months` to period statistics, welfare totals and calibration. Retain
  complete raw agent and monthly histories and separately labeled initialization diagnostics.
- When describing model outcomes, use the final 120 completed months after burn-in
  unless the user requests a different interval. For a standard 360-month run this
  means months 241–360 inclusive. If fewer post-burn-in months exist, report the
  available interval and its length. State the months and the denominator for rates.
  Use the monthly histories or event logs for this window: the standard saved
  comparison summary can cover a longer interval. Label point-in-time diagnostics
  separately from period statistics.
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
- Standard supply uses one dwelling class. Quality measures physical condition. With the
  $200 base, fixed upkeep is $1,631.25 at condition 0, $1,000 at 1 and $495 at 3. It is $450 just above
  3 through 4, then decreases linearly to $400 at 10. The separate rent-based tax
  defaults to `economy.tax_rate = 0.0`. A positive rate applies to comparable
  monthly rent for active stock, billed monthly and reassessed annually by default. Construction instead uses the unit’s own last rent actually charged, with a zero base until its first paid settlement.
  The tenant quality term has diminishing returns and a persistent household
  offset. Its neutral quality is 2.5, 4 and 5 at the opening residents’ mean,
  95th and 99th percentile incomes. See [the model equations](docs/model.md#preferences-and-spending).
- The standard city uses `LandlordAppraisal` and `RentForecast` for landlord
  cash flows. Listings and renewals use a fixed 36 months including vacancy. Use the current-run
  adaptive match hazard, a first signed term and a new retention decision at each subsequent expiry. Withdrawn units cost $100 per month, never-admitted rights cost zero and fixed upkeep is suspended throughout renovation and resumes at handover. Renewals
  apply the configurable risk discount (2% by default) to the lower of the equivalent rent from reletting and the
  replacement ask, with a current-rent floor and a legal ceiling. Vacant asks are
  capped at 120% of the observed local condition-specific asking reference. Group uncapped public asks and achieved new-lease rents by actual peer condition and apply count-weighted monotone fits to grade medians. When the policy allows vacancy resets, pool both unit types for asking and achieved price curves. Under perpetual stabilization, use the subject's protection class. Match outcomes and retention remain specific to the tenant protection offered. Compare feasible quotes on the 36-month calendar. Infeasible vacancies accumulate vacant
  months without an offer. At each new listing, sample the public ask uniformly within ±5% of the feasible target and within its floor and cap (`pricing.opening_listing_error_rate`). The draw is fixed for that vacancy spell. At month zero, anchor the target to twice the original stock’s mean fixed upkeep and add $50 per condition point relative to the original stock’s mean condition. Original
  units draw a reservation profit of 10–40% of fixed upkeep. Reserve units start at
  condition 0 with zero dormant value. Their supply decision compares a funded full renovation with leaving the unit dormant at $0. Below condition 1, a full renovation must finish before listing. Original units retain their reservation-profit rule. Hold the opening ask for six rounds,
  cut 10% once, then cut another 5% once after twelve vacant rounds, subject to the floor and ceilings. After twelve complete vacant months, withdraw only
  if the expected additional wait for rent exceeds six months, in every policy. Each withdrawal draws a uniform 6–18 month cooldown before either
  relisting or renovation (`pricing.withdrawal_cooldown_months`). A standard reserve joins admitted stock at the start of full renovation and becomes available to tenants at completion. Ordinary
  projects cost $15,000/$40,000 for +1/+2, take one/three months respectively,
  and have a 120-month valuation. Full renovations have absolute targets 4–10,
  take eight months and have a 240-month valuation. Both include the invoice, time without rent and post-handover upkeep during vacancy and occupancy. The accompanying archive backtest
  and opening-price audit are described in [the landlord specification](docs/landlord-profit.md).
- Pricing and long-horizon appraisals use the same lease calendar. Use visible completed expiries in the current run for retention, preserve the unit's scheduled wear during construction and operation, and update condition-related expenses and successor rents. Older resolved runs replay their archived cash-flow rule.
- Keep the evidence estimator, investment valuation and action comparison independently swappable. The standard forecast uses up to 36 completed months of the subject’s outcomes at its current quality and 12 months of owner-visible local observations. For an upgrade, evaluate comparable apartments at the target quality and feasible price after construction. Compare each project with actually available alternatives on its own horizon. Credit future outside use on paths still vacant when the wait-based withdrawal review permits exit. Keep the candidate decisions and rejection reasons in the standard run output.
  With the original joint, baseline and schedule archives supplied explicitly, reproduce the fit and held-out error tables with
  `analysis/local_landlord_forecasts/validate_tenancy_forecast.py`.

- Household decisions and affordability use the offered lease term, including in buyout negotiations. The 20-year annuity determines the installment. Standard tenant ages are fixed, with birth-year progression available independently of historical retirement and mortality. Suburban rent uses the latest ask per citywide public vacancy spell in the trailing year, including regulated listings. Every hypothetical later vacancy has its own markdown and withdrawal clock.
- All owners appraise dormant reserve targets together in months 1, 13, 25, … using their own information sets. Monthly funding combines those stored NPVs with existing-unit work and negotiated buyouts followed by reletting or renovation. Take the highest affordable incremental dollar NPV, deduct the full cash commitment, and repeat across properties. Cash at the appraisal date does not restrict which targets are valued. [Capital allocation](docs/landlord-profit.md#annual-reserve-appraisals-and-monthly-capital-allocation)
