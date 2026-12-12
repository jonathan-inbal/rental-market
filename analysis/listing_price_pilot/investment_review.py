"""Revalue previously observed floor-priced vacancies from saved information, without stepping the city."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import pickle

import pandas as pd

from rental_abm.config import DEFAULT_CONFIG_PATH, load_config, load_saved_config
from rental_abm.entities import PostedRent
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.renovations import renovation_options


def restore_listing_outcomes(city, ledger, date, floor_by_post, memory):
    """Old baselines saved the public outcomes separately. Never infer a failure from missing data."""
    history = ledger.loc[ledger.month.between(date-memory, date-1)]
    for r in history.itertuples():
        posts = city.posted_rents.setdefault(r.month, {})
        if r.unit not in posts:
            posts[r.unit] = PostedRent(r.month, r.unit, r.area, r.ask, r.quality, r.start)
        post = posts[r.unit]
        post.matched = bool(r.match)
        post.agreed_rent = r.signed_rent if post.matched else None
        if (r.month,r.unit) in floor_by_post:
            post.at_cost_floor = abs(r.ask-floor_by_post[r.month,r.unit]) < 1e-7


def current_investment_configs(archived):
    defaults = load_config(DEFAULT_CONFIG_PATH)
    decision = replace(archived, economy=replace(archived.economy,
        renovation_decision_rule=defaults.economy.renovation_decision_rule,
        renovation_valuation_rule=defaults.economy.renovation_valuation_rule))
    current = replace(decision, economy=replace(decision.economy, withdrawn_monthly_cost=defaults.economy.withdrawn_monthly_cost),
        pricing=replace(archived.pricing,
        cash_flow_rule=defaults.pricing.cash_flow_rule, renewal_retention_prior=defaults.pricing.renewal_retention_prior,
        renewal_retention_prior_weight=defaults.pricing.renewal_retention_prior_weight,
        vacancy_forecast_rule=defaults.pricing.vacancy_forecast_rule,
        own_listing_memory_months=defaults.pricing.own_listing_memory_months))
    return {"archived": archived, "decision_only": decision, "current": current}


def floor_cases(history):
    return history.loc[(history.cut_room.abs() < 1e-8) & history.continuous_unmatched12]


def review_investments(root):
    root = Path(root)
    out = root/("renovation_review_"+datetime.now().strftime("%Y-%m-%d--%H-%M-%S-%f"))
    out.mkdir()
    history = pd.read_csv(root/"baseline_opening_forecasts.csv", float_precision="round_trip")
    cases = floor_cases(history)
    summaries, projects = [], []
    for seed, sample in cases.groupby("seed"):
        folder = root/str(seed)
        archived = load_saved_config(folder)
        ledger = pd.read_csv(folder/"listing_rounds.csv", float_precision="round_trip")
        floors = history.loc[history.seed.eq(seed)].set_index(["month","unit"]).floor.to_dict()
        variants = current_investment_configs(archived)
        for case in sample.itertuples():
            for offset in (0,6):
                month = case.month + offset
                checkpoint = folder/f"before_{month}.pkl"
                if not checkpoint.is_file():
                    continue
                with checkpoint.open("rb") as f:
                    sim = pickle.load(f)
                city = sim.city
                if city.month != month-1:
                    raise ValueError("Checkpoint is not at the opening month boundary")
                city.month = month
                restore_listing_outcomes(city, ledger, month, floors, max(variants["current"].pricing.own_listing_memory_months,
                                                                          archived.pricing.listing_history_months))
                unit = city.apartments[case.unit]
                for name, cfg in variants.items():
                    appraisal = LandlordAppraisal(cfg, city, sim.policy)
                    audit = {}
                    opts = renovation_options(city, unit, cfg.economy, sim.policy, appraisal=appraisal, audit=audit)
                    ordinary = next((r for r in audit.values() if r["quality_gain"] == 1 and r["full_target"] is None), {})
                    choice = max(opts, key=lambda o:(o.equivalent_monthly_gain, o.monthly_gain, -o.cost), default=None)
                    info = dict(seed=seed, origin=case.month, valuation_month=month, offset=offset, unit=unit.id, variant=name)
                    quote, age, hold = appraisal.continuing_quote(unit)
                    forecast = appraisal.forecast(unit)
                    rental = forecast.opening(forecast.floor, rent=quote, age=age, hold=hold)
                    summaries.append(dict(**info, owner_cash=city.landlords[unit.owner_id].cash, quality=unit.quality,
                        own_rounds=forecast.own_rounds, peer_rounds=forecast.observed_rounds,
                        next_match_probability=rental.first, as_is_ask=quote, one_point_gain=ordinary.get("incremental_pv"),
                        one_point_result=ordinary.get("result"), best_gain=choice.gain if choice else None,
                        best_full_target=choice.full_target if choice else None,
                        best_incremental_pv=choice.net_present_value if choice else None))
                    projects.extend(dict(**info, **row) for row in audit.values())
    pd.DataFrame(summaries).to_csv(out/"decisions.csv", index=False)
    pd.DataFrame(projects).to_csv(out/"project_values.csv", index=False)
    print(out.resolve(),flush=True)
    return out
