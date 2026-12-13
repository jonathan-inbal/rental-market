"""Pricing targets for an original rental stock before it has market observations."""
from statistics import fmean
import csv
from pathlib import Path


INITIAL_RENT_MODES = ("condition_premium", "maintenance_multiple")


def opening_stock_basis(city, run):
    if city.opening_stock_basis is not None:
        return city.opening_stock_basis
    originals = [u for u in city.apartments.values() if not u.is_reserve]
    if city.month == 0:
        points = [(u.quality, u.operating_cost-u.maintenance_rent_surcharge)
                  for u in originals if not u.requires_full_renovation]
    else:
        # Older checkpoints did not store the frozen opening means. Recover
        # them from archived inputs, never from today's worn/renovated stock.
        wanted = {u.id for u in originals}
        with (Path(run.data_dir)/"apartments.csv").open(newline="") as source:
            rows = {r["id"]: r for r in csv.DictReader(source) if r["id"] in wanted}
        if rows.keys() != wanted:
            raise ValueError("Original apartment inputs or an opening stock basis are required to resume condition pricing")
        points = [(float(r["quality"]), float(r["operating_cost"])) for r in rows.values() if float(r["quality"]) >= 1]
    city.opening_stock_basis = (tuple(map(fmean, zip(*points))) if points else (5., 0.))
    return city.opening_stock_basis


def initial_rent_targets(stock, *, mode, multiplier, condition_premium):
    """Return month-zero targets, in input order, for (condition, fixed monthly upkeep) pairs."""
    if mode == "maintenance_multiple":
        return [multiplier * upkeep for _, upkeep in stock]
    if mode != "condition_premium":
        raise ValueError(f"Unknown initial_rent_mode: {mode!r}")
    stock = list(stock)
    if not stock:
        return []
    mean_condition = fmean(condition for condition, _ in stock)
    mean_target = multiplier * fmean(upkeep for _, upkeep in stock)
    # Centering preserves the citywide mean before an individual upkeep floor binds.
    return [max(upkeep, mean_target + condition_premium * (condition - mean_condition))
            for condition, upkeep in stock]


def initial_unit_rents(apartments, run):
    """Key the targets by original unit; dormant reserve rights supply no opening price signal."""
    if run.initial_rent_maintenance_multiplier is None:
        return {}
    originals = [unit for unit in apartments.values() if not unit.is_reserve and not unit.requires_full_renovation]
    targets = initial_rent_targets(
        ((unit.quality, unit.operating_cost - unit.maintenance_rent_surcharge) for unit in originals),
        mode=run.initial_rent_mode, multiplier=run.initial_rent_maintenance_multiplier,
        condition_premium=run.initial_rent_condition_premium)
    return {unit.id: target for unit, target in zip(originals, targets, strict=True)}
