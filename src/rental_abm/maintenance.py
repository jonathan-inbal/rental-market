"""Base upkeep and periodic assessments from active local leases."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate
from math import isfinite


def validate_bands(settings):
    if (not 0 < settings.maintenance_low_threshold < settings.maintenance_high_threshold < float("inf")
            or not 0 < settings.maintenance_middle_factor < float("inf")
            or any(not isfinite(v) or v < 0 for v in
                   (settings.maintenance_low_entry, settings.maintenance_low_curvature, settings.maintenance_high_curvature))):
        raise ValueError("Invalid maintenance bands or premiums")


def quality_factor(quality, economy):
    if economy.maintenance_cost_model == "input_linear":
        return quality
    if economy.maintenance_cost_model == "affine":
        return 0.75 + economy.maintenance_quality_sensitivity * 0.5 * quality
    premium = 0.
    if quality <= economy.maintenance_low_threshold:
        gap = economy.maintenance_low_threshold - quality
        premium = economy.maintenance_low_entry + economy.maintenance_low_curvature * gap**2
    elif quality > economy.maintenance_high_threshold:
        premium = economy.maintenance_high_curvature * (quality - economy.maintenance_high_threshold)**2
    return economy.maintenance_middle_factor * (1 + economy.maintenance_quality_sensitivity * premium)


def cost_with_inflated_base(cost, surcharge, inflation_factor):
    return (cost - surcharge) * inflation_factor + surcharge


def cost_at_quality(apartment, quality, economy):
    surcharge = apartment.maintenance_rent_surcharge
    base = (apartment.operating_cost - surcharge) * quality_factor(quality, economy) / quality_factor(apartment.quality, economy)
    return base + surcharge


def review_rent_surcharges(city, economy):
    """Assess all units from the same start-of-month stock of signed contracts."""
    share = economy.maintenance_rent_share
    if share == 0:
        return None
    previous_review = city.last_maintenance_rent_review_month
    if previous_review is not None and city.month - previous_review < economy.maintenance_rent_review_months:
        return None

    samples = defaultdict(list)
    for unit_id, lease in city.leases.items():
        apartment = city.apartments[unit_id]
        samples[apartment.neighborhood_id].append((apartment.quality, lease.rent))
    neighborhoods = {}
    for neighborhood_id, leases in samples.items():
        qualities, rents = zip(*sorted(leases))
        neighborhoods[neighborhood_id] = (qualities, list(accumulate(rents, initial=0.0)))

    updated = 0
    for apartment in city.physical_units():
        qualities, cumulative_rent = neighborhoods.get(apartment.neighborhood_id, ((), ()))
        lower = bisect_left(qualities, apartment.quality - 1)
        upper = bisect_right(qualities, apartment.quality + 1)
        if upper > lower:
            surcharge = share * (cumulative_rent[upper] - cumulative_rent[lower]) / (upper - lower)
            apartment.operating_cost = apartment.operating_cost - apartment.maintenance_rent_surcharge + surcharge
            apartment.maintenance_rent_surcharge = surcharge
            updated += 1
    city.last_maintenance_rent_review_month = city.month
    return dict(rent_share=share, units_assessed=updated, units_without_comparables=len(city.apartments) + len(city.reserve_apartments) - updated,
                total_surcharge=sum(a.maintenance_rent_surcharge for a in city.physical_units()))
