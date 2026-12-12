# Paired opening-price diagnostic

Run the following commands from the repository root. The first command prints its new timestamped output folder.

For an existing diagnostic folder, `python analysis/listing_price_pilot/run_diagnostic.py renovations --folder <folder>` revalues the observed year-long floor vacancies at saved decision dates. It compares the archived rules, the current decision with the archived forecast, and both current defaults using information preceding the decision. A timestamped child folder contains `decisions.csv` and `project_values.csv`. This calculation leaves the city at its saved decision date.

The `renovation-pairs` stage measures realized outcomes. At each saved origin it creates two copies of the city with the current vacancy and investment rules. One owner funds a one-point renovation from cash before other discretionary commitments. The other keeps the unit available that month. Both can reconsider every subsequent month, including further renovation. Tenant ordering and visibility priorities share the seed and month across branches. Each branch records 120 settlements. `branch_results.csv` contains the levels at 12, 36 and 120 months. `paired_results.csv` contains renovation-minus-listing differences. First-rent waits are capped at each observation horizon and accompanied by a payment indicator. Rental cash profit includes all realized rent, upkeep and actual project invoices. The economic-value column adds the original unit’s alternative-use income in the months it actually spent withdrawn. The sample was selected for a prolonged vacancy under the archived policy.

```sh
.venv/bin/python analysis/listing_price_pilot/run_diagnostic.py baseline
.venv/bin/python analysis/listing_price_pilot/run_diagnostic.py trials --folder PATH_FROM_BASELINE --workers 8
.venv/bin/python analysis/listing_price_pilot/run_diagnostic.py report --folder PATH_FROM_BASELINE
.venv/bin/python analysis/listing_price_pilot/run_diagnostic.py renovation-pairs --folder PATH_FROM_BASELINE --workers 8
.venv/bin/python analysis/listing_price_pilot/run_diagnostic.py renovation-pairs-report --folder PATH_FROM_RENOVATION_PAIRS
```

## Design

Use the standard physical inputs and shared initialization, 900 opening units, 900 reserve units, 720 opening residents, 7% potential annual immigration, and the free-market policy. The two default behavior seeds are 73129 and 95843. Both continue to month 360. Beginning in month 241 tenant order and sampling use reproducible rankings by household, apartment and month, coupling exogenous draws even if the set of available units changes. The rest of the city follows the production model.

Save a month-boundary checkpoint every six months from month 241 through 325. Among fresh listings in those months, draw one opening per distinct apartment and select 15 per seed with priority to distinct months. The draw uses no future lease outcomes. Each continuation changes one opening ask before it is publicly posted. Subsequent listing decisions, withdrawal, tenant choices and settlement follow the ordinary rule. Each typical-price branch must reproduce the control's ordered event digest in every one of its 36 months.

The interventions are the ordinary ask, 10% below, 10% above, and the achieved-comparable rule's quote. Each respects the ordinary floor and ceiling. Observationally identical asks share a single continuation. Every selected unit receives equal weight in each rule comparison.

## Decisions and outcomes

The achieved-comparable rule uses the observed median agreed rent at similar physical quality. The three-quote rule estimates the chance of a match using price-specific exposure. A six-round unsuccessful listing at one rent followed by a match at a lower rent contributes six failures at the first price and one success at the second. Open and withdrawn spells retain their observed exposure. Reservations end marketing and delay payment until occupancy. Use only the preceding twelve completed months, in the subject's neighborhood, from the owner's information sample. An owner follows each known competitor spell to its outcome. The incumbent rule, the signed-comparable rule, and the three-quote rule use the shared simulator's cash-flow valuation. [Landlord decision settings](../../docs/landlord-profit.md#comparing-opening-asks-with-the-landlords-own-listing-history)

Realized operating profit discounts actual rent receipts less paid upkeep on the focal physical unit through month 36, including subsequent unoccupied or withdrawn months. A unit with no payment receives a restricted wait of 36. Report both zero payments in the first twelve months and twelve uninterrupted unsuccessful advertised rounds. The latter ends if the unit leaves the market. Sampling counts in the monthly ledgers record households shown the focal unit in a fresh draw. Previously remembered listings are a separate channel.

The report also scores an exploratory version of the three-quote rule that requires two distinct comparable apartments to have achieved the higher ask within three rounds. It uses the same completed branches and information available at the opening. The outputs include resolved configurations, listing-round observations, the eligible and selected openings, monthly focal-unit cash and search exposure, individual forecast/realization comparisons, a rule-choice table, results for each seed, the pooled comparison and figure, and vacancy incidence by physical quality and by price-cut room. Baselines and branches store the diagnostic ledgers and checkpoints rather than full tenant histories. The generated data stay under the ignored `save/diagnostics/` directory.

## Earlier pilot

The earlier experiment in `save/listing_price_pilot_20261207T020154_431177Z` used an older pricing rule, one seed, two discounted asks, and twelve months of follow-up. Its saved results describe that specification.
