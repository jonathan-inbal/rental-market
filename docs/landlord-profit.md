# Landlord valuation and opening-city audit

The standard city uses discounted operating cash flows to set rents and appraise investments. The single-run and comparison presets learn vacancy risk from listings observed during the current run. Opening and renewal pricing use a fixed 36-month window. The same lease-by-lease forecast values 36-month pricing, 120-month ordinary renovations, 240-month full renovations and 240-month buyouts. [Single-run settings](../configs/city_900_units_630_households_360_months.toml) · [Comparison settings](../scripts/run_experiments.py)

## Current renewal and reletting rule

The first lease on either stock is market-priced. The perpetual ceiling starts at the first signed rent. Until that signing, the ordinary asking-price ceiling still applies. Projecting this first tenancy also projects its subsequent protection. A vacancy reset permits market repricing on every turnover.

An ask published before monthly capital allocation remains observable even if work starts later that month. It still enters the suburban price index and, where eligible, the local asking-price evidence. A cancellation for construction yields no match observation. The owner learns from actual matching outcomes. [Forecast accuracy by listing age and price gap](vacancy-and-condition-review.md)

Under vacancy resets, the replacement listing uses the owner's visible local asks and new-lease signing prices from both stabilized and unregulated units of comparable condition. Under perpetual stabilization, the price evidence comes from peers with the same protection. The owner sends a binding renewal quote one month before expiry. In the standard city, `renewal_pricing_rule = "vacancy_parity"`, `opening_horizon_months = 36`, and `risk_discount = 0.02`. The renewal effective month starts the cash-flow comparison. The notice month's collections are common to both choices.

The standard cash-flow rule is `pricing.cash_flow_rule = "tenancy_calendar"`. Let $v=(1+i)^{-1/12}$, where $i$ is the effective annual discount rate. For the opening or renewal under consideration, the expected discounted operating profit is

$$
V_H=\sum_{t=1}^{H}v^t\left(E[R_t]-P(\text{active}_t)\,[F(q_t)+A_t]-100\,P(\text{withdrawn}_t)\right).
$$

$R_t$ is rent actually expected to be paid. $F(q_t)$ is fixed monthly upkeep at the apartment's projected quality, indexed if inflation is enabled. $A_t$ is the periodic rent-based assessment. Active rental stock, including listed vacancies, incurs both. A released home earns zero in the expiry month and first advertises the following month. An already available home can match immediately. In its first listing spell the owner uses the ordinary price cuts, price-specific match probabilities and withdrawal review. An advance reservation starts paying one month after agreement.

A household that signs pays its agreed rent for one contractual term. At **every** subsequent expiry it stays with probability $p$ at that rent. Otherwise the unit loses the release month's rent, then faces a new vacancy. Each successor also receives a full lease. The owner estimates $p$ from completed expiries in this run, in the same neighborhood and regulation class, over `pricing.lookback_months` (24 by default). An owner sees its own expiries and a reproducible sample of peers according to its information score. A scheduled construction displacement or a notice without a feasible renewal offer is excluded. Ordinary moves count as departures, including notice-stage reservations. For a completed buyout the retention estimate uses the tenant’s observed choice without payment. Old paid exits with unknown no-deal choices are excluded from the estimate. The actual move stays in the cash and occupancy ledgers. Before seeing evidence, the adjustable retention prior is 0.75 with a weight of four expiries. With $K$ renewals among $N$ visible expiries, $p=(3+K)/(4+N)$. This starting value is a modeling assumption. The probability describes future expiries conditional on signing today.

Each later departure produces an unpaid release month and a fresh vacancy spell. Forecasts include the scheduled cuts after six and twelve vacant rounds, the withdrawal review, an advance reservation’s payment delay, applicable legal caps and condition-dependent costs. After a forecast withdrawal the unit pays the carrying charge through the remaining horizon. Live owners reconsider entry after the cooldown. The historical constant-quote continuation is selectable through `pricing.successor_vacancy_rule`. [Successor cash flows](../src/rental_abm/successor_spells.py)

For renewal pricing, $V^*$ is the operating profit on the landlord's replacement-listing alternative. The accepted renewal and the replacement both face later turnover. The owner finds the nonnegative equivalent rent $r_{\rm eq}$ where $V_H(\mathrm{renew},r_{\rm eq})=V^*$, or uses zero if even a zero-rent first contract exceeds the alternative. For a vacancy-reset or free-market unit, each dollar of starting rent adds $\sum_{t=1}^H v^t p^{\lfloor(t-1)/L\rfloor}$ to operating PV, where $L=12$ is the term. A perpetual cap can link a later successor's rent to the initial contract, so that case solves the equality numerically. The owner quotes

$$
r_{\rm offer}=\min\!\left(r_{\rm legal},\max\!\left(r_{\rm current},(1-d)\min(r_{\rm eq},a^*)\right)\right).
$$

Here $a^*$ is the calculated opening target for the replacement listing. The risk discount $d$ applies to the lower of that ask and the equivalent monthly rent. Its default is 2%. If the current rent already exceeds the discounted amount, the owner offers the current rent, subject to the legal cap. If no replacement ask is feasible, the renewal stays at the legally permitted current rent. The tenant decides using their own utility. A departure triggers a fresh opening decision using the then-current market and learned beliefs. The hypothetical replacement ask calculated at notice makes no commitment.

The `renewal_offered` event records the hypothetical replacement ask and operating PV, the equivalent rent before the discount, the issued offer, and operating PV conditional on acceptance. In `landlord_profit_forecast_errors.csv`, `renewal_if_accepted` counts all eligible offers and scores only accepted offers with complete follow-up. It compares the conditional forecast with actual later receipts, upkeep and withdrawal charges for the unit. Opening and renewal events record the estimated retention probability. [Valuation](../src/rental_abm/landlord_profit.py) · [Renewal notices and fresh listings](../src/rental_abm/simulation.py)

## Forecast versus realized operating profit

This historical audit used the previous acceptance-based renewal and variable-horizon pricing rules. In the December 9 five-policy test, **every policy overpredicted operating profit on opening offers**. Renewals show smaller average errors of both signs. The table compares the quote-time forecast with subsequent cash flows for the same apartment over exactly the horizon the owner used. Amounts are mean discounted dollars per offer. Positive error means the owner forecast too much profit.

| Policy | Scored openings | Opening forecast ($) | Opening realized ($) | Opening error ($) | Renewal error ($) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Free market | 5,600 | 9,971 | 3,648 | +6,323 | -983 |
| 50% perpetual, no buyouts | 2,564 | 10,513 | 2,257 | +8,256 | +901 |
| 100% perpetual, no buyouts | 466 | 1,464 | 389 | +1,075 | +25 |
| 50% vacancy reset with buyouts | 4,219 | 9,348 | 2,303 | +7,046 | +219 |
| 100% vacancy reset with buyouts | 2,892 | 5,881 | 971 | +4,910 | -378 |

The archive is `standard_test_5policies_7pct_immigration_360months_2026-12-09--21-52-38` under `save/`, with 540 opening households, 7% annual potential immigration, adaptive vacancy beliefs and seed 73129. It predates the 80%-occupied opening city. Each policy folder contains `landlord_profit_forecast_errors.csv`. The scorer keeps offers effective after month 120 whose entire forecast is observable through month 360. It discounts actual contract rent received less upkeep paid from the effective month, including zero receipts during vacancy and a prorated final month. Openings can recur for the same unit and forecast windows can overlap. These averages describe the chosen quotes in one matched city. They do not identify the effect of changing a price. [Scoring implementation](../src/rental_abm/forecast_diagnostics.py)

In the free market, the mean opening forecast included $23,599 of rent receipts and $13,628 of upkeep. The corresponding unit histories yielded $16,993 of rent and $13,346 of upkeep. About $6,606 of excess predicted receipts, offset by $283 of excess predicted upkeep, accounts for the $6,323 net overestimate. This decomposition uses the opening events’ `opening_rent_receipts_pv` and `opening_operating_expenses_pv` and the same discount weights on `apartments.csv`. The operating measure excludes renovation outlays, buyout transfers and turnover fees. For realized owner cash profit after those payments, use `landlord_cash_profit`. The headline producer-surplus account also has its own cost convention. [Welfare accounts](policy-sweep.md#surplus-accounting)

The following three mechanisms describe the archived run.

- **Reservation timing.** The adaptive rule learns a successful match when the unit leases or receives a binding reservation. Its operating forecast credits rent in the match month. A notice-stage reservation can leave the destination empty and paying upkeep until the following month. The settlement ledger first credits rent when the lease is active. This mismatch has a known direction for those matches. Its contribution to the aggregate bias has not been isolated. [Learning labels](../src/rental_abm/vacancy_beliefs.py) · [Cash-flow timing](../src/rental_abm/tenancy_cash.py) · [Move execution](../src/rental_abm/transactions.py)
- **Withdrawal and later occupancy.** Before first signing, the forecast allows for the unregulated vacancy deadline. A live listing can also withdraw earlier if it fails its profit hurdle. The lease-up forecast does not estimate a probability for that early exit. After signing, the forecast uses historical occupancy, successor rent and active-upkeep probabilities, which may differ in this city or under a different policy. Both receipts and costs can be affected. [Pricing forecast](../src/rental_abm/landlord_profit.py)
- **Comparison horizon.** Each feasible ask is ranked by total discounted profit over its own `12 + expected vacancy` months. A longer predicted wait gives that price a longer calendar window. This can affect the ranking. The recorded errors above already use each quote’s exact window, so a mismatch of evaluation horizons does not explain them.

### Where the opening revenue error arises

Across 15,741 openings in the same five-policy archive, every policy predicted too few months without a first rent payment. The table follows the apartment through later withdrawal, renovation and re-entry. “Unpaid by month six” means zero contract rent in all six settlements beginning with the opening month. The final column counts the first exit from the listing before payment in those six months when that exit was a withdrawal. Every such withdrawal cited the owner's reservation-profit hurdle.

| Policy | Openings | Forecast months before first rent | Actual months before first rent | Forecast unpaid by month six | Actual unpaid by month six | Withdrawn before first rent within six months |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Free market | 5,600 | 5.65 | 7.91 | 41.4% | 60.8% | 3.3% |
| 50% perpetual, no buyouts | 2,564 | 5.89 | 9.94 | 41.1% | 62.1% | 19.4% |
| 100% perpetual, no buyouts | 466 | 3.16 | 10.57 | 20.5% | 69.5% | 66.1% |
| 50% vacancy reset with buyouts | 4,219 | 6.19 | 9.26 | 44.2% | 62.1% | 10.1% |
| 100% vacancy reset with buyouts | 2,892 | 5.75 | 13.64 | 41.1% | 79.9% | 65.0% |

Each opening's two duration figures stop at its own valuation horizon, including an unpaid fraction of the final month. An apartment earns zero throughout that window if no tenant pays. For the forecast, reconstruct monthly probabilities from the logged first-month probability, the owner's pre-search price weight, and the planned hold, markdown, floor and deadline. The calculation reproduces the logged expected wait to within one millionth of a month across the scored openings. For actuals, use the apartment's first positive contract rent in `apartments.csv`. The six-month percentages give each offer the same follow-up.

In the free market, 20.7% of scored openings obtained a lease or reservation in the opening month, 15.9% collected rent then, and the forecast credited a 13.9% first-month chance. Among *all* free-market listing-months aged three through five months, the predicted match rate was 12.1%, the actual match rate was 4.2%, and 3.5% collected rent that month. At ages 12 through 23 months the corresponding match rates were 13.8% predicted and 26.1% observed. Listing age, markdowns, and which units survive to each age all vary together in these observations.

To express the timing error in dollars, value each missing discounted month before first payment at the owner’s forecast signed rent. In the free market this gives $7,142 per opening, compared with $6,606 of gross receipts overprediction. Later occupancy and differences in the rent actually paid can offset timing errors. In the 100% buyout policy the corresponding amounts are $10,634 and $10,707. These are accounting comparisons on chosen offers, without a counterfactual change to the asking price.

**Renewals.** On the 14,266 fully observed free-market offers, landlords predicted a 45.9% chance of incumbent acceptance. The same tenant still occupied the unit in the effective month on 68.2% of offers. Mean discounted renewal receipts were underestimated by $794. The acceptance decision and the timing of a replacement lease need separate checks.

**Renovations.** For projects started and valued after the settling period, compare the first paid month after completion with the owner's forecast, including projects that yielded no rent before the pricing cutoff. Use 24 months of follow-up for unregulated units and 36 for regulated units, retaining only projects with that whole window observable. The free market had 907 projects, with mean waits of 6.49 months predicted and 10.10 realized. The 100% buyout policy had 716, with 7.28 predicted and 19.63 realized. In that policy landlords forecast a 0.3% chance of no rent by the cutoff, and 32.4% of projects actually had none. The 100% perpetual policy had only one eligible project. A realized return to the same unit without its renovation is unobserved.

## Switchable landlord beliefs about vacancy

Select `pricing.vacancy_belief_rule` in TOML or pass `--vacancy-belief-rule` to the single-run or comparison command. Both standard presets select `adaptive_heuristic`. Both heuristic settings use the same forecast of the probability that tenants take a vacant unit at asking rent \(r\) during one monthly search round.

\[
p_i(r)=\operatorname{logit}^{-1}\!\left[a_i-b_i\log(r/R_i)-c_i(v_i-v_0)\right].
\]

In the standard city the anchor is the local achieved-rent curve at the subject’s condition. Sparse grades borrow adjacent grades and, without any observed deal, the subject’s prior uncapped new lease or the opening schedule. The price floor in the logarithm is one cent.

The owner knows its own active vacancies and samples peer spells. To estimate local supply pressure, scale visible peer vacancies by their inclusion probability, bounded by the number of peer active rentals. With no sampled peers use the reference vacancy share for that portion. Divide own plus estimated peer vacancies by local active rentals, excluding the subject. This estimate informs take-up in listing, renewal, conversion and renovation appraisals.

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

## Comparable vacant listings and the 120% ceiling

Owners group observed apartments by physical condition in their own neighborhood, using the preceding twelve completed months. They fit two nondecreasing curves to grade medians, one for advertised rents and one for agreed new-lease rents. Each observed vacancy spell supplies its lowest uncapped ask and, if it lets on uncapped terms, its agreed rent. An owner sees their own spells and an information-score sample of peers. They compare the asking reference and 95%, 100% and 105% of the agreed-rent reference using expected 36-month operating profit. The conditions of previously unsuccessful listings inform vacancy risk. With less than one effective trial at every candidate, the owner uses the lower reference within feasible bounds. An observed asking curve caps offers at 120% of its estimate. Legal ceilings and the upkeep floor also apply. [Condition curves, sparse evidence and price selection](landlord-quality-pricing-proposal.md)

At first posting, draw the actual rent uniformly between the larger of the floor and 95% of the feasible target and the smaller of the ceiling and 105% of the target. The setting is `pricing.opening_listing_error_rate` (0.05 by default, zero for an exact target). Each vacancy spell uses a single seeded draw. The posting event records the target in `opening_quote_before_error` when the setting is positive and the public price in `asking_rent`. Forecasts evaluated at posting use the public price. Hypothetical projects and renewal alternatives use the calculated target.

Month-zero matching uses its own opening schedule. The historical price-rank estimator remains available as `listing_price_buckets`. The standard condition-specific estimator, candidate selection and vacancy-forecast switches are stored in each resolved configuration.

### Comparing opening asks with the landlord’s own listing history

The default `pricing.vacancy_forecast_rule = "unit_history"` uses two sources of evidence about the monthly probability of a match. The owner always knows the subject apartment’s previous 36 completed months of advertisements at its current physical quality. The owner also observes other apartments in the same neighborhood over the preceding 12 completed months. The owner sees its own spells and a fixed-size fraction of peer spells selected by a stable seeded ranking each month. The condition-based implementation uses its ranked owner-visible peer spell sample for both prices and outcomes. Known unsuccessful exposures at the advertised price inform the time to lease.

For a feasible ask $a$ and quality $q$, each observed advertisement $i$ has an actual price $a_i$, quality $q_i$, and outcome $y_i$. A signing or firm reservation gives $y_i=1$. A completed round exposed to search without a match gives $y_i=0$. The model counts only completed rounds and stops counting exposure when the listing leaves search. With current-run market prior $h_0(a,q)$, the raw estimate is

$$
w_i=\exp\!\left[-\tfrac12\left(\frac{\ln(a/a_i)}{0.08}\right)^2-\tfrac12\left(\frac{q-q_i}{1}\right)^2\right],
\qquad
\hat h(a,q)=\frac{8h_0(a,q)+\sum_iw_i y_i}{8+\sum_i w_i}.
$$

The owner pools adjacent price levels that violate decreasing demand, with weights $8+\sum_iw_i$. Repeated failed rounds at the subject’s floor are evidence at the actual rent posted. A hypothetical upgrade uses observations of other dwellings weighted by their proximity to the target quality and asking rent. The old apartment’s failed rounds do not enter that estimate. With no eligible observations the forecast uses the owner's market prior. Set `own_listing_memory_months` and `listing_history_months` to change the two windows. `peer_history` and `market_prior` select the archived peer-only and prior-only approaches. The separate `fitted` vacancy-belief option uses its historical hazard model. [Match forecast and price choices](../src/rental_abm/listing_outcomes.py)

The standard `condition_profit` rule uses the feasible condition-based menu above. Two historically selectable menus also use the vacancy forecast.

- `copy_signed_comparable` takes the median agreed rent of observed new lettings within one quality point, widening to two if needed. It excludes lettings that closed against a binding legal cap when forming this price reference and falls back to the ordinary opening ask when no comparable signed. Legal bounds and the cost floor apply.
- `three_quote_outcomes` compares the ordinary ask and asks 10% to either side at the normal decision horizon. Each uses the selected vacancy forecast, markdowns, reservation delay and operating costs.

The parameters are `outcome_quote_spread`, `outcome_price_width`, `outcome_quality_width` and `outcome_prior_rounds`. To require evidence for the upper ask, set `outcome_min_quick_comps_for_increase` to a positive count. A distinct comparable apartment must have achieved at least that price, within one quality point and within `outcome_quick_match_rounds` of first listing. The default count is zero and the default time limit is three rounds. Forecasts for renewals, renovations and reserve units use the same candidate set and demand forecast. The price experiment changes a single opening quote and measures its realized consequences with later decisions under the reference policy. [Paired diagnostic](../analysis/listing_price_pilot/README.md)

For a renovation the standard city sets `pricing.renovation_quote_rule = "compare_as_is"`. The owner computes the fresh opening ask at the apartment's current quality, if feasible. They add that ask to the upgraded unit's usual menu, bounded by the upgraded floor and ceiling. Each price faces the same target-quality vacancy forecast, markdowns and turnover. The owner chooses the highest discounted operating profit over 36 months from handover, then uses the winning opening ask in the 120- or 240-month investment appraisal. Once funded, the project carries the as-is candidate through construction. The first feasible post-construction listing repeats the comparison using the evidence and legal bounds at that date. Later markdowns follow the usual schedule. The decision ledger records both `pre_renovation_ask` and the chosen `opening_ask`. The `target_only` setting reproduces the earlier pricing menu.

## Decisions before and after

| Decision | Previous city rule | Current rule |
| --- | --- | --- |
| New vacancy | Optimize 36 months at a single estimated wait. Keep the ask and subsequent occupancy constant when valuing it. Rivals supplied a full-inventory congestion signal. | Compare quotes derived from local condition-specific asking and achieved rents, subject to feasible bounds. Value receipts less upkeep over 36 months with the scheduled cuts and possible withdrawal. |
| Expiring lease | Take 98% of a six-month comparable ask, subject to incumbent rent, upkeep and legal restrictions. | Offer 98% of the lower of the equivalent rent from 36-month reletting profit and the replacement listing ask. Apply the current-rent floor and the legal renewal cap. |
| Renovation | Estimate delays from completed local leases over three months. Value construction and then 240 additional operating months. | Compare ordinary projects over 120 months and full renovations over 240 months. Evaluate the ordinary target-quality menu and the feasible fresh as-is ask using post-upgrade vacancy risk. Construction, subsequent vacancy, increased upkeep and the current-quality alternative all enter the comparison. |
| First reserve admission | Enter when a capped estimated rent covered current upkeep plus a monthly outside-use value. Another vacant listing could qualify a unit on its own. | Compare affordable full renovations to conditions 4–10 with leaving the condition-0 reserve dormant at $0 over 240 months. |
| Listing an admitted reserve | An unregulated unit retained a floor equal to the greater of 120% of upkeep and upkeep plus its alternative-use value. | Apply the ordinary listing floor. After withdrawal, the converted unit has a $100 monthly carrying charge and zero imputed outside-use income. |
| Withdrawal and return | Six complete vacant months at the floor triggered withdrawal. Re-entry used a price comparison. | All active listings complete twelve vacant months before a monthly wait review can withdraw them. After the cooldown, entry as-is or after renovation must compete with continuing the alternative use. |
| Buyout ceiling | Value the replacement-minus-renewal rent as a 20-year annuity with immediate replacement occupancy. | Value release versus renewal over 240 months and evaluate each feasible post-buyout renovation. Deduct the turnover fee and reserve its invoice in the cash limit. The tenant's bargaining and payout rules continue to use their own parameters. |

**Which horizon each caller actually uses.** Openings and renewals use `pricing.opening_horizon_months` (36), inclusive of vacancy. Direct re-entry of admitted habitable stock uses that same fixed horizon. A never-admitted standard reserve requires a full renovation. The configured `pricing.reserve_horizon_months = 240` applies only to reserves on the older alternative-use-value path. A reserve brought in through construction instead uses the chosen project’s horizon. Minor and intermediate projects use 120 months, full renovations use 240 months, and buyout bids use 240 months. The time to the first withdrawal review is a separate 12-month setting. [Appraisal callers](../src/rental_abm/landlord_appraisal.py) · [Configuration](../src/rental_abm/config.py)

## Information at the decision date

1. Freeze signed evidence at the start of month $t$. Refresh the vacancy inventory after moves and construction decisions, before repricing. Count admitted units as local stock. Dormant reserve units enter the stock count upon admission.
2. Collect each distinct unit's most recent signed price and quality in completed months $t-24,\ldots,t-1$. New leases, renewals, regulated contracts and opening contracts all qualify. Collect currently available vacancies separately. A previously public quote contributes its latest ask and spell age. An available unit without a prior quote contributes to vacancy pressure. A unit seen as vacant at the cutoff can subsequently withdraw that month.
3. An owner with score $s$ sees a uniform sample of $\lfloor sN+0.5\rfloor$ units without replacement in each pool. Each owner uses one reproducible draw per pool, neighborhood and month. Exclude the subject from the drawn comparables. Evaluate all its candidate prices and qualities against those same samples.
4. For the historical fitted features, let $B$ be the mean comparable signed rent within one quality point. If the observed qualities fall outside that band, use the local sample mean rent times $\max(0,1+0.10(q-\bar q))$. Construct the visible asking-price reference $L$ separately by the same rule. If signed prices are absent, use the visible asking reference for $B$, then the unit's own last rent. If asking prices are absent, use $L=B$. A one-cent numerical minimum protects price logarithms.
5. The visible rival count $N_v$, mean age of those listings $\bar a$, and public admitted neighborhood stock $S$ measure competition. The fitted regression uses $z_v=\log(1+100N_v/(sS))-\log(11)$ for positive sample exposure. A zero information score gives the owner its own fallback rent and neutral vacancy-pressure input. Future rent-based maintenance assessments use a separate score-limited sample of outstanding contracts within one quality point. The actual assessment uses all qualifying outstanding contracts.

A fully occupied neighborhood can have signed rent evidence and zero rival vacancies. A long-unlet listing contributes to congestion and its latest ask, and supplies a signed price only if an eligible contract actually occurred inside the window. [Snapshot and sampling](../src/rental_abm/landlord_market.py)

## Lease-up and discounted profit

Under the fitted vacancy rule, for initial signing at price $r$, $h_0=\operatorname{logit}^{-1}(\beta_0^\top x(r))$. Later signing uses the ask actually posted in each remaining round and adds $\log(1+d)$ for the listing's age. Under the archived acceptance-model renewal rule, the fitted acceptance equation adds the incumbent's tenure and the offered increase over current rent. The original predictors cover the offer relative to comparable signed rents, competing asks, vacancy pressure, listing ages, unit quality, real local rent level and regulation.

The fitted model’s owner-visible sample also supplies a comparable **move-in rent** $M$, current low competing asks, the ratio of observed move-ins to vacancies and the fraction of completed move-ins that leased immediately. $M$ uses the subset of the sampled latest contracts that were move-ins, with the same quality rule and $B$ as fallback. The model also knows the unit's own previous rent and whether it is in the core. Two additional price terms, $\max(0,\log(r_{\rm real}/k))$, allow demand to fall more steeply at high prices. The breakpoints are the 75th and 95th percentiles of observed training move-in prices, approximately $2,088 and $3,519 in opening dollars. The three fitted own-price responses are nonincreasing. [Information and feature definitions](../src/rental_abm/landlord_market.py) · [Fitted coefficients and occupancy tables](../src/rental_abm/tenancy_forecast.json)

Under the standard `vacancy_markdown_rule = "milestones"`, cut the current ask once by 10% after six complete vacant months and once by 5% after twelve. A $1,000 initial ask gives $1,000 in rounds 1–6, $900 in rounds 7–12, and $855 from round 13 onward, subject to feasible bounds and withdrawal. Month zero consumes no calendar month. The posting, expected rent, vacancy-duration and withdrawal calculations use the same schedule. Set the two dates and cuts with `vacancy_markdown_after_months`, `vacancy_discount_rate`, `vacancy_second_markdown_after_months` and `vacancy_second_discount_rate`.

### Withdrawal review

The `vacancy_wait_review` rule applies equally to stabilized and market-rate units, including admitted reserves. Beginning after `vacancy_deadline_months = 12` full vacant months, forecast continuing at today's scheduled ask and future markdowns using the owner's current local evidence. A unit leaves rental use only if the expected additional unpaid months exceed `withdrawal_max_wait_months = 6`. Equality keeps the listing active. Admission, re-entry and investment compare the feasible alternatives below.

Write $h_j$ for the probability of a match in future search round $j$, and $S_j=\prod_{k=1}^j(1-h_k)$ for the probability the unit remains unmatched. The owner projects monthly prices and match probabilities for $K$ rounds (36 by default), then extends the final monthly chance for the remaining tail. With $s$ the owner's observed share of matches that reserve for the next month, the expected remaining wait is

$$
W=\sum_{j=1}^{K} S_j + S_K\frac{1-h_K}{h_K}+s.
$$

With constant $h>0$ and no further price or condition changes inside the projection, $W=(1-h)/h+s$. A zero hazard gives an infinite wait. When the initial vacancy spans a scheduled deterioration, the owner revises the cost floor, local asking ceiling and match probabilities using the new condition and decision-date information. Keep the elapsed vacancy age and apply only remaining markdowns. An infeasible price contributes no matches. Existing contracts and reservations keep their agreed rent.

A review above the withdrawal threshold closes the unit to new commitments while the owner allocates capital. Its renovation bids still compete against other projects. Start construction if one wins. Otherwise complete withdrawal and draw the cooldown. A cooldown imposed in an earlier month remains binding.

A match with immediate occupancy pays this month. A reserved move delays the first payment by one month. For a fixed 10% monthly chance and immediate move-ins, $W=9$ months. With a 20% chance it is four months. Continuing vacancies receive a fresh review every month. If there is no feasible asking price, $W$ is unbounded. The event log records each review, its prospective quote, the wait and the decision.

The price optimizer, renewal replacement alternative and renovation appraisal apply the same review to each hypothetical ask. They hold today's market evidence fixed for that projection. A candidate whose surviving, still-vacant path would be withdrawn stops earning rent or incurring upkeep on that path. Paths that already found a tenant keep their signed-tenancy cash flows.

With fixed-window pricing, a longer vacancy leaves fewer paid months through month 36. The historical `term_plus_vacancy` switch instead extended the horizon by the expected vacant months at that price and paired it with the acceptance-model renewal rule.

With annual effective discount rate $i=0.07$ by default, the monthly discount factor is $v=(1+i)^{-1/12}$. For each feasible action $a$ the owner values

$$
V_H(a)=-K_a+\sum_{k=1}^H v^k\,E[\text{rent received}_k-\text{operating expense}_k\mid a,\mathcal I_t].
$$

The following post-signing equations describe the archived cohort calculation under `cash_flow_rule = "legacy"`. In that version's longer investment and buyout appraisals, conditional on signing at price $s$, a month at tenancy age $a$ has expected operating cash

$$
P_{\rm same}(a)\,R_{\rm same}(s,a)
+P_{\rm successor}(a)\,R_{\rm successor}(M,a)
-P_{\rm active}(a)\,C_a .
$$

The signing month has $P_{\rm same}=P_{\rm active}=1$ and pays exactly $s$. Subsequent occupancy probabilities come from unit-month records with tenant IDs. Vacancy earns zero, an active vacancy pays upkeep, and inactive units pay zero. $R_{\rm same}$ starts at the signed rent and can grow at reviews by the historical same-household rent multiplier, subject to regulation. $R_{\rm successor}$ uses the visible move-in rent times the historical successor-rent multiplier, subject to the applicable vacancy cap. A zero cap follows the household under vacancy reset and follows the apartment under perpetual stabilization. The forecast uses the current upkeep assessment until the next scheduled review and the owner's sampled assessment thereafter. [Cash-flow calculation](../src/rental_abm/tenancy_cash.py) · [Price selection](../src/rental_abm/landlord_profit.py)

The history tables distinguish new lettings from accepted renewals, regulation, the core, local vacancy, the previous contract relative to the move-in rent and incumbent tenure. They pool sparse groups with broader parent groups. The standard age bands start at months 0, 1, 3, 6, 12, 18, 24, 36, 60 and 120. The last band's averages carry forward. One timing approximation matters for investments. The long-horizon tenancy profile starts in the match month, including for an advance reservation. Actual settlement first pays when the lease starts. The 36-month pricing calculation accounts for that one-month delay explicitly. The investment forecast also holds a failed first spell out of rental use after its withdrawal deadline for the rest of that appraisal. Actual units can qualify for re-entry in later decisions. [Cohort construction](../analysis/local_landlord_forecasts/tenancy_data.py) · [Long-horizon cash flows](../src/rental_abm/tenancy_cash.py)

In the historical price-rank rule, when bucket evidence was missing, its opening optimizer compares the configured 41 candidate prices from 50% through 150% of the pricing benchmark, subject to the comparable-listing ceiling, legal ceiling and ordinary floor. A selected opening price can exceed the local average. The incumbent's offer follows the turnover-aware parity equation above. A stabilized zero cap with a current-rent floor gives exactly one legal renewal price. The tenant's actual choice is still made by the tenant's own utility function.

Version 0.50.1 evaluates the full price grid in one NumPy calculation. For each possible signing month it looks up the discounted receipts and active upkeep for the remaining tenancy months, prorates the fractional last month and weights by the signing probability. The single-horizon ledger supplies an independent numerical check. [Cash-flow implementation](../src/rental_abm/tenancy_cash.py) · [Pricing regression checks](../tests/test_shared_landlord_profit.py)

## Investment, withdrawal and re-entry

Minor and intermediate projects add one and two quality points for $15,000 and $40,000. They take one and three months respectively and share a 120-month cooldown. A full renovation sets the completed apartment to a chosen higher integer quality from 4 through 10. It takes eight months for every target and has independent eligibility. Any unit below condition 1 requires a full renovation before listing. At exactly 1, direct rental and ordinary projects are physically eligible. A project starting in month $m$ returns to the market in $m+1$, $m+3$ or $m+8$, respectively. Full renovation leaves the ordinary-project clock intact.

For a full target `q = 4 + n`, the fixed upfront cost is

    K(q) = 100,000 + 10,000 n + 5,000 n(n+1)/2

Targets 4 through 10 therefore cost $100,000, $115,000, $135,000, $160,000, $190,000, $225,000 and $265,000. Costs are specified in model dollars. The landlord must have the cash at commitment. An occupied unit still requires a lawful lease ending and, under the standard rule, a funded advance notice.

An ordinary project uses 120 months from the decision and a full project uses 240. The landlord values each project and its alternatives from the same date through the same ending month. During construction the unit earns zero rent and pays zero fixed upkeep. The standard setting `economy.renovation_operating_cost_rule = "tax_only"` charges monthly construction tax at `economy.tax_rate` times the last rent actually charged on the unit. A unit that has never earned rent has a zero base. For a project announced in advance, the owner forecasts the notice month's contractual rent. The cash ledger uses the amount actually charged before work starts. Both the forecast and the cash ledger resume ordinary upkeep at handover, including months waiting for a tenant. The project audit reports the discounted construction tax separately from fixed upkeep. The optional rule values `full` and `none` reproduce previous fixed-price and rent-multiple construction billing. After construction the owner forecasts a feasible ask, time to lease, and upkeep at the completed quality. The forecast applies the legal cap, scheduled markdowns and subsequent rent-based assessments. The owner pays the discounted invoice once. The alternative of continuing to list earns any rent the old apartment is expected to collect during construction and afterward. Subtracting that alternative accounts for forgone rental income once.

Each original unit draws a permanent reservation-profit share uniformly from 10% to 40% of its fixed upkeep. A standard reserve starts at condition 0 with a dormant value of $0. The $1,631.25 condition-0 upkeep figure is a cost-schedule entry. The owner pays the full renovation invoice at commitment and starts paying fixed upkeep at handover, eight months later. The never-let unit incurs zero tax during construction. A converted reserve retains zero imputed outside-use income throughout its life. If later withdrawn, it incurs the same $100 monthly carrying charge as other admitted units.

The default investment decision, `economy.renovation_decision_rule = "feasible_alternatives"`, values a never-admitted standard reserve at $0 while dormant. Each affordable full project competes against that baseline over 240 months. Once admitted, a habitable withdrawn unit can also qualify for direct re-entry on a 36-month comparison after cooldown. The first rent forecast uses the completed target condition and includes expected vacancy after construction. For an existing listing the baseline is its actual asking price, vacancy age and remaining markdown schedule. Immediate withdrawal becomes an alternative only when the monthly withdrawal rule permits it. For an occupied project decision, the alternative is renewal. Existing commitments, available cash, project cooldowns and protection against occupied renovation still constrain the choices.

Write $O_t$ for the reservation share times fixed upkeep at the quality scheduled for month $t$. For standard reserves $O_t=0$ throughout. Remaining dormant has zero present value. A withdrawn apartment has value $\sum_{t=1}^H v^t (O_t-c)$ with $c=\$100$ per month by default. When a listed unit withdraws, the same fee enters operating expenses from the first withdrawn settlement. Its separate gross opportunity value enters the investment comparison once. Suppose a rental path could first withdraw after $D$ advertised rounds and $d$ months before advertising, and $S_D$ is the probability of remaining unmatched through those rounds. Its outside-use component is

$$
S_D\sum_{t=d+D+1}^{H}v^t O_t .
$$

This term is zero when the projected wait review never triggers within the horizon. Construction and occupied months earn no outside-use income. A single appraisal holds today's match beliefs fixed. The as-is forecast values a possible later withdrawal and then carries outside use through the horizon. It assigns no explicit value to choosing a renovation at a later date. In the simulation the landlord learns after each completed round, can choose a project at a later monthly review and can reconsider entry after the cooldown. Outside-use income is an opportunity value in the decision and is recorded separately from cash profit.

Both the project and its alternative advance the subject's individual wear clock. Each scheduled tick lowers habitable quality by the configured loss, stopping at the quality floor. Condition already below the floor stays unchanged until a full renovation. It changes fixed upkeep immediately and changes the rent-based assessment on the next review with visible comparables. Wear during construction affects the condition delivered by an incremental project and can affect the assessment carried into handover. An ordinary upgrade adds to condition at handover. A full renovation sets the specified target at handover. Neither resets the wear clock. The owner uses only today's observable comparable rents and demand, evaluated at the future quality. Current tenant rent stays contracted across a wear tick. [Forecast calendar](../src/rental_abm/landlord_calendar.py)

After withdrawal in month $w$, the unit can next qualify for direct re-entry or start a renovation in month $w+C$. Each withdrawal draws $C$ uniformly from the integers 6 through 18. Set the inclusive bounds with `pricing.withdrawal_cooldown_months = [6, 18]`, or supply one integer for a fixed delay. The model saves the eligibility month and uses the run seed, apartment ID and withdrawal month to reproduce the draw across policies. The usual profitability and funding checks apply once the delay expires. The clock applies to original rentals and previously admitted reserves. A never-admitted reserve remains eligible for its first investment decision. An opening snapshot with an undated withdrawal counts from month zero.

### Screening perpetually stabilized upgrades

The default setting is `economy.renovation_npv_screening = true`. For an original apartment with a signed, flat perpetual ceiling $R$, condition-based upkeep and zero tax and inflation, bound the monthly return by

$$
M = \max(0, R-F_{\min}, \rho F_{\max}-w).
$$

Here $\rho$ is the reservation share and $w$ is the monthly withdrawal charge. Derive the minimum and maximum habitable fixed costs from the unit’s cost basis. At standard settings these are \$400 and \$1,000. The bound grants the highest possible rent with the lowest upkeep, or the best possible withdrawn value, in every month after handover. It also waives any construction bills. A project with notice $b$, duration $d$, horizon $H$ and invoice $I$ therefore satisfies

$$
V_{\mathrm{project}} \le M[A(H)-A(b+d)]-v^b I.
$$

The code compares this upper bound with the exact best feasible alternative for the same horizon before fitting the target’s curve. A gap greater than one cent in the alternative’s favor rules out the project. Near ties, free-market and reset units, reserves, first lettings and unsupported rules receive full evaluation subject to the ordinary feasibility checks. Each skipped row retains `comparison_pv`, `project_pv_upper_bound` and the reason `dominated_by_npv_bound`. Exact rejected values remain empty. Set the switch to false for exhaustive appraisals.

### Annual reserve appraisals and monthly capital allocation

The standard model appraises all still-dormant reserves together in months 1, 13, 25 and so on. Each option uses its owner’s information set in that month, including local comparable spells, estimated demand, retention and the unit’s regulatory and cost constraints. The batch groups numerical work and preserves each owner’s observations. For reserve unit $j$ and target condition $q=4,\ldots,10$, the incremental NPV at review month $s$ is

$$
\Delta_{o,j,q}(s)=\mathrm{PV}_{240}(\text{rent collected}-\text{operating costs}\mid q,\mathcal I_{o,s})
-\mathrm{invoice}(q)-\mathrm{PV}_{240}(\text{dormant use}).
$$

Dormant use is $0$. The first eight months are construction. Subsequent occupancy, vacancy and maintenance enter the projected cash flows. Owners assess every target regardless of their cash at the review date. The schedule stores the cost, NPV or reason a value is unavailable, and eligibility of each target. The configuration parameter is `economy.reserve_appraisal_interval_months`, default 12.

Every month, each owner compares work on existing units, conversions from the annual reserve schedule, and eligible buyouts followed by reletting or renovation. Each alternative has an incremental NPV in dollars and an immediate cash outlay. A previously funded construction notice or signed housing reservation is binding.

For a tenant who would renew without payment, let $V_h^0$ be the value of getting the unit back and reletting it as is over $h$ months, and $V_H^S$ the value of the renewal actually offered. Here $H$ is the buyout horizon, normally 240 months. The gain before paying for possession is $G_0=V_H^0-V_H^S$. A repair or full renovation $j$ changes it to

$$
G_j=G_0+V_{h_j}^{j}-V_{h_j}^{0}.
$$

$V_{h_j}^{j}$ includes the invoice, construction time and taxes, the target-quality rent and vacancy forecast, subsequent upkeep and expected turnover. Both paths include the same opportunity-value convention for any future withdrawal. An ordinary repair receives 120 months of incremental improvement and a full renovation receives 240. Reletting as is has invoice $I_0=0$.

For available cash $K$ and turnover fee $F$ ($500 by default), the maximum offered to the household is the largest feasible payment across uses:

$$
B=\max\bigl(0,\max_j[\min(G_j,K-I_j)-F]\bigr).
$$

The tenant chooses a destination at $B$ and negotiates one payment $P$ for that move. At the agreed payment, **rank each use by $G_j-P-F$**. Signing requires cash $P+F+I_j$. The renovation invoice enters its NPV once and must also be available to pay the contractor. A voluntary move that the tenant already prefers at zero compensation requires no deal.

Under `economy.capital_allocation_rule = "negotiated_npv"`, the owner funds the highest affordable positive gain, deducts the full cash outlay, removes conflicting choices for that property, and repeats. Equal gains favor the lower cash outlay and then the unit identifier. An unaffordable project leaves cheaper uses and other properties eligible. Each owner has a separate budget. This is a greedy rule for individual projects. The historical `projects_first` setting funds construction before bargaining.

All standard policies post vacant asks and set the suburban quote before allocating new capital for the month. When buyouts compete for funds, the shared tenant lottery determines who can negotiate for each destination. Agreements are conditional until funding. If another owner funds works on the proposed destination, those works take priority and the failed deal's budget is reconsidered. The ordinary housing choices then clear in the same household order, using the same household-specific listing priorities, the surviving vacancies and any firm renewal terms. An unfunded offer creates no transfer and releases its tentative claim. A funded buyout with construction starts work as soon as the tenant leaves.

The event log records each funded project in `capital_project_funded`, including incremental NPV and cash before and after signing. The `buyout_project_reviewed` events record the agreed payment, fee, invoice, net gain and funding decision for each candidate use. The annual reserve appraisal and monthly construction audit remain in `renovation_decisions.csv.gz`. [Funding rule](../src/rental_abm/capital_allocation.py) · [Project valuation](../src/rental_abm/investment.py) · [Funding regression checks](../tests/test_capital_allocation.py)

## Historical fitted vacancy accuracy on archived opening asks

On 2,936 held-out openings in the seed-123 buyout/reset city, months 205–325, the fitted model predicted 2.67 fully vacant months at the actual archived opening asks with the planned markdowns. The restricted time to first signing in the original listing spell averaged 4.02 months. An unsuccessful spell is assigned the cutoff on this measure even when its listing ended earlier. Counting only observed vacant listing months gives 3.46. Immediate signing was predicted for 56.8% and occurred for 65.4%. At the cutoff the model predicted 2.3% unsigned against 5.7% observed. These data establish forecast error under the archived pricing policy.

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

The target was the discounted sum of unit rent received minus maintenance actually paid in the offer month and the following 35 months. Each archive's unit-month receipts and costs were reconciled to its monthly owner ledger. Training used 52,408 opening or renewal offers in seed 125 across four policies, origin months 25–204, with all outcomes complete by month 239. The principal check used a different city and seed 126, origins 240–325, with all outcomes complete by month 360. An additional untouched stock, seed 124 under permanent stabilization and the standard household spending coefficient, supplied a second check. The primary training and test archives have a 50% information score and a 1.5 spending coefficient. The current baseline spending coefficient is 2. [Reproducible fit](../analysis/local_landlord_forecasts/fit_landlord_profit.py) · Full scores by policy (archived `analysis/local_landlord_forecasts/profit_backtest.json`)

| Seed 126 test set | Offers | Mean actual 36-month profit | Model mean absolute error | Full-collection mean absolute error | Training-fitted collection benchmark error | Model RMSE | Model R² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fresh vacancy | 4,198 | $2,633 | $9,557 | $22,918 | $17,100 | $13,682 | 0.780 |
| Incumbent offer | 19,223 | $21,643 | $6,358 | $4,818 | $9,513 | $9,532 | 0.907 |
| Both | 23,421 | $18,236 | $6,931 | $8,062 | $10,873 | $10,399 | 0.893 |

The three logit fits minimize average binomial negative log likelihood with a 0.0001 ridge penalty on slopes. Own-price slopes are constrained to be nonpositive. The direct renewal-price-increase coefficient is at most −1.01 so high-price demand is elastic and the uncapped optimization has a finite solution. The two continuation equations fit nonnegative dollar coefficients against the training-period discounted profit rows, separately for openings and accepted renewals. Qualities, vacancy exposure and candidate prices are computed from the information available at the offer date. Costs and future cash flows from the ledger supply the validation outcome.

The full-collection comparison collects the offer every month and pays current upkeep. The second benchmark fits a collection fraction separately to training openings and renewals. In this historical 36-month backtest, opening profit bias averaged −$4. Pooling policies hides meaningful errors. The buyout-reset opening forecast was low by $5,257 on average and the permanent-stabilization opening forecast was high by $2,722. First-month letting was overpredicted, 19.7% versus 15.5% observed. Renewal acceptance was underpredicted, 83.3% versus 91.0%. On seed 124, opening MAE was $10,930 versus $31,623 for full collection. Renewal MAE was $5,641 versus $4,028. The simpler renewal benchmark did well for the typical incumbent, while the model improved squared error on large misses.

Only historical, actually offered prices have observable forward outcomes. Overlapping windows share calendar shocks and often units. These scores describe prediction and supply no independent-observation confidence intervals or causal demand elasticities. In the version 0.48 forecast evaluated here, the continuation account estimated average collections and charged upkeep throughout the period after first signing. The later archived cohort forecast separately weighted successor occupancy and upkeep by their historical probabilities. Future supply, wear and competing investments can still depart from those histories.

For new standard runs, `landlord_profit_forecast_errors.csv` counts offers and fully matured windows and measures error against their realized discounted operating cash. A decision near a run's end remains in the offer count and receives an accuracy score once its entire horizon is observable. Future run outputs can therefore reveal deterioration under the new pricing policy.

## Opening stock, reserve values and price discovery

The 900 opening rentals are split evenly over nine neighborhoods. The saved single-run city examined below designated 450 original units and 450 reserve units for stabilization. A policy sweep can override that share. The seeded portfolio allocation gives 90 owners ten random opening properties each. Under the current settings, the 900 reserve units start at condition 0 in those same neighborhoods, with ten randomly assigned rights per owner. Initial wear and renovation clocks are independently assigned by unit identity. The 900 dormant units enter their owners' portfolios as active rentals only upon admission. The suburban occupancy denominator starts with the 900 original rentals and expands irrevocably with each first admission. [Ownership](../src/rental_abm/initialization.py) · [Reserve generation and diagnostics](../src/rental_abm/reserve.py)

At month zero the target at the original rental stock’s mean condition equals twice its mean fixed upkeep. Each extra condition point adds $50 per month (`run.initial_rent_condition_premium`). In the standard city the targets at conditions 3, 5 and 7 are $775.66, $875.66 and $975.66 before the listing-price draw. The optional rent-based tax is assessed after matching when `economy.tax_rate` is positive. Its default is zero. Opening applicants each see a random sample of up to 40 vacancies. The standard preset selects 630 willing households at those prices, with initial terms of 1–12 months. It rechecks each resident’s suburban alternative after neighborhood conditions change. Incumbent shopping rounds and the optional extra rounds of price discovery are disabled.

### Historical opening-margin experiment

The figures below use an earlier city and its opening-margin mechanism. In that rule, $R_0$ is the quality-comparable mean of opening *advertised* rents and $C_0$ is upkeep including the assessed charge. The monthly outside-use value is $\max(0,R_0-C_0)(1+P)$. The synthetic premium $P$ is lognormal with median 0.40 and tenth percentile 0.15, so $\sigma=\log(0.40/0.15)/\Phi^{-1}(0.90)$. This construction assigns every positive-margin reserve a positive premium over its opening rental margin. The archived parameters establish the implementation. Their original authorship and empirical calibration are unverified.

| Saved opening city, dollars per month | 10th percentile | Median | 90th percentile |
| --- | ---: | ---: | ---: |
| All advertised opening rents | $2,525 | $3,302 | $4,061 |
| Signed opening rents | $2,398 | $2,910 | $3,435 |
| Asking rents of the 360 left vacant | $3,454 | $3,815 | $4,144 |
| Ordinary unregulated floor after assessment | $1,049 | $1,324 | $1,700 |
| Reserve alternative-use value alone | $2,263 | $3,084 | $4,663 |
| Reserve upkeep plus alternative-use value | $3,199 | $4,273 | $5,769 |

In the saved city, 440 applicants were rejected while filling 540 homes. None of the final residents preferred the suburbs in the opening diagnostic. Forty-eight could improve on their home if shown every vacancy. The core filled all 100 units. The eight peripheral neighborhoods had 32–56 vacancies apiece. Across the remaining vacancies the median owner saw **two signed quality matches and 21 rival vacancies**. Price and location sorting matters even in a balanced physical grid. Saved opening diagnostics (archived `save/rental_horizon_verification/36_months/20261130T091109_838160Z_buyout_reset_seed123/initialization_diagnostics.json`)

A static appraisal exposed the month-zero signings as month-one evidence. If the 360 residual vacancies had all been fresh listings, version 0.48 would have chosen the highest permitted candidate for 356 of them, with a median ask of $5,178. Under version 0.49, none chose the highest candidate. The median hypothetical ask was $2,929 and its predicted vacancy lasted 5.56 months. At the actual residual asks the median predicted wait was 13.54 months. Of 900 dormant reserves, 27 passed the revised static admission calculation. The standard initializer still posts its configured initial quotes. Revised opening audit (archived `analysis/local_landlord_forecasts/tenancy_opening_audit.json`) · Historical opening audit (archived `analysis/local_landlord_forecasts/opening_audit.json`)

Across those vacancies, version 0.49 predicts median three-year operating profit of $12,793 at the local reference rent, $1,336 at 125% of that rent, and −$9,890 at 150%. A static comparison tests the owner's incentive at each quote. The tenant response to prices that were never actually posted remains a counterfactual.

The first calibration priority is to identify the effect of the asking price itself. A paired experiment that varies the price of comparable fresh vacancies around the owner's preferred quote, holding city, unit and market state fixed across arms, would distinguish the response to price from selection of unusually profitable units. Widening the price grid alone would leave that question open. For reserve supply, compare actual quality- and neighborhood-matched opening leases with the advertised-rent anchor, then calibrate the distribution to a stated admission rate or supply response at several margins. The opening premium distribution, the 540-household target and the existing price grid remain explicit modeling choices. All checks in this review used saved data and isolated code paths.
