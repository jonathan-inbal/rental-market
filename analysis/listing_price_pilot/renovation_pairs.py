"""Paired continuations for floor-priced units. Intervene on the focal decision once."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
import json
from os.path import relpath
from pathlib import Path
import pickle
from time import perf_counter
from unittest.mock import patch

import pandas as pd

from branches import append_csv
from investment_review import current_investment_configs, floor_cases, restore_listing_outcomes, review_investments
from rental_abm.config import load_saved_config
from rental_abm.investment import monthly_outside_use
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.renovations import possible_projects, project_constraint, renovation_eligible_month


@contextmanager
def origin_action(sim, uid, arm):
    """Commit the first month's focal choice before discretionary portfolio spending."""
    start_all, normal_projects = sim._start_renovations, sim.appraisal.projects

    def other_projects(unit, **kwargs):
        return [] if unit.id == uid else normal_projects(unit, **kwargs)

    def first_round(**kwargs):
        city, e = sim.city, sim.config.economy
        unit = city.apartments[uid]
        if not unit.on_market or uid in city.leases or uid in city.committed_unit_ids():
            raise ValueError(f"Focal unit cannot choose between listing and renovation: {uid}")
        project = next(p for p in possible_projects(unit,e) if p.gain == 1 and p.full_target is None)
        reason = project_constraint(project,city.month,renovation_eligible_month(unit,e.renovation_cooldown_months),
                                    city.landlords[unit.owner_id].cash)
        if reason or sim.transactions.in_withdrawal_cooldown(unit):
            raise ValueError(f"Focal renovation is unavailable at the intervention: {uid}, {reason}")
        if arm == "renovate_now":
            sim.transactions.start_renovation(uid,project.gain,project.cost,project.duration,
                                              e.renovation_cooldown_months,fixed_project=True)
        with patch.object(sim.appraisal, "projects", other_projects):
            start_all(**kwargs)

    with patch.object(sim, "_start_renovations", first_round):
        yield


@lru_cache(maxsize=2)
def origin_inputs(root, seed):
    folder = root / str(seed)
    cfg = current_investment_configs(load_saved_config(folder))["current"]
    ledger = pd.read_csv(folder/"listing_rounds.csv", float_precision="round_trip")
    history = pd.read_csv(root/"baseline_opening_forecasts.csv", float_precision="round_trip")
    floors = history.loc[history.seed.eq(seed)].set_index(["month","unit"]).floor.to_dict()
    return cfg, ledger, floors


def settlement(sim, uid, offset, outside_rate):
    city, e = sim.city, sim.config.economy
    u = city.apartments[uid]
    events = [r for r in sim.events if r.get("apartment_id") == uid]
    receipts = sum(r["amount"] for r in events if r["event"] == "rent_paid")
    upkeep = sum(r["amount"] for r in events if r["event"] == "operating_cost_paid" and r.get("cost_type") != "withdrawn")
    carrying = sum(r["amount"] for r in events if r["event"] == "operating_cost_paid" and r.get("cost_type") == "withdrawn")
    bill = sum(r["cost"] for r in events if r["event"] == "renovation_started")
    ask = next((r["asking_rent"] for r in events if r["event"] == "listing_priced"), None)
    v = e.monthly_discount_factor
    # A project invoice is due at the start of its month. Rent and upkeep settle at month end.
    cash = v**(offset+1)*(receipts-upkeep-carrying)-v**offset*bill
    outside = 0.
    if u.withdrawn:
        projected = outside_rate*(1+e.monthly_inflation_rate)**offset
        if getattr(getattr(sim.config,"pricing",None),"uses_tenancy_calendar",False):
            projected = monthly_outside_use(u,e,city.month)
        outside = v**(offset+1)*projected
    return dict(offset=offset, month=city.month, state=u.state, quality=u.quality, ask=ask,
                occupied=int(uid in city.leases), rentable_vacant=int(u.on_market and uid not in city.leases),
                withdrawn=int(u.withdrawn), construction=int(u.renovation_end_month is not None),
                rent=receipts, upkeep=upkeep, withdrawn_cost=carrying, renovation_cost=bill, cash_pv=cash, outside_use_pv=outside)


def follow_investment(root, out, seed, month, uid, arm, horizon):
    cfg, ledger, floors = origin_inputs(root, seed)
    with (root/str(seed)/f"before_{month}.pkl").open("rb") as stream:
        sim = pickle.load(stream)
    if sim.city.month != month-1:
        raise ValueError("Checkpoint is not at the requested decision boundary")
    restore_listing_outcomes(sim.city,ledger,month,floors,max(cfg.pricing.listing_history_months,
                                                              cfg.pricing.own_listing_memory_months))
    sim.config = cfg
    sim.appraisal = LandlordAppraisal(cfg, sim.city, sim.policy)
    sim.focal = None
    unit = sim.city.apartments[uid]
    outside = monthly_outside_use(unit,cfg.economy,month)
    path = out/f"{seed}_{month}_{uid}_{arm}.csv"
    start = perf_counter()
    for offset in range(horizon):
        if offset == 0:
            with origin_action(sim,uid,arm):
                sim.step()
        else:
            sim.step()
        row = settlement(sim,uid,offset,outside)
        if offset == 0 and bool(row["renovation_cost"]) != (arm == "renovate_now"):
            raise ValueError(f"Could not execute assigned action for {uid}")
        append_csv(path,[row])
    return dict(seed=seed, origin=month, unit=uid, arm=arm, months=horizon, seconds=perf_counter()-start)


def summarize_branch(frame):
    paid = frame[frame.rent.gt(0)]
    projects = frame[frame.renovation_cost.gt(0)]
    return dict(months_to_first_rent=int(paid.offset.iloc[0]) if len(paid) else len(frame),
                ever_paid=int(bool(len(paid))), occupied_months=frame.occupied.sum(),
                rentable_vacant_months=frame.rentable_vacant.sum(), withdrawn_months=frame.withdrawn.sum(),
                construction_months=frame.construction.sum(), rent=frame.rent.sum(), upkeep=frame.upkeep.sum(),
                withdrawn_cost=frame.withdrawn_cost.sum() if "withdrawn_cost" in frame else 0.,
                ever_renovated=int(bool(len(projects))),
                months_to_first_renovation=int(projects.offset.iloc[0]) if len(projects) else len(frame),
                renovation_cost=frame.renovation_cost.sum(), cash_profit_pv=frame.cash_pv.sum(),
                outside_use_pv=frame.outside_use_pv.sum(), economic_value_pv=(frame.cash_pv+frame.outside_use_pv).sum())


def report_investment_pairs(out, appraisal_folder=None):
    """Regenerate the paired table and figure from the realized unit-month ledgers."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out = Path(out)
    design = json.loads((out/"design.json").read_text())
    cases = pd.read_csv(out/"cases.csv")
    records = []
    for seed, month, uid in cases.itertuples(index=False,name=None):
        for arm in design["arms"]:
            frame = pd.read_csv(out/f"{seed}_{month}_{uid}_{arm}.csv")
            if (len(frame) != design["horizon"] or frame.offset.tolist() != list(range(len(frame)))
                    or frame.month.tolist() != list(range(month,month+len(frame)))):
                raise ValueError(f"Missing or out-of-order settlements for {seed}, {uid}, {arm}")
            for window in sorted(w for w in {12,36,design["horizon"]} if w <= len(frame)):
                records.append(dict(seed=seed,origin=month,unit=uid,arm=arm,horizon=window,
                                    **summarize_branch(frame.iloc[:window])))
    results = pd.DataFrame(records).set_index(["seed","origin","unit","horizon","arm"]).sort_index()
    results.to_csv(out/"branch_results.csv")
    delta = results.xs("renovate_now",level="arm")-results.xs("list_now",level="arm")
    delta.to_csv(out/"paired_results.csv")
    averages = results.groupby(["horizon","arm"]).mean()
    differences = delta.groupby("horizon").mean().assign(arm="renovate_minus_list").set_index("arm",append=True)
    pd.concat([averages,differences]).sort_index().to_csv(out/"mean_outcomes.csv")

    full = delta.xs(design["horizon"],level="horizon").sort_values("cash_profit_pv")
    if appraisal_folder is None and "appraisal_folder" in design:
        appraisal_folder = out.parent/design["appraisal_folder"]
    if appraisal_folder is not None:
        checks = pd.read_csv(Path(appraisal_folder)/"decisions.csv")
        keys = ["seed","origin","unit"]
        forecasts = checks.loc[checks.variant.eq("current") & checks.offset.eq(0)].set_index(keys)
        if set(forecasts.index) != set(full.index) or not forecasts.index.is_unique:
            raise ValueError("The opening appraisals and paired outcomes describe different cases")
        individual = results.xs(design["horizon"],level="horizon").unstack("arm")
        individual.columns = [f"{arm}_{measure}" for measure,arm in individual.columns]
        forecasts[["quality","as_is_ask","own_rounds","peer_rounds","one_point_result","one_point_gain"]].join(
            individual).join(full.add_prefix("difference_")).to_csv(out/"forecast_and_outcome.csv")
        design["appraisal_folder"] = relpath(Path(appraisal_folder).resolve(),out.parent.resolve())
        (out/"design.json").write_text(json.dumps(design,indent=2))
    labels = [f"{uid}  ·  {seed}" for seed, origin, uid in full.index]
    fig, axes = plt.subplots(1,2,figsize=(9,4.8),sharey=True)
    for ax, column, scale, xlabel in zip(axes,("cash_profit_pv","occupied_months"),(1000.,1.),
                                        ("Discounted rental profit ($ thousands)", "Months occupied"),strict=True):
        values = full[column]/scale
        colors = ["#16785c" if n>0 else "#a94b37" if n<0 else "#666666" for n in values]
        ax.axvline(0,color="#555555",lw=.9)
        ax.hlines(range(len(values)),0,values,color=colors,lw=2)
        ax.scatter(values,range(len(values)),color=colors,s=30,zorder=3)
        ax.set_xlabel(xlabel)
        ax.spines[["top","right","left"]].set_visible(False)
    axes[0].set_yticks(range(len(labels)),labels)
    axes[1].tick_params(axis="y",left=False)
    fig.suptitle(f"Renovate now minus continue listing · {design['horizon']} months")
    fig.tight_layout()
    fig.savefig(out/"paired_renovation_outcomes.png",dpi=180,bbox_inches="tight")
    plt.close(fig)


def run_investment_pairs(root, workers, *, horizon=120):
    root = Path(root).resolve()
    history = pd.read_csv(root/"baseline_opening_forecasts.csv")
    cases = floor_cases(history)[["seed","month","unit"]].drop_duplicates()
    if cases.empty:
        raise ValueError("No floor-priced twelve-round vacancies in this diagnostic")
    out = root/("paired_renovations_"+datetime.now().strftime("%Y-%m-%d--%H-%M-%S-%f"))
    out.mkdir()
    cases.to_csv(out/"cases.csv",index=False)
    appraisal_folder = review_investments(root)
    for seed in cases.seed.unique():
        cfg = current_investment_configs(load_saved_config(root/str(seed)))["current"]
        (out/f"config_{seed}.json").write_text(json.dumps(cfg.as_dict(),indent=2))
    arms = ("list_now", "renovate_now")
    design = dict(horizon=horizon, workers=workers, arms=arms, cases=len(cases), appraisal_folder=appraisal_folder.name,
                  intervention="One origin-month decision, vacant one-point project or continue listing. All subsequent choices follow current rules.",
                  comparison="Renovate now minus list now. The first-rent wait is restricted to the observation window.",
                  outside_use="Realized alternative-use value at that month's quality, credited only for withdrawn months. Cash includes the carrying charge.")
    (out/"design.json").write_text(json.dumps(design,indent=2))
    print(out,flush=True)
    start = perf_counter()
    futures = {}
    with ProcessPoolExecutor(max_workers=min(workers,2*len(cases))) as pool:
        for seed, month, uid in cases.itertuples(index=False,name=None):
            for arm in arms:
                task = pool.submit(follow_investment, root, out, seed, month, uid, arm, horizon)
                futures[task] = (seed, month, uid, arm)
        for task in as_completed(futures):
            result = task.result()
            append_csv(out/"timing.csv",[result])
            seed, month, uid, arm = futures[task]
            print(f"{uid} {arm} complete ({result['seconds']:.1f}s)",flush=True)
    report_investment_pairs(out)
    design["elapsed_seconds"] = perf_counter()-start
    (out/"design.json").write_text(json.dumps(design,indent=2))
    print(f"Saved {len(cases)} completed pairs in {design['elapsed_seconds']:.1f}s",flush=True)
    return out
