"""Bounded, age-dependent attachment to a home and its neighborhood."""
import math


def _bonus(tenant, months, month, economy, maximum, scale):
    if maximum == 0 or months <= 0:
        return 0.0
    age = tenant.age_at(month)
    fraction = .5 if age is None else min(1., max(0., (age-economy.attachment_age_min) /
                                                        (economy.attachment_age_max-economy.attachment_age_min)))
    age_weight = economy.attachment_young_age_factor + (1-economy.attachment_young_age_factor)*fraction
    return maximum * -math.expm1(-months/scale) * age_weight


def attachment_bonus(tenant, tenure_months, month, economy):
    return _bonus(tenant, tenure_months, month, economy, economy.attachment_max_bonus,
                  economy.attachment_tenure_scale_months)


def neighborhood_attachment_bonus(tenant, tenure_months, month, economy):
    return _bonus(tenant, tenure_months, month, economy, economy.neighborhood_attachment_max_bonus,
                  economy.neighborhood_attachment_tenure_scale_months)


def initial_tenures(city, tenant, destination, start):
    """Months carried to the proposed home and neighborhood, before future accrual."""
    if city is None or destination is None:
        return 0, 0
    source = tenant.apartment_id or city.displaced_sources.get(tenant.id)
    if source is None or city.apartments[source].neighborhood_id != city.apartments[destination].neighborhood_id:
        return 0, 0
    lease = city.leases.get(source)
    home_months = start - lease.start_month if lease is not None and destination == source else 0
    since = tenant.neighborhood_start_month
    if since is None and lease is not None:
        since = lease.start_month  # Older city states record only apartment tenure.
    return home_months, start - since if since is not None else 0


def tenure_bonus(tenant, tenures, start, offset, economy):
    home, neighborhood = tenures
    month = start + offset
    return (attachment_bonus(tenant, home+offset, month, economy)
            + neighborhood_attachment_bonus(tenant, neighborhood+offset, month, economy))


def forecast_attachment(city, tenant, apartment_id, start_month, k, economy):
    return tenure_bonus(tenant, initial_tenures(city, tenant, apartment_id, start_month), start_month, k, economy)
