"""Bounded, age-dependent attachment to a home and its neighborhood."""
import math
from functools import lru_cache

import numpy as np


def _age_weight(tenant, month, economy):
    age = tenant.age_at(month)
    if age is None:
        fraction = .5
    else:
        fraction = (age-economy.attachment_age_min) / (economy.attachment_age_max-economy.attachment_age_min)
        fraction = np.clip(fraction, 0., 1.) if isinstance(fraction, np.ndarray) else min(1., max(0., fraction))
    return economy.attachment_young_age_factor + (1-economy.attachment_young_age_factor)*fraction


def _tenure_factor(months, scale):
    return -math.expm1(-months/scale) if months > 0 else 0.


def _bonus(tenant, months, month, economy, maximum, scale):
    if maximum == 0 or months <= 0:
        return 0.0
    return maximum * _tenure_factor(months, scale) * _age_weight(tenant, month, economy)


@lru_cache(maxsize=256)
def _tenure_curve(start_tenure, horizon, scale):
    # Keep the scalar curve's precision. Only the calendar of tenure is shared
    # across households, never age, income, residence or a utility score.
    curve = np.fromiter((_tenure_factor(start_tenure + k, scale) for k in range(horizon)),
                        float, count=horizon)
    curve.flags.writeable = False
    return curve


def attachment_age_weights(tenant, start, economy):
    return _age_weight(tenant, start + np.arange(economy.horizon), economy)


def attachment_path(tenures, age_weights, economy):
    home, neighborhood = tenures
    home_curve = _tenure_curve(home, economy.horizon, economy.attachment_tenure_scale_months)
    area_curve = _tenure_curve(neighborhood, economy.horizon, economy.neighborhood_attachment_tenure_scale_months)
    return (economy.attachment_max_bonus * home_curve * age_weights
            + economy.neighborhood_attachment_max_bonus * area_curve * age_weights).tolist()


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
