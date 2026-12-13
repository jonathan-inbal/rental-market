"""Score public quotes forward against searches, first payments and unit operating ledgers."""
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd


def score_city(folder, paths):
    portions, forecasts = [], []
    for rule, relative in paths.items():
        path = folder/relative
        states = pd.read_csv(path/"apartments.csv", usecols=["month", "apartment_id", "quality", "occupied",
            "contract_rent", "reserved", "state", "available_from", "maintenance_paid", "withdrawn_cost_paid"])
        last = states.month.max()
        index = states.set_index(["month","apartment_id"])
        cfg = json.loads((path/"config_resolved.json").read_text())
        discount = (1+cfg["economy"]["annual_discount_rate"])**(-np.arange(1,37)/12)
        openings, starts = [], defaultdict(list)
        with (path/"events.jsonl").open() as stream:
            for line in stream:
                event = json.loads(line)
                kind, month = event["event"], event["month"]
                if kind == "lease_started" and event.get("listing_spell_start") is not None:
                    starts[event["apartment_id"], event["listing_spell_start"]].append(month)
                if kind == "listing_priced" and month > 120:
                    openings.append(event)
        rows = []
        for event in openings:
            uid, month = event["apartment_id"], event["month"]
            unit = index.loc[month,uid]
            match = unit.occupied or unit.reserved
            if not match and (unit.state != "on_market" or unit.available_from > month):
                continue
            p = event["belief_lease_probability"]
            fresh = "opening_net_income_pv" in event
            row = dict(rule=rule, month=month, apartment=uid, condition=unit.quality,
                fresh=fresh, forecast=p, matched=int(match), brier=(p-int(match))**2,
                reference=event.get("condition_deal_source"),
                empirical_support=event.get("condition_max_effective_rounds"),
                cap_bound=np.isclose(event["asking_rent"], event["legal_ceiling"]) if event["legal_ceiling"] is not None else False)
            if fresh and month+11 <= last:
                start = month-event["listing_age"]
                payments = starts.get((uid, start), ())
                row["predicted_unpaid_12"] = event["expected_unpaid_to_first_rent_capped_12"]
                row["actual_unpaid_12"] = min((m-month for m in payments if month <= m < month+12), default=12)
            if fresh and month+35 <= last:
                ledger = index.xs(uid, level="apartment_id").loc[month:month+35]
                if len(ledger) != 36:
                    raise ValueError("Incomplete admitted-unit ledger")
                actual = ledger.contract_rent.fillna(0.)-ledger.maintenance_paid.fillna(0.)-ledger.withdrawn_cost_paid.fillna(0.)
                row["predicted_npv"] = event["opening_net_income_pv"]
                row["actual_npv"] = float(actual@discount)
                row["npv_error"] = row["predicted_npv"]-row["actual_npv"]
            rows.append(row)
        data = pd.DataFrame(rows)
        for col in ("actual_unpaid_12", "predicted_unpaid_12", "npv_error"):
            if col not in data:
                data[col] = np.nan
        forecasts.append(data)
        for label, part in (("all exposed rounds",data), ("fresh openings",data[data.fresh]),
                            ("condition 1-3",data[data.condition < 3.5]),
                            ("condition 4-6",data[data.condition.between(3.5,6.5,inclusive="left")]),
                            ("condition 7-10",data[data.condition >= 6.5]),
                            ("sparse under one effective round",data[data.empirical_support.lt(1)]),
                            ("legal cap binding",data[data.cap_bound])):
            portions.append(dict(rule=rule, sample=label, trials=len(part), predicted_match=part.forecast.mean(),
                observed_match=part.matched.mean(), brier=part.brier.mean(), complete_wait_windows=part.actual_unpaid_12.count(),
                predicted_unpaid_12=part.predicted_unpaid_12.mean(), actual_unpaid_12=part.actual_unpaid_12.mean(),
                spells_unpaid_12=part.actual_unpaid_12.eq(12).sum(), complete_npv_windows=part.npv_error.count(),
                mean_npv_error=part.npv_error.mean(), mean_absolute_npv_error=part.npv_error.abs().mean()))
    for part in forecasts:
        part["reference"] = part.reference.astype("string")
        part["empirical_support"] = pd.to_numeric(part.empirical_support)
    pd.concat(forecasts, ignore_index=True).to_csv(folder/"forward_predictions.csv.gz",index=False)
    pd.DataFrame(portions).to_csv(folder/"forecast_scores.csv",index=False)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    score_city(args.folder, json.loads((args.folder/"design.json").read_text())["runs"])
