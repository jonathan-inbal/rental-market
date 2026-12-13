from dataclasses import dataclass
import numpy as np
from scipy.special import expit
from collections import defaultdict
from itertools import chain
from statistics import mean
from ..information import information_rng, sample_size


@dataclass
class LogisticPricing:
    config: object

    def __call__(self, market_rent, operating_cost, legal_ceiling=float("inf"), *, context=None):
        if legal_ceiling <= 0:
            return 0.0
        p = self.config
        grid = market_rent * np.linspace(p.grid_min_multiplier, p.grid_max_multiplier, p.grid_points)
        grid = np.unique(np.minimum(grid, legal_ceiling))
        probabilities = expit(p.acceptance_intercept - p.acceptance_slope * np.log(grid / market_rent))
        profits = probabilities * grid - operating_cost
        # Ascending grid makes ties select the lower rent. Full precision is retained.
        return float(grid[int(np.argmax(profits))])


class NeighborhoodPricing:
    """One owner-specific neighborhood sample, frozen for each decision month."""

    def __init__(self, pricing, seed, *, new_leases_only=False, rent_pricing=None):
        self.new_leases_only = new_leases_only
        self.rent_pricing = rent_pricing
        self.config = pricing
        self.seed = seed
        self.snapshot = None
        self.by_neighborhood = {}
        self.active_contracts = {}
        self.assessment_samples = {}
        self.samples = {}
        self.estimates = {}

    def _refresh(self, city):
        latest = {}
        first_month = city.month - self.config.lookback_months
        if self.config.comparable_evidence == "posted_listings":
            for month in sorted(city.posted_rents):
                if first_month <= month < city.month:
                    latest.update(city.posted_rents[month])
        else:
            for record in chain(city.initial_market_rents, city.rental_history,
                                () if self.new_leases_only else city.renewal_history):
                if first_month <= record.month < city.month:
                    previous = latest.get(record.apartment_id)
                    if previous is None or record.month >= previous.month:
                        latest[record.apartment_id] = record
        self.by_neighborhood = defaultdict(list)
        for unit_id in sorted(latest):
            record = latest[unit_id]
            self.by_neighborhood[record.neighborhood_id].append(record)
        self.snapshot = (id(city), city.month)
        self.samples.clear()
        self.estimates.clear()
        self.assessment_samples.clear()
        if self.new_leases_only:
            self.active_contracts = defaultdict(list)
            for aid in sorted(city.leases):
                unit = city.apartments[aid]
                self.active_contracts[unit.neighborhood_id].append((unit.quality,city.leases[aid].rent))

    def observations(self, city, apartment):
        if self.snapshot != (id(city), city.month):
            self._refresh(city)
        key = (apartment.owner_id, apartment.neighborhood_id)
        if key not in self.samples:
            records = self.by_neighborhood[apartment.neighborhood_id]
            score = city.landlords[apartment.owner_id].information_score
            count = sample_size(len(records), 1.0 if score is None else score)
            if count == len(records):
                sample = records
            elif not count:
                sample = []
            else:
                rng = information_rng(self.seed, "rent-observations", city.month, *key)
                sample = [records[index] for index in sorted(rng.choice(len(records), count, replace=False))]
            self.samples[key] = sample
        return self.samples[key]

    def expected_assessment(self, city, apartment, quality, share):
        if share == 0:
            return 0.
        key = (apartment.owner_id, apartment.neighborhood_id)
        if key not in self.assessment_samples:
            contracts = self.active_contracts.get(apartment.neighborhood_id, [])
            fraction = city.landlords[apartment.owner_id].information_score
            count = sample_size(len(contracts), 1. if fraction is None else fraction)
            rng = information_rng(self.seed, "assessment-observations", city.month, *key)
            self.assessment_samples[key] = (contracts if count == len(contracts) else
                                            [contracts[i] for i in rng.choice(len(contracts), count, replace=False)])
        rents = [rent for q, rent in self.assessment_samples[key] if abs(q-quality) <= 1.]
        return share * mean(rents) if rents else apartment.maintenance_rent_surcharge

    def comparable_rent(self, sample, quality):
        matches = [record.rent for record in sample
                   if abs(record.quality - quality) <= self.config.comparable_quality_band]
        if matches:
            return mean(matches)
        difference = quality - mean(record.quality for record in sample)
        return mean(record.rent for record in sample) * max(0.0, 1 + self.config.comparable_quality_adjustment * difference)

    def estimate(self, city, apartment):
        sample = self.observations(city, apartment)
        if sample:
            key = (apartment.owner_id, apartment.neighborhood_id, apartment.quality)
            if key not in self.estimates:
                self.estimates[key] = self.comparable_rent(sample, apartment.quality)
            return self.estimates[key]
        if self.config.comparable_evidence == "posted_listings" and apartment.id in city.leases:
            return city.leases[apartment.id].rent
        return apartment.last_rent

    def __call__(self, market_rent, operating_cost, legal_ceiling=float("inf"), *, context=None):
        if self.config.comparable_evidence == "signed_contracts":
            return min(legal_ceiling, market_rent * (1 + self.config.comparable_markup))
        if context and context.tenant_id is not None:
            lease = context.city.leases.get(context.apartment_id)
            if lease is not None and lease.tenant_id == context.tenant_id:
                return min(legal_ceiling, max(lease.rent, market_rent * (1 - self.config.renewal_discount)))
        return min(legal_ceiling, market_rent)
