"""Forward test of alternative pricing rules on the same generated free-market city."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from copy import copy
from datetime import datetime
from pathlib import Path
import sys
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts"))
from run_policy_sweep import resized_city_inputs
from run_experiments import run_policy, worker_thread_defaults
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config, load_saved_config
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.simulation import Simulation
from rental_abm.storage import create_output_directory, write_json


def condition_config(cfg, guard):
    return replace(cfg, pricing=replace(cfg.pricing, quote_reference_rule="condition_buckets",
        opening_decision_rule="condition_profit", condition_upside_weight=2. if guard else 0.))


def score_same_postings(folder, baseline):
    """Replay once. Alternative landlords only observe; they cannot alter an ask or a match."""
    cfg = load_saved_config(folder/baseline)
    sim = Simulation(cfg)
    observers = []
    for label, guard in (("condition_guard", True), ("condition_unguarded", False)):
        state = copy(sim.city)
        owners = {i:copy(owner) for i,owner in state.landlords.items()}
        state.landlords = owners
        observers.append((label, owners, LandlordAppraisal(condition_config(cfg,guard),state,sim.policy)))

    def sync(app, owners):
        # Leases and reservations can be rebound during a step. Each observer
        # has independent learning weights and read-only access to the public city.
        app.city.__dict__.update(vars(sim.city))
        app.city.landlords = owners

    begin, choose = sim.appraisal.begin_month, sim._ordinary_choices
    def begin_month(**kwargs):
        begin(**kwargs)
        for _,owners,app in observers:
            sync(app,owners)
            app.begin_month(**kwargs)
    sim.appraisal.begin_month = begin_month
    predictions = {}
    def observe_search(*args, **kwargs):
        if not sim.city.month:
            return choose(*args, **kwargs)
        observations = {}
        openings = {e["apartment_id"]:e for e in sim.events if "opening_net_income_pv" in e}
        for name,owners,app in observers:
            sync(app,owners)
            observations[name] = app.beliefs.observe()
            if sim.city.month > 120:
                for unit in sim.city.available():
                    if unit.last_listing_month == sim.city.month:
                        f=app.forecast(unit)
                        row=predictions.setdefault((sim.city.month,unit.id),{})
                        row[name] = float(f.vacancy_demand.probability(unit.asking_rent))
                        event = openings.get(unit.id)
                        if event and f.floor <= unit.asking_rent <= f.quote_ceiling:
                            age = event["listing_age"]
                            value = app.opening(unit,rent=unit.asking_rent,age=age)
                            row[name+"_npv"] = value.net
                            row[name+"_unpaid"] = f.lease_outcomes(value,age,unpaid_window=12)[-1]
        result = choose(*args, **kwargs)
        for name,owners,app in observers:
            sync(app,owners)
            list(app.beliefs.settle(observations[name]))
        return result
    sim._ordinary_choices = observe_search
    resolved = []
    for _ in range(cfg.run.months):
        sim.step()
        if sim.city.month <= 120:
            continue
        for event in sim.events:
            if event["event"] != "listing_priced":
                continue
            uid, t = event["apartment_id"], event["month"]
            post=sim.city.posted_rents[t][uid]
            if post.matched is None:
                continue
            resolved.append(dict(month=t,apartment=uid,matched=int(post.matched),ask=post.rent,
                price_quantiles=event["belief_lease_probability"], **predictions[t,uid]))
    scored=pd.DataFrame(resolved).set_index(["month","apartment"]).sort_index()
    original=pd.read_csv(folder/"forward_predictions.csv.gz").query("rule == 'price_quantiles'").set_index(["month","apartment"]).sort_index()
    if not scored.index.equals(original.index) or not np.allclose(scored.price_quantiles,original.forecast) or not np.array_equal(scored.matched,original.matched):
        raise ValueError("Replay disagrees with the actual baseline quotes or matches")
    scored["price_quantiles_npv"] = original.predicted_npv
    scored["price_quantiles_unpaid"] = original.predicted_unpaid_12
    scored["actual_npv"], scored["actual_unpaid"] = original.actual_npv, original.actual_unpaid_12
    scored.to_csv(folder/"same_postings.csv.gz")
    names = ("price_quantiles","condition_guard","condition_unguarded")
    cash = scored.dropna(subset=["actual_npv",*(name+"_npv" for name in names)])
    waits = scored.dropna(subset=["actual_unpaid",*(name+"_unpaid" for name in names)])
    scores=[dict(rule=name,trials=len(scored),predicted=scored[name].mean(),actual=scored.matched.mean(),
                 brier=((scored[name]-scored.matched)**2).mean(), complete_common_waits=len(waits),
                 predicted_unpaid=waits[name+"_unpaid"].mean(),actual_unpaid=waits.actual_unpaid.mean(),
                 complete_common_npv=len(cash), mean_npv_error=(cash[name+"_npv"]-cash.actual_npv).mean(),
                 mean_absolute_npv_error=(cash[name+"_npv"]-cash.actual_npv).abs().mean()) for name in names]
    pd.DataFrame(scores).to_csv(folder/"same_postings_scores.csv",index=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--units", type=int, default=90)
    parser.add_argument("--months", type=int, default=192)
    parser.add_argument("--seed", type=int, default=73129)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    folder = create_output_directory(ROOT/"save"/"diagnostics",
        datetime.now().strftime("condition_pricing_city_%Y-%m-%d--%H-%M-%S"))
    cfg = load_config(DEFAULT_CONFIG_PATH)
    cfg = replace(cfg, run=replace(cfg.run, scenario="free_market", months=args.months, seed=args.seed),
                  economy=replace(cfg.economy, immigration_rate=.07))
    resized_city_inputs(cfg, args.units, round(.7*args.units), folder/"inputs")
    cfg = replace(cfg, run=replace(cfg.run, data_dir=str(folder/"inputs"), initial_state_path=None))
    opening = Simulation(cfg).city
    print(folder, flush=True)
    variants = {"price_quantiles": cfg, "condition_guard": condition_config(cfg, True),
                "condition_unguarded": condition_config(cfg, False)}
    with worker_thread_defaults(), ProcessPoolExecutor(max_workers=args.workers) as pool:
        tasks = {name: pool.submit(run_policy, model, opening, None, DEFAULT_CONFIG_PATH, folder/name)
                 for name, model in variants.items()}
        outputs = {name: str(task.result()[0].relative_to(folder)) for name, task in tasks.items()}
    write_json(folder/"design.json", dict(**vars(args), immigration=.07, burn_in=120, runs=outputs))
    from condition_scores import score_city
    score_city(folder, outputs)
    score_same_postings(folder, outputs["price_quantiles"])
    print(folder/"forecast_scores.csv", flush=True)


if __name__ == "__main__":
    main()
