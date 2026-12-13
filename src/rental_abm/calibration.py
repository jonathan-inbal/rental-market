"""Observable moments alongside 2023 NYC Housing and Vacancy Survey benchmarks."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from .report_window import burn_in_for_run
from .forecast_diagnostics import profit_offer, save_profit_scores

NYCHVS = "https://www.nyc.gov/assets/hpd/downloads/pdfs/about/2023%20NYCHVS%20Selected%20Initial%20Findings.pdf"
TARGETS = {"available_rental_vacancy": .0141, "median_monthly_rent": 1641.,
           "median_annual_household_income": 70000., "median_rent_burden": .295,
           "median_burden_income_under_70000": .54, "recent_mover_share": 325400 / 2324000}


def event_lines(path):
    with path.open() as events:
        yield from events


def listed_vacancy_rate(path, occupied):
    """Share of occupied or publicly offered units that have an available asking rent."""
    listed = pd.Series(0, index=occupied.index)
    for chunk in pd.read_csv(path / "apartments.csv", usecols=["month", "asking_rent"], chunksize=100000):
        counts = chunk.dropna(subset=["asking_rent"]).groupby("month").size()
        listed += counts.reindex(occupied.index, fill_value=0)
    return (listed / (occupied + listed).replace(0, np.nan)).rename("available_rental_vacancy")


def save_calibration(path):
    path = Path(path)
    burn_in = burn_in_for_run(path)
    tenants = pd.read_csv(path/"tenants.csv", usecols=["tenant_id", "month", "status", "income",
                          "rent", "apartment_id", "age_band", "tenure_months"])
    residents = tenants[tenants.status.eq("resident")].copy()
    residents["burden"] = residents.rent / residents.income
    months = pd.read_csv(path/"monthly.csv").set_index("month")
    group = residents[residents.month.gt(0)].groupby("month")
    frame = pd.DataFrame(index=months.index)
    frame["available_rental_vacancy"] = (months.listed_available_vacancy_rate if "listed_available_vacancy_rate" in months
                                         else listed_vacancy_rate(path, months.occupied_count))
    frame["median_monthly_rent"] = group.rent.median()
    frame["median_annual_household_income"] = 12 * group.income.median()
    frame["median_rent_burden"] = group.burden.median()
    frame["median_burden_income_under_70000"] = residents[residents.income*12 < 70000].groupby("month").burden.median()
    movers = residents.assign(recent=residents.tenure_months.lt(12)).groupby("month").recent.mean()
    frame["recent_mover_share"] = movers.where(movers.index >= 12)
    for key, target in TARGETS.items():
        frame[key + "_nyc_2023"] = target
        frame[key + "_gap"] = frame[key] - target
    frame.loc[frame.index > burn_in].to_csv(path/"nyc_calibration.csv")
    prior = residents[["tenant_id", "month", "apartment_id", "age_band", "tenure_months"]].copy()
    prior["month"] += 1
    prior = prior[prior.month <= months.index.max()]
    transitions = prior.merge(tenants[["tenant_id","month","apartment_id","status"]],
                              on=["tenant_id","month"], suffixes=("_prior",""), validate="one_to_one")
    transitions = transitions.loc[transitions.month.gt(burn_in)].copy()
    transitions["tenure_band"] = pd.cut(transitions.tenure_months, [-1,11,59,np.inf], labels=["<1y","1–4y","5y+"])
    transitions["moved"] = transitions.apartment_id.ne(transitions.apartment_id_prior) & transitions.status.ne("demographic_exit")
    leases = pd.read_csv(path/"new_leases.csv")
    leases.loc[leases.month.gt(burn_in)].groupby(["month","regulated"]).agg(leases=("rent","size"),mean_rent=("rent","mean"),
        median_listing_wait=("listing_wait","median")).to_csv(path/"signed_rents_and_vacancy_duration.csv")
    renewal_keys = set()
    renewed_units = set()
    projects = {}
    completed = []
    config_path = path/"config_resolved.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    shared = config.get("pricing",{}).get("opening_rent_rule") == "shared_profit"
    offers = []
    for line in event_lines(path/"events.jsonl"):
        if shared and ('"opening_net_income_pv"' in line or '"expected_profit_pv"' in line
                       or '"renewal_if_accepted_profit_pv"' in line):
            event = json.loads(line)
            if event.get("effective_month", event["month"]) > 0:
                offers.append(profit_offer(event))
            continue
        if not any(mark in line for mark in ('"rent_review"', '"renovation_valued"', '"lease_started"',
                                             '"move_scheduled"', '"buyout_scheduled"')):
            continue
        event = json.loads(line)
        key = event.get("apartment_id")
        if event["event"] in ("move_scheduled", "buyout_scheduled"):
            row = projects.get(event.get("destination_id"))
            if row is not None and event["month"] >= row["completion_month"] and pd.isna(row["actual_agreement_wait"]):
                row["actual_agreement_wait"] = event["month"]-row["completion_month"]
                row["achieved_rent"] = event["destination_rent"]
                row["relet_status"] = "agreed_awaiting_first_occupancy"
            continue
        if event["event"] == "rent_review" and event.get("tenant_id"):
            renewal_keys.add((event["tenant_id"],event["month"]))
            if event.get("occupied"):
                renewed_units.add((event["month"],key))
        elif event["event"] == "renovation_valued":
            if key in projects:
                projects[key]["relet_status"] = "superseded"
                completed.append(projects.pop(key))
            start = event.get("start_month", event["month"])
            projects[key] = dict(apartment_id=key, start_month=start, completion_month=start+event["duration"],
                                 expected_rent=event["expected_rent"], expected_agreement_wait=event.get("expected_relet_months"),
                                 expected_move_in_wait=event.get("expected_move_in_months"),
                                 relet_forecast_rounds=event.get("relet_forecast_rounds"),
                                 relet_status="unobserved",
                                 achieved_rent=np.nan, actual_agreement_wait=np.nan, actual_move_in_wait=np.nan)
        elif event["event"] == "lease_started" and key in projects:
            if event["month"] < projects[key]["completion_month"]:
                continue
            row = projects.pop(key)
            agreement = event.get("agreement_month")
            row["actual_move_in_wait"] = event["month"]-row["completion_month"]
            if pd.isna(row["actual_agreement_wait"]) and agreement is not None:
                row["actual_agreement_wait"] = agreement - row["completion_month"]
            if pd.isna(row["achieved_rent"]):
                row["achieved_rent"] = event["rent"]
            row["relet_status"] = "agreement_date_unknown" if pd.isna(row["actual_agreement_wait"]) else "observed"
            completed.append(row)
    transitions["renewed"] = [key in renewal_keys for key in zip(transitions.tenant_id, transitions.month)]
    transitions.groupby(["age_band","tenure_band"],observed=True).agg(
        household_months=("moved","size"), moves=("moved","sum"), renewals=("renewed","sum"),
        monthly_move_rate=("moved","mean"), monthly_renewal_rate=("renewed","mean")).to_csv(path/"mobility_by_age_tenure.csv")
    forecasts = pd.DataFrame([*completed, *projects.values()], columns=["apartment_id", "start_month",
                            "completion_month", "expected_rent", "expected_agreement_wait", "expected_move_in_wait",
                            "achieved_rent", "actual_agreement_wait", "actual_move_in_wait", "relet_status", "relet_forecast_rounds"])
    forecasts = forecasts.loc[forecasts.start_month.gt(burn_in)].copy()
    horizon = pd.to_numeric(forecasts.relet_forecast_rounds)
    late = forecasts.actual_agreement_wait.ge(horizon)
    forecasts.loc[late, "relet_status"] = "agreed_after_forecast_window"
    unobserved = forecasts.relet_status.eq("unobserved")
    forecasts.loc[unobserved & (months.index.max()-forecasts.completion_month+1 < horizon), "relet_status"] = "right_censored"
    forecasts.loc[unobserved & (months.index.max()-forecasts.completion_month+1 >= horizon), "relet_status"] = "unlet_through_forecast_window"
    measured = forecasts.actual_agreement_wait.notna() & ~late
    forecasts["rent_error"] = (forecasts.achieved_rent - forecasts.expected_rent).where(measured)
    for clock in ("agreement", "move_in"):
        forecasts[f"{clock}_wait_error"] = (forecasts[f"actual_{clock}_wait"] - forecasts[f"expected_{clock}_wait"]).where(measured)
    # Historical readers use these aliases for the match forecast. Both sides use the agreement clock.
    forecasts["expected_wait"] = forecasts.expected_agreement_wait
    forecasts["actual_wait"] = forecasts.actual_agreement_wait
    forecasts["wait_error"] = forecasts.agreement_wait_error
    forecasts["unobserved_relet"] = forecasts.actual_move_in_wait.isna()
    forecasts.to_csv(path/"renovation_forecast_errors.csv", index=False)
    forecasts.relet_status.value_counts().rename_axis("relet_status").rename("projects").to_csv(path/"renovation_forecast_counts.csv")


    if shared:
        save_profit_scores(path,offers,config["pricing"]["opening_horizon_months"],
                          config["economy"]["annual_discount_rate"],months.index.max(),renewed_units=renewed_units)
