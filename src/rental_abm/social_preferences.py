"""Weak coethnic preference using the resident composition of each neighborhood."""
from .demographics import GROUPS


def coethnic_share(city, tenant, apartment_id, economy):
    neighborhood_id = city.apartments[apartment_id].neighborhood_id if apartment_id is not None else None
    return neighborhood_coethnic_share(city, tenant, neighborhood_id, economy)


def neighborhood_coethnic_share(city, tenant, neighborhood_id, economy):
    if tenant.demographic_group not in GROUPS:
        return 0.0
    weights = economy.demographics.get("pop_dist", (.25, .25, .25, .25))
    prior = weights[GROUPS.index(tenant.demographic_group)] / sum(weights)
    # The infinite external pool has the configured population composition.
    # Empty city neighborhoods use the same neutral prior.
    if neighborhood_id is None:
        return prior
    neighborhood = city.neighborhoods[neighborhood_id]
    count = neighborhood.group_counts.get(tenant.demographic_group, 0)
    total = neighborhood.resident_count
    # A household does not count itself as a neighbor. Keep the reference
    # composition fixed during the randomized search pool, as with income.
    if city.coethnic_reference_locations.get(tenant.id) == neighborhood_id:
        count -= 1
        total -= 1
    return count / total if total > 0 else prior


def composition_score(share, target):
    """Peak at the target, with equal marginal slopes on either side."""
    if target == 1.0:
        return share  # Preserve archived linear scores exactly.
    return target - abs(share - target)


def neighborhood_coethnic_bonus(city, tenant, neighborhood_id, economy):
    share = neighborhood_coethnic_share(city, tenant, neighborhood_id, economy)
    return tenant.coethnic_preference * composition_score(share, economy.coethnic_target_share)


def coethnic_bonus(city, tenant, apartment_id, economy):
    neighborhood_id = city.apartments[apartment_id].neighborhood_id if apartment_id is not None else None
    return neighborhood_coethnic_bonus(city, tenant, neighborhood_id, economy)
