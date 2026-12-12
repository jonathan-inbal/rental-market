"""Discount observed tenancy outcomes from the date a lease actually signs."""
from dataclasses import dataclass
from bisect import bisect_left
from functools import lru_cache
from itertools import product
import math

import numpy as np


def cohort_key(incumbent, regime, core, pressure, old, market, vacancy_cuts, rent_cuts, tenure=0, tenure_cut=24):
    # Cell membership uses information fixed before a price is proposed.
    vacancy = sum(pressure >= cut for cut in vacancy_cuts)
    relative = old / market if old is not None and old > 0 and market > 0 else 1.
    tier = sum(relative >= cut for cut in rent_cuts)
    return f"{int(incumbent)}:{regime}:{int(core)}:{vacancy}:{tier}:{int(incumbent and tenure>=tenure_cut)}"


@dataclass(frozen=True)
class TenancyHistory:
    age_starts: tuple
    vacancy_cuts: tuple
    rent_cuts: tuple
    profiles: dict
    tenure_cut: int = 24

    def __post_init__(self):
        for name in ("age_starts","vacancy_cuts","rent_cuts"):
            cuts = tuple(getattr(self,name))
            if not all(math.isfinite(x) for x in cuts) or any(b <= a for a,b in zip(cuts,cuts[1:])):
                raise ValueError(f"Invalid tenancy forecast {name}")
            object.__setattr__(self,name,cuts)
        if self.age_starts[:2] != (0,1) or any(int(a)!=a for a in self.age_starts):
            raise ValueError("Tenancy history must distinguish the signing month")
        if self.tenure_cut<=0:
            raise ValueError("Invalid incumbent tenure threshold")
        expected = {f"{i}:{r}:{c}:{v}:{t}:{e}" for i,r,c,v,t in product(range(2),range(3),range(2),
                      range(len(self.vacancy_cuts)+1),range(len(self.rent_cuts)+1)) for e in range(i+1)}
        if set(self.profiles)!=expected:
            raise ValueError("Missing tenancy forecast cohort")
        for profile in self.profiles.values():
            x=np.asarray(profile)
            if x.shape!=(len(self.age_starts),5) or not np.isfinite(x).all() or (x<0).any():
                raise ValueError("Invalid tenancy forecast profile")
            same,other,active,_,_ = x.T
            if (same+other>active+1e-7).any() or (active>1.+1e-7).any() or tuple(x[0,:4])!=(1.,0.,1.,1.):
                raise ValueError("Inconsistent occupancy in tenancy forecast")

    def profile(self, evidence, incumbent, regulated, permanent, tenure=0):
        regime = 2 if permanent else int(regulated)
        market = evidence.new_lease_rent or evidence.base
        key = cohort_key(incumbent,regime,evidence.core,evidence.vacancy_pressure,
                         evidence.last_contract,market,self.vacancy_cuts,self.rent_cuts,tenure,self.tenure_cut)
        return np.asarray(self.profiles[key],dtype=float)


@lru_cache(maxsize=128)
def band_starts(term, ages):
    return tuple(0 if age == 0 else max(1, round(age * term / 12)) for age in ages)


def band_weights(n, remaining, delay, term, ages, v):
    # The first month is always distinct. Annual breaks follow the configured lease term.
    start = np.array(band_starts(term, ages))
    end = np.r_[start[1:], max(n, start[-1])]
    length = np.maximum(0, np.minimum(remaining, end) - start)
    annuity = length if v == 1 else v * np.expm1(length * math.log(v)) / (v - 1)
    return v ** (delay + start) * annuity


@lru_cache(maxsize=4096)
def age_weights(n, rounds, term, ages, v):
    """End-of-month dollar PV for each signing delay and subsequent tenure band."""
    delay = np.arange(rounds)[:, None]
    return band_weights(n, n-delay, delay, term, ages, v)


@lru_cache(maxsize=512)
def tenure_totals(n, term, ages, v):
    """Row m contains the first m months of each tenure band's discounted cash."""
    return band_weights(n, np.arange(n+1)[:, None], 0, term, ages, v)


class SignedTenancy:
    def __init__(self, history, profile, term, market, regulated, permanent, cap):
        self.ages, self.term = history.age_starts, term
        self.same, self.other, self.active, same_growth, other_growth = profile.T
        reviews = np.array(self.ages) // 12
        self.same_growth = np.where(reviews == 0, 1., np.maximum(1., same_growth))
        self.legal_growth = (1. + cap) ** reviews
        if regulated:
            self.same_growth = np.minimum(self.same_growth, self.legal_growth)
        self.other_rent = market * other_growth
        self.permanent = permanent

    def income(self, weights, prices):
        """PV conditional on the first signing month (rows) and price proposal (columns)."""
        result = (weights @ (self.same * self.same_growth))[:, None] * prices
        if not self.permanent:
            return result + (weights @ (self.other * self.other_rent))[:, None]
        for band in range(len(self.ages)):
            successor_rent = np.minimum(self.other_rent[band], prices * self.legal_growth[band])
            result += weights[:, band, None] * self.other[band] * successor_rent
        return result

    def accepted_curve(self, n, v):
        """Return gross PV and its right derivative for the renewal optimizer."""
        weights = age_weights(n, 1, self.term, self.ages, v)[0]
        own_slope = weights @ (self.same * self.same_growth)
        other = weights * self.other

        def value_and_slope(r):
            if not self.permanent:
                return r * own_slope + other @ self.other_rent, own_slope
            cap = r * self.legal_growth
            successor = other @ np.minimum(self.other_rent, cap)
            slope = other @ np.where(cap < self.other_rent, self.legal_growth, 0.)
            return r * own_slope + successor, own_slope + slope

        return value_and_slope

    def cash_by_horizon(self, mass, prices, horizons, v, costs, offset, *, unlet=None):
        """Value all quotes together, each to its own fractional post-construction horizon."""
        limit = math.ceil(horizons.max())
        delay = np.arange(len(mass))[:, None]
        if unlet is None:
            unlet = 1. - np.cumsum(mass, axis=0)

        def exposure(ends, discount, with_income=False):
            remaining = np.maximum(0., ends-delay)
            whole = remaining.astype(int)
            fraction = remaining-whole
            following = np.minimum(whole+1,limit)
            totals = tenure_totals(limit,self.term,self.ages,discount)
            signed = mass * discount**delay

            def accrued(curve):
                start = curve[whole]
                return start + fraction*(curve[following]-start)

            active = (signed*accrued(totals @ self.active)
                      + unlet*np.minimum(remaining,1.)*discount**(delay+1)).sum(axis=0)
            if not with_income:
                return active
            income = prices*accrued(totals @ (self.same*self.same_growth))
            if self.permanent:
                # Later tenure bands have zero exposure at every candidate's horizon.
                for band in range(bisect_left(band_starts(self.term, self.ages), limit)):
                    successor = np.minimum(self.other_rent[band],prices*self.legal_growth[band])
                    income += self.other[band]*successor*accrued(totals[:,band])
            else:
                income += accrued(totals @ (self.other*self.other_rent))
            return active,(signed*income).sum(axis=0)

        active,receipts = exposure(horizons,v,with_income=True)
        indexed = active
        if costs.monthly_growth != 1.:
            indexed = exposure(horizons,v*costs.monthly_growth)*costs.monthly_growth**(offset-1)
        expenses = costs.fixed*indexed + costs.reassessed*active
        if costs.surcharge != costs.reassessed and costs.review_in > offset:
            before = active if costs.review_in-offset >= limit else exposure(np.minimum(horizons,costs.review_in-offset),v)
            expenses += (costs.surcharge-costs.reassessed)*before
        return receipts,expenses,active,indexed

    def cash(self, mass, prices, n, v, costs, offset, *, active_until=None):
        weights = age_weights(n, len(mass), self.term, self.ages, v)
        receipts = (mass * self.income(weights, prices)).sum(axis=0)
        unlet = 1. - np.cumsum(mass, axis=0)
        if isinstance(active_until,np.ndarray):
            unlet = np.where(np.arange(len(mass))[:,None] < active_until,unlet,0.)

        def exposure(months, discount):
            rounds = min(months, len(mass))
            vacant = (discount ** np.arange(1, rounds + 1)) @ unlet[:rounds]
            after_signing = age_weights(months, rounds, self.term, self.ages, discount) @ self.active
            return vacant + after_signing @ mass[:rounds]

        active = exposure(n, v)
        growth = costs.monthly_growth
        indexed = active if growth == 1 else exposure(n, v * growth) * growth ** (offset - 1)
        expenses = costs.fixed * indexed + costs.reassessed * active
        if costs.surcharge != costs.reassessed and costs.review_in > offset:
            before_review = active if costs.review_in-offset >= n else exposure(costs.review_in-offset, v)
            expenses += (costs.surcharge - costs.reassessed) * before_review
        return receipts, expenses, active, indexed
