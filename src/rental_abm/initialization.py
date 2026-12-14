from pathlib import Path
import csv
import hashlib
import json
import math
from .decisions import CONSUMPTION_RULES
from .entities import (Tenant, Landlord, Apartment, Neighborhood, Lease, City,
                       BuyoutIncomeStream, PendingBuyout, PendingMove, RenovationNotice, RentalRecord, OutsideBenchmark, PostedRent, ExpiryOutcome)
from .maintenance import quality_factor
from .initial_rents import initial_unit_rents

INPUT_FILES = ("tenants.csv", "landlords.csv", "apartments.csv", "neighborhoods.csv")


def rows(path):
    with Path(path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def unique(items):
    result = {}
    for item in items:
        if not item.id or item.id in result:
            raise ValueError(f"Empty or duplicate ID: {item.id!r}")
        result[item.id] = item
    return result


def flag(value):
    if value.lower() in ("true", "1"):
        return True
    if value.lower() in ("false", "0"):
        return False
    raise ValueError(f"Expected true/false, got {value!r}")


def assign_stabilization(apartments, share, seed):
    """Assign an exact rounded share without consuming any simulation RNG streams."""
    if share == "input":
        return
    ranked_ids = sorted(apartments, key=lambda unit_id: (
        hashlib.sha256(f"initial-stabilization:{seed}:{unit_id}".encode()).digest(), unit_id))
    count = math.floor(share * len(ranked_ids) + 0.5)
    for index, unit_id in enumerate(ranked_ids):
        apartments[unit_id].stabilized = index < count


def apply_stabilization_to_opening_city(city, share, seed):
    """Apply a policy's designated stock to an already matched opening city."""
    assign_stabilization(city.apartments, share, seed)
    assign_stabilization(city.reserve_apartments, share, seed)
    for record in city.initial_market_rents:
        record.regulated = city.apartments[record.apartment_id].stabilized
    for event in city.initialization_events:
        if "regulated" in event and event.get("apartment_id") in city.apartments:
            event["regulated"] = city.apartments[event["apartment_id"]].stabilized


def assign_ownership(city, units_per_landlord, seed):
    """Create seeded portfolios, using the input landlords' opening cash where available."""
    ranked_units = sorted(city.apartments, key=lambda unit_id: (
        hashlib.sha256(f"initial-ownership:{seed}:{unit_id}".encode()).digest(), unit_id))
    owner_count = (len(ranked_units) + units_per_landlord - 1) // units_per_landlord
    owners = [city.landlords[key] for key in sorted(city.landlords)[:owner_count]]
    owner_serial = len(city.landlords)
    while len(owners) < owner_count:
        owner_serial += 1
        owner_id = f"L{owner_serial:05d}"
        if owner_id not in city.landlords:
            owners.append(Landlord(owner_id, 0.0))
    for index, owner in enumerate(owners):
        start = index * units_per_landlord
        owner.apartment_ids = ranked_units[start:start + units_per_landlord]
        for unit_id in owner.apartment_ids:
            city.apartments[unit_id].owner_id = owner.id
    city.landlords = {owner.id: owner for owner in owners}


def apply_rental_quality_floor(city, floor):
    """Apply the resolved rule to supplied stock without breaking an existing commitment."""
    reserved = city.reserved_ids()
    for unit in city.apartments.values():
        if unit.quality > 0 and unit.quality >= floor:
            continue
        if unit.id in city.leases or unit.id in reserved:
            raise ValueError(f"{unit.id} has a lease or reservation below the configured rental quality floor")
        if unit.renovation_end_month is not None and (
                unit.renovation_target is None or unit.renovation_target < floor or unit.renovation_target <= 0):
            raise ValueError(f"{unit.id} requires a full renovation to habitable condition")
    for unit in city.physical_units():
        unit.minimum_rental_quality = floor
        if (unit.requires_full_renovation and unit.id in city.apartments
                and unit.renovation_end_month is None and not unit.withdrawn):
            unit.withdrawn = True
            unit.earliest_reentry_month = 0  # A pre-existing defect has no vacancy cooldown.
            unit.asking_rent = 0.


def load_city(cfg, *, consumption=None):
    if cfg.run.initial_state_path:
        from .reserve import prepare_conversion_reserves
        city = load_initial_state(cfg.run.initial_state_path, rental_quality_floor=cfg.economy.rental_quality_floor)
        prepare_conversion_reserves(city, cfg)
        return city
    folder = Path(cfg.run.data_dir)
    neighborhoods = unique(Neighborhood(r["id"], float(r["reference_rent"]),
                                         json.loads(r["attributes"]),
                                         grid_x=int(r["grid_x"]) if r.get("grid_x") else None,
                                         grid_y=int(r["grid_y"]) if r.get("grid_y") else None,
                                         base_desirability=float(r["base_desirability"]) if r.get("base_desirability") else None)
                           for r in rows(folder / "neighborhoods.csv"))
    landlords = unique(Landlord(r["id"], float(r["cash"]), work_neighborhood_id=r.get("work_neighborhood_id") or None)
                       for r in rows(folder / "landlords.csv"))
    apartments = unique(Apartment(r["id"], r["owner_id"], r["neighborhood_id"],
                                  float(r["quality"]), float(r["operating_cost"]),
                                  flag(r["stabilized"]), float(r["last_rent"]),
                                  int(r["next_review_month"]),
                                  last_charged_rent=float(r["last_charged_rent"]) if r.get("last_charged_rent") else None,
                                  maintenance_base_cost=float(r["maintenance_base_cost"]) if r.get("maintenance_base_cost") else None,
                                  initial_renovation_eligible_month=int(r["initial_renovation_eligible_month"])
                                  if r.get("initial_renovation_eligible_month") else None,
                                  initial_wear_age_months=int(r["initial_wear_age_months"])
                                  if r.get("initial_wear_age_months") else None)
                        for r in rows(folder / "apartments.csv"))
    assign_stabilization(apartments, cfg.run.initial_stabilized_share, cfg.run.seed)
    tenants = unique(Tenant(r["id"], float(r["income"]),
                            float(r["alpha"]), json.loads(r["theta"]),
                            r["apartment_id"] or None, int(r["arrival_month"]),
                            demographic_group=r.get("demographic_group") or None,
                            head_age=float(r["head_age"]) if r.get("head_age") else None,
                            suburbs_affinity=float(r.get("suburbs_affinity") or 0),
                            work_neighborhood_id=r.get("work_neighborhood_id") or None)
                     for r in rows(folder / "tenants.csv"))
    if any(not math.isfinite(t.suburbs_affinity) for t in tenants.values()):
        raise ValueError("suburbs_affinity must be finite")
    city = City(tenants, landlords, apartments, neighborhoods)
    if not neighborhoods:
        raise ValueError("At least one neighborhood is required")
    for n in neighborhoods.values():
        if not math.isfinite(n.reference_rent) or n.reference_rent <= 0:
            raise ValueError(f"Invalid reference rent: {n.id}")
        if not isinstance(n.attributes, dict) or not all(math.isfinite(v) for v in n.attributes.values()):
            raise ValueError(f"Invalid attributes: {n.id}")
        if (n.grid_x is None) != (n.grid_y is None):
            raise ValueError(f"Grid coordinates must be supplied together: {n.id}")
        if n.base_desirability is not None and not math.isfinite(n.base_desirability):
            raise ValueError(f"Invalid base desirability: {n.id}")
    for owner in landlords.values():
        if not math.isfinite(owner.cash):
            raise ValueError(f"Invalid cash: {owner.id}")
    for a in apartments.values():
        if a.maintenance_base_cost is not None:
            if not math.isfinite(a.maintenance_base_cost) or a.maintenance_base_cost < 0:
                raise ValueError(f"Invalid maintenance base: {a.id}")
            if cfg.economy.maintenance_cost_model != "input_linear":
                a.operating_cost = a.maintenance_base_cost*quality_factor(a.quality,cfg.economy)
        if a.owner_id not in landlords or a.neighborhood_id not in neighborhoods:
            raise ValueError(f"Invalid owner or neighborhood: {a.id}")
        if not all(math.isfinite(x) for x in (a.quality, a.last_rent, a.operating_cost)):
            raise ValueError(f"Nonfinite apartment input: {a.id}")
        if a.quality < 0 or a.last_rent < 0 or a.operating_cost < 0 or a.next_review_month < 1:
            raise ValueError(f"Invalid apartment input: {a.id}")
        if a.last_charged_rent is not None and not 0 <= a.last_charged_rent < math.inf:
            raise ValueError(f"Invalid last charged rent: {a.id}")
        landlords[a.owner_id].apartment_ids.append(a.id)
        if cfg.run.initialization == "matching":
            a.available_from = 0
            a.original_awaiting_first_lease = a.last_charged_rent is None
    apply_rental_quality_floor(city, cfg.economy.rental_quality_floor)
    # Seed the price estimate after repricing upkeep. Only a signing creates a rent cap.
    if (cfg.run.initialization == "matching" and
            (cfg.run.initial_rent_mode == "condition_premium" or
             cfg.economy.maintenance_cost_model in ("condition", "banded") or cfg.economy.renovation_cost_rule == "fixed")):
        for unit_id, target in initial_unit_rents(apartments, cfg.run).items():
            if apartments[unit_id].awaiting_first_lease:
                apartments[unit_id].last_rent = target
    if cfg.run.units_per_landlord is not None:
        assign_ownership(city, cfg.run.units_per_landlord, cfg.run.seed)
    if consumption is None:
        consumption = CONSUMPTION_RULES[cfg.components.consumption](cfg)
    for t in tenants.values():
        if t.demographic_group not in (None, "A", "B", "C", "D"):
            raise ValueError(f"Invalid demographic group: {t.id}")
        if t.head_age is not None and (not math.isfinite(t.head_age) or t.head_age < 18):
            raise ValueError(f"Invalid household-head age: {t.id}")
        if not all(math.isfinite(x) for x in (t.income, t.alpha)):
            raise ValueError(f"Nonfinite tenant input: {t.id}")
        if not 0 < t.alpha < 1 or t.arrival_month < 0 or t.income < 0:
            raise ValueError(f"Invalid tenant input: {t.id}")
        if not isinstance(t.theta, dict) or not all(math.isfinite(v) for v in t.theta.values()):
            raise ValueError(f"Invalid preferences: {t.id}")
        if cfg.economy.outside_option_mode == "fixed" and consumption(t.income, cfg.economy.outside_rent) <= 0:
            raise ValueError(f"Outside option must be affordable from income: {t.id}")
        if cfg.run.initialization == "matching":
            t.apartment_id = None
            t.status = "prospect"  # arrival_month=0 participates in the initial round
        elif t.apartment_id:
            if t.arrival_month != 0 or t.apartment_id not in apartments or t.apartment_id in city.leases:
                raise ValueError(f"Invalid/duplicate initial occupancy: {t.id}")
            a = apartments[t.apartment_id]
            if a.requires_full_renovation:
                raise ValueError(f"Initial lease in {a.id} requires a full renovation first")
            if consumption(t.income_at(0), a.last_rent) <= 0:
                raise ValueError(f"Initial current-month consumption must be positive: {t.id}")
            t.status = "resident"
            city.leases[a.id] = Lease(t.id, a.id, a.last_rent, 0, a.next_review_month)
        else:
            t.status = "prospect" if t.arrival_month > 0 else "outside"
    for change in cfg.income_changes:
        if change.tenant_id != "*" and change.tenant_id not in tenants:
            raise ValueError(f"Unknown income-change tenant: {change.tenant_id}")
    city.assert_invariants()
    city.initialization_complete = cfg.run.initialization == "assigned"
    return city


def load_initial_state(path, *, rental_quality_floor=None):
    """Restore the actual month-zero state, including custom cities and streams."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if raw["month"] != 0:
        raise ValueError("Replay requires a month-zero initial state, not a checkpoint")
    from .reserve_appraisal import ReserveSchedule
    def restore_tenant(record):
        record = dict(record)
        record.pop("preference_base_income", None)
        record["buyout_income_streams"] = [BuyoutIncomeStream(**s)
                                          for s in record.get("buyout_income_streams", [])]
        return Tenant(**record)

    tenants = {key: restore_tenant(record) for key, record in raw["tenants"].items()}
    outside = raw.get("outside_benchmark")
    if outside is not None:
        outside.pop("income", None)
    city = City(
        tenants=tenants,
        landlords={k: Landlord(**v) for k, v in raw["landlords"].items()},
        apartments={k: Apartment(**{"minimum_rental_quality": 0., **v}) for k, v in raw["apartments"].items()},
        reserve_apartments={k: Apartment(**{"minimum_rental_quality": 0., **v}) for k, v in raw.get("reserve_apartments", {}).items()},
        reserve_appraisal=ReserveSchedule.from_snapshot(raw["reserve_appraisal"]) if raw.get("reserve_appraisal") else None,
        neighborhoods={k: Neighborhood(**v) for k, v in raw["neighborhoods"].items()},
        renovation_notices={k: RenovationNotice(**v) for k, v in raw.get("renovation_notices", {}).items()},
        leases={k: Lease(**v) for k, v in raw["leases"].items()},
        pending=[PendingBuyout(**v) for v in raw["pending"]],
        pending_moves=[PendingMove(**v) for v in raw.get("pending_moves", [])],
        rental_history=[RentalRecord(**v) for v in raw["rental_history"]],
        renewal_history=[RentalRecord(**v) for v in raw.get("renewal_history", [])],
        expiry_history=[ExpiryOutcome(**v) for v in raw.get("expiry_history", [])],
        initial_market_rents=[RentalRecord(**v) for v in raw.get("initial_market_rents",[])],
        opening_stock_basis=tuple(raw["opening_stock_basis"]) if raw.get("opening_stock_basis") else None,
        posted_rents={int(month): {aid: PostedRent(**record) for aid, record in records.items()}
                      for month, records in raw.get("posted_rents", {}).items()},
        initialization_complete=raw.get("initialization_complete", True),
        initialization_events=raw.get("initialization_events", []),
        outside_benchmark=OutsideBenchmark(**outside) if outside else None,
        immigration_templates=[restore_tenant(record) for record in raw.get("immigration_templates", [])],
        immigration_carry=raw.get("immigration_carry", 0.0),
        immigration_serial=raw.get("immigration_serial", 0),
        demography_initialized=raw.get("demography_initialized", False),
        displaced_sources=raw.get("displaced_sources", {}),
        archived_tenants=raw.get("archived_tenants", {}),
        current_mean_income=raw.get("current_mean_income"),
        initial_mean_income=raw.get("initial_mean_income"),
        quality_income_ratios=tuple(raw["quality_income_ratios"]) if raw.get("quality_income_ratios") else None,
        utility_income_reference=raw.get("utility_income_reference"),
        commute_initialized=raw.get("commute_initialized", False),
        core_neighborhood_id=raw.get("core_neighborhood_id"),
        commute_times=raw.get("commute_times", {}),
        suburbs_rent=raw.get("suburbs_rent"),
        suburbs_maintenance_cost=raw.get("suburbs_maintenance_cost"),
        suburbs_last_update_month=raw.get("suburbs_last_update_month", 0),
        last_maintenance_rent_review_month=raw.get("last_maintenance_rent_review_month"),
        suburbs_pricing_occupancy=raw.get("suburbs_pricing_occupancy"),
        suburbs_pricing_median=raw.get("suburbs_pricing_median"),
        suburbs_pricing_ratio=raw.get("suburbs_pricing_ratio"),
        suburbs_median_source=raw.get("suburbs_median_source"),
        suburbs_reference_count=raw.get("suburbs_reference_count", 0),
        suburbs_last_listing_month=raw.get("suburbs_last_listing_month"),
        income_price_index=raw.get("income_price_index", 1.0),
        coethnic_reference_locations=raw.get("coethnic_reference_locations", {}),
        month=0)
    if "posted_rents" not in raw:
        # Old snapshots can seed the new estimator from actual public opening quotes.
        for event in city.initialization_events:
            if event["event"] in ("listing_priced", "initial_competitive_discount", "initial_listing_discount"):
                unit = city.apartments[event["apartment_id"]]
                city.posted_rents.setdefault(0, {})[unit.id] = PostedRent(
                    0, unit.id, unit.neighborhood_id, event["asking_rent"], unit.quality, listing_start_month=0)
    if rental_quality_floor is not None:
        apply_rental_quality_floor(city, rental_quality_floor)
    city.assert_invariants()
    return city
