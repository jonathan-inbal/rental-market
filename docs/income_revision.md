# Income-only tenants and finite buyout payments (version 0.2.0)

**Historical version 0.2.0.** The current city uses a 20-year payout and an income-based moving expense. The annuity identity below still applies. [Current buyout income](model.md#consumption-and-buyout-income) · [Moving expense](model.md#estimated-moving-cost)

User-selected defaults: 7% effective annual discount rate, shared by tenants and
landlords; 10-year buyout payout term; zero tenant moving costs. No tenant wealth
balance, asset drawdown, saving or borrowing is modeled.

Let R be the effective annual rate, r=(1+R)^(1/12)-1 the effective monthly rate,
N payout years, M=12N payout months, and B the one-time landlord payment.

    A(M,r) = sum((1+r)^(-k), k=1,...,M)
    a = B/A(M,r) = B*r/[1-(1+r)^(-M)]  when r > 0
    a = B/M                             when r = 0

At R=0.07, N=10 and B=10,000: r=0.005654145387405277 and a=115.003300045173.
Amounts are kept at floating-point precision internally, not rounded to cents.
A month-m execution creates payments in months m,...,m+119. Month m+120 has no
payment from that stream. Additional buyouts create separately dated streams.

    total_income(t) = base_income(t) + sum(active monthly payments at t)
    other_spending(t) = total_income(t) - rent(t)

Utility requires other_spending > 0. No rent-to-income percentage rule is added.
The input income column is base monthly household income; output income is total
monthly income, accompanied by base_income and annuity_income. A scheduled base
income shock does not change a stream's fixed monthly payment.

## Run configuration

In the [economy] section of a current TOML:

```toml
annual_discount_rate = 0.07
buyout_payout_years = 10.0
```

Or at launch:

```bash
python scripts/run_simulation.py --config configs/demo.toml --annual-discount-rate 0.07 --buyout-payout-years 10
```

Both flags also work with run_experiments.py and --replay. Overrides create new
runs; they do not edit archived inputs. Saved config_resolved.json contains the
effective annual rate and payout years. manifest.json also records the derived
monthly rate and discount factor.

R must be finite and >=0. N must be finite and represent a positive integer number
of months; e.g. 0.5 years is supported, 1.1 years (13.2 months) is rejected.
The rate is fixed within each run. For a different rate, initiate another run.

Payout duration, forecast duration, and run duration are separate:

- buyout_payout_years=10 sets 120 payments per completed buyout.
- horizon=36 (existing default) sets H=36 months of tenant utility forecasts and
  landlord rent-differential forecasts. It is editable in TOML. If H<M, the decision
  evaluates only payments within H; remaining payments still occur when simulated.
- run.months=36 (existing default) sets how many months the simulation executes.

No horizon is silently changed to another. Tenant forecasts account for stream
expiration within their H months; after expiration only base income and any other
active streams remain. The baseline forecast still holds future rent and base
income fixed and does not anticipate future moves or unknown buyouts.

## Upgrade the previous project

Use this complete ZIP in a separate directory. It includes the demographic generator
and supersedes the prior demographic add-on. Keep earlier saved runs with their
original 0.1.0 code for reproducibility; the economic model has changed.

For your own previous TOML, remove tenant_discount, landlord_monthly_discount and
moving_cost; add annual_discount_rate and buyout_payout_years. Change
components.consumption from "wealth_drawdown" to "income_budget". Old configurations
are not silently migrated because doing so would assign a rate and payout term.
Old input CSV wealth columns are ignored by the loader, but no wealth field is
created. New generators and bundled inputs omit that column. The demographic
copying script strips it if present in old inputs.

## Logging and accounting

Completed buyout events contain the lump sum, monthly_income_added, and income
stream start/end months. Expirations have buyout_income_expired events. Aggregate
logs contain active annuity income, additions and expirations; tenant logs contain
base income, active annuity income and their total. Agent state JSONs retain all
stream dates and amounts, including expired records.

The landlord pays the lump sum once, using the existing escrow mechanism. Monthly
annuity income is not another landlord expense. No investment account or annuity
provider balance sheet is simulated. Landlord cash plus escrow satisfies:

    change = rent receipts - operating costs - executed buyouts - turnover costs

The existing landlord turnover cost is separate from the removed tenant moving
cost; no change to that existing parameter was requested in this revision.

## Other existing assumptions (historical version 0.2)

The current model documentation supersedes the historical outside-budget and
initial-assignment defaults below. Version 0.6 uses a starting-average reservation
benchmark, month-zero matching, maintenance inflation and automatic immigration.

This revision implements the requested budget and buyout changes. It does not
calibrate demographic means or change the existing demographic income floor,
outside rent, preference weights, pricing beliefs, entry schedule, rent caps,
landlord turnover costs or search limits. Their numeric values remain in the
supplied JSON/TOML/CSV files. In particular, demographics.json still has the
previous illustrative income_floor=900 and the run TOMLs have outside_rent=700;
these are not empirical estimates. The demographic generator still defaults to
stopping on an infeasible initial rent assignment; --unaffordable release is an
explicit opt-in that instead schedules those households to search in month 1.
