"""Bounded, nonlinear suburbs/city rent ratio calibrated to two anchors."""
import math
from itertools import chain
from statistics import fmean, median


def restore_market_price_flags(city, policy):
    """Recover the price-setting terms of active leases from older snapshots or assigned inputs."""
    missing = {aid: lease for aid, lease in city.leases.items() if lease.market_priced is None}
    if not missing:
        return
    latest = {}
    for record in chain(city.initial_market_rents, city.rental_history, city.renewal_history):
        aid = record.apartment_id
        lease = missing.get(aid)
        if (lease is not None and record.tenant_id == lease.tenant_id
                and lease.start_month <= record.month <= city.month
                and (aid not in latest or record.month >= latest[aid].month)):
            latest[aid] = record
    for aid, lease in missing.items():
        record = latest.get(aid)
        if record is not None and record.rent == lease.rent:
            lease.market_priced = record.market_priced if record.market_priced is not None else not record.regulated
        else:
            # An assigned incumbent in a regulated unit has no documented vacancy reset.
            lease.market_priced = not policy.regulated(city.apartments[aid])


def active_market_reference(city, opening_rent):
    rents = [lease.rent for lease in city.leases.values() if lease.market_priced]
    if rents:
        return median(rents), "active_market_rents"
    if city.suburbs_median_source in ("active_market_rents", "last_active_market_median"):
        return city.suburbs_pricing_median, "last_active_market_median"
    return opening_rent, "opening_reference_rent"


def listing_reference(city, months, opening_rent):
    """Equal weight per public vacancy spell, using its latest ask inside the trailing window."""
    latest = {}
    previous = {}
    for month in range(max(0, city.month-months+1), city.month+1):
        current = {}
        for post in city.posted_rents.get(month, {}).values():
            start = post.listing_start_month
            if start is None:  # Older snapshots have no spell identifier.
                start = previous.get(post.apartment_id, month)
            current[post.apartment_id] = start
            latest[post.apartment_id, start] = (post.rent, month)
        previous = current
    if latest:
        return (fmean(price for price, _ in latest.values()), "trailing_vacancy_listings",
                len(latest), max(month for _, month in latest.values()))
    if city.suburbs_median_source in ("trailing_vacancy_listings", "last_listing_reference"):
        return city.suburbs_pricing_median, "last_listing_reference", 0, city.suburbs_last_listing_month
    return opening_rent, "opening_reference_rent", 0, None


def rent_ratio(occupancy, economy):
    e=economy
    if not math.isfinite(occupancy) or not 0 <= occupancy <= 1:
        raise ValueError('occupancy must be between zero and one')
    if occupancy==0:return e.suburbs_ratio_max
    if occupancy==1:return e.suburbs_ratio_min
    span=e.suburbs_ratio_max-e.suburbs_ratio_min
    a=span/(e.suburbs_ratio_at_low-e.suburbs_ratio_min)-1
    b=span/(e.suburbs_ratio_at_high-e.suburbs_ratio_min)-1
    logit=lambda o:math.log(o)-math.log1p(-o)
    curvature=math.log(b/a)/(logit(e.suburbs_ratio_occupancy_high)-logit(e.suburbs_ratio_occupancy_low))
    z=math.log(a)+curvature*(logit(occupancy)-logit(e.suburbs_ratio_occupancy_low))
    share=math.exp(-z)/(1+math.exp(-z)) if z>=0 else 1/(1+math.exp(z))
    return e.suburbs_ratio_min+span*share
