"""Base upkeep and periodic assessments from active local leases."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate
from math import isfinite


DEFAULT_RENOVATION_OPERATING_COST_RULE = "tax_only"


def last_rent_tax(tax_rate, last_charged_rent):
    """A never-let unit has no tax base, even if it has a price estimate."""
    return tax_rate * (last_charged_rent or 0.)


def expected_construction_tax(city, unit, tax_rate, notice):
    # An incumbent due to pay for the notice month supplies the last charge before works.
    if notice and city.month > 0 and unit.id in city.leases:
        return last_rent_tax(tax_rate, city.leases[unit.id].rent)
    return last_rent_tax(tax_rate, unit.last_charged_rent)


def construction_bill(rule, operating_cost, rent_tax):
    """Monthly operating charge during works. The renovation invoice is paid separately."""
    if rule == "tax_only":
        return rent_tax
    if rule == "none":
        return 0.
    if rule == "full":
        return operating_cost
    raise ValueError(f"Unknown renovation operating cost rule: {rule!r}")


def validate_bands(settings):
    upper_threshold = settings.maintenance_high_threshold
    if settings.maintenance_cost_model == "condition":
        upper_threshold = settings.maintenance_discount_start_quality
        discount = settings.maintenance_discount_at_ten
        if (not upper_threshold < 10 or not 0 <= discount < 1
                or not settings.maintenance_quality_sensitivity * discount < 1):
            raise ValueError("Condition upkeep requires a discount starting below quality 10 and a positive cost at 10")
    if (not 0 < settings.maintenance_low_threshold < upper_threshold < float("inf")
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
    elif economy.maintenance_cost_model == "condition":
        start = economy.maintenance_discount_start_quality
        if quality > start:
            fraction = (min(quality, 10.) - start) / (10. - start)
            premium = -economy.maintenance_discount_at_ten * fraction
    elif quality > economy.maintenance_high_threshold:
        premium = economy.maintenance_high_curvature * (quality - economy.maintenance_high_threshold)**2
    return economy.maintenance_middle_factor * (1 + economy.maintenance_quality_sensitivity * premium)


def cost_with_inflated_base(cost, surcharge, inflation_factor):
    return (cost - surcharge) * inflation_factor + surcharge


def cost_at_quality(apartment, quality, economy):
    surcharge = apartment.maintenance_rent_surcharge
    current_factor = quality_factor(apartment.quality, economy)
    if current_factor == 0:
        # Under input_linear, zero-condition upkeep is zero. Preserve the per-point
        # cost from the source dwelling for the eventual full renovation.
        return (apartment.maintenance_base_cost or 0.) * quality_factor(quality, economy) + surcharge
    base = (apartment.operating_cost - surcharge) * quality_factor(quality, economy) / current_factor
    return base + surcharge


def clear_tax_assessments(city):
    """Remove carried tax from total operating costs when using a tax-free city."""
    for unit in city.physical_units():
        if unit.maintenance_rent_surcharge:
            unit.operating_cost -= unit.maintenance_rent_surcharge
            unit.maintenance_rent_surcharge = 0.
    city.last_maintenance_rent_review_month = None


def review_rent_surcharges(city, economy):
    """Assess all units from the same start-of-month stock of signed contracts."""
    share = economy.tax_rate
    if share == 0:
        if city.last_maintenance_rent_review_month is not None:
            clear_tax_assessments(city)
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
