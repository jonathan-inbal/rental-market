# Tenant demographics and neighborhood composition

Each tenant represents a household, with an adult household-head age and monthly
model income. A–D are synthetic ethnic-group labels. They are drawn with equal
25% probabilities by default; realized sample counts need not be equal. They
have no assigned correspondence to real US ethnic populations.

## Standard initialization

`scripts/generate_data.py` now generates demographics directly. The standard city
is `data/city_900_units_630_households`, with 630 initial households
and 900 opening rentals. Each neighborhood has 100 opening rentals and 100 dormant reserve units. Each of 90 initially cashless landlords holds ten of each.

```bash
python scripts/generate_data.py --output-dir data/my_city --apartments 900 --tenants 630 --months 360 --group-income-means 5000 4000 6000 4500
```

The generator writes groups, ages and incomes into `tenants.csv`, plus the complete
sampling specification and source links in `generation_parameters.json`. Choose
`--demographic-mode legacy_uniform` for the former uniform-income generator;
`--min-income` and `--max-income` apply only in that mode. Raw preferences retain
their configured distributions, followed by individual initialization perturbations.

## Census age distribution

The default uses Census Vintage 2024 national resident population counts for adults
18+, both sexes, aggregated into these buckets:

| Adult age | Probability |
| --- | ---: |
| 18–24 | 11.7475% |
| 25–34 | 17.3999% |
| 35–44 | 17.0573% |
| 45–54 | 15.2748% |
| 55–59 | 7.6261% |
| 60–64 | 7.9789% |
| 65–74 | 13.2763% |
| 75–84 | 7.2290% |
| 85+ | 2.4104% |

Age is uniform within the selected band; the open 85+ band is bounded at 101.
This uses US adult age shares as requested, rather than a fitted distribution of
renter household heads. Each synthetic group uses the same age profile unless
configured otherwise. The raw Census CSV and derived profile are archived under
`data/reference/`.

Source: [Census 2024 national age estimates](https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/national/asrh/nc-est2024-agesex-res.csv).

## Income distributions

Initial monthly group means default to A=5,000, B=4,000, C=6,000, D=4,500;
log standard deviations are respectively 0.55, 0.65, 0.50, 0.60. These group means,
dispersions and the 900 monthly floor are synthetic configurable assumptions.

ACS 2024 household income medians by householder age supply only a relative age
profile: under 25 = 46,651 annually; 25–44 = 92,084; 45–64 = 100,055;
65+ = 59,648. These are medians, not means. They set the shape of income differences
across age bands; they do not set the model's group means or identify A–D.
The broad Census categories map to the finer adult age buckets above.

For group g, age multiplier a and normal draw Z:

    raw_weight = a[g, age_band] * exp(sigma[g] * Z)
    initial_income = floor + (group_mean[g] - floor) * raw_weight / realized_group_mean(raw_weight)

Thus each nonempty initial group has exactly its configured mean; initial
mean matching introduces dependence between finite-sample draws. A singleton
initial group has its configured mean. Income remains heterogeneous within larger
groups. The lognormal body represents skewed household incomes; no pure power-law
or fitted Pareto tail is claimed.

Source: [Census ACS 2024 household income report, Appendix Table 3](https://www2.census.gov/library/publications/2025/demo/acsbr-025.pdf).

## Potential immigrants and inflation

`immigration_sampling_mode = "census"` draws every new candidate independently from
the same group, age and income distributions. Its income weight is normalized by
the theoretical expected weight, rather than the realized mean of a single draw.
Consequently one-at-a-time immigration does not collapse incomes to group means.
Group probabilities remain 25% each even if the initial sample or current city is
unequal. Candidate ages are measured at arrival. Ages and age bands stay fixed in standard runs. Enabling aging alone changes the calendar age and its band without changing real income.

When income indexing is enabled, active base incomes and candidate income levels
rise by `(1 + inflation_rate)^(1/12)` monthly. The current baseline has zero inflation
and disables income indexing. Nominal buyout annuities stay fixed. Archived
departures remain frozen. The number of candidates uses the fractional accumulator and
fixed initial household count. The single-run preset uses 10% annual potential arrivals. The five-policy comparison uses 7%.

`economy.demographics` controls candidate group probabilities, monthly means,
log dispersions, income floor, age-band probabilities and the 4-by-9 age-income
multipliers. Initial CSV draws are controlled when generating the city; if changing
population parameters, regenerate inputs using matching settings. Legacy
`immigration_sampling_mode = "bootstrap"` samples frozen original household records,
with base income indexed to the current price level when income inflation is enabled.

## Coethnic neighborhood preference

Monthly utility adds:

    coethnic_bonus = tenant.coethnic_preference * (target - abs(share_of_neighbors_in_tenant_group - target))

The coefficient has configurable mean `coethnic_preference_strength = 0.3` and a
mean-preserving lognormal perturbation using `preference_noise_std = 0.1`.
The configurable `coethnic_target_share` defaults to two-thirds. The other groups
are pooled. At the mean coefficient, neighborhoods with 25%, two-thirds and 100%
same-group neighbors contribute 0.075, 0.20 and 0.10 utility points respectively.
Archived runs predating this setting use their original linear rule (target 1). It affects move, entry, staying and buyout valuations
and realized utility, without changing consumption or affordability.

Shares count leased resident households, excluding the evaluating household.
Prospects, archived departures and landlords do not count. Empty neighborhoods
and the infinite external population use the configured population shares (25%
per group by default). Composition is fixed during a monthly randomized search
pool and refreshed afterward for settlement. Repeated month-zero matching can
produce substantial segregation even with a small coefficient.

`tenants.csv` logs group, age, age band, coefficient, perceived share and utility
bonus. `neighborhoods.csv` logs each group's count and share. Actual recorded
shares include all resident households and are blank for empty neighborhoods;
the perceived share excludes the evaluating household. `monthly.csv` includes
mean coethnic utility. Initial/final snapshots preserve these states for replay.

## Alternative profiles and verification

`census_spec()` supplies the current defaults. `DemographicSpec(age_model="beta")`
retains the earlier bounded beta age sampler, with per-group age means and
concentrations, optional Gaussian copula correlation, and configurable age-income
profiles. Independent Census immigration requires zero copula correlation;
Census age-dependent income differences already enter through the age profile.

`scripts/generate_demographics.py` can replace demographics in a copy of an
existing city and emit group/age summaries. `configs/demographics.json` supplies
the current equal-share Census profile. Explicit profiles remain configurable.
Initial market matching never changes incomes to force affordability.

Regression tests cover Census proportions, adult bounds, group means, skewed
candidate draws, lifecycle shape, inflation, frozen archives, social preferences,
maintenance forecasts and exact saved-state replay. These are implementation
checks, not an empirical validation of the full model or its segregation outcomes.


## Candidate distributions and selected residents (v0.27)

The active default is initial_population_mode="city_choice". Initialization fills
630 homes with households that prefer their feasible city lease to the suburban
option, drawing replacements for rejected candidates. The initial input CSV and
demographic means describe the potential population; accepted residents can have
different realized group shares, ages and incomes. The new initial_tenants.csv
records the actual selected city. Source income means and probabilities are not
silently changed to obtain these accepted-household statistics. Each candidate uses its own income in the suburban budget. The theoretical candidate mean describes the source population.
The immigration population base is the target of 630 starting households.

Each standard household retains its age at entry, age-conditioned income and work commute. Apartment and neighborhood tenure continue to advance. Set `economy.tenant_aging_enabled = true` for calendar aging alone. The historical retirement and household-mortality experiment has its own switch, `lifecycle_enabled`, disabled in every supplied preset. [Lifecycle rules](../src/rental_abm/lifecycle.py)
