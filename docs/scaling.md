# Scaling the city without changing the model

The 9,000-unit test uses
[`configs/city_9000_units_5400_households_360_months.toml`](../configs/city_9000_units_5400_households_360_months.toml).
Its resolved settings match the 1,000-unit baseline except for the input city
directory. It runs the stabilized-with-buyouts policy for 360 months at seed 123.
The current default has 900 opening rentals and 900 reserve units, with 100 of
each per neighborhood and ten of each per landlord. The active 9,000-unit preset
likewise adds one reserve right per opening rental. The saved historical test
described below predates reserve supply.

| Parameter | How it scales in this test |
| --- | --- |
| Apartments and starting households | Separate input counts. Increase apartments from 1,000 to 9,000 and the household target from 600 to 5,400 to preserve 60% opening occupancy. The generator can also take an occupancy fraction. |
| Landlords | The active configuration assigns ten random units per landlord: 900 owners, each with zero opening cash. |
| Stabilization | A 50% fraction of the entire stock, assigned exactly at initialization: 4,500 units. |
| Immigration | Annual rate (10%) multiplied by the starting household target and applied via a fractional monthly accumulator. This yields 45 prospects per month instead of 5. |
| Search and pricing information | Each tenant samples a fraction of current vacancies. Each owner samples a fraction of distinct units advertised in the neighborhood during the previous six months. The score bounds are 25% and 75%. |
| Demographic and workplace mix | Candidate group probabilities and the 75% core workplace share are proportions. The composition of residents is an output of the matching and migration rules. |
| Neighborhoods and commutes | Nine grid cells and the same commute times. The test increases homes per neighborhood, not the number of neighborhoods or modeled travel distances. |
| Income and rents | Both sizes use the same income distributions, $200 maintenance base, 5× opening rent multiplier, 15% assessed maintenance surcharge, and $500 turnover expense. The 2% listing markdown and 0% stabilized cap remain fractions. |
| Calendar and thresholds | The 12-month lease reviews, six-month landlord asking-rent window, three-month completed leasing waits, 120-month renovation/degradation clocks, 20-year buyout terms, and 360-month run length stay fixed. The minimum comparable count for legacy/withdrawal estimates stays at three. |
| Suburbs and desirability | Suburban pricing uses the fraction of all units occupied. Desirability compares current neighborhood mean income to the inflation-adjusted opening city mean. |

The generator and runner commands are:

```bash
python scripts/generate_data.py --output-dir data/city_9000_units_5400_households_maintenance200_rent5x_quality3to7 --apartments 9000 --tenants 5400 --months 360
python scripts/run_simulation.py --config configs/city_9000_units_5400_households_360_months.toml
```

The full monthly histories grow roughly with the number of agents and months.
Search can grow faster: there are more searchers and more visible options per
searcher. The larger run batches the discounted calculations across a
household's visible city options without changing candidate draws, feasibility,
or the order of discounting.

## Measured result under v0.32.1

The seeded test completed in 2,008.01 seconds (33 minutes 28 seconds).
Initialization through creation of the run folder took 1,115.61 seconds;
monthly execution, saving and plotting took 892.40 seconds. Month-zero
selection used 18 rounds and 165 reconsideration passes. The previous
1,000-unit run used 14 rounds and 78 passes.

The run is in [the saved 9,000-unit folder](../save/20261118T055136_790137Z_buyout_reset_seed123).
It retained 8,453 households at month 360 (93.9% of all units); average
occupied rent was $3,981.78. Full outputs occupy 5.01 GB. The
[scale audit](../save/20261118T055136_790137Z_buyout_reset_seed123/analysis/scale_check.json)
verified all 360 months, a matching baseline config except for the input city,
45 potential immigrant households every month, and landlord cash plus escrow.
