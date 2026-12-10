# Landlord valuation and opening-city audit

The standard city uses discounted unit cash flows for every landlord decision. Version 0.50 prices openings and renewals over one year plus expected vacancy. The tenancy forecast introduced in version 0.49 values a signed lease from the rent actually agreed and the observed histories of comparable tenancies. It predicts first signing, continuing occupancy, subsequent tenants and active upkeep separately. The checks below use completed offer and unit histories. [Active settings](../configs/city_900_units_540_households_360_months.toml) · [Forecast scores](../analysis/local_landlord_forecasts/tenancy_backtest.json) · [Fixed-city audit](../analysis/local_landlord_forecasts/tenancy_opening_audit.json)

## Switchable landlord beliefs about vacancy

Select `pricing.vacancy_belief_rule` in TOML or pass `--vacancy-belief-rule` to the single-run or comparison command. `fitted` selects the standard archive-fitted forecast. Both heuristic settings use the same forecast of the probability that tenants take a vacant unit at asking rent \(r\) during one monthly search round.

\[
p_i(r)=\operatorname{logit}^{-1}\!\left[a_i-b_i\log(r/R_i)-c_i(v_i-v_0)\right].
\]

Here \(R_i\) is the mean rent of quality-comparable transactions in the owner's neighborhood sample over the configured lookback (24 months in the standard city). The sample contains the latest signing or renewal of each visible unit. The subject unit is excluded. An empty quality band triggers the local mean and continuous quality adjustment. An empty signed sample triggers the same calculation on visible posted asks, followed by the owner's previous rent for their own unit. A peer listing with no observable reference supplies no training example. A one-cent numerical floor protects the logarithm.

The competition measure \(v_i\) is the number of other visible vacancies with public asks at the opening snapshot, divided by the observer's information fraction times local on-market stock, including occupied and reserved rentals. The estimate is capped at one. An owner with zero information uses the reference vacancy for this feature. Each owner uses the same monthly comparable and inventory samples when quoting and when learning. The lease-up estimate flows into the ordinary discounted valuation for openings, rejected renewals, renovations, reserve admissions, re-entry and buyouts. Incumbent acceptance and cash flows conditional on a signed lease use the separate standard tenancy models.

| Setting | Default | Meaning |
| --- | ---: | --- |
| `belief_intercept` | 0 | Initial log odds at the reference rent and vacancy |
| `belief_price_weight` | 4 | Initial response to log relative asking rent |
| `belief_vacancy_weight` | 4 | Initial response to local vacancy measured as a fraction |
| `belief_reference_vacancy` | 0.10 | Reference vacancy |
| `belief_learning_rate` | 0.20 | Monthly update step |
| `belief_batch_damping` | 10 | Shrink a small monthly update toward zero |

These are experimental starting parameters. At reference vacancy the initial monthly chance is 50% at the comparable rent and about 41% at a 10% premium. At the comparable rent and 20% vacancy it is about 40%.

With `fixed_heuristic`, beliefs stay at the configured coefficients. With `adaptive_heuristic`, every landlord monitors their own posted vacancies and a reproducible random information-score fraction of peers' postings in each neighborhood where they hold property or reserve rights. Monitoring begins immediately before monthly tenant search. A newly signed lease or binding reservation is a success, an offer still available at the end of search is a failure, and an unconfirmed disappearance is censored. Continuing listings can supply one new observation per month per observer. Month-zero clearing supplies no training labels.

For the \(n\) usable observations, write \(x=(1,-\log(r/R_i),-(v_i-v_0))\), \(w=(a_i,b_i,c_i)\) and \(y\in\{0,1\}\). Once the search round ends, update

\[
w_{i,t+1}=\Pi\left(w_{i,t}+\frac{\eta}{n+d}\sum_{j=1}^n x_j(y_j-p_j)\right).
\]

The projection \(\Pi\) keeps both slopes nonnegative. With no outcomes, the landlord keeps their previous coefficients. These are predictions for the offers actually observed. Market selection and shared peer observations limit a causal interpretation of the coefficients.

Each heuristic run saves one row per owner per month in `landlord_learning.csv`. Counts, mean predicted take-up, realized take-up and Brier score use that month's pre-search predictions. Coefficients in that row apply from the next month. The listing events separately record each issuing owner's reference rent, vacancy gap and predicted take-up at the actual ask.

## Occupied-rent cap

The standard multiple is `pricing.occupied_rent_cap_multiple = 1.20`. Take the arithmetic mean of the monthly contract rents actually paid on **all current leases** in the unit's neighborhood within ±1 quality point, including regulated tenancies and the subject lease at renewal. This ceiling uses the complete local contract register. The owner's information score governs the separate demand forecast. The register reflects departures and renovation displacements already processed before quoting.

If the band is empty, use the neighborhood's current mean contract rent adjusted by 10% per quality point of difference from its mean quality, with a lower bound of zero. A neighborhood with no signed leases has no observed cap until its first contracts exist. The initial all-vacant market uses the configured opening procedure. The resulting contracts constrain the remaining opening listings.

A vacant offer must satisfy the applicable cost floor, legal limit and occupied-rent cap. If the interval is empty, the continuing-rental forecast has zero receipts and includes active upkeep. A stabilized vacancy withdraws when that forecast implies a loss. An unregulated vacancy with an empty interval continues its vacancy clock without an offer. The model checks again the next month. Unregulated units remain subject to their 24-month withdrawal deadline. For a renewal the occupied-rent cap permits the existing rent to continue, and an increase must respect both ceilings.

## Decisions before and after

| Decision | Previous city rule | Current rule |
| --- | --- | --- |
| New vacancy | Optimize 36 months at a single estimated wait. Keep the ask and subsequent occupancy constant when valuing it. Rivals supplied a full-inventory congestion signal. | Maximize expected receipts less upkeep over 12 months plus expected vacancy for each feasible ask. Use the owner's sample, the price actually posted in each forecast month, and possible withdrawal. |
| Expiring lease | Take 98% of a six-month comparable ask, subject to incumbent rent, upkeep and legal restrictions. | Optimize over 12 months plus expected vacancy from rejection. Apply the legal ceiling and occupied-rent cap. An incumbent above the occupied-rent cap may renew at the current rent. |
| Renovation | Estimate delays from completed local leases over three months. Value construction and then 240 additional operating months. | Compare ordinary projects over 120 months and full renovations over 240 months. The feasible rent after completion comes from the ordinary rental pricing decision. Construction, subsequent vacancy, increased upkeep and the current-quality alternative all enter the comparison. |
| First reserve admission | Enter when a capped estimated rent covered current upkeep plus a monthly outside-use value. Another vacant listing could qualify a unit on its own. | Use the ordinary listing window and the unit’s reservation-profit hurdle. Consider renovation if profitable at a higher quality. |
| Listing an admitted reserve | An unregulated unit retained a floor equal to the greater of 120% of upkeep and upkeep plus its alternative-use value. | Apply the ordinary listing floor. Reservation profit governs participation in the rental market. |
| Withdrawal and return | Six complete vacant months at the floor triggered withdrawal. Re-entry used a price comparison. | Every vacant listing can withdraw when operating profit falls below the hurdle. Unregulated vacancies also have a 24-month deadline. Re-entry requires evidence that the unit clears the hurdle. |
| Buyout ceiling | Value the replacement-minus-renewal rent as a 20-year annuity with immediate replacement occupancy. | Use the same 240-month operating forecasts for the released unit and its no-deal alternative. Deduct the turnover fee and check spendable cash. The tenant's bargaining and payout rules continue to use their own parameters. |

The time horizons are independent TOML settings. Rental and renewal use `pricing.opening_horizon_months` as the base term under `pricing.rental_horizon_rule = "term_plus_vacancy"`, projects use `economy.renovation_horizon_months`, reserve decisions use `pricing.reserve_horizon_months`, and the vacancy deadline is `pricing.vacancy_deadline_months`. Buyout horizons have their own settings. The four city-size presets use the shared rule. The resolved configuration also serializes fields for historical modes. In particular, the legacy six-month floor clock and three-month renovation evidence window do not control the active shared rule. Demonstration configurations and resolved historical snapshots retain their specified legacy mechanisms. [Appraisal callers](../src/rental_abm/landlord_appraisal.py) · [Configuration and archive loading](../src/rental_abm/config.py)

## Information at the decision date

1. Freeze one neighborhood snapshot at the beginning of month $t$, before this month's admissions, renovations, repricing or tenant search. Count admitted units as local stock. Dormant reserve units enter the stock count upon admission.
2. Collect each distinct unit's most recent signed price and quality in completed months $t-24,\ldots,t-1$. New leases, renewals, regulated contracts and opening contracts all qualify. Collect currently available vacancies separately. A previously public quote contributes its latest ask and spell age. An available unit without a prior quote contributes to vacancy pressure. A unit seen as vacant at the cutoff can subsequently withdraw that month.
3. An owner with score $s$ sees a uniform sample of $\lfloor sN+0.5\rfloor$ units without replacement in each pool. Each owner uses one reproducible draw per pool, neighborhood and month. Exclude the subject from the drawn comparables. Evaluate all its candidate prices and qualities against those same samples.
4. Let $B$ be the mean comparable signed rent within one quality point. If the observed qualities fall outside that band, use the local sample mean rent times $\max(0,1+0.10(q-\bar q))$. Construct the visible asking-price reference $L$ separately by the same rule. If signed prices are absent, use the visible asking reference for $B$, then the unit's own last rent. If asking prices are absent, use $L=B$. A one-cent numerical minimum protects price logarithms.
5. The visible rival count $N_v$, mean age of those listings $\bar a$, and public admitted neighborhood stock $S$ measure competition. The regression uses $z_v=\log(1+100N_v/(sS))-\log(11)$ for positive sample exposure. A zero information score gives the owner its own fallback rent and neutral vacancy-pressure input. Future rent-based maintenance assessments use a separate score-limited sample of outstanding contracts within one quality point. The actual assessment uses all qualifying outstanding contracts.

A fully occupied neighborhood can have signed rent evidence and zero rival vacancies. A long-unlet listing contributes to congestion and its latest ask, and supplies a signed price only if an eligible contract actually occurred inside the window. [Snapshot and sampling](../src/rental_abm/landlord_market.py)

## Lease-up and discounted profit

For initial signing at price $r$, $h_0=\operatorname{logit}^{-1}(\beta_0^\top x(r))$. Later signing uses the ask actually posted in each remaining round and adds $\log(1+d)$ for the listing's age. Renewal acceptance adds the incumbent's tenure and the offered increase over current rent. The original predictors cover the offer relative to comparable signed rents, competing asks, vacancy pressure, listing ages, unit quality, real local rent level and regulation. 

The same owner-visible sample also supplies a comparable **move-in rent** $M$, current low competing asks, the ratio of observed move-ins to vacancies and the fraction of completed move-ins that leased immediately. $M$ uses the subset of the sampled latest contracts that were move-ins, with the same quality rule and $B$ as fallback. The model also knows the unit's own previous rent and whether it is in the core. Two additional price terms, $\max(0,\log(r_{\rm real}/k))$, allow demand to fall more steeply at high prices. The breakpoints are the 75th and 95th percentiles of observed training move-in prices, approximately $2,088 and $3,519 in opening dollars. The three fitted own-price responses are nonincreasing. [Information and feature definitions](../src/rental_abm/landlord_market.py) · [Fitted coefficients and occupancy tables](../src/rental_abm/tenancy_forecast.json)

The probability of first signing at delay $d$ is $h_d\prod_{j<d}(1-h_j)$. For the opening hold, compute expected fully vacant rounds if this price were held constant, $W=\sum_{d=0}^{K-1}\prod_{j=0}^d(1-h_j)$. The vacancy forecast cutoff $K$ is 36 months for a protected unit and at most the remaining 24-month vacancy window for an unregulated one. Hold for $\max(1,\lceil W\rceil)$ rounds, then cut 2% every unsuccessful month to the floor. Recalculate signing probabilities along that actual markdown schedule for valuation. The listing event records the hold forecast, the probability of remaining unlet at the pricing cutoff, and expected delay and signed rent conditional on finding a tenant.

For each candidate opening price, let $S_j(r)$ be the probability the original listing remains unsigned after the first $j$ search rounds, using each month's scheduled ask. The expected capped wait and the pricing horizon are

$$
W(r)=\sum_{j=1}^K S_j(r),\qquad H(r)=12+W(r).
$$

Immediate signing contributes zero vacant months. An unsigned spell contributes at most $K$. The fixed-ask wait determines the first markdown date. The wait under scheduled markdowns determines the valuation horizon. A renewal with acceptance probability $p(r)$ has expected vacancy $(1-p(r))(1+W_{\rm replacement})$, since a departing incumbent releases the unit the following month. Both renewal outcomes are valued over the same candidate-specific horizon. A fractional final month contributes that fraction of its discounted cash flow. The event log records the planned wait and valuation horizon separately. An offer with a longer predicted wait gets more calendar months in its valuation. The window targets roughly one year's rent collection in expectation, and does not guarantee a full year of receipts for every realized tenancy.

With annual effective discount rate $i=0.07$ by default, the monthly discount factor is $v=(1+i)^{-1/12}$. For each feasible action $a$ the owner values

$$
V_H(a)=-K_a+\sum_{k=1}^H v^k\,E[\text{rent received}_k-\text{operating expense}_k\mid a,\mathcal I_t].
$$

An exposed vacancy earns zero and pays full routine upkeep until signing or withdrawal. Conditional on signing at price $s$, a month at tenancy age $a$ has expected operating cash

$$
P_{\rm same}(a)\,R_{\rm same}(s,a)
+P_{\rm successor}(a)\,R_{\rm successor}(M,a)
-P_{\rm active}(a)\,C_a .
$$

The signing month has $P_{\rm same}=P_{\rm active}=1$ and pays exactly $s$. Subsequent occupancy probabilities come from unit-month records with tenant IDs. Vacancy earns zero, an active vacancy pays upkeep, and inactive units pay zero. $R_{\rm same}$ starts at the signed rent and can grow at reviews by the historical same-household rent multiplier, subject to regulation. $R_{\rm successor}$ uses the visible move-in rent times the historical successor-rent multiplier, subject to the applicable vacancy cap. A zero cap follows the household under vacancy reset and follows the apartment under perpetual stabilization. The forecast uses the current upkeep assessment until the next scheduled review and the owner's sampled assessment thereafter. [Cash-flow calculation](../src/rental_abm/tenancy_cash.py) · [Price selection](../src/rental_abm/landlord_profit.py)

The history tables distinguish new lettings from accepted renewals, regulation, the core, local vacancy, the previous contract relative to the move-in rent and incumbent tenure. They pool sparse groups with broader parent groups. The standard age bands start at months 0, 1, 3, 6, 12, 18, 24, 36, 60 and 120. The last band's averages carry forward. This approximates future market conditions and discretionary investments. The forecast holds a failed first spell out of rental use after its withdrawal deadline for the rest of that appraisal. Actual units can qualify for re-entry in later decisions. [Cohort construction](../analysis/local_landlord_forecasts/tenancy_data.py)

The opening optimizer compares the configured 41 prices from 50% through 150% of (B), clipped to the occupied-rent ceiling, legal ceiling and ordinary floor. A selected opening price can exceed the local average. An incumbent optimization has continuous support from current rent to the permitted renewal ceiling. It values acceptance immediately and, on rejection, one month of upkeep without rent followed by a new listing. A stabilized zero cap with a current-rent floor gives exactly one legal renewal price. The tenant's actual choice is still made by the tenant's own utility function.

Version 0.50.1 evaluates the full price grid in one NumPy calculation. For each possible signing month it looks up the discounted receipts and active upkeep for the remaining tenancy months, prorates the fractional last month and weights by the signing probability. The single-horizon ledger supplies an independent numerical check. [Cash-flow implementation](../src/rental_abm/tenancy_cash.py) · [Pricing regression checks](../tests/test_shared_landlord_profit.py)

## Investment, withdrawal and re-entry

Minor and intermediate projects add one and two quality points for $15,000 and $40,000. They take one and three months respectively and share a 120-month cooldown. A full renovation sets the completed apartment to a chosen higher integer quality from 4 through 10. It takes eight months for every target and has independent eligibility, including for a quality-1 reserve. A project starting in month $m$ returns to the market in $m+1$, $m+3$ or $m+8$, respectively. Full renovation leaves the ordinary-project clock intact.

For a full target `q = 4 + n`, the fixed upfront cost is

    K(q) = 100,000 + 10,000 n + 5,000 n(n+1)/2

Targets 4 through 10 therefore cost $100,000, $115,000, $135,000, $160,000, $190,000, $225,000 and $265,000. Costs are specified in model dollars. The landlord must have the cash at commitment. An occupied unit still requires a lawful lease ending and, under the standard rule, a funded advance notice.

The ordinary-project horizon is 120 months from the decision and the full-project horizon is 240. Both include construction, vacancy after handover, quality-specific operating costs, periodic rent assessments, legal rent caps and discounted receipts. Continuing the tenancy, listing as-is or leaving the unit dormant provides the applicable baseline. A positive project NPV must also cover the unit’s reservation-profit stream after paying the upfront bill and upkeep. Landlords rank affordable improvements by incremental NPV divided by the discounted annuity factor for that project’s horizon. The highest monthly-equivalent gain is funded first and available cash is rechecked for each subsequent commitment.

Original stock draws a reservation-profit share uniformly between 0.10 and 0.40. Reserve stock draws between 0.50 and 2.00 and starts at quality 1. Each share is drawn once by seed and unit ID. Its dollar value each month equals that share times the unit’s current fixed upkeep. The separate local-rent assessment is an operating expense. With the standard $200 base, the initial reserve therefore requires $500–$2,000 in monthly profit.

Owners use their usual price-dependent vacancy and rent forecast when comparing immediate listing with keeping a unit off market. The hurdle is discounted over the expected months of rental operation, including vacancies while offered. A vacant listing with forecast operating profit below the hurdle withdraws even when its profit is positive. This applies to every policy and both stock origins. Unregulated listings also retain the 24-month deadline. Firm reservations and existing leases are honored. A withdrawn unit or dormant reserve can enter as-is or via a cash-funded profitable renovation. An unactivated or withdrawn unit incurs no upkeep until it enters or construction begins. The reservation profit is a decision threshold. It is recorded separately from cash expenses.

After withdrawal in month $w$, the unit can next qualify for direct re-entry or start a renovation in month $w+C$. Each withdrawal draws $C$ uniformly from the integers 6 through 18. Set the inclusive bounds with `pricing.withdrawal_cooldown_months = [6, 18]`, or supply one integer for a fixed delay. The model saves the eligibility month and uses the run seed, apartment ID and withdrawal month to reproduce the draw across policies. The usual profitability and funding checks apply once the delay expires. The clock applies to original rentals and previously admitted reserves. A never-admitted reserve remains eligible for its first investment decision. An opening snapshot with an undated withdrawal counts from month zero.

For discount factor `v` and project horizon `H`, the monthly-equivalent gain is

    (project operating PV − best feasible as-is operating PV − v^notice × upfront cost)
    / sum(v^t for t=1…H)

The occupied notice month is common to both paths. Each construction month carries upkeep without rent. The owner uses the same leasing probabilities, legal caps, markdowns, and local evidence as the rent-setting forecast. The first signing date remains uncertain after construction ends.

The buyout maximum is $\max(0,\min(\mathrm{cash},V_{\mathrm{release}}-V_{\mathrm{no\ deal}})-\mathrm{turnover\ fee})$. The standard ordinary-choice protocol pays only tenants who would stay without compensation. The no-deal cash flow in the bid is therefore conditional on renewal at the actual offer. If the chance of reaching bargaining is $p$, it multiplies both the incremental benefit and the conditional payment and cancels from the ceiling. An ordinary renewal forecast averages the acceptance and rejection paths. Cash is rechecked at the tenant's turn. This is owner decision accounting. The published tenant and producer welfare measures keep their separate accounting conventions.

## Vacancy accuracy on archived opening asks

On 2,936 held-out openings in the seed-123 buyout/reset city, months 205–325, the fitted model predicted 2.67 fully vacant months at the actual archived opening asks with the planned markdowns. The restricted time to first signing in the original listing spell averaged 4.02 months. An unsuccessful spell is assigned the cutoff on this measure even when its listing ended earlier. Counting only observed vacant listing months gives 3.46. Immediate signing was predicted for 56.8% and occurred for 65.4%. At the cutoff the model predicted 2.3% unsigned against 5.7% observed. These data establish forecast error under the archived pricing policy. [Reproduce the vacancy check](../analysis/local_landlord_forecasts/audit_vacancy_wait.py)

## Historical 36-month profit accuracy on archived offers

Each target is the discounted rent collected less upkeep actually paid over the offer month and the following 35 months. The fit used 60,875 offers, with training outcomes ending at month 159 in the current-policy city and month 239 in four seed-125 policy runs. In the current-policy city the first evaluated offer was in month 205. The other tests used separate runs. The two pricing-schedule archives reuse seed 126 and share a starting city. The final schedule was held back through the high-rent revision. These windows overlap across offers. [Fit and scoring code](../analysis/local_landlord_forecasts/validate_tenancy_forecast.py) · [Counts, bias, RMSE and benchmarks](../analysis/local_landlord_forecasts/tenancy_backtest.json)

| Mean absolute 36-month operating profit error | Offers | Version 0.48 | Version 0.49 |
|---|---:|---:|---:|
| Recent standard city, new listing | 2,936 | $15,430 | $13,238 |
| Recent standard city, renewal | 7,295 | $12,591 | $8,715 |
| Separate city seeds 124 and 126, new listing | 5,285 | $9,839 | $8,959 |
| Separate city seeds 124 and 126, renewal | 24,348 | $6,207 | $5,459 |
| Alternative pricing schedule, new listing | 906 | $7,754 | $8,457 |
| Alternative pricing schedule, renewal | 4,943 | $6,515 | $5,972 |
| Final pricing schedule, new listing | 490 | $6,021 | $5,260 |
| Final pricing schedule, renewal | 4,707 | $4,188 | $3,645 |

Recent standard-city openings still overpredict profit by $4,836 on average, up from $1,891. Renewal bias falls from +$4,995 to +$2,033. On the independent city seeds a full-collection renewal benchmark has lower absolute error ($4,652) and higher RMSE ($12,362) than the revised model ($5,459 and $8,947). The checks cover historical offered prices. Counterfactual optimal prices, equilibrium changes and 120- or 240-month profit accuracy require separate evidence.

## Historical version 0.48 backtest

The target was the discounted sum of unit rent received minus maintenance actually paid in the offer month and the following 35 months. Each archive's unit-month receipts and costs were reconciled to its monthly owner ledger. Training used 52,408 opening or renewal offers in seed 125 across four policies, origin months 25–204, with all outcomes complete by month 239. The principal check used a different city and seed 126, origins 240–325, with all outcomes complete by month 360. An additional untouched stock, seed 124 under permanent stabilization and the standard household spending coefficient, supplied a second check. The primary training and test archives have a 50% information score and a 1.5 spending coefficient. The current baseline spending coefficient is 2. [Reproducible fit](../analysis/local_landlord_forecasts/fit_landlord_profit.py) · [Full scores by policy](../analysis/local_landlord_forecasts/profit_backtest.json)

| Seed 126 test set | Offers | Mean actual 36-month profit | Model mean absolute error | Full-collection mean absolute error | Training-fitted collection benchmark error | Model RMSE | Model R² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fresh vacancy | 4,198 | $2,633 | $9,557 | $22,918 | $17,100 | $13,682 | 0.780 |
| Incumbent offer | 19,223 | $21,643 | $6,358 | $4,818 | $9,513 | $9,532 | 0.907 |
| Both | 23,421 | $18,236 | $6,931 | $8,062 | $10,873 | $10,399 | 0.893 |

The three logit fits minimize average binomial negative log likelihood with a 0.0001 ridge penalty on slopes. Own-price slopes are constrained to be nonpositive. The direct renewal-price-increase coefficient is at most −1.01 so high-price demand is elastic and the uncapped optimization has a finite solution. The two continuation equations fit nonnegative dollar coefficients against the training-period discounted profit rows, separately for openings and accepted renewals. Qualities, vacancy exposure and candidate prices are computed from the information available at the offer date. Costs and future cash flows from the ledger supply the validation outcome.

The full-collection comparison collects the offer every month and pays current upkeep. The second benchmark fits a collection fraction separately to training openings and renewals. Opening profit bias averaged −$4. Pooling policies hides meaningful errors. The buyout-reset opening forecast was low by $5,257 on average and the permanent-stabilization opening forecast was high by $2,722. First-month letting was overpredicted, 19.7% versus 15.5% observed. Renewal acceptance was underpredicted, 83.3% versus 91.0%. On seed 124, opening MAE was $10,930 versus $31,623 for full collection. Renewal MAE was $5,641 versus $4,028. The simpler renewal benchmark did well for the typical incumbent, while the model improved squared error on large misses.

Only historical, actually offered prices have observable forward outcomes. Overlapping windows share calendar shocks and often units. These scores describe prediction and supply no independent-observation confidence intervals or causal demand elasticities. The same coefficients are extrapolated beyond 36 months for investment decisions. Future rents, rival supply, demographic exits, discretionary projects, continuing wear after handover, and repeated vacancy spells are not separately simulated inside an owner's forecast. In particular, after a first signing the continuation account estimates average collections and keeps the unit active for upkeep. A major policy change can alter that relationship.

For new standard runs, `landlord_profit_forecast_errors.csv` counts offers and fully matured windows and measures error against their realized discounted operating cash. A decision near a run's end remains in the offer count and receives an accuracy score once its entire horizon is observable. Future run outputs can therefore reveal deterioration under the new pricing policy.

## Opening stock, reserve values and price discovery

The 900 opening rentals are split evenly over nine neighborhoods. The saved single-run city examined below designated 450 original units and 450 reserve units for stabilization. A policy sweep can override that share. The seeded portfolio allocation gives 90 owners ten random opening properties each. The reserve starts at quality 1 in the same neighborhoods, with ten randomly assigned rights per owner. Initial wear and renovation clocks are independently assigned by unit identity. The 900 dormant units enter their owners' portfolios as active rentals only upon admission. The suburban occupancy denominator starts with the 900 original rentals and expands irrevocably with each first admission. [Ownership](../src/rental_abm/initialization.py) · [Reserve generation and diagnostics](../src/rental_abm/reserve.py)

Opening proposals are twice banded fixed monthly upkeep. Qualities 3, 5 and 7 give $990, $900 and $900 respectively. The initial 15% lease-based assessment is applied after matching. Households search with their information scores. Unwilling applicants are replaced until 540 willing households have city homes, with initial leases of 1–12 months. Reconsideration permits changes at existing prices. The standard preset disables the extra price-discovery rounds. That optional procedure discounts every remaining vacancy repeatedly even after the population target is filled. Those mechanisms represent different starting economies.

In the archived opening-margin rule examined below, $R_0$ is the quality-comparable mean of opening *advertised* rents and $C_0$ is upkeep including the assessed charge. The monthly outside-use value is $\max(0,R_0-C_0)(1+P)$. The synthetic premium $P$ is lognormal with median 0.40 and tenth percentile 0.15, so $\sigma=\log(0.40/0.15)/\Phi^{-1}(0.90)$. This construction assigns every positive-margin reserve a positive premium over its opening rental margin. The archived parameters establish the implementation. Their original authorship and empirical calibration are unverified.

| Saved opening city, dollars per month | 10th percentile | Median | 90th percentile |
| --- | ---: | ---: | ---: |
| All advertised opening rents | $2,525 | $3,302 | $4,061 |
| Signed opening rents | $2,398 | $2,910 | $3,435 |
| Asking rents of the 360 left vacant | $3,454 | $3,815 | $4,144 |
| Ordinary unregulated floor after assessment | $1,049 | $1,324 | $1,700 |
| Reserve alternative-use value alone | $2,263 | $3,084 | $4,663 |
| Reserve upkeep plus alternative-use value | $3,199 | $4,273 | $5,769 |

In the saved city, 440 applicants were rejected while filling 540 homes. None of the final residents preferred the suburbs in the opening diagnostic. Forty-eight could improve on their home if shown every vacancy. The core filled all 100 units. The eight peripheral neighborhoods had 32–56 vacancies apiece. Across the remaining vacancies the median owner saw **two signed quality matches and 21 rival vacancies**. Price and location sorting matters even in a balanced physical grid. [Saved opening diagnostics](../save/rental_horizon_verification/36_months/20261130T091109_838160Z_buyout_reset_seed123/initialization_diagnostics.json)

A static appraisal exposed the month-zero signings as month-one evidence. If the 360 residual vacancies had all been fresh listings, version 0.48 would have chosen the highest permitted candidate for 356 of them, with a median ask of $5,178. Under version 0.49, none chose the highest candidate. The median hypothetical ask was $2,929 and its predicted vacancy lasted 5.56 months. At the actual residual asks the median predicted wait was 13.54 months. Of 900 dormant reserves, 27 passed the revised static admission calculation. The standard initializer still posts its configured initial quotes. [Revised opening audit](../analysis/local_landlord_forecasts/tenancy_opening_audit.json) · [Historical opening audit](../analysis/local_landlord_forecasts/opening_audit.json) · [Audit code](../analysis/local_landlord_forecasts/audit_opening.py)

Across those vacancies, version 0.49 predicts median three-year operating profit of $12,793 at the local reference rent, $1,336 at 125% of that rent, and −$9,890 at 150%. A static comparison tests the owner's incentive at each quote. The tenant response to prices that were never actually posted remains a counterfactual.

The first calibration priority is to identify the effect of the asking price itself. A paired experiment that varies the price of comparable fresh vacancies around the owner's preferred quote, holding city, unit and market state fixed across arms, would distinguish the response to price from selection of unusually profitable units. Widening the price grid alone would leave that question open. For reserve supply, compare actual quality- and neighborhood-matched opening leases with the advertised-rent anchor, then calibrate the distribution to a stated admission rate or supply response at several margins. The opening premium distribution, the 540-household target and the existing price grid remain explicit modeling choices. All checks in this review used saved data and isolated code paths.
