# How owners learn and how tenants value condition

Evidence comes from the five policies at 7% and 11% potential immigration, seed 73129, commit `6ec5291`. These observations precede the first-lease, displacement, project sequencing and wear corrections. They describe saved data. No new market was run for this review.

## Vacancy forecasts

Use months 241–360 inclusive. Count each advertised apartment once in each round in which it remained available for matching. A new contract or binding reservation counts as a match even if cash starts next month. The 843 posted units sent for work within the same month still supply visible price evidence. Their match outcomes are censored. The remaining 55,913 unit-months include all ten policy and immigration combinations.

| Completed vacant months | Available postings | Matches | Mean predicted | Observed |
|---|---:|---:|---:|---:|
| 0, new listing | 19,024 | 10,693 | 48.4% | 56.2% |
| 1–5 | 27,006 | 4,180 | 22.9% | 15.5% |
| 6, first scheduled cut | 3,309 | 1,658 | 25.4% | 50.1% |
| 7–11 | 5,394 | 762 | 15.2% | 14.1% |
| 12, second scheduled cut | 401 | 127 | 20.9% | 31.7% |
| 13 or more | 779 | 148 | 19.6% | 19.0% |
| All | 55,913 | 17,568 | 30.9% | 31.4% |

The [adaptive prior](../src/rental_abm/vacancy_beliefs.py) is one set of weights per landlord, learned from completed outcomes the owner could see. It uses the log ratio of ask to the owner's local achieved-rent estimate and the local vacancy gap. The [condition model](../src/rental_abm/condition_pricing.py) then uses recent local evidence for the same protection, similar conditions and prices, and the subject's own experience at this condition. The [price curve](../src/rental_abm/listing_outcomes.py) smooths the match frequencies toward the prior and enforces weakly decreasing match probabilities as asking price rises.

A vacant home contributes one trial for every observed month. A slow listing can contribute six failures at the opening rent and a success at the first cut. The model pools evidence from new and continuing listings at similar prices. It does not explicitly distinguish a fresh price cut from an old price. Selection matters too. The homes still listed after the first round have already failed once. The difference between the rows therefore cannot identify the causal effect of cutting rent.

On the first round, the average shortfall was 6.7 percentage points for unregulated apartments, 6.5 for protected apartments with vacancy resets and 27.6 for those with perpetual protection. Their denominators were 6,840, 11,071 and 1,113 respectively. First-round demand was underestimated in all nine neighborhoods. Over the full vacancy spell, errors on new postings and those on continuing listings largely offset in aggregate. Their economic consequences can differ because early rent receipts matter more to the owner.

### A check on the source of the errors

An offline diagnostic fitted additive corrections to the model's log odds on 24,122 postings in months 241–300 and scored the next 31,791 postings in months 301–360. All ten cases used the same correction coefficients. The score is mean squared probability error, or Brier score. Lower is better. Price gap uses the ask divided by the owner's achieved-rent reference, split at 90%, 98%, 102% and 110%. Age uses the six groups above. Condition uses the nearest integer.

| Explanatory variables added to the saved forecast | Test Brier score |
|---|---:|
| None | 0.15585 |
| Intercept alone | 0.15681 |
| Protection class | 0.15618 |
| Neighborhood | 0.15795 |
| Condition | 0.15810 |
| Listing age | 0.14596 |
| Price gap | 0.14374 |
| Listing age and price gap | 0.13814 |
| Listing age, price gap, neighborhood, condition and protection | 0.13960 |

Listing age and price gap reduced mean squared error by 11.4% and improved the score in all ten cases. This is a time split on one seed, with the same cities and sometimes the same apartments in both periods. A pooled analyst sees more than an individual owner. The diagnostic does not establish how an owner would perform after changing its prices. None of these fitted coefficients enter the simulation.

Keep the existing bounded learning rule. Some errors are plausible under limited information. More important checks are whether a landlord uses feasible rents, applies the correct cost schedule, responds to observed failures, and can fund a better alternative. If a future study investigates large systematic errors, separate a recent price change from repeated failures at the same price and learn from each owner's own observations.

## Historical condition cap and its removal

These figures describe the pre-change opening city. New runs apply the full household coefficient to every comparison. The [current buyout and welfare algorithms](model.md#buyouts) handle multiple crossings directly.

The [quality curve](../src/rental_abm/decisions/utility.py) contributes

$$
U_q=B_i\frac{q-Q_i(Y)}{q+2}.
$$

The income-dependent center $Q_i$ gives the condition at which the tenant is neutral. At the reference income and with zero individual offset it is 2.5. It moves to 4 and 5 at the opening income distribution's 95th and 99th percentiles. The amplitude $B_i$ scales the strength of the preference. These are separate controls.

Previously the buyout solver tested the maximum payment and then searched for the smallest acceptable amount under an assumption of increasing utility. A larger installment increases spending money, raises the household's standards and can make commuting more costly in utility. The old code limited the preference coefficient to ensure the solver's assumption held.

For a fixed home with positive discretionary spending $C$, the spending derivative with respect to log income is $2(1-\alpha)Y/C$ on the usual budget branch. The adverse commute derivative is bounded in magnitude by $(1-\alpha)J$, where $J=9/13$ uses a 90-minute commute. The adverse condition derivative is at most $B_i b/(q+2)$, with $b$ the larger log-income slope of $Q_i$. The code uses the conservative lower bound $q+2\ge 2$ across all homes. The standard nonnegative amenity term can only help. The resulting sufficient bound is

$$
B_i=\min\left(3\alpha_i,\frac{2(2-J)(1-\alpha_i)}{b}\right).
$$

The common opening city had $b=2.81014$, giving $B_i=\min(3\alpha_i,0.93070(1-\alpha_i))$. The bound applied to 617 of 630 residents at initialization. It is a worst-case safeguard, so this count says nothing about how many real offers would violate monotonicity. The same coefficient applies to ordinary searches, renewals, buyouts and household welfare.

**The effect on tradeoffs.** For a capped tenant the ratio $B_i/[2(1-\alpha_i)]$ is about 0.46535 regardless of $\alpha_i$. If income, personal condition offset, spending money and other attributes are held constant, changing $\alpha_i$ within this range has no effect on the rent premium for an upgrade. Income and individual offsets still create variation.

For example, hold location, commute, attachments and moving costs constant. Let $\alpha=0.35$, $Q=2.5$ and start with \$2,000 left to spend. Upgrading from condition 3 to 7 changes the normalized condition score from 0.10 to 0.50. Solving $1.3\log((2000-P)/2000)+0.4B=0$ gives $P=2000[1-\exp(-0.4B/1.3)]$.

| Weight rule | Weight | Gain in utility | Equivalent monthly rent premium |
|---|---:|---:|---:|
| Archived safeguard | 0.605 | 0.242 | $340 |
| Current preference | 1.050 | 0.420 | $552 |

The dollar amounts measure willingness to pay at a fixed budget. Actual rents also depend on vacancies and landlord decisions. In new runs the full strength setting affects all centered quality comparisons. Saved past outcomes retain their original interpretation.
