"""Monthly report inputs grouped in the same order as the state and event logs."""

from collections import defaultdict
import json
from pathlib import Path
from .report_window import burn_in_for_run, report_window, reported_months


def property_report_inputs(city, events):
    units_by_neighborhood = defaultdict(list)
    rents_by_owner = defaultdict(list)
    renovation_costs_by_owner = defaultdict(list)
    buyouts_by_owner = defaultdict(list)
    turnover_costs_by_owner = defaultdict(list)
    escrow_by_owner = defaultdict(list)
    for unit in city.apartments.values():
        units_by_neighborhood[unit.neighborhood_id].append(unit)
    for unit_id, lease in city.leases.items():
        rents_by_owner[city.apartments[unit_id].owner_id].append(lease.rent)
    for event in events:
        if event["event"] == "renovation_started":
            renovation_costs_by_owner[event["landlord_id"]].append(event["cost"])
        elif event["event"] == "buyout_completed":
            buyouts_by_owner[event["landlord_id"]].append(event["payment"])
            turnover_costs_by_owner[event["landlord_id"]].append(event["turnover_cost"])
    for aid, notice in city.renovation_notices.items():
        escrow_by_owner[city.apartments[aid].owner_id].append(notice.cost)
    for deal in city.pending:
        escrow_by_owner[city.apartments[deal.source_id].owner_id].append(deal.escrow)
    return (units_by_neighborhood, rents_by_owner, renovation_costs_by_owner,
            buyouts_by_owner, turnover_costs_by_owner, escrow_by_owner)


def comparison_row(path, elapsed):
    import pandas as pd
    from .welfare import period_welfare_totals

    path = Path(path)
    cfg = json.loads((path / "config_resolved.json").read_text())["run"]
    frame = reported_months(path)
    window = report_window(burn_in_for_run(path), cfg["months"])
    initial = json.loads((path / "initial_state.json").read_text())
    diagnostics = json.loads((path / "initialization_diagnostics.json").read_text())
    expected = range(window["report_burn_in_months"] + 1, cfg["months"] + 1)
    if frame.month.tolist() != list(expected):
        raise ValueError(f"Incomplete reporting history in {path}")
    welfare = {}
    if (path / "monthly_surplus.csv").exists():
        ledger = pd.read_csv(path / "monthly_surplus.csv", float_precision="round_trip").set_index("month")
        if not frame.month.isin(ledger.index).all() or not ledger.index.is_unique:
            raise ValueError(f"Incomplete welfare history in {path}")
        welfare = period_welfare_totals(ledger.loc[frame.month])
    metadata = dict(scenario=cfg["scenario"], seed=cfg["seed"], months=cfg["months"], **window,
                initial_residents=len(initial["leases"]),
                initial_eligible_units=diagnostics["initial_eligible_unit_count"],
                initial_regulated_units=diagnostics["initial_regulated_unit_count"],
                initial_regulated_share=(diagnostics["initial_regulated_unit_count"] / len(initial["apartments"])
                                         if initial["apartments"] else None), **welfare,
                elapsed_seconds=elapsed, run_directory=path.name)
    # An empty period has no endpoint and no observed flows.
    final = frame.iloc[-1] if len(frame) else pd.Series(index=frame.columns, dtype=float)
    def count(field):
        return int(frame[field].sum()) if len(frame) and field in frame else None
    def final_count(field):
        return int(final[field]) if pd.notna(final.get(field)) else None
    incomes = frame.get("mean_base_income", pd.Series(index=frame.index, dtype=float))
    vacancy_rates = {f"mean_{field}": frame[field].mean() for field in
                     ("physical_active_vacancy_rate", "physical_active_vacancy_rate_stabilized", "physical_active_vacancy_rate_unregulated",
                      "listed_available_vacancy_rate", "market_vacancy_rate", "market_vacancy_rate_stabilized", "market_vacancy_rate_unregulated")
                     if field in frame}
    return dict(**metadata, **vacancy_rates,
                report_start_resident_base_income=incomes.iloc[0] if len(frame) else None,
                final_resident_base_income=incomes.iloc[-1] if len(frame) else None,
                resident_base_income_change=incomes.iloc[-1] - incomes.iloc[0] if len(frame) else None,
                final_residents=final_count("resident_count"), final_rental_stock=final_count("apartment_count"),
                final_physical_stock=final_count("physical_apartment_count" if "physical_apartment_count" in frame else "apartment_count"),
                reserve_activations=count("reserve_activations"),
                final_occupancy=final.occupied_count/final.apartment_count if final.apartment_count > 0 else None,
                final_on_market_occupancy=final.occupied_count/final.active_apartment_count if final.active_apartment_count > 0 else None,
                final_mean_occupied_rent=final.avg_rent_overall, final_mean_stabilized_rent=final.avg_rent_stabilized,
                final_mean_unregulated_rent=final.avg_rent_unregulated, final_new_lease_rent=final.market_rent,
                final_suburbs_rent=final.suburbs_rent, final_withdrawn=final_count("withdrawn_count"),
                final_renovating=final_count("renovating_count"), final_mean_quality=final.average_quality,
                new_leases=count("new_lease_count"), months_without_new_leases=int(frame.new_lease_count.eq(0).sum()) if len(frame) else None,
                buyouts=count("buyouts_completed"), renovations=count("renovations_started"),
                renovation_displacements=count("renovation_displacements"),
                immigrant_entries=count("immigrant_entries"), exits=count("exits"))
