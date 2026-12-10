"""Listing discovery, notice-month recall and the early reservation decision."""
import math


def uniform_search(apartments, limit, rng, *, context=None):
    apartments = sorted(apartments, key=lambda a: a.id)
    if limit == "all" or limit >= len(apartments):
        return apartments
    indices = rng.choice(len(apartments), size=limit, replace=False)
    return sorted((apartments[int(i)] for i in indices), key=lambda a: a.id)


def recalled_listings(available, fresh, memory, month):
    """Return additional still-live postings from the previous search round."""
    fresh_ids = {unit.id for unit in fresh}
    # Turnover, re-entry and construction reset availability. Opening vacancies
    # sometimes receive their first listing clock after month-zero notice.
    return [unit for unit in available if unit.id in memory and unit.id not in fresh_ids
            and unit.available_from < month
            and (memory[unit.id] is None or memory[unit.id] == unit.listing_start_month)]


def reserve_at_notice(unit_id, rent, favorite_value, runner_up, margin, tolerance, value):
    """Return the reservation decision and, when tested, its stressed utility."""
    if unit_id is None or favorite_value <= runner_up + tolerance:
        return False, None
    if runner_up == -math.inf:
        return True, None
    stressed = value(unit_id, rent + margin)
    return stressed > runner_up + tolerance, stressed
