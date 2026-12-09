# Paired opening-price pilot

The baseline uses the standard 900-unit city, the free-market policy, 7% annual potential immigration, and seed 95843. It regenerates the applicant data with the same generator used for seed sweeps, initializes the city with the standard shared-initialization procedure, and uses the active utility configuration. The experiment changes one newly posted quote per continuation. The normal run saves the standard histories and figures.

Run the commands from the project root. Use the timestamped directory printed by the first command in the second command.

```sh
PYTHONHASHSEED=0 .venv/bin/python analysis/listing_price_pilot/baseline.py --seed 95843
PYTHONHASHSEED=0 .venv/bin/python analysis/listing_price_pilot/run_branches.py SAVE_DIRECTORY --workers 4
```

From month 241 onward all arms use the same randomly ordered tenant IDs each month and the same random ranking of physical units per tenant and month. The visible set is the usual information-score fraction of currently available units. This couples the random choices across prices while permitting different people to search and different units to be available. The experiment baseline is a new realization. Admission, landlord appraisal, tenant decisions, rents, and cash settlement run through the shared simulator.

Baseline snapshots are taken every six months before pricing. From all observed fresh opening quotes in months 241–349, select one opening at random per unit, form three neighborhood vacancy-rate bands from that pool, and take ten units in each band. Selection uses pre-search information. Vacancy is the fraction of all on-market neighborhood units that are unoccupied at the opening. Units under renovation, withdrawn, and never admitted are excluded. One unit is perturbed per branch. Its opening quote is multiplied by 1.00, 0.95, or 0.90 with the normal floor. For an effective cut the landlord recalculates its expected wait at the actual price and subsequently uses the ordinary markdown rule. The zero-discount replay must reproduce the baseline's complete ordered event stream for each of the twelve observation months.

A month-zero wait means a lease started in the opening month. A unit with no lease start in twelve months contributes twelve months to the restricted wait. Total unoccupied months includes later gaps and off-market months. Cash uses the focal unit's end-of-month rent receipts less operating costs and renovation outlays, discounted at the model's 7% effective annual rate. The separate operating-profit measure excludes capital expenditure. Terminal value and cash flows beyond month twelve are outside this comparison. First signed rents are conditional on a signing. See the selected listings, listing outcomes, branch monthly histories, results table, paired-effects plot, and pilot manifest in the experiment directory.
