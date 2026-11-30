"""Synthetic household demographics with Census age bands and matched group means."""
from dataclasses import dataclass, asdict
import numpy as np
from scipy.special import ndtr
from scipy.stats import beta

GROUPS = ("A", "B", "C", "D")
AGE_BANDS = ("18-24", "25-34", "35-44", "45-54", "55-59", "60-64", "65-74", "75-84", "85+")
AGE_CUTS = (25, 35, 45, 55, 60, 65, 75, 85)
# Census Vintage 2024 resident population, SEX=0, adults 18+, normalized.
# Sources and original counts are archived in data/reference/.
CENSUS_ADULT_COUNTS = (31363181, 46453864, 45539224, 40780356, 20359928,
                       21301797, 35444962, 19299813, 6435143)
CENSUS_ADULT_PROBABILITIES = tuple(v / sum(CENSUS_ADULT_COUNTS) for v in CENSUS_ADULT_COUNTS)
# ACS 2024 household income medians by householder age, used ONLY for shape.
# These are not mean incomes or empirical income differences between A-D.
CENSUS_AGE_INCOME_PROFILE = (46651., 92084., 92084., 100055., 100055., 100055., 59648., 59648., 59648.)


def age_band(age):
    if not np.isfinite(age) or age < 18:
        raise ValueError("Householder age must be finite and >= 18")
    return AGE_BANDS[int(np.searchsorted(AGE_CUTS, age, side="right"))]


@dataclass(frozen=True)
class DemographicSpec:
    pop_dist: tuple = (.25, .25, .25, .25)
    age_model: str = "beta"  # Legacy/custom beta profile; census_spec selects Census buckets.
    age_band_probabilities: tuple = CENSUS_ADULT_PROBABILITIES
    age_means: tuple = (43., 36., 50., 40.)
    income_means: tuple = (5000., 4000., 6000., 4500.)  # monthly household income
    age_concentration: tuple = (10., 12., 8., 10.)
    income_log_sigma: tuple = (.55, .65, .5, .6)
    age_income_rho: tuple = (0., 0., 0., 0.)  # Gaussian copula, NOT Pearson correlation
    age_min: float = 18.
    age_max: float = 90.
    income_floor: float = 900.  # monthly; zero gives an ordinary lognormal
    # Relative income levels within each demographic, ordered as AGE_BANDS.
    # Neutral until an empirical age profile is supplied; not Census estimates.
    age_income_multipliers: tuple = ((1.,) * 9,) * 4

    def probabilities(self):
        self.validate()
        weights = np.asarray(self.pop_dist, dtype=float)
        # Scaling first avoids overflow for large finite weights.
        weights = weights / weights.max()
        return weights / weights.sum()

    def validate(self):
        probabilities = np.asarray(self.age_band_probabilities, dtype=float)
        if self.age_model not in ("beta", "census"):
            raise ValueError("age_model must be beta or census")
        if probabilities.shape != (9,) or not np.isfinite(probabilities).all() or (probabilities < 0).any() or probabilities.sum() <= 0:
            raise ValueError("age_band_probabilities must contain nine nonnegative finite weights")
        if self.age_model == "census" and (self.age_min != 18 or self.age_max <= 85):
            raise ValueError("Census buckets require age_min=18 and age_max>85")
        for name in ("pop_dist", "age_means", "income_means", "age_concentration",
                     "income_log_sigma", "age_income_rho"):
            values = np.asarray(getattr(self, name), dtype=float)
            if values.shape != (4,) or not np.isfinite(values).all():
                raise ValueError(f"{name} must contain four finite values, ordered A, B, C, D")
        if not np.isfinite([self.age_min, self.age_max, self.income_floor]).all():
            raise ValueError("Bounds must be finite")
        if not 18 <= self.age_min < self.age_max or self.income_floor < 0:
            raise ValueError("Require 18 <= age_min < age_max and income_floor >= 0")
        if min(self.pop_dist) < 0 or max(self.pop_dist) <= 0:
            raise ValueError("Population weights must be nonnegative, with at least one positive")
        if not all(self.age_min < m < self.age_max for m in self.age_means):
            raise ValueError("Age means must be strictly inside age bounds")
        if not all(m > self.income_floor for m in self.income_means):
            raise ValueError("Income means must exceed income_floor")
        if min(self.age_concentration) <= 0 or min(self.income_log_sigma) <= 0:
            raise ValueError("Concentrations and log standard deviations must be positive")
        if max(abs(r) for r in self.age_income_rho) >= 1:
            raise ValueError("Each copula correlation must lie strictly between -1 and 1")
        profile = np.asarray(self.age_income_multipliers, dtype=float)
        if profile.shape != (4, 9) or not np.isfinite(profile).all() or (profile <= 0).any():
            raise ValueError("age_income_multipliers must be four rows of nine positive finite values")

    def as_dict(self):
        return asdict(self)


def census_spec(**overrides):
    """Equal synthetic groups, Census adult ages and a relative age-income profile.

    Age shares describe all US adults, not a fitted renter/householder sample.
    The open 85+ bucket is bounded at 101 for synthetic age draws.
    """
    params = dict(age_model="census", age_max=101.,
                  age_income_multipliers=(CENSUS_AGE_INCOME_PROFILE,) * 4)
    params.update(overrides)
    return DemographicSpec(**params)


def draw_tenants(n, spec=None, seed=None, *, match_means=True):
    """Return n dictionaries: demographic_group, head_age and monthly income.

    Age is continuous years at month 0. Income is household disposable income
    in the same currency/month as rents. A-D are abstract labels. Within-group
    age/income independence in raw weights is the default; a Gaussian copula
    and relative age-band income levels are optional. Realized group income
    means are matched exactly by scaling income above the configured floor.
    """
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or n < 0:
        raise ValueError("n must be a nonnegative integer")
    spec = spec or DemographicSpec()
    probabilities = spec.probabilities()
    rng = np.random.default_rng(seed)
    groups = rng.choice(4, size=n, p=probabilities)
    ages, incomes = np.empty(n), np.empty(n)
    width = spec.age_max - spec.age_min
    for g in range(4):
        idx = np.flatnonzero(groups == g)
        m = len(idx)
        z_age, epsilon = rng.standard_normal((2, m))
        rho = spec.age_income_rho[g]
        z_income = rho * z_age + np.sqrt(1 - rho**2) * epsilon
        relative_mean = (spec.age_means[g] - spec.age_min) / width
        k = spec.age_concentration[g]
        # Avoid exact PPF endpoints due to floating point saturation.
        u = np.clip(ndtr(z_age), np.finfo(float).eps, 1 - np.finfo(float).eps)
        if spec.age_model == "census":
            probabilities = np.asarray(spec.age_band_probabilities, dtype=float)
            probabilities /= probabilities.sum()
            edges = np.r_[0., np.cumsum(probabilities)]
            bands = np.minimum(np.searchsorted(edges, u, side="right") - 1, 8)
            bounds = np.asarray((18, *AGE_CUTS, spec.age_max), dtype=float)
            ages[idx] = bounds[bands] + (u-edges[bands])/probabilities[bands] * (bounds[bands+1]-bounds[bands])
        else:
            ages[idx] = spec.age_min + width * beta.ppf(u, relative_mean*k, (1-relative_mean)*k)
        sigma = spec.income_log_sigma[g]
        if m == 0:
            continue
        bands = np.searchsorted(AGE_CUTS, ages[idx], side="right")
        profile = np.asarray(spec.age_income_multipliers[g])[bands]
        # Normalize log weights before exponentiation to avoid avoidable overflow.
        log_weights = sigma*z_income + np.log(profile)
        with np.errstate(over="raise", invalid="raise"):
            if match_means:
                weights = np.exp(log_weights-log_weights.max())
                weights /= weights.mean()
            else:
                if spec.age_model != "census" or spec.age_income_rho[g] != 0:
                    raise ValueError("Independent candidate draws require census ages and zero copula correlation")
                expected_profile = np.dot(probabilities, spec.age_income_multipliers[g])
                weights = np.exp(log_weights-sigma*sigma/2) / expected_profile
            incomes[idx] = spec.income_floor + (spec.income_means[g] - spec.income_floor) * weights
    if not np.isfinite(ages).all() or not np.isfinite(incomes).all():
        raise ValueError("Numerically invalid sample; choose less extreme parameters")
    return [dict(demographic_group=GROUPS[int(g)], head_age=float(a), age_band=age_band(a), income=float(y))
            for g, a, y in zip(groups, ages, incomes)]
