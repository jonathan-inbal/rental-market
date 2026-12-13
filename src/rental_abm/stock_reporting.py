"""Apartment cohorts and project activity in saved reports."""
import json
from pathlib import Path

import pandas as pd


CONDITION_COHORTS = {
    "Original rental stock": "average_quality_original",
    "Occupied homes": "average_quality_occupied",
    "Admitted reserves, including units under construction": "average_quality_admitted_reserve",
}
QUALITY_COUNTS = {
    "average_quality": "apartment_count",
    "average_quality_stabilized": "admitted_apartment_count_stabilized",
    "average_quality_unregulated": "admitted_apartment_count_unregulated",
    "average_quality_original": "original_apartment_count",
    "average_quality_occupied": "occupied_count",
    "average_quality_admitted_reserve": "activated_reserve_count",
}


def is_regulated(scenario, unit):
    return scenario != "free_market" and unit.get("stabilized", False)


def _archived_quality(run_dir, months):
    """Recover means from unit-months. A month can span several CSV chunks."""
    path = run_dir / "apartments.csv"
    if not path.is_file():
        return pd.DataFrame(index=months)
    available = set(pd.read_csv(path, nrows=0))
    if not {"month", "quality"} <= available:
        return pd.DataFrame(index=months)
    fields = available & {"month", "quality", "state", "occupied", "regulated"}
    origin = next((key for key in ("reserve_stock", "reserve_value", "reserve_first_entry_month", "apartment_id")
                   if key in available), None)
    reserve_ids = None
    if origin:
        fields.add(origin)
    if "state" not in fields and "reserve_first_entry_month" in available:
        fields.add("reserve_first_entry_month")
    if (origin in ("apartment_id", "reserve_first_entry_month") and "apartment_id" in available
            and (run_dir / "initial_state.json").is_file()):
        fields.add("apartment_id")
        opening = json.loads((run_dir / "initial_state.json").read_text())
        reserve_ids = set(opening.get("reserve_apartments", {}))
        reserve_ids.update(key for key, u in opening["apartments"].items()
                           if u.get("reserve_stock") or u.get("reserve_value") is not None)

    sums, counts = [], []
    for chunk in pd.read_csv(path, usecols=list(fields), dtype={"apartment_id": str}, chunksize=100_000):
        units = chunk.loc[chunk.month.isin(months)]
        if units.empty:
            continue
        reserve = None
        if origin == "reserve_stock":
            reserve = units.reserve_stock
        elif origin == "reserve_value":
            reserve = units.reserve_value.notna()
        elif reserve_ids is not None:
            reserve = units.apartment_id.isin(reserve_ids)
        elif origin == "reserve_first_entry_month" and "state" in units:
            reserve = units.reserve_first_entry_month.notna() | units.state.eq("reserve")
        quality = units.quality
        if "state" in units:
            quality = quality.where(units.state.ne("reserve"))
        elif reserve is not None and "reserve_first_entry_month" in units:
            quality = quality.where(~reserve | units.reserve_first_entry_month.le(units.month))
        measures = {"average_quality": quality}
        if "regulated" in units:
            measures["average_quality_stabilized"] = quality.where(units.regulated)
            measures["average_quality_unregulated"] = quality.where(~units.regulated)
        if reserve is not None:
            measures["average_quality_original"] = quality.where(~reserve)
            measures["average_quality_admitted_reserve"] = quality.where(reserve)
        if "occupied" in units:
            measures["average_quality_occupied"] = quality.where(units.occupied)
        groups = pd.DataFrame(measures).groupby(units.month)
        sums.append(groups.sum())
        counts.append(groups.count())
    if not sums:
        return pd.DataFrame(index=months)
    totals = pd.concat(sums).groupby(level=0).sum()
    sizes = pd.concat(counts).groupby(level=0).sum()
    return (totals / sizes.where(sizes.gt(0))).join(sizes.rename(columns=QUALITY_COUNTS))


def quality_statistics(frame, run_dir):
    """Use monthly aggregates when available, backfilling absent columns from unit histories."""
    columns = [*QUALITY_COUNTS, *QUALITY_COUNTS.values()]
    available = frame.set_index("month").filter(items=columns)
    missing = [column for column in columns if column not in available]
    if missing:
        recovered = _archived_quality(run_dir, available.index)
        available = available.join(recovered.filter(items=missing))
    if not any(column in available for column in QUALITY_COUNTS):
        return None
    available = available.reindex(columns=columns).astype(dict.fromkeys(QUALITY_COUNTS, float)).sort_index()
    if "reserve_activations" in frame:
        available["reserve_activations"] = frame.set_index("month").reserve_activations
    else:
        # A first visible stock count can include admissions before the reporting window.
        stock = available.activated_reserve_count
        consecutive = available.index.to_series().diff().eq(1)
        available["reserve_activations"] = stock.diff().where(consecutive).mask(stock.eq(0), 0)
    return available.reset_index()


def occupied_rent_by_quality(run_dir, months):
    """One occupied apartment-month per observation, classified by its current physical condition."""
    path = Path(run_dir) / "apartments.csv"
    fields = ["month", "quality", "occupied", "contract_rent"]
    if not path.is_file() or not set(fields).issubset(pd.read_csv(path, nrows=0).columns):
        return None
    chunks = []
    for rows in pd.read_csv(path, usecols=fields, chunksize=100_000):
        leased = rows.loc[rows.month.isin(months) & rows.occupied.eq(True)].dropna(subset=["quality", "contract_rent"])
        if not leased.empty:
            band = ((leased.quality + .5) // 1).astype(int)
            chunks.append(leased.contract_rent.groupby(band).agg(["sum", "count"]))
    totals = (pd.concat(chunks).groupby(level=0).sum() if chunks
              else pd.DataFrame(columns=["sum", "count"], dtype=float))
    # Keep empty condition bands visible as gaps, including in runs with no leases.
    bands = pd.Index(range(1, 11)).union(totals.index).sort_values()
    totals = totals.reindex(bands, fill_value=0).rename_axis("quality_band")
    return pd.DataFrame({
        "mean_contract_rent": totals["sum"] / totals["count"].where(totals["count"].gt(0)),
        "occupied_unit_months": totals["count"].astype(int),
    }).reset_index()


def _snapshot_stock(run_dir, opening, types, months):
    """Fallback for archives without monthly counts or usable unit histories."""
    admissions = {key: 0 for key in opening["apartments"]}
    reserve = opening.get("reserve_apartments", {})
    if reserve:
        final = run_dir / "final_state.json"
        events = run_dir / "events.jsonl"
        if final.is_file():
            admitted = json.loads(final.read_text())["apartments"]
            admissions.update({key: admitted[key].get("reserve_first_entry_month") for key in reserve.keys() & admitted.keys()})
            if None in admissions.values():
                return pd.DataFrame(index=months)
        elif events.is_file():
            with events.open() as handle:
                for line in handle:
                    if '"reserve_activated"' in line:
                        event = json.loads(line)
                        if event["event"] == "reserve_activated":
                            admissions.setdefault(event["apartment_id"], event["month"])
        else:
            return pd.DataFrame(index=months)
    arrivals = pd.Series(admissions, dtype=int)
    table = {}
    for kind in ("stabilized", "unregulated"):
        additions = arrivals[types.reindex(arrivals.index).eq(kind)].value_counts()
        table[f"admitted_apartment_count_{kind}"] = additions.reindex(
            months.union(additions.index), fill_value=0).sort_index().cumsum().reindex(months)
    return pd.DataFrame(table, index=months)


def renovation_activity(frame, run_dir):
    """Count actual starts, including a reserve's first project on admission."""
    run_dir = Path(run_dir)
    initial = run_dir / "initial_state.json"
    ledger = run_dir / "renovation_starts.csv"
    events = run_dir / "events.jsonl"
    if frame.empty or not initial.is_file() or not (ledger.is_file() or events.is_file()):
        return None
    opening = json.loads(initial.read_text())
    physical = {**opening["apartments"], **opening.get("reserve_apartments", {})}
    scenario = frame.scenario.iat[0]
    types = pd.Series({key: "stabilized" if is_regulated(scenario, unit) else "unregulated"
                       for key, unit in physical.items()}, dtype=str)
    fields = ["month", "apartment_id", "cost"]
    if ledger.is_file():
        starts = pd.read_csv(ledger, usecols=fields, dtype={"apartment_id": str})
    else:
        with events.open() as handle:
            records = (json.loads(line) for line in handle if '"renovation_started"' in line)
            starts = pd.DataFrame.from_records((r for r in records if r["event"] == "renovation_started"), columns=fields)
    months = pd.Index(frame.month.unique(), name="month").sort_values()
    starts = starts.loc[starts.month.isin(months)].copy()
    starts["unit_type"] = starts.apartment_id.map(types)
    if starts.unit_type.isna().any():
        unknown = starts.loc[starts.unit_type.isna(), "apartment_id"].unique()
        raise ValueError(f"Renovation starts reference units missing from the physical inventory: {unknown.tolist()}")

    columns = ["admitted_apartment_count_stabilized", "admitted_apartment_count_unregulated"]
    stock = frame.set_index("month").reindex(index=months, columns=columns)
    if stock.isna().any().any():
        stock = stock.combine_first(_snapshot_stock(run_dir, opening, types, months))
    if stock.isna().any().any():
        stock = stock.combine_first(_archived_quality(run_dir, months).filter(items=columns))
    tables = []
    for kind, column in zip(("stabilized", "unregulated"), columns):
        units = stock[column]
        grouped = starts.loc[starts.unit_type.eq(kind)].groupby("month").cost
        counts = grouped.size().reindex(months, fill_value=0)
        if not (units.gt(0).any() or counts.any()):
            continue
        if (counts.gt(0) & units.eq(0)).any():
            raise ValueError(f"Renovation starts on zero admitted {kind} stock in {run_dir}")
        monthly_rate = 100 * counts / units.where(units.gt(0))
        # A known empty cohort contributes no exposure or starts to the running total.
        cumulative_rate = monthly_rate.mask(units.eq(0), 0.).cumsum(skipna=False).where(units.gt(0))
        tables.append(pd.DataFrame(dict(month=months, unit_type=kind, units=units, starts=counts,
                                        cumulative_starts=counts.cumsum(), starts_per_100_units=cumulative_rate,
                                        monthly_starts_per_100_units=monthly_rate,
                                        spending=grouped.sum().reindex(months, fill_value=0))))
    return pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=[
        "month", "unit_type", "units", "starts", "cumulative_starts", "starts_per_100_units",
        "monthly_starts_per_100_units", "spending"])
