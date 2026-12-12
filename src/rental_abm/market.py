"""Immutable-in-use estimate snapshot; transaction execution is elsewhere."""
from statistics import median
from itertools import chain


def market_snapshot(city, pricing):
    samples = {nid: [] for nid in city.neighborhoods}
    last = city.month
    first = last - pricing.lookback_months
    for record in chain(city.initial_market_rents, city.rental_history):
        if first <= record.month <= last:
            # A zero-rent lease is logged but cannot seed a positive log-price estimate.
            if record.rent > 0:
                samples[record.neighborhood_id].append(record.rent / record.quality)
    return {nid: median(values) if len(values) >= pricing.minimum_observations
            else city.neighborhoods[nid].reference_rent for nid, values in samples.items()}


def apartment_market_rent(apartment, snapshot):
    return apartment.quality * snapshot[apartment.neighborhood_id]


def withdrawal_market_support(city, apartment, policy, pricing, transaction_estimate):
    """Require weak transaction and current competitive-contract evidence.

    Capped rents must not be interpreted as evidence that an unregulated unit
    cannot recover its costs. Current unregulated leases provide an independent
    neighborhood check when the recent transaction estimate is below cost.
    """
    if not pricing.withdrawal_use_current_unregulated_leases or policy.regulated(apartment):
        return transaction_estimate
    if transaction_estimate>apartment.operating_cost:
        return transaction_estimate
    samples=[]
    for aid,lease in city.leases.items():
        other=city.apartments[aid]
        if other.neighborhood_id==apartment.neighborhood_id and not policy.regulated(other) and lease.rent>0:
            samples.append(lease.rent/other.quality)
    if len(samples)<pricing.minimum_observations:
        return transaction_estimate
    return max(transaction_estimate,median(samples)*apartment.quality)
