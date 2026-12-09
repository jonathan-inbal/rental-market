# Landlord valuation and opening-city audit

The standard city uses discounted unit cash flows for every landlord decision. Version 0.50 prices openings and renewals over one year plus expected vacancy. The tenancy forecast introduced in version 0.49 values a signed lease from the rent actually agreed and the observed histories of comparable tenancies. It predicts first signing, continuing occupancy, subsequent tenants and active upkeep separately. The checks below use completed offer and unit histories. [Active settings](../configs/city_900_units_540_households_360_months.toml) · [Forecast scores](../analysis/local_landlord_forecasts/tenancy_backtest.json) · [Fixed-city audit](../analysis/local_landlord_forecasts/tenancy_opening_audit.json)

## Occupied-rent cap

The standard multiple is `pricing.occupied_rent_cap_multiple = 1.20`. Take the arithmetic mean of the monthly contract rents actually paid on **all current leases** in the unit's neighborhood within ±1 quality point, including regulated tenancies and the subject lease at renewal. This ceiling uses the complete local contract register. The owner's information score governs the separate demand forecast. The register reflects departures and renovation displacements already processed before quoting.

If the band is empty, use the neighborhood's current mean contract rent adjusted by 10% per quality point of difference from its mean quality, with a lower bound of zero. A neighborhood with no signed leases has no observed cap until its first contracts exist. The initial all-vacant market uses the configured opening procedure. The resulting contracts constrain the remaining opening listings.

A vacant offer must satisfy the applicable cost floor, legal limit and occupied-rent cap. If the associated interval is empty, the owner makes no offer, pays active upkeep and continues the vacancy clock. The model checks again the next month. Unregulated units remain subject to their 24-month withdrawal deadline. For a renewal the occupied-rent cap permits the existing rent to continue, and an increase must respect both ceilings.

## Decisions before and after

| Decision | Previous city rule | Current rule |
| --- | --- | --- |
| New vacancy | Optimize 36 months at a single estimated wait. Keep the ask and subsequent occupancy constant when valuing it. Rivals supplied a full-inventory congestion signal. | Maximize expected receipts less upkeep over 12 months plus expected vacancy for each feasible ask. Use the owner's sample, the price actually posted in each forecast month, and possible withdrawal. |
| Expiring lease | Take 98% of a six-month comparable ask, subject to incumbent rent, upkeep and legal restrictions. | Optimize over 12 months plus expected vacancy from rejection. Apply the legal ceiling and occupied-rent cap. An incumbent above the occupied-rent cap may renew at the current rent. |
| Renovation | Estimate delays from completed local leases over three months. Value construction and then 240 additional operating months. | Compare upgrading with continuing for exactly 120 months from the decision. The feasible rent after completion comes from the ordinary rental pricing decision. Construction, subsequent vacancy, increased upkeep and the current-quality alternative all enter the comparison. |
| First reserve admission | Enter when a capped estimated rent covered current upkeep plus a monthly outside-use value. Another vacant listing could qualify a unit on its own. | Compare 240 months of expected rental profit with keeping the unit in its alternative use. An observed local price and a strictly positive gain are required. |
| Listing an admitted reserve | An unregulated unit retained a floor equal to the greater of 120% of upkeep and upkeep plus its alternative-use value. | Apply the ordinary listing floor. Alternative-use value enters first entry and re-entry only. |
| Withdrawal and return | Six complete vacant months at the floor triggered withdrawal. Re-entry used a price comparison. | An unregulated unit withdraws after 24 complete, uninterrupted vacant rental months at any posted price. Re-entry requires positive discounted gain and an improvement from the lowest forecast since withdrawal. |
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

An owner commits to project $j$ if spendable cash covers its cost $K_j$ and the incremental present value is positive,

$$V_{120}(\mathrm{upgrade}_j)-V_{120}(\mathrm{continue})-v^n K_j>0,$$

where $v=(1+i_{\mathrm{monthly}})^{-1}$ and $n$ is zero for a vacant project or one for an occupied project with notice. Both alternatives run for 120 months from the decision. Both collect the same contract rent and pay the same upkeep during an occupied notice month, so this common flow cancels. The landlord reserves $K_j$ at notice and pays it when construction starts. A six-month project on an occupied home leaves at most 113 months to collect rent after the work.

Continuing means offering renewal, maintaining the current listing with its remaining markdown and withdrawal clocks, or leaving a withdrawn unit idle. Upgrades cost 4, 10 or 20 times last rent for gains of 1, 2 or 3 points and take 2, 4 or 6 months. Foregone net income enters through the continuing path once. Target upkeep reflects quality, reassessment and wear before handover. Owners rank affordable projects by incremental NPV and recheck cash before each commitment. The vacant-only protection and stabilized withdrawal exemption still apply.

Let $A_k$ indicate active rental use at month $k$, including unsuccessful marketing. If a reserve fails to let before the unregulated deadline, it can return to its outside use. Admission requires

$$
G=V_{240}(\mathrm{list})-\sum_{k=1}^{240}v^k E[A_k]V_{\mathrm{alt},k}>0 .
$$

The opportunity value is a forgone benefit. Admitted reserves and original rentals use the same floor rules. At withdrawal the owner records the gain from starting a fresh spell. Re-entry requires observed local prices and $G>\max(0,G_{\mathrm{low}})$, where $G_{\mathrm{low}}$ is the lowest estimate since the failed spell. An original withdrawn rental uses the ordinary rental pricing window and zero outside-use income. A reserve uses 240 months and its own outside-use income. A listing first offered in month 1 is eligible for withdrawal before search in month 25. Month-zero matching consumes no calendar month.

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

The 900 opening rentals are split evenly over nine neighborhoods. The saved single-run city examined below designated 450 original units and 450 reserve units for stabilization. A policy sweep can override that share. The seeded portfolio allocation gives 90 owners ten random opening properties each. The reserve clones the physical neighborhood and opening-quality distribution and shuffles an additional ten rights to each owner. Initial wear and renovation clocks are independently assigned by unit identity. The 900 dormant units enter their owners' portfolios as active rentals only upon admission. The suburban occupancy denominator starts with the 900 original rentals and expands irrevocably with each first admission. [Ownership](../src/rental_abm/initialization.py) · [Reserve generation and diagnostics](../src/rental_abm/reserve.py)

Opening rents are five times fixed monthly upkeep, $5\times 200(0.75+0.5q)$. Quality 3, 5 and 7 therefore produce $2,250, $3,250 and $4,250. The initial 15% lease-based assessment is applied after matching. Households search with their information scores. Unwilling applicants are replaced until 540 willing households have city homes, with initial leases of 1–12 months. Reconsideration permits changes at existing prices. The standard preset disables the extra price-discovery rounds. That optional procedure discounts every remaining vacancy repeatedly even after the population target is filled. Those mechanisms represent different starting economies.

For the reserve draw, $R_0$ is the quality-comparable mean of opening *advertised* rents and $C_0$ is upkeep including the assessed charge. The monthly outside-use value is $\max(0,R_0-C_0)(1+P)$. The synthetic premium $P$ is lognormal with median 0.40 and tenth percentile 0.15, so $\sigma=\log(0.40/0.15)/\Phi^{-1}(0.90)$. This construction assigns every positive-margin reserve a positive premium over its opening rental margin. The archived parameters establish the implementation. Their original authorship and empirical calibration are unverified.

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
