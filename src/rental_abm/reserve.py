"""Potential rental supply, valued in opening-month dollars."""
from collections import defaultdict
from math import log
from statistics import NormalDist

from .decisions.pricing import NeighborhoodPricing
from .entities import Apartment
from .information import information_rng
from .initialization import assign_stabilization


def initialize_reserve(city, config):
    copies = config.run.reserve_units_per_initial_unit
    if not copies or city.month != 0 or city.reserve_apartments:
        return
    templates = sorted(city.apartments.values(), key=lambda a: a.id)
    ids = {f"reserve-{n}-{a.id}" for a in templates for n in range(1, copies+1)}
    if not ids.isdisjoint(city.apartments):
        raise ValueError("Generated reserve IDs overlap the input rental stock")
    owners = [a.owner_id for a in templates] * copies
    information_rng(config.run.seed, "reserve-rights").shuffle(owners)
    by_neighborhood = defaultdict(list)
    for post in city.posted_rents.get(0, {}).values():
        by_neighborhood[post.neighborhood_id].append(post)
    pricing = NeighborhoodPricing(config.pricing, config.run.seed)
    e = config.economy
    sigma = log(e.reserve_premium_median / e.reserve_premium_p10) / NormalDist().inv_cdf(.90)
    for source in templates:
        sample = by_neighborhood[source.neighborhood_id]
        rent = pricing.comparable_rent(sample, source.quality) if sample else source.last_rent
        margin = max(0., rent - source.operating_cost)
        for n in range(1, copies+1):
            aid = f"reserve-{n}-{source.id}"
            rng = information_rng(config.run.seed, "reserve-premium", aid)
            premium = float(rng.lognormal(log(e.reserve_premium_median), sigma))
            city.reserve_apartments[aid] = Apartment(
                id=aid, owner_id=owners.pop(), neighborhood_id=source.neighborhood_id,
                quality=source.quality, operating_cost=source.operating_cost,
                maintenance_base_cost=source.maintenance_base_cost,
                maintenance_rent_surcharge=source.maintenance_rent_surcharge,
                stabilized=source.stabilized, last_rent=rent, next_review_month=e.review_interval,
                reserve_opening_margin=margin, reserve_premium=premium, reserve_value=margin*(1+premium))
    assign_stabilization(city.reserve_apartments, config.run.initial_stabilized_share, config.run.seed)

def opening_price_diagnostics(city, policy, multiple):
    """Describe opening price discovery and the reserve supply assumption in monthly dollars."""
    from numpy import quantile

    def distribution(values):
        values = list(values)
        if not values:
            return {"count": 0, "p10": None, "median": None, "p90": None}
        low, mid, high = map(float,quantile(values,(.1,.5,.9)))
        return {"count": len(values), "p10": low, "median": mid, "p90": high}

    vacant = city.available()
    return dict(
        opening_posted_rents=distribution(r.rent for r in city.posted_rents.get(0,{}).values()),
        signed_rents=distribution(lease.rent for lease in city.leases.values()),
        remaining_asking_rents=distribution(u.asking_rent for u in vacant),
        ordinary_unregulated_floors_after_assessment=distribution(
            multiple*u.operating_cost for u in city.apartments.values() if not policy.regulated(u)),
        reserve_monthly_opportunity_value=distribution(u.reserve_value for u in city.reserve_apartments.values()),
        reserve_upkeep_plus_opportunity=distribution(
            u.operating_cost+u.reserve_value for u in city.reserve_apartments.values()),
        neighborhood_counts={area: dict(
            admitted=sum(u.neighborhood_id==area for u in city.apartments.values()),
            leased=sum(city.apartments[aid].neighborhood_id==area for aid in city.leases),
            competing_vacancies=sum(u.neighborhood_id==area for u in vacant),
            dormant=sum(u.neighborhood_id==area for u in city.reserve_apartments.values()))
            for area in sorted(city.neighborhoods)})
