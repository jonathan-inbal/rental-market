# Economic model changes in version 0.43

This historical implementation report describes previous versions. Current city presets use fixed household ages, the offered lease term, the trailing-year citywide advertised-rent index and condition-based landlord pricing. [Current specification](mathematical_specification.tex)

This report records version 0.43 and its subsequent historical amendments. Current rental quotes and direct entry with a reservation-profit share use a fixed 36 months including vacancy. The standard project horizons are 120 and 240 months. All policies review listings after 12 vacant months and withdraw if expected time to first payment exceeds six additional months. [Current implementation and validation](landlord-profit.md)


The standard single-run, experimental comparison, and policy-sweep commands use the same model. The 900-, 1,000-, and 9,000-unit active city presets select the revised rules. Version 0.43 used 1,000 units, 600 opening households and 100 owners as its default. The current standard city has 900 opening rentals, 630 opening households and 90 owners. Both use zero inflation and 360 simulated months. Exact replication of a historical result uses the source and settings archived with that run. [Default city configuration](../configs/city_900_units_630_households_360_months.toml)

## What changed from version 0.42

| Decision or measure | Previous behavior | Implemented behavior |
|---|---|---|
| Initial resident selection | Final selection could use the source income mean or base neighborhood scores before the populated neighborhood feedback took effect. | Recompute the provisional resident income reference, neighborhood composition, and suburban quote. Recheck every matched resident. Replace households preferring the suburbs and repeat until the target is met. |
| Utility origins | The lowest quality and lowest attribute values in the current choice environment set the origins of income-sensitive tastes. | Fixed configurable origins of quality 1 and neighborhood attributes 0. Changes to another unit can no longer shift a household's valuation through these origins. |
| Suburban price reference | Used occupied unregulated rents. A fully vacancy-reset city could carry a stale pre-policy median indefinitely despite many new free-price leases. | Use a trailing 12-month median of quality-standardized, freely priced contracts, including vacancy-reset signings. Apply the existing nonlinear full-stock occupancy curve to that index. |
| Vacancy and re-entry | An estimated below-cost market could cause immediate withdrawal. A listing could also sit indefinitely at its cost floor. | Unregulated vacant listings mark down 2% monthly to 120% of current operating cost. Six complete unsuccessful months at the floor trigger withdrawal. Local price recovery can reactivate the unit. |
| Landlord renovation evidence | All landlords saw the same recent neighborhood rent per quality point. A quality increase mechanically raised the rent forecast in direct proportion. | Use the owner's own information-limited sample and the same comparable-quality rule used for rent estimation. Forecast the change in quality-dependent operating costs and the expected time to lease. |
| No-renovation alternative | Used a new lease at current quality even for occupied protected units. Re-letting and future reassessment were omitted. | Compare with the legal renewal actually offered to an incumbent, the expected current-quality vacancy and lease for a vacant unit, or continued zero cash flow for a withdrawn unit that cannot re-enter. |
| Incumbents and renovation | Renovation at expiry could displace a resident without a distinct protection comparison. | Report occupied renovation starts as displacements. A separate `vacant_only` switch prevents an occupied start, including at expiry. The ordinary policy permits renovation at expiry. |
| Buyout bargaining | A tenant could collect compensation for a departure they would choose at zero payment. Staying supplied the bargaining fallback. | Evaluate the ordinary zero-transfer decision on exactly the same visible choices first. Pay only when that household would stay. Bargain against its best credible zero-payment alternative. |
| Economic and demographic exits | Terminal `priced_out` did not identify missed listings. A household head could age indefinitely while continuing to earn and commute as before. | Record the cause of an economic exit separately from age-dependent household dissolution. Retirement changes base income and commuting. Economic exit and death have distinct counts. |
| Surplus | Resident WTP and the requested landlord surplus were available in sweep reports. Changing resident composition, outside prices and owner expenses were difficult to disentangle. | Standard runs save the accounts directly. Matched reports add common-price comparisons and a fixed opening cohort valued in dollars over time, including after departure. Hardship receives a household-month count. |
| Policy identification | Standard sweep varied vacancy rules, buyout rights and coverage together. Both sides' information moved together. | An optional fourth arm holds coverage and vacancy rules equal and disables buyouts. Tenant and landlord information can be set independently. Replications report paired seed-level differences and uncertainty. |
| Empirical comparison | Outputs did not score the model against observed renter-household moments. | Every standard city run reports six NYC renter-household comparisons, age/tenure mobility, signed rents, and renovation forecast performance. A calibration command evaluates a stated grid and held-out seeds. |

## Household utility and opening conditions

Let \(Y\) be the household's monthly base income plus active buyout installments, \(R\) its rent, \(E=300\) its fixed expense, and \(Y_0(t)\) the opening residents' mean income indexed by the configured inflation rate. With \([z]_+=\max(0,z)\), the active one-month settled utility is

```text
C       = Y − R − E
k       = spending_multiplier × (1 − α)
scale   = (Y / Y₀(t))^γ
quality = A (q − c) / (q + s)
U       = k ln(C) + quality + scale × Σ θⱼ [zⱼ − z₀]₊
          + home_attachment + neighborhood_attachment + coethnic_bonus
          + suburban_affinity × 1{suburbs} − commute_penalty
```

A nonpositive spending balance makes the option infeasible. The quality center c passes through 2.5, 4 and 5 at the opening mean, 95th and 99th percentile incomes, before the household taste offset. The default attribute origin is zero. [Income interpolation and weights](model.md#preferences-and-spending) With the default coefficient of 2, a populated neighborhood's desirability is \(5+2\ln(\bar Y_n/Y_0(t))\). Each opening household must prefer or be indifferent to its feasible city contract under the final neighborhood and suburban conditions. This is a conditional resident sample. At less than full information, some residents can still prefer a city vacancy outside their search sample. The recorded monthly rent-equivalent surplus uses settled utility. The 24-month moving-cost surcharge enters choice forecasts. [Utility](../src/rental_abm/decisions/utility.py) · [Opening selection and settlement](../src/rental_abm/simulation.py)

## Suburban rent

An intermediate version used the median actual rent across active market-priced leases. The current preset uses the trailing-year mean of the latest advertised rents per vacancy spell. The calculation below documents the earlier `market_signings` option. [Current pricing rule](model.md#nonlinear-suburbscity-rent-ratio)

For occupancy \(o\), count occupied apartments immediately before the shared search and divide by every physical apartment, including withdrawn and renovating units. Each eligible signing at rent \(R_j\) and quality \(q_j\) contributes \(R_j(5/q_j)^{0.5}\). The reference quality, exponent and observation window are configurable. The common market-matched opening seeds the index. Later windows include freely priced new leases and unregulated renewals, and exclude capped renewals, perpetual-capped signings, posted asks and the current month's search. Carry the previous index forward when the completed window has no eligible transactions. The carry-forward can still bind in a genuinely fully capped market.

```text
M(t)       = median of standardized signing rents in months t−12 through t−1
ρ(o)       = 0.5 + 4.5 / {1 + 8 × [(o/(1−o)) / (0.7/0.3)]^κ}
κ          = ln(21.5 / 8) / ln(57 / 7)
suburb rent = M(t) × ρ(o)
```

The endpoint limits give ratios of 5 at zero occupancy and 0.5 at full occupancy. The two interior anchors give 1 at 70% and 0.7 at 95%. The active presets apply the curve directly. A quality elasticity of 0.5 is a modeling choice. It can be varied independently of the ratio anchors. [Price curve](../src/rental_abm/suburbs_pricing.py) · [Eligible observations](../src/rental_abm/simulation.py)

## Vacancy and withdrawal

For unregulated vacancies, let \(K_t\) be current potential monthly upkeep, including the assessed rent-based charge. First quote at least \(1.2K_t\). On subsequent vacant listing months post \(\max(1.2K_t,0.98R_{t-1}^{ask})\). A unit first posted at the floor in month 1 remains searchable in months 1–6 and can withdraw before search in month 7. An above-floor listing restarts the clock. Letting or renovation clears the spell. The unit pays no upkeep while withdrawn. The owner's local estimate must exceed both the current floor and the lowest estimate recorded since withdrawal before re-entry. This latter check prevents an immediate relisting at the same unsuccessful estimate. Incumbent unregulated renewal offers have a cost floor of \(K_t\). The 1.2 multiplier applies to vacant listings. This earlier version exempted stabilized units from withdrawal. The current operating-loss rule is specified in [Landlord valuation](landlord-profit.md). Unit histories leave unavailable asking rents blank, so a missing offer cannot look like a genuine zero-dollar listing. [Pricing and re-entry](../src/rental_abm/simulation.py) · [Transaction checks](../src/rental_abm/transactions.py)

## Renovation investment

Since version 0.45 the owner's rent forecast uses the latest posted ask per unit in six completed months. The three-month completed-signing sample below still supplies observed leasing waits. [Current pricing rules](model.md#active-information-lease-expiry-and-buyout-rules)

The equations and example below document the version 0.43 runs. From version 0.44 onward, new runs value 240 months after completion. The $10 monthly premium in this example now has a present value of $1,296.86, giving a project NPV of −$4,487.98. [Current appraisal equation](model.md#renovation-unit-states-and-quality-degradation)

The same owner sees a consistent sample for the neighborhood during a decision period. With owner score \(p\), sample the nearest integer to \(pN\) distinct eligible observations, with halves rounded up. For project appraisal the lookback is three completed months of new signings, using the latest eligible signing per unit. Ordinary pricing uses the previous 12 months of signings and renewals. At candidate quality \(q\), use the mean signed rent within one quality point. When the sample contains other qualities only, use \(\bar R\max(0,1+0.10(q-\bar q))\). With no observed signings, defer the project. The asking-price markup belongs to listing decisions. Expected achieved rent uses the estimate before that markup and obeys the appropriate legal ceiling.

Construction costs \(K\) equal 4, 10 or 20 times the last contract rent for upgrades of 1, 2 or 3 points. Construction lasts 2, 4 or 6 months. The actual unit must have completed its cooldown, and the owner must already have the cash. The no-project path uses the incumbent renewal quote or an achievable lease at current quality. A withdrawn unit that cannot re-enter under current evidence has a zero no-project path. For vacancies, expected re-letting delay is the mean observed completed wait for comparable quality, rounded half up, with a configurable one-month fallback. An occupied renewal has no initial vacancy delay.

Let \(F^1_h,F^0_h\) be monthly net cash under the project and its no-project alternative, with \(h=0\) the decision month. Construction earns and spends zero operating cash. During re-letting the landlord pays upkeep without rent. During occupancy, net cash equals rent less quality-dependent fixed upkeep and the scheduled assessment. The current assessment stays in force until its next review. In the archived experiment, the tax rate was 15% of the mean visible standing local rents within one quality point, with the prior assessment carried forward without comparable leases. New runs use the configured tax rate, which defaults to zero. Actual assessments still use all qualifying standing contracts. A review during construction uses the pre-completion quality. The later completed quality takes effect at the first applicable review.

```text
r   = (1 + annual_discount_rate)^(1/12) − 1
NPV = −K + Σ[h=0..H−1] (F¹ₕ−F⁰ₕ)/(1+r)^(h+1)
         + (F¹∞−F⁰∞) / [r(1+r)^H]
```

\(H\) is the first offset by which the projected leasing and reassessment transitions are complete. The net margin is then held constant in real terms. At a zero discount rate an enduring nonzero differential has signed infinite present value. The owner funds positive-NPV projects in descending NPV order, checking remaining cash at each commitment. The perpetuity assumes the incremental margin persists even though the physical unit can wear or be upgraded later. This assumption is economically material. [Project cash flows](../src/rental_abm/renovations.py) · [Comparable samples](../src/rental_abm/decisions/pricing.py) · [Actual assessments](../src/rental_abm/maintenance.py)

**Arithmetic check.** At a 7% annual discount rate, a two-month project increasing monthly net rent from $900 to $910 buys a $10 monthly improvement. Its delayed perpetuity is worth $1,748.78. Foregone net rent is $1,784.85. With a $4,000 cost and immediate re-letting, NPV is **−$4,036.07**. Capitalizing the entire $910 instead yields $159,139.18 before deductions. The historical +$153,156 illustration is consistent with deducting the $4,000 cost and two months of discounted **$1,000 gross rent** from that figure. Gross rent cannot be recovered from the two net figures alone. Version 0.42 already used incremental valuation. Version 0.43 corrects the evidence, counterfactual, waiting time and reassessment entering that differential.

## Buyout bargaining

The equations here document the earlier treatment. The current model uses [lease-term bargaining with payment reversals](model.md#buyouts) and [discounted profit comparisons](landlord-profit.md).

For a monthly rate \(r\) and horizon \(H\), let \(a_H=[1-(1+r)^{-H}]/r\), with \(a_H=H\) at zero interest. The economic and cash constraints give

```text
B = max(0, min[(expected replacement rent − legal renewal quote) × a_H − fee,
               available cash − fee])
```

At its place in the randomized queue, the tenant compares renewal with the best visible replacement and the suburbs at zero transfer over the ordinary 36-month horizon. A tenant who strictly prefers to leave takes that option for zero payment. For a tenant who would stay, evaluate the very same choices at the funded ceiling \(B\) over the tenant bargaining horizon. Let \(j^*\) be the best destination at \(B\). Solve for the smallest \(b\in[0,B]\) at which \(V(j^*,b)\) reaches the best zero-transfer value, including staying. The payment is \(b+0.5(B-b)\). A transfer \(P\) adds monthly income \(P/a_{H_T}\) for \(H_T\) months. The landlord and tenant horizons both default to 240 months and can be changed separately. The baseline assumes landlords can condition payment on the tenant's counterfactual decision on these choices. It models more information about the tenant than landlords would generally have in practice. [Bargaining and valuation](../src/rental_abm/decisions/valuation.py) · [Shared search and negotiation](../src/rental_abm/simulation.py)

## Household lifecycle and hardship

The simulation assigns each household head a reproducible survival draw using seed and identity. With annual death probability \(q_x\) at attained age \(x\), monthly survival is \((1-q_x)^{1/12}\). The model averages the male and female US 2023 period-table probabilities equally and caps survival at age 120. Head death stands in for household dissolution. The home is released, pending commitments are cancelled and the terminal status is `demographic_exit`. This assumption omits survivors forming a continuing household. Retirement occurs at configurable age 65, sets commute to zero, and multiplies base income once by 0.70 for those crossing that threshold. Households drawn already retired retain their age-conditioned income. Buyout installments keep their contracted amount. The retirement ratio is an assumption. The mortality source covers the US Social Security area. [Lifecycle implementation](../src/rental_abm/lifecycle.py) · [SSA 2023 period life table](https://www.ssa.gov/oact/STATS/table4c6.html)

An incumbent who cannot continue or find an acceptable city option and cannot afford the suburbs receives terminal status `priced_out`. The diagnostic distinguishes an affordable listing outside the tenant's visible sample, no currently affordable listing, and a visible currently affordable listing whose forward valuation is infeasible. An applicant who declines entry is a separate case. The fixed-cohort report counts a priced-out exit month as hardship. Following an exit, each later month with unaffordable suburban housing is also unvalued. If the suburbs subsequently become affordable, the report imputes that outside bundle. This reporting convention gives the household no new search turn or city history.

## Welfare accounts and population comparisons

Version 0.46 credits each completed buyout as a lump sum on the tenant side in
the same month the owner pays it. The equations below document the earlier
version 0.43 accounts. [Current transfer accounting](policy-sweep.md#surplus-accounting)

Write settled utility as \(U=k\ln C+A\) at the observed income and bundle. The rent-equivalent surplus relative to the household's own feasible suburban utility \(U_s\) is

```text
WTP = R + C [1 − exp((Uₛ−U)/k)]
CS  = WTP − R
PS  = rents received − renovation outlays − buyout payments
SS  = Σ CS + Σ PS
owner cash profit = PS − fixed upkeep − assessed rent charge − turnover fees
```

The WTP equation holds income, taste weights and the bundle fixed while varying rent. Signed negative surplus is possible. If suburban spending is nonpositive for a **housed** household, its city WTP approaches the affordability ceiling, and CS equals \(C\). This is different from a household with no affordable realized bundle. The report identifies the former in the resident accounts and the latter in the fixed-cohort hardship counts. Month zero has no settlement. The accounts use undiscounted within-window cash. Buyouts appear up front for owners. Annuities enter tenant budgets only when active, and the monthly ledger shows installments accruing to city residents separately. An owner's payment and the tenant's installments have equal contract PV, but their undiscounted cash totals within a finite run can differ. The headline social sum is the project-defined measure. Treating taxes, transfers, public revenue, foregone suburban housing and all resource costs as a complete social account would require additional incidence assumptions. [Welfare implementation](../src/rental_abm/welfare.py)

Three comparisons now answer different questions.

| Output | Population, price and unit |
|---|---|
| `monthly_surplus.csv` | Each policy's actual city residents and current suburban price. Reports total CS, CS per resident-month, opening-resident and entrant contributions, owner cash profit, and cost components. |
| `common_price_consumer_surplus` | Each policy's actual residents at a common suburban rent in that month. Recomputes affordability at that price. The comparison uses the free-market price path across all policies and the no-buyout vacancy-reset path for the matched buyout pair. |
| `realized_bundle_income_gain` | The same opening households across arms, followed through city and imputed outside months until their shared demographic exit. For each valued household-month, solve \(U_p(j_p,Y^*)=U_{ref}(j_{ref},Y_{ref})\). Report \(Y_p-Y^*\) in dollars. Positive means income could be removed from the policy bundle while attaining reference utility. Recompute income-sensitive housing and commute terms at each candidate income. |

The current [matched income calculation](model.md#buyouts) checks the direction of compensation and searches the nearest crossing in that direction. The old global monotonicity assumption has been removed. A month with hardship in either arm contributes one unvalued household-month to the pair. If all households in a month are unvalued, its dollar subtotal is blank. Death ends observation. Post-exit housing is an imputed outside outcome, and its attachment term starts at zero. This is a realized-bundle comparison with observed placements and frozen characteristics for that month. It does not solve the household's search problem again when hypothetical compensation changes its income. [Matched accounts](../src/rental_abm/policy_comparison.py)

## Policy identification and uncertainty

The established three-policy sweep uses 100% vacancy-reset stabilization with buyouts, 50% perpetual stabilization, and free market. Its contrasts combine several policy changes. The additional `vacancy_reset` arm can match `buyout_reset` in coverage, unit identities, vacancy treatment, renewal cap, and renovation rights. The difference within that pair isolates permission to bargain within the model. Both can use `--renovation-tenancy vacant_only`. Separate flags control each role's information. Each seed shares the opening city and identity-keyed exogenous characteristics. Search paths can diverge after choices differ. For a metric, the interval uses the sample of within-seed differences \(d_s\) and reports \(\bar d\pm t_{S-1,.975}s_d/\sqrt S\). A single seed has a mean difference and blank interval bounds. Small-seed intervals describe simulation variation only. Empirical work finding mobility and supply responses to rent regulation motivates reporting displacement and exit separately. [Comparison runner](../scripts/run_experiments.py) · [Diamond, McQuade and Qian](https://www.nber.org/papers/w24181)

## NYC calibration

The target population is NYC renter households. The calibration output records each monthly moment, the 2023 survey target, and their difference. For spending multiplier and vacancy markdown candidates, average each simulated moment over the final observation window. Minimize mean squared relative discrepancy across moments, averaged over the specified training seeds. Evaluate the selected setting on disjoint validation seeds. The fit is reported in its experiment directory. The reference year and target definitions come from the 2023 NYC Housing and Vacancy Survey, tables 6, 9 and 10 and the rent-burden discussion. [HPD survey report](https://www.nyc.gov/assets/hpd/downloads/pdfs/about/2023%20NYCHVS%20Selected%20Initial%20Findings.pdf) · [Calibration moments](../src/rental_abm/calibration.py) · [Fitting command](../scripts/calibrate_nyc.py)

Available vacancy divides actually listed vacant homes by occupied plus listed homes. It differs from the full physical vacancy rate in the suburb price mechanism. Recent-mover share uses current tenures below 12 months once a full model year is observable. Its survey proxy is 325,400 renters who moved in 2022 divided by 2,324,000 renter households observed in 2023. The survey uses the previous calendar year. The model uses a trailing twelve-month window. Rent burden uses simulated contract rent divided by modeled household income. The survey burden includes separately paid utilities, and model income, buyout treatment, subsidies and the stock of public housing do not reproduce NYC survey definitions. Model amounts are interpreted in 2023 dollars for this exercise. The model also exports movement and renewal rates by age and tenure, signed rents and completed vacancy durations, and achieved-minus-forecast rent and wait for renovated units. An unobserved re-let stays identifiable. Sorted location preferences can vary substantially by household characteristics, so aggregate calibration alone cannot identify them. [NYCHVS definitions](https://www.nyc.gov/assets/hpd/downloads/pdfs/about/2023%20NYCHVS%20Selected%20Initial%20Findings.pdf) · [Bayer, McMillan and Rueben](https://www.nber.org/papers/w10865)

## Reproduce the checks

```bash
python scripts/run_simulation.py --months 2
python scripts/run_experiments.py --config configs/city_900_units_540_households_360_months.toml \
  --months 24 --immigration-rate .07 --tenant-information .5 --landlord-information .5 \
  --matched-buyouts --replications 2
python scripts/run_experiments.py --config configs/city_900_units_540_households_360_months.toml \
  --months 24 --immigration-rate .07 --tenant-information .5 --landlord-information .5 \
  --matched-buyouts --scenarios vacancy_reset buyout_reset --renovation-tenancy vacant_only
python scripts/calibrate_nyc.py --config configs/city_900_units_540_households_360_months.toml \
  --months 60 --window 12 --spending 1.5 2 --vacancy-markdown .02 \
  --training-seeds 123 124 --validation-seeds 125
python -m unittest discover -s tests -q
```


## Verification results

All **256 tests passed**. The standard 1,000-unit baseline, eight runs of the four-policy comparison, two vacant-only runs, and five calibration runs completed. All 16 archived source digests matched the working Python sources and entry points. Replaying the saved standard baseline reproduced the opening and final states, four monthly histories, event log, monthly surplus and NYC calibration data byte for byte. All 16 opening diagnostics found zero selected households strictly preferring the suburbs at final opening conditions. Across the 16 runs, independently summed owner receipts and costs reproduced the reported monthly producer surplus and cash profit to within $0.000001. Standard baseline settings as run (archived `save/economic_review/baseline/20261118T195648_627734Z_buyout_reset_seed123/config_resolved.json`)

The 24-month comparison used 900 units, 540 opening households, 7% potential immigration and 50% information on each side. The two reset arms had identical 100% designation. The unrestricted-renovation comparison produced the following counts. Four-policy summary (archived `save/economic_review/comparison_20261118T195635_348284Z/summary.csv`) · Monthly displacement figure (archived `save/economic_review/comparison_20261118T195635_348284Z/plots/displacement_comparison.png`)

| Matched reset policy | Seed | Completed buyouts | Already leaving at zero payment among tenants offered a buyout | Residents displaced by renovation |
|---|---:|---:|---:|---:|
| Buyouts allowed | 123 | 92 | 56 | 36 |
| Buyouts disabled | 123 | 0 | — | 38 |
| Buyouts allowed | 124 | 90 | 62 | 35 |
| Buyouts disabled | 124 | 0 | — | 38 |

Under the separate vacant-only protection, both seed-123 arms recorded **zero renovation displacements**. The arm permitting buyouts still completed 98. Under ordinary renovation rights, 48 opening household-months for seed 123 and 50 for seed 124 were unvalued across the matched pair. The seed-123 control compared with itself gave a cumulative income gain smaller than one millionth of a dollar. Vacant-only comparison (archived `save/economic_review/protection/comparison_20261118T195635_362340Z/summary.csv`) · Seed 123 paired monthly welfare (archived `save/economic_review/comparison_20261118T195635_348284Z/seed_123/buyout_pair/matched_monthly_accounts.csv`)

The NYC exercise used the 900-unit preset with 50% stabilization, buyouts, 10% potential annual immigration and each role's standard information distribution. Both candidates used a 2% monthly markdown. The training criterion selected spending weight 2.0 over 1.5 on seeds 123 and 124. The following model values average the last 12 monthly moments of the 60-month held-out seed 125. Held-out calibration data (archived `save/economic_review/nyc_calibration_20261118T195635_343838Z/fit.csv`) · [NYC survey estimates](https://www.nyc.gov/assets/hpd/downloads/pdfs/about/2023%20NYCHVS%20Selected%20Initial%20Findings.pdf)

| Moment | NYC target | Held-out model |
|---|---:|---:|
| Available rental vacancy | 1.41% | 29.33% |
| Median monthly contract rent | $1,641 | $2,365 |
| Median annual renter household income | $70,000 | $59,153 |
| Median rent burden | 29.50% | 50.15% |
| Median rent burden below $70,000 | 54.00% | 54.84% |
| Recent-mover share | 14.00% | 79.52% |

The city starts 60% occupied. Available vacancy is over twenty times the NYC estimate in this window, and recent mobility exceeds the benchmark by about 65.5 percentage points. The relative-error criterion gives vacancy substantial influence because its target is small. These results establish a poor fit for this experiment even though the below-$70,000 burden is close. This grid compared two spending weights at one markdown on a single housing-policy configuration. It does not identify a uniquely calibrated preference coefficient or establish a policy ranking for New York.
