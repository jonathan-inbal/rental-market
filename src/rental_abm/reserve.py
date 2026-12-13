"""Dormant rental supply, persistent reservation profits and opening diagnostics."""
from collections import defaultdict
from math import log
from statistics import NormalDist

from .decisions.pricing import NeighborhoodPricing
from .entities import Apartment
from .maintenance import cost_at_quality
from .information import information_rng
from .initialization import assign_stabilization


def assign_reservation_profit(unit, config):
    e = config.economy
    if unit.is_reserve and e.conversion_only_reserves:
        unit.reserve_stock = True  # Some older states identified reserve origin only by reserve_value.
        unit.reserve_value = unit.reserve_premium = unit.reserve_opening_margin = None
        unit.reservation_profit_share = 0.
    elif e.reservation_profit_rule == "maintenance_share" and unit.reservation_profit_share is None:
        bounds = e.reserve_profit_share if unit.is_reserve else e.original_profit_share
        unit.reservation_profit_share = (float(information_rng(config.run.seed, "reservation-profit", unit.id).uniform(*bounds))
                                         if bounds is not None else 0.)


def prepare_conversion_reserves(city, config):
    """Apply the current supply rule to supplied cities, including previously converted stock."""
    e = config.economy
    if not e.conversion_only_reserves:
        return
    for unit in city.reserve_apartments.values():
        unit.reserve_stock = True
        if unit.quality != e.reserve_initial_quality:
            if e.maintenance_cost_model == "input_linear" and e.reserve_initial_quality == 0:
                unit.maintenance_base_cost = cost_at_quality(unit, 1., e) - unit.maintenance_rent_surcharge
            unit.operating_cost = cost_at_quality(unit, e.reserve_initial_quality, e)
            unit.quality = e.reserve_initial_quality
        unit.minimum_rental_quality = e.rental_quality_floor
        assign_reservation_profit(unit, config)
    for unit in city.apartments.values():
        if unit.is_reserve or unit.reserve_first_entry_month is not None:
            unit.reserve_stock = True
            assign_reservation_profit(unit, config)


def admit_reserve(city, unit, review_interval):
    if unit.requires_full_renovation and (unit.renovation_end_month is None
            or unit.renovation_target is None or not unit.rentable_at(unit.renovation_target)):
        raise ValueError("A substandard reserve can be admitted only into a full renovation")
    del city.reserve_apartments[unit.id]
    city.apartments[unit.id] = unit
    city.landlords[unit.owner_id].apartment_ids.append(unit.id)
    unit.reserve_first_entry_month = city.month
    unit.available_from = unit.renovation_end_month or city.month
    unit.next_review_month = city.month + review_interval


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
    profit_rule = e.conversion_only_reserves or e.reservation_profit_rule == "maintenance_share"
    leases = defaultdict(list)
    for aid, lease in city.leases.items():
        home = city.apartments[aid]
        if e.reserve_initial_quality is not None and abs(home.quality-e.reserve_initial_quality) <= 1:
            leases[home.neighborhood_id].append(lease.rent)
    assessments = {nid: e.tax_rate*sum(rents)/len(rents) for nid, rents in leases.items()}
    sigma = None if profit_rule else log(e.reserve_premium_median / e.reserve_premium_p10) / NormalDist().inv_cdf(.90)
    for source in templates:
        sample = by_neighborhood[source.neighborhood_id]
        quality = source.quality if e.reserve_initial_quality is None else e.reserve_initial_quality
        rent = pricing.comparable_rent(sample, quality) if sample else source.last_rent
        fixed = cost_at_quality(source, quality, e) - source.maintenance_rent_surcharge
        surcharge = (source.maintenance_rent_surcharge if e.reserve_initial_quality is None
                     else assessments.get(source.neighborhood_id, 0.))
        basis = source.operating_cost if e.reserve_initial_quality is None else fixed + surcharge
        margin = max(0., rent - basis)
        upkeep_base = source.maintenance_base_cost
        if quality == 0 and e.maintenance_cost_model == "input_linear":
            upkeep_base = cost_at_quality(source, 1., e) - source.maintenance_rent_surcharge
        for n in range(1, copies+1):
            aid = f"reserve-{n}-{source.id}"
            premium = None if profit_rule else float(information_rng(config.run.seed, "reserve-premium", aid).lognormal(log(e.reserve_premium_median), sigma))
            city.reserve_apartments[aid] = Apartment(
                id=aid, owner_id=owners.pop(), neighborhood_id=source.neighborhood_id,
                quality=quality, operating_cost=fixed+surcharge, reserve_stock=True,
                minimum_rental_quality=e.rental_quality_floor,
                maintenance_base_cost=upkeep_base,
                maintenance_rent_surcharge=surcharge,
                stabilized=source.stabilized, last_rent=rent, next_review_month=e.review_interval,
                reserve_opening_margin=None if profit_rule else margin, reserve_premium=premium,
                reserve_value=None if profit_rule else margin*(1+premium))
            assign_reservation_profit(city.reserve_apartments[aid], config)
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
        original_reservation_profit=distribution(u.reservation_profit for u in city.apartments.values() if u.reservation_profit is not None and not u.is_reserve),
        reserve_reservation_profit=distribution(u.reservation_profit for u in city.reserve_apartments.values() if u.reservation_profit is not None),
        reserve_monthly_opportunity_value=distribution(u.reserve_value for u in city.reserve_apartments.values() if u.reserve_value is not None),
        reserve_upkeep_plus_opportunity=distribution(
            u.operating_cost+u.reserve_value for u in city.reserve_apartments.values() if u.reserve_value is not None),
        neighborhood_counts={area: dict(
            admitted=sum(u.neighborhood_id==area for u in city.apartments.values()),
            leased=sum(city.apartments[aid].neighborhood_id==area for aid in city.leases),
            competing_vacancies=sum(u.neighborhood_id==area for u in vacant),
            dormant=sum(u.neighborhood_id==area for u in city.reserve_apartments.values()))
            for area in sorted(city.neighborhoods)})
