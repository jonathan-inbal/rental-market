"""Sample ex ante listing conditions and compare three quotes per unit."""
import argparse
import json
import pickle
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from time import monotonic
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from branches import FIRST, FOLLOW, INTERVAL, event_digest
from rental_abm.storage import write_json

ARMS = (0., .05, .10)
BANDS = ["low", "medium", "high"]


def select_listings(pool, seed):
    # Use only pre-search evidence. Give each distinct unit one random opening,
    # then draw ten units per tertile. Keep identical vacancy rates together.
    draws = pool.sample(frac=1, random_state=seed).drop_duplicates("unit").copy()
    draws["band"] = pd.qcut(draws.vacancy, 3, labels=BANDS)
    return (draws.groupby("band", observed=True).head(10)
            .sort_values(["month", "unit"]).reset_index(drop=True))


def one_listing(root, obs, hashes):
    start, uid = int(obs["month"]), obs["unit"]
    replay_at = FIRST + (start-FIRST)//INTERVAL*INTERVAL
    with (root/"restart_states"/f"{replay_at}.pkl").open("rb") as f:
        state = pickle.load(f)
    while state.city.month < start - 1:
        state.step()
        if event_digest(state.events) != hashes[state.city.month]:
            raise RuntimeError(f"Prefix mismatch at {state.city.month} before {uid}")
    base = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
    histories, summaries = [], []
    for cut in ARMS:
        sim = pickle.loads(base)
        sim.intervention = (start, uid, cut)
        history = []
        signed = []
        for k in range(FOLLOW):
            sim.step()
            if cut == 0 and event_digest(sim.events) != hashes[start+k]:
                raise RuntimeError(f"Control mismatch for {uid} in month {start+k}")
            unit = sim.city.apartments[uid]
            events = [e for e in sim.events if e.get("apartment_id") == uid]
            lease = sim.city.leases.get(uid)
            paid = sum(e["amount"] for e in events if e["event"] == "rent_paid")
            operating = sum(e["amount"] for e in events if e["event"] == "operating_cost_paid")
            capex = sum(e["cost"] for e in events if e["event"] == "renovation_started")
            for e in events:
                if e["event"] == "lease_started":
                    signed.append((k, e["rent"]))
            disc = sim.config.economy.monthly_discount_factor**(k+1)
            history.append(dict(unit=uid, opening_month=start, discount=cut, month=start+k,
                                occupied=lease is not None, tenant=lease.tenant_id if lease else None,
                                state=unit.state, rent_received=paid, operating_cost=operating, renovation=capex,
                                pv_rent=paid*disc, pv_operating=operating*disc, pv_capex=capex*disc))
        if not np.isclose(sim.applied, max(obs["floor"], obs["normal"]*(1-cut))):
            raise RuntimeError(f"Wrong treatment for {uid}")
        histories.extend(history)
        receipts = sum(row["pv_rent"] for row in history)
        net = receipts - sum(row["pv_operating"] for row in history)
        wait, rent = signed[0] if signed else (FOLLOW, None)
        summaries.append(dict(**obs, discount=cut, actual_quote=sim.applied,
                              actual_discount=1-sim.applied/obs["normal"], leased_first=wait==0,
                              leased_year=wait<FOLLOW, first_signed_rent=rent, restricted_wait=wait,
                              unoccupied_months=sum(not row["occupied"] for row in history),
                              rent_receipts_pv=receipts, operating_profit_pv=net,
                              net_cash_pv=net-sum(row["pv_capex"] for row in history)))
    return summaries, histories


def verify_controls(monthly, path):
    fields = ["month", "apartment_id", "occupied", "contract_rent", "maintenance_paid"]
    units = pd.read_csv(path/"apartments.csv", usecols=fields).rename(columns={"apartment_id": "unit"})
    costs = pd.read_csv(path/"renovation_starts.csv", usecols=["month", "apartment_id", "cost"])
    controls = monthly[monthly.discount == 0].merge(units, on=["unit", "month"], validate="one_to_one",
                                                   suffixes=("", "_baseline"))
    controls = controls.merge(costs.rename(columns={"apartment_id": "unit"}), how="left", on=["month", "unit"],
                              validate="one_to_one")
    if len(controls) != 30*FOLLOW:
        raise ValueError("Incomplete baseline follow-up")
    np.testing.assert_array_equal(controls.occupied, controls.occupied_baseline)
    np.testing.assert_allclose(controls.rent_received, controls.contract_rent.fillna(0))
    np.testing.assert_allclose(controls.operating_cost, controls.maintenance_paid)
    np.testing.assert_allclose(controls.renovation, controls.cost.fillna(0))


def summarize(root, runs):
    measures = ["leased_first", "leased_year", "restricted_wait", "unoccupied_months",
                "rent_receipts_pv", "operating_profit_pv", "net_cash_pv"]
    controls = runs[runs.discount == 0].set_index("unit")
    paired = runs.copy()
    for metric in measures:
        paired["delta_"+metric] = (runs[metric].astype(float)
                                   - runs.unit.map(controls[metric]).astype(float))
    unchanged = paired[paired.actual_discount.abs() < 1e-12]
    np.testing.assert_allclose(unchanged[["delta_"+m for m in measures]].to_numpy(), 0., atol=1e-7)
    if (paired.actual_discount > paired.discount + 1e-10).any():
        raise ValueError("Actual price cut exceeded its assigned discount")
    paired.to_csv(root/"listing_outcomes.csv", index=False)
    combined = pd.concat([paired, paired.assign(band="all")])
    summary = combined.groupby(["band", "discount"])[
        ["actual_discount", "first_signed_rent", *measures, *["delta_"+m for m in measures]]].mean()
    grouped = combined.groupby(["band", "discount"])
    summary["n"] = grouped.size()
    summary["median_net_cash_change"] = grouped.delta_net_cash_pv.median()
    summary["higher_net_cash"] = grouped.delta_net_cash_pv.agg(lambda x: (x > .01).sum())
    summary["lower_net_cash"] = grouped.delta_net_cash_pv.agg(lambda x: (x < -.01).sum())
    summary["earlier_first_signing"] = grouped.delta_restricted_wait.agg(lambda x: (x < 0).sum())
    summary["later_first_signing"] = grouped.delta_restricted_wait.agg(lambda x: (x > 0).sum())
    summary.to_csv(root/"results.csv")
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), layout="constrained")
    for cut, color in [(0.05, "#0072B2"), (0.10, "#C45100")]:
        s = summary.xs(cut, level="discount").loc[BANDS]
        x = np.arange(3) + (-.17 if cut == .05 else .17)
        for ax, metric in zip(axes, ["delta_restricted_wait", "delta_net_cash_pv"]):
            ax.bar(x, s[metric], width=.32, color=color, label=f"{cut:.0%} cut")
    for ax in axes:
        ax.set_xticks(range(3), ["Low", "Medium", "High"])
        ax.set_xlabel("Neighborhood vacancy at listing")
        ax.axhline(0, color="#444444", lw=.8)
    axes[0].set_ylabel("Change in months to lease (12-month limit)")
    axes[1].set_ylabel("Change in discounted 12-month net cash ($)")
    axes[0].legend(frameon=False)
    fig.savefig(root/"paired_effects.png", dpi=180)
    plt.close(fig)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    root = args.root.resolve()
    baseline = json.loads((root/"baseline.json").read_text())
    hashes = pd.read_csv(root/"baseline_event_hashes.csv").set_index("month").digest.to_dict()
    pool = pd.read_csv(root/"eligible_listings.csv", float_precision="round_trip")
    sample = select_listings(pool, baseline["seed"])
    if len(sample) != 30 or sample.unit.nunique() != 30:
        raise ValueError("Need ten distinct fresh listings per vacancy band")
    sample.to_csv(root/"selected_listings.csv", index=False)
    start = monotonic()
    summaries, histories = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        jobs = [executor.submit(one_listing, root, obs, hashes) for obs in sample.to_dict("records")]
        for number, job in enumerate(as_completed(jobs), 1):
            summ, hist = job.result()
            summaries.extend(summ)
            histories.extend(hist)
            print(f"Checked controls and completed discount arms for {number}/30 listings", flush=True)
    monthly = pd.DataFrame(histories).sort_values(["opening_month", "unit", "discount", "month"])
    verify_controls(monthly, root/baseline["path"])
    monthly.to_csv(root/"branch_monthly.csv", index=False)
    result = summarize(root, pd.DataFrame(summaries).sort_values(["month", "unit", "discount"]))
    write_json(root/"pilot.json", dict(**baseline, status="completed", full_event_control_months_verified=len(sample)*FOLLOW,
                                       branch_seconds=monotonic()-start, workers=args.workers,
                                       eligible_openings=len(pool), unique_eligible_units=pool.unit.nunique(),
                                       listing_window=[FIRST, max(hashes)-FOLLOW+1], follow_months=FOLLOW,
                                       population="Free market", immigration=.07, discounts=ARMS))
    print(result.loc["all"].round(3).to_string(), flush=True)


if __name__ == "__main__":
    main()
