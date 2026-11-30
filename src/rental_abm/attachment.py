"""Small, bounded attachment to the current home; independent of affordability."""
import math


def attachment_bonus(tenant, tenure_months, month, economy):
    e=economy
    if e.attachment_max_bonus==0:return 0.0
    age=tenant.age_at(month)
    age_fraction=.5 if age is None else min(1.0,max(0.0,(age-e.attachment_age_min)/(e.attachment_age_max-e.attachment_age_min)))
    age_weight=e.attachment_young_age_factor+(1-e.attachment_young_age_factor)*age_fraction
    tenure_weight=-math.expm1(-max(0.0,tenure_months)/e.attachment_tenure_scale_months)
    return e.attachment_max_bonus*tenure_weight*age_weight


def forecast_attachment(city,tenant,apartment_id,start_month,k,economy):
    lease=city.leases.get(apartment_id) if apartment_id is not None else None
    month=start_month+k
    tenure=month-lease.start_month if lease is not None and lease.tenant_id==tenant.id else k
    return attachment_bonus(tenant,tenure,month,economy)
