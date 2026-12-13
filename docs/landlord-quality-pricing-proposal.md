# Proposed landlord pricing rule by apartment condition

**Standard pricing rule since v0.52.0.** Owners group neighborhood advertisements and new-lease agreements by the observed physical condition of the comparables. The city presets select `condition_buckets` and `condition_profit` with the quick-deal safeguard disabled (`condition_upside_weight = 0`). The tests below describe the original experiments, including runs with that safeguard enabled.

Each month the owner estimates competing asks and achieved rents, forecasts the chance of matching at several prices, and chooses a feasible opening quote on 36-month discounted profit. Outcomes feed back into the next month's estimates. Numerical values below are configurable first-version settings. In particular, the intentional candidate spread and the confidence given to quick deals are proposals for testing. The existing ±5% posting error is a separate setting.

## 1. What an owner knows

For owner $i$, neighborhood $n$, and decision month $t$, freeze the information available before owners post the new month's quotes. A listing spell is one apartment's uninterrupted period of advertising. A markdown belongs to the same spell. Use the preceding 12 completed months and include competitors already visibly available at the decision snapshot. A listing posted this month can inform other owners' pricing from next month.

Owners know their own listings. From $N$ other-owner spells in the neighborhood, an owner with information score $s_i$ sees $k=\lfloor s_iN+0.5\rfloor$ distinct spells. For the proposed rule, give each spell a reproducible random rank keyed by seed, owner, neighborhood, apartment and spell start. Take the lowest $k$ ranks. This limits changes in visibility when the window rolls. Use the same sample for every candidate price, target condition and project in that decision month. The subject apartment is always excluded from peer comparisons.

Each visible spell can supply three different observations.

| Observation | What counts |
| --- | --- |
| Competing ask | One price per spell, the lowest public ask in the window at which the legal cap did not bind, paired with the unit's condition at that quote. Use the latest occurrence in a tie. |
| Achieved rent | One executed new lease at its actual agreed monthly rent and the condition when agreed. Its signing must be known by the decision date and fall inside the window. The market-price reference uses agreements whose legal cap did not bind. |
| Demand at a price | One trial per completed month the unit was offered to searching tenants, at that month's actual public ask and condition. A lease or binding reservation gives $y=1$. A completed search round without a match gives $y=0$. A disappearance with unknown outcome is censored. |

A six-round market-priced spell that signs in round six supplies one competing ask, one achieved rent, five unsuccessful trials and one success. A reservation closes exposure immediately. The cash-flow calendar starts rent at move-in. A withdrawal, unposted quote, renovation or continued occupancy supplies no search trial. An incumbent renewal supplies no open-market signing. For a spell already in progress at the start of the window, use its in-window observations and only certify a quick match if its actual marketing duration is known.

Within the owner's visible neighborhood sample, pool stabilized and unregulated asking prices and new-lease signings whenever the policy allows vacancy resets. Under perpetual caps, price each unit from peers with the same protection. A binding capped deal supplies demand evidence at its offered terms. It cannot establish the unrestricted price of an upgrade. Count all visible competing vacancies when measuring local supply pressure, since households can consider both unit types.

## 2. Two rent estimates on the same quality scale

Let $q$ be current physical condition or the condition at handover for a proposed project. For rentable $1\le q\le10$, assign each observation to

$$
g(q)=\min(10,\max(1,\lfloor q+0.5\rfloor)).
$$

A condition-0 reserve has no as-is rental quote. Its first prospective rent is evaluated at the target of a feasible full renovation.

Run the following calculation twice. $A(q)$ is the curve for competing asks. $D(q)$ is the curve for achieved new-lease rents. For each populated grade $g$, let $m_g$ be the median observed price and $n_g$ the number of distinct contributing spells. Use the ordinary midpoint of the middle two observations for an even sample. The fitted grade estimates minimize the following error in monthly rents.

$$
(\hat b_g)_{g\in G}
=\arg\min_{b_g,\ g\in G}\sum_{g\in G}n_g(b_g-m_g)^2,
\qquad b_g\le b_h\quad\text{for }g<h.
$$

Here $G$ contains only the populated grades for that curve. When estimates reverse, pool adjacent grades at their count-weighted value until the fitted sequence is weakly increasing. A flat segment gives zero estimated rent gain from improving condition within that segment. The ordering applies to the reference estimate. Raw rents, legal ceilings and individual quotes retain their observed dispersion. [Pool-adjacent-violators algorithm](https://www.jstatsoft.org/article/view/v102c01)

Evaluate the fitted curve at the owner's actual, possibly fractional condition.

| Available evidence | Estimate |
| --- | --- |
| At an observed grade center $g$ | Use $\hat b_g$. |
| Between observed centers $l<q<h$ | Use $\hat b_l+(q-l)(\hat b_h-\hat b_l)/(h-l)$. This also fills empty interior grades. |
| Beyond the observed grades | From nearest observed center $e$, use $\hat b_e+s_0(q-e)$. The proposed provisional slope $s_0=\$50$ per point borrows the standard month-zero assumption. With only one observed grade, this rule applies on both sides. |
| No achieved comparables | Use the subject's last genuinely market-priced new-lease rent, adjusted by $s_0$ times the difference from its condition at that agreement. If unavailable, use the original city's opening schedule before the individual expense floor, $2\bar c_0+s_0(q-\bar q_0)$. The bars denote mean fixed upkeep and mean condition of the original opening stock. |
| No competing asks | Use $D(q)$ as the starting reference and mark the asking comparison unavailable. |

Record separately whether each estimate is directly observed, pooled, interpolated, extrapolated, or from the subject/opening schedule. An extrapolated premium is a prior assumption. One expensive lease at grade 5 alone establishes no observed premium at grade 8. Truncate both reference rents at zero. Use a one-cent numerical minimum only inside logarithms. When the owner is observing somebody else's unit, any fallback to its previous rent requires a deal visible to that owner. In a neighborhood with only binding legal prices, the unrestricted rent is unobserved even when the owner has perfect information about every listing.

**Example.** Two grade-4 asks centered at USD 1,600 and eight grade-5 asks centered at USD 1,400 give both grades $(2\times1600+8\times1400)/10=\$1,440$. If grade 7 is USD 1,800, an empty grade 6 gets USD 1,620. With no observations above grade 7, grade 8 gets a provisional USD 1,850. The report should distinguish the evidence behind USD 1,620 from that behind USD 1,850.

## 3. Monthly probability of finding a tenant

Let $p$ be a candidate ask. The owner's current-run adaptive vacancy belief uses the achieved-rent estimate as its proposed price anchor.

$$
h_0(q,p)=\operatorname{logit}^{-1}
\left[a_i-b_i\log\{p/D(q)\}-c_i(\hat v_n-v_*)\right],
\qquad b_i,c_i\ge0.
$$

The existing starting values are $(a_i,b_i,c_i)=(0,4,4)$ and $v_*=0.10$. For this proposal, estimate advertised vacancy using all other active rental units in the neighborhood as the denominator. Count the owner's own available competing listings exactly. For other owners, divide the visible advertised count by the sampling probability $k/N$, capped at their total active inventory. When $k=0$ or $N=0$, use $v_*$ for the unobserved inventory. With no active competitors use $\hat v_n=v_*$. Thus a higher candidate ask or more competing vacancies weakly reduces the prior match probability.

Update that prior with the actual search trials. For trial $j$, let $p_j,q_j,y_j$ be the exposed ask, observed condition and outcome. The weights use the existing widths of one quality point and 0.08 natural-log price units.

$$
w_j(q,p)=\exp\left[-\tfrac12\left(\frac{q_j-q}{1.0}\right)^2
                    -\tfrac12\left(\frac{\log(p_j/p)}{0.08}\right)^2\right],
\qquad
\tilde h(q,p)=\frac{8h_0(q,p)+\sum_j w_j(q,p)y_j}{8+\sum_j w_j(q,p)}.
$$

The eight prior rounds are a smoothing weight. Use visible local peer rounds with the subject's tenant protection from the last 12 completed months. For the subject's as-is forecast also use its own rounds at its current condition over the last 36 months, counting each round once. For an upgrade estimate target-condition demand solely from peers. For a legally capped peer round, give it zero weight above that cap, and use it at or below the cap only for like tenant protections.

At a fixed condition, pool any increases in $\tilde h$ across ascending prices by weighted **decreasing** isotonic regression with weights $8+\sum_j w_j$. Call the resulting probability $h(q,p)$. Evaluate at the candidate prices, their scheduled markdowns, observed feasible price levels and the floor. Interpolate between knots in log price. Outside the fitted knots, continue the boundary log-odds with the owner's slope $-b_i$. Vacancy duration enters through exposure, the hazard and the cash-flow calendar. This proposal replaces the separate vacancy-age percentage adjustment to the reference ask.

After the search round settles, the owner's broad belief learns once from each newly observed outcome. Freeze $x_j=(1,-\log[p_j/D(q_j)],-(\hat v_n-v_*))$ before tenants choose. For $M$ resolved observations, use the existing update

$$
\beta_{i,t+1}=\Pi_{b,c\ge0}\left[\beta_{i,t}
+\frac{0.20}{M+10}\sum_{j=1}^M x_j
\{y_j-\operatorname{logit}^{-1}(x_j^\top\beta_{i,t})\}\right].
$$

Here $\beta_i=(a_i,b_i,c_i)$ and the projection clips the last two coefficients at zero. Newly advertised spells can be monitored after posting using the same visibility rule and the pre-choice price curves. Their outcomes enter the next month's forecasts. With no new outcomes the weights carry forward. A record can inform the broad behavioral estimate and its local adjustment. The local estimate is rebuilt from raw, distinct rounds each month to avoid repeatedly adding the same window of evidence to last month's estimate.

## 4. Which rent to post

Let $L$ be the applicable legal ceiling and $c(q)$ the monthly operating cost at the condition being priced. The standard floor is $F=\min(L,c(q))$ for a regulated unit and $F=\min(L,1.20c(q))$ for an unregulated unit. When an unrestricted neighborhood asking curve has evidence, use the vacancy ceiling $U=\min(L,1.20A(q))$. With a pure fallback use $U=L$ and record the lack of an empirical ceiling. If $F>U$, withhold the offer and keep the vacancy clock running.

Project prices to $[F,U]$. Let $d$ be the projected $D(q)$. The owner considers matching the quality-specific competing ask and three prices around the achieved-rent estimate.

$$
\mathcal P_0=\operatorname{clip}_{[F,U]}
\{A(q),\ (1-\gamma)D(q),\ D(q),\ (1+\gamma)D(q)\},
\qquad \gamma=0.05\ \text{proposed}.
$$

For a renovation the existing comparison can also include the feasible pre-renovation ask. Evaluate every candidate at the **target** condition.

**Proposed safeguard for thin markets.** For an intentional target $p>d$, count $m$ distinct comparable apartments within one quality point that secured a match within three exposed rounds, with an executed market-priced rent of at least $(d+p)/2$. Use the same visible neighborhood deals as the achieved-rent curve over the prior 12 months. The proposed candidate is

$$
p'=d+\frac{m}{m+2}(p-d)\quad(p>d),\qquad p'=p\quad(p\le d).
$$

Two confirmations permit half the proposed increase. One permits a smaller increase. With zero, the owner can still discover a higher price through the existing opening-price variation. The halfway evidence threshold is deliberate. A continuous draw up to USD 1,575 can generate evidence above USD 1,537.50 even though drawing exactly USD 1,575 has probability zero. Apply this safeguard to the competing-ask candidate as well. The strength of two is a proposed calibration choice. Make the safeguard switchable. With it disabled, pass each feasible candidate directly to the profit calculation. A paired comparison can show whether the extra caution improves forecasts or delays price discovery in a thin market.

Remove duplicate candidates. If no resolved local or subject trial supplies even one effective round at any feasible candidate ($\max_{p'}\sum_j w_j(q,p')<1$), start at the projected lower of $A(q)$ and $D(q)$. Otherwise choose the candidate with highest expected discounted operating profit. In a tie prefer the price closest to $d$, then the lower price.

For an opening, let $H=36$, $v=(1+0.07)^{-1/12}$, $I_s$ indicate that rent is payable in month $s$, $R_s$ be the contract rent on that path, and $C_s$ be expenses due in that state. The existing tenancy calendar supplies the expected discounted net income.

$$
J_H(p')=\sum_{s=1}^{H}v^s\,
\mathbb E[I_sR_s-C_s\mid q,p',\mathcal I_{i,t}].
$$

For an available listing at successive asks $p_s$, the probability it is still unmatched after $s$ rounds is $S_s=\prod_{j=1}^{s}(1-h(q_j,p_j))$. Its first-match probability in round $s$ is $S_{s-1}h(q_s,p_s)$, with $S_0=1$. Apply these probabilities until a match or withdrawal. A listed vacancy earns zero rent and incurs active expenses. Reservations can delay rent collection further. Once leased, the calendar values the signed term, later renewal or turnover, scheduled wear and further vacancies inside the horizon. Lost rent is already captured by $I_s=0$.

**Worked profit comparison.** Suppose a USD 1,500 lease can start immediately, each signed lease lasts through month 36, and monthly costs are identical along both paths. At 7% annual discount, USD 1,575 with one extra unpaid month beats USD 1,500 by **USD 870.59** in present value. With two extra unpaid months it loses by **USD 686.75**. The difference for $d_v$ unpaid months is $1575\sum_{s=d_v+1}^{36}v^s-1500\sum_{s=1}^{36}v^s$. This example isolates the wait. The full appraisal also includes later turnover.

After choosing $p^*$, draw the actual opening price once per listing spell.

$$
p_{\rm post}\sim \operatorname{Uniform}\!\left[\max(F,0.95p^*),\ \min(U,1.05p^*)\right].
$$

The candidate spread is a deliberate choice. The final draw is the model's existing ±5% posting variation. Record both prices and evaluate the published forecast at the actual ask. Learn from the price tenants saw. Hold the opening ask for six rounds, then use $0.90p_{\rm post}$ and, after twelve unsuccessful rounds, $0.855p_{\rm post}$, subject to feasible bounds. After twelve vacant months the existing withdrawal review evaluates whether the expected additional unpaid wait exceeds six months. Repricing keeps the original spell clock.

**How a premium emerges.** Start grades 5 and 7 at the same price. If higher-price trials at grade 7 lease promptly, their agreed rents raise $D(7)$, their successes raise the evidence for demand at those prices, and future owners can justify better offers. If equivalent trials at grade 5 stay vacant, the local evidence lowers the odds of collecting those rents. Subsequent lower-priced agreements can bring $D(5)$ down. In a grade nobody offers, the assumed premium remains empirically unidentified.

## 5. Integration and proposed tests

Register separate selectable rules for the grade curves, vacancy probability and candidate decision. Record the rule names and parameter values in resolved settings. The existing price-quantile rule remains available for reproducing historical configurations. The shared cash-flow calendar values the alternatives.

Use the same frozen information for replacement rent in a renewal, the as-is comparison, and every renovation target. For a renewal, find the incumbent rent $r_{\rm eq}$ that makes its 36-month operating value equal to the reletting alternative, including the release delay. The existing offer applies 95% to the lower of $r_{\rm eq}$ and the feasible replacement quote, then applies the current-rent floor and the legal ceiling. With no feasible vacancy quote, the standard vacancy-parity rule uses the current rent subject to law.

Select future opening asks with the same 36-month rule at the projected condition. Then value the ordinary project's **incremental** return over 120 months, or the full project or reserve conversion over its applicable 240-month horizon. Include the invoice, construction delay, subsequent vacancy, state-specific expenses and scheduled wear. A condition-0 reserve enters admitted stock at funded construction start and becomes available to tenants on completion.

For an audit, save raw ask and deal medians and counts, fitted grades, source of interpolation or extrapolation, effective trial weight, vacancy pressure, legal and economic bounds, candidate match probabilities and NPVs, and intended and posted rents. Compute grade curves once for each applicable owner, area, protection and excluded-subject evidence set per monthly snapshot.

The first tests should distinguish three mechanisms.

1. **Estimator arithmetic.** Reproduce the USD 1,440 pooled and USD 1,620 interpolated estimates. Vary asking prices among apartments all at quality 5. The only premium inferred outside that grade should be the explicitly labeled prior. Verify incomplete spells, binding caps, zero peer information, and reservations with later rent collection.
2. **Price discovery.** Start quality 5 and quality 7 at the same rent. Give them identical costs, legal limits, search exposure and opening slope $s_0=0$. In one fixture make demand identical. In another make higher asks lease faster at quality 7. Compare the learned premium against the identical-demand control over multiple paired seeds. Judge a finite-sample trend against the control's sampling variation.
3. **Forecast performance.** Make predictions using only information available on the posting date. Check monthly match calibration, unpaid months to first rent, and 36-month realized versus forecast net income for openings with a complete follow-up horizon. Pair nearby randomized opening asks to measure the response at prices landlords would otherwise rarely try. Report sparse grades, binding constraints and long vacancies separately. Observational prediction and the paired price experiment answer different questions.

The key choices for discussion are whether to give achieved rents this role in the asking decision, how much confidence to place in a small number of quick deals, and how large a provisional premium to allow at qualities the neighborhood has never offered. [Standard settings](../configs/city_900_units_630_households_360_months.toml) · [Market evidence](../src/rental_abm/landlord_market.py) · [Listing outcomes](../src/rental_abm/listing_outcomes.py) · [Adaptive vacancy beliefs](../src/rental_abm/vacancy_beliefs.py) · [Discounted owner cash flows](../src/rental_abm/landlord_profit.py)

## Selecting the rule and reproducing the tests

In the standard configuration's `[pricing]` section, set `quote_reference_rule = "condition_buckets"` and `opening_decision_rule = "condition_profit"`. The intentional candidate spread is `condition_quote_spread = 0.05`. Set `condition_upside_weight = 0` for the unguarded rule or `2` for the tested safeguard. The existing `vacancy_forecast_rule` controls whether the hazard uses the broad belief alone, peer rounds, or peer and own rounds. The condition curves also support two simpler opening decisions, `reference` for the competing ask or `copy_signed_comparable` for the achieved rent. A projected successor uses the same pricing decision at its forecast condition. To give planning a finite depth, the successor's own 36-month appraisal values later replacements at the achieved-rent curve. [Implementation](../src/rental_abm/condition_pricing.py) · [Successor calendar](../src/rental_abm/landlord_calendar.py)

From the project root, run the following independent diagnostics. Each creates a dated folder in `save/diagnostics`. The city test also saves the ordinary run outputs for each pricing rule.

```sh
.venv/bin/python analysis/listing_price_pilot/condition_discovery.py
.venv/bin/python analysis/listing_price_pilot/condition_city.py
```

### Controlled price discovery

The first test uses 16 grade-5 and 16 grade-7 apartments, one neighborhood, 50% landlord information, a $1,500 opening contract, $750 upkeep, zero prior quality premium and fixed stock. Each expiring lease renews at its current price with probability 0.4. Conditional on a search opportunity, the test draws a match with probability $\operatorname{logit}^{-1}[-0.65-14\log(p/r_q)]$. In the equal-demand treatment $r_5=r_7=1500$. In the quality-sensitive treatment $r_5=1500$ and $r_7=1800$. Owners see the realized trials. All four treatments share unit and calendar-month random draws within each seed.

The table gives the mean **signed** grade-7 minus grade-5 monthly rent over months 121–192. Intervals use the 12 independent seeds as the sampling unit. Subtracting each seed's equal-demand premium from its quality-sensitive premium measures the response to demand within that seed. [Controlled market and paired-price trials](../analysis/listing_price_pilot/condition_discovery.py)

| Safeguard | Equal demand | Quality-sensitive demand | Paired response, 95% interval |
| --- | ---: | ---: | ---: |
| Off | $2.73 | $302.71 | $299.99 [$281.42, $318.55] |
| On | $28.40 | $286.19 | $257.79 [$217.87, $297.70] |

The equal-demand premium's 95% interval was −$13.22 to $18.68 without the safeguard and $9.07 to $47.73 with it. In the quality-sensitive treatment without the safeguard, paired opening-price interventions at 105% and 95% of the same ask, clipped to feasible terms, differed by 2.89 unpaid months on average. The test uses the known demand schedule, common future shocks, the scheduled markdowns and a 12-round cutoff.

### Forward forecasts in a city with household search

The second test uses the full simulation with 90 opening rentals, 90 reserves, 63 initial residents, nine neighborhoods, 7% immigration, free-market policy and seed 73129. It runs each pricing rule for 192 months from the same opening city. It then replays the price-quantile trajectory with two independent sets of observing landlords. Each observer updates its own weights from month one and predicts the baseline's actual posted prices before tenants search. The diagnostic verifies that the replay reproduces the baseline's scored listing-months, match outcomes and probabilities. [City experiment](../analysis/listing_price_pilot/condition_city.py) · [Forward scoring](../analysis/listing_price_pilot/condition_scores.py)

| Rule predicting the same listings | Predicted monthly match | Brier score | Predicted unpaid months | Mean 36-month profit error | Mean absolute profit error |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standard price quantiles | 13.97% | 0.07429 | 4.64 | +$11,781 | $14,342 |
| Condition, safeguard off | 13.40% | 0.07496 | 5.13 | +$4,467 | $12,763 |
| Condition, safeguard on | 13.41% | 0.07497 | 5.13 | +$4,829 | $12,421 |

There were 56 matches in 741 exposed listing-months after month 120 (7.56%). A binding reservation counts as a match. Unpaid time starts at posting and ends at first rent from that spell, capped at 12 months. Across 82 feasible openings with complete one-year follow-up, the realized mean was 7.63 unpaid months. Profit equals discounted receipts less active upkeep and withdrawn carrying costs. The 47 common feasible openings with complete 36-month follow-up supply the profit errors, calculated as forecast minus realized operating profit. All three rules overestimated take-up. The condition rules reduced dollar errors in this pilot, while the standard rule had the lowest Brier score. Larger neighborhoods and regulated markets require separate validation.
