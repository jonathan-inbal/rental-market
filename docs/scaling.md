# Scaling the city without changing the model

The standard 900-unit preset starts 70% occupied and uses a 40-listing opening draw. The earlier 9,000-unit preset retains its 60% starting occupancy and information-based opening search. The input directory names record the quotes used when the CSVs were generated. The run configuration determines opening asks at initialization. [900-unit preset](../configs/city_900_units_630_households_360_months.toml) · [9,000-unit preset](../configs/city_9000_units_5400_households_360_months.toml)

| Quantity | 900 opening rentals | 9,000 opening rentals |
| --- | ---: | ---: |
| Opening residents | 630 | 5,400 |
| Dormant reserve units | 900 | 9,000 |
| Owners with ten opening rentals and ten reserve rights | 90 | 900 |
| Opening rentals per neighborhood | 100 | 1,000 |
| Stabilized units at 50% coverage, in each stock separately | 450 | 4,500 |
| Potential arrivals per year at the single-run rate of 10% | 63 | 540 |

The nine neighborhoods, quality scale, per-unit cost schedule, 2× opening multiplier, 0% rent-based tax rate, 2% vacancy markdown and dollar fees stay fixed. Each owner samples a fraction of same-neighborhood contracts from the previous 24 months and current inventory. Each tenant samples a fraction of available listings. Increasing the city size therefore increases the number of comparable leases and housing options an agent can observe at a given score. Realized choices and vacancy rates can change with scale. The calendar periods and discount rate are shared. [Model equations](model.md) · [Decision horizons](landlord-profit.md#decisions-before-and-after)

To use the supplied larger city, run `python scripts/run_simulation.py --config configs/city_9000_units_5400_households_360_months.toml`. For a different stock size, use `scripts/generate_data.py` with explicit `--apartments` and `--tenants` and select the new inputs in a copied configuration. The five-policy comparison has its own immigration and belief overrides. [Standard test](../README.md#install-and-run)

## Measured result under v0.32.1

The seeded test completed in 2,008.01 seconds (33 minutes 28 seconds).
Initialization through creation of the run folder took 1,115.61 seconds;
monthly execution, saving and plotting took 892.40 seconds. Month-zero
selection used 18 rounds and 165 reconsideration passes. The previous
1,000-unit run used 14 rounds and 78 passes.

The run is in the saved 9,000-unit folder (archived `save/20261118T055136_790137Z_buyout_reset_seed123`).
It retained 8,453 households at month 360 (93.9% of all units); average
occupied rent was $3,981.78. Full outputs occupy 5.01 GB. The
scale audit (archived `save/20261118T055136_790137Z_buyout_reset_seed123/analysis/scale_check.json`)
verified all 360 months, a matching baseline config except for the input city,
45 potential immigrant households every month, and landlord cash plus escrow.
