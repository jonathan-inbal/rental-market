"""Fit a NYC baseline, then compare four policies on held-out matched cities."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timezone
from itertools import product
import json
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
import numpy as np
import pandas as pd
from scipy.stats import t as student_t
from generate_data import apply_stock_settings, generate, make_parser
from rental_abm.calibration import NYCHVS
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.forecast_diagnostics import forecast_diagnostics
from rental_abm.initialization import apply_stabilization_to_opening_city
from rental_abm.joint_calibration import RGB, SCALES, TARGETS, baseline_moments, joint_loss, save_summary_figure, welfare_row, window_rows
from rental_abm.policy_comparison import save_matched_accounts
from rental_abm.plotting import plot_surplus_comparison
from rental_abm.simulation import Simulation
from rental_abm.storage import write_json


BASELINE = "stabilized"
COVERAGE = {"free_market": 0., BASELINE: .5, "vacancy_reset": 1., "buyout_reset": 1.}


def city_input(cfg, root, stock_seed):
    recipe = json.loads((Path(cfg.run.data_dir)/"generation_parameters.json").read_text())
    args = make_parser().parse_args(["--output-dir", str(root/"cities"/str(stock_seed))])
    for field in vars(args):
        if field in recipe and field not in ("output_dir", "seed", "months"):
            setattr(args, field, recipe[field])
    args.seed, args.months = stock_seed, cfg.run.months
    apply_stock_settings(args, cfg)
    return str(generate(args))


def settings(cfg, city, seed, spending, markdown):
    return replace(cfg, run=replace(cfg.run, scenario=BASELINE, initial_stabilized_share=.5,
                                    data_dir=city, seed=seed),
                   economy=replace(cfg.economy, spending_utility_multiplier=spending),
                   pricing=replace(cfg.pricing, vacancy_discount_rate=markdown))


def run_arm(cfg, policy, opening, source, folder):
    if opening is None:
        opening = Simulation(cfg).city
    share = COVERAGE[policy]
    apply_stabilization_to_opening_city(opening, share, cfg.run.seed)
    cfg = replace(cfg, run=replace(cfg.run, scenario=policy, initial_stabilized_share=share))
    return Simulation(cfg, city=opening).run(source_config=source, output_dir=folder)


def evidence_reports(root, runs, first, last):
    summaries, areas, signings = [], [], []
    for meta, path in runs:
        a, s = forecast_diagnostics(path, first, last)
        paired = s.dropna(subset=["posted_estimate", "signed_estimate"])
        summaries.append(dict(**meta, neighborhood_months=len(a),
                              median_prior_distinct_move_ins=a.local_distinct_move_ins.median(),
                              median_prior_quality_matches=a.comparable_move_ins.median(),
                              probability_zero_visible=a.probability_zero_visible.mean(),
                              probability_at_most_two_visible=a.probability_at_most_two_visible.mean(),
                              new_market_leases=len(s), paired_predictions=len(paired),
                              posted_mae=(paired.posted_estimate-paired.signed_rent).abs().mean(),
                              signed_mae=(paired.signed_estimate-paired.signed_rent).abs().mean()))
        areas.append(a.assign(**meta))
        signings.append(s.assign(**meta))
    pd.DataFrame(summaries).to_csv(root/"forecast_evidence.csv", index=False)
    pd.concat(areas).to_csv(root/"neighborhood_samples.csv", index=False)
    pd.concat(signings).to_csv(root/"signed_rent_predictions.csv", index=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--months", type=int, default=None)
    parser.add_argument("--window", type=int, nargs=2, metavar=("FIRST","LAST"))
    parser.add_argument("--spending", type=float, nargs="+", default=[1.5, 2.])
    parser.add_argument("--vacancy-markdown", type=float, nargs="+", help="Grid of first price cuts; defaults to the city preset")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--immigration-rate", type=float, default=.07)
    parser.add_argument("--information", type=float, default=.5)
    parser.add_argument("--training-seeds", type=int, nargs="+", default=[123,124])
    parser.add_argument("--validation-seeds", type=int, nargs="+", default=[125,126])
    parser.add_argument("--first-stock-seed", type=int, default=456)
    parser.add_argument("--loss-scales", type=float, nargs=4, default=list(SCALES.values()),
                        metavar=("VACANCY","MOBILITY","RENT","MARGIN"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--save-dir", type=Path)
    parser.add_argument("--evidence-sweep", type=Path, help="Also audit comparable counts and predictions in this archived sweep")
    args = parser.parse_args()
    cfg = load_config(args.config)
    if args.vacancy_markdown is None:
        args.vacancy_markdown = [cfg.pricing.vacancy_discount_rate]
    months = cfg.run.months if args.months is None else args.months
    first, last = args.window or (max(12, cfg.run.report_burn_in_months+1, months-119), months)
    first = max(first, cfg.run.report_burn_in_months + 1)
    seeds = args.training_seeds + args.validation_seeds
    if not (12 <= first <= last <= months and args.workers >= 1 and args.first_stock_seed >= 0
            and all(s >= 0 for s in seeds) and len(seeds) == len(set(seeds))):
        parser.error("Require disjoint nonnegative seeds, positive workers, and a window within months 12 through the horizon")
    if (not all(np.isfinite(args.loss_scales)) or min(args.loss_scales) <= 0
            or any(len(grid) != len(set(grid)) for grid in (args.spending,args.vacancy_markdown))
            or not all(np.isfinite(args.spending)) or min(args.spending) < 1):
        parser.error("Use a finite distinct grid, spending >= 1 for matched welfare, and positive finite loss scales")
    if cfg.run.initial_state_path or not (Path(cfg.run.data_dir)/"generation_parameters.json").is_file():
        parser.error("Independent stock replications need a generator recipe in the input city directory")
    if (cfg.economy.surplus_utility_reference != "suburbs" or cfg.economy.utility_quality_reference is None
            or cfg.components.utility != "income_sensitive" or not cfg.economy.buyouts_enabled
            or cfg.pricing.comparable_evidence not in ("posted_listings", "transactions_and_inventory")):
        parser.error("Use the shared city preset with suburban welfare, income-sensitive utility, posted asks and buyouts enabled")
    if first <= cfg.pricing.lookback_months:
        parser.error("Start the window after a full lookback of simulated new leases")
    if args.evidence_sweep:
        archived = args.evidence_sweep.resolve()
        info = json.loads((archived/"experiment.json").read_text())
        if info["status"] != "completed" or last > info["months"]:
            parser.error("Archived evidence needs a completed sweep covering the window")
    cfg = replace(cfg, run=replace(cfg.run, months=months), economy=replace(cfg.economy,
                  immigration_rate=args.immigration_rate, tenant_information_rule="uniform",
                  tenant_information_min=args.information, tenant_information_max=args.information,
                  landlord_information_rule="uniform", landlord_information_min=args.information, landlord_information_max=args.information))
    for spending, markdown in product(args.spending, args.vacancy_markdown):
        settings(cfg, cfg.run.data_dir, seeds[0], spending, markdown).validate()
    print(f"Calibration policies: {', '.join(COVERAGE)} | months {first}–{last} | first markdown grid {args.vacancy_markdown} | pricing: {cfg.pricing.quote_reference_rule} / {cfg.pricing.opening_decision_rule}")
    if args.dry_run:
        return
    root = (args.save_dir or Path(cfg.run.save_dir)).resolve()/("joint_calibration_4policies_"+datetime.now().strftime("%Y-%m-%d--%H-%M-%S-%f"))
    root.mkdir(parents=True)
    scales = dict(zip(TARGETS,args.loss_scales))
    stock = {seed:args.first_stock_seed+i for i,seed in enumerate(seeds)}
    manifest = dict(status="running", baseline=BASELINE, coverage=COVERAGE, months=months, window=[first,last],
                    quote_reference_rule=cfg.pricing.quote_reference_rule, opening_decision_rule=cfg.pricing.opening_decision_rule,
                    source_config=str(args.config.resolve()), targets=TARGETS, scales=scales, sources=[NYCHVS,RGB],
                    training=args.training_seeds, validation=args.validation_seeds, stock_seeds=stock,
                    immigration_rate=args.immigration_rate, information=args.information, spending_grid=args.spending,
                    markdown_grid=args.vacancy_markdown, runs=[], evidence_sweep=str(args.evidence_sweep) if args.evidence_sweep else None)
    started = perf_counter()
    print(root, flush=True)
    write_json(root/"experiment.json", manifest)
    try:
        cities = {s:city_input(cfg, root, stock[s]) for s in seeds}
        fits, accounts, effects, evidence = [], [], [], []
        def collect(tasks):
            done = {}
            for task in as_completed(tasks):
                meta = tasks[task]
                path = task.result()
                entry = {**meta,"path":str(path.relative_to(root))}
                manifest["runs"].append(entry)
                write_json(root/"experiment.json", manifest)
                print(f"{meta['stage']} {meta['policy']} seed {meta['seed']} ({len(manifest['runs'])} runs complete)", flush=True)
                if meta["policy"] == BASELINE:
                    moments = baseline_moments(path, first, last)
                    fits.append(dict(**entry, **moments, loss=joint_loss(moments,scales)))
                    pd.DataFrame(fits).to_csv(root/"fit_by_run.csv", index=False)
                done[meta["seed"], meta["policy"]] = path
            return done

        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            jobs = {}
            for spending, markdown, seed in product(args.spending,args.vacancy_markdown,args.training_seeds):
                candidate = settings(cfg,cities[seed],seed,spending,markdown)
                folder = root/"training"/f"spending_{spending}_markdown_{markdown}"/str(seed)
                job = pool.submit(run_arm,candidate,BASELINE,None,args.config,folder)
                jobs[job] = dict(stage="training",policy=BASELINE,seed=seed,stock_seed=stock[seed],spending=spending,markdown=markdown)
            collect(jobs)
            grid = pd.DataFrame(fits).groupby(["spending","markdown"], as_index=False).loss.mean().sort_values(["loss","spending","markdown"])
            grid.to_csv(root/"training_grid.csv",index=False)
            best = grid.iloc[0]
            manifest["selected"] = dict(spending=best.spending, markdown=best.markdown, training_loss=best.loss)
            write_json(root/"experiment.json",manifest)
            jobs = {}
            for seed in args.validation_seeds:
                candidate = settings(cfg,cities[seed],seed,best.spending,best.markdown)
                opening = Simulation(candidate).city
                for policy in COVERAGE:
                    folder = root/"validation"/str(seed)/policy
                    job = pool.submit(run_arm,candidate,policy,opening,args.config,folder)
                    jobs[job] = dict(stage="validation",policy=policy,seed=seed,stock_seed=stock[seed],spending=best.spending,markdown=best.markdown)
            held_out = collect(jobs)

        for seed in args.validation_seeds:
            folder = root/"validation"/str(seed)
            paths = {p:held_out[seed,p] for p in COVERAGE}
            save_matched_accounts(paths.values(),folder)
            matched = pd.read_csv(folder/"matched_monthly_accounts.csv")
            pair_folder = folder/"buyout_pair"
            pair_folder.mkdir()
            save_matched_accounts([paths["vacancy_reset"],paths["buyout_reset"]],pair_folder,reference_name="vacancy_reset")
            pair = pd.read_csv(pair_folder/"matched_monthly_accounts.csv")
            for policy, path in paths.items():
                meta = dict(policy=policy,seed=seed,stock_seed=stock[seed])
                row = welfare_row(path, matched.loc[matched.policy.eq(policy)],first,last,cfg.economy.monthly_inflation_rate)
                accounts.append({**meta,**row})
                evidence.append((meta,path))
            sample = pd.DataFrame(accounts).query("seed == @seed").set_index("policy")
            delta = (sample.loc["buyout_reset"]-sample.loc["vacancy_reset"]).drop(["seed","stock_seed"]).to_dict()
            pair_control = window_rows(pair.loc[pair.policy.eq("vacancy_reset")],first,last)
            pair_buyout = window_rows(pair.loc[pair.policy.eq("buyout_reset")],first,last)
            delta["opening_cohort_income_gain"] = pair_buyout.realized_bundle_income_gain.sum(min_count=1)
            delta["opening_cohort_unvalued_months"] = pair_buyout.unvalued_households.sum()
            for key in ("common_price_consumer_surplus","common_price_social_surplus"):
                delta[key] = pair_buyout[key].sum()-pair_control[key].sum()
            effects.append(dict(seed=seed,stock_seed=stock[seed],**delta))
        frame = pd.DataFrame(accounts)
        frame.to_csv(root/"welfare_by_seed.csv", index=False)
        report = frame.drop(columns=["seed","stock_seed"]).groupby("policy",as_index=False).mean()
        report.to_csv(root/"welfare_side_by_side.csv",index=False)
        paired = pd.DataFrame(effects)
        paired.to_csv(root/"buyout_effect_by_seed.csv",index=False)
        distribution = paired.drop(columns=["seed","stock_seed"]).agg(["mean","std","count"]).T
        n = distribution["count"]
        half_width = student_t.ppf(.975,n-1)*distribution["std"]/np.sqrt(n)
        distribution.assign(lower_95=distribution["mean"]-half_width,upper_95=distribution["mean"]+half_width).to_csv(root/"buyout_effect.csv",index_label="metric")
        validation = pd.DataFrame(fits).query("stage == 'validation'")
        fit = pd.DataFrame(dict(target=TARGETS, held_out=validation[list(TARGETS)].mean(), scale=scales))
        fit["standardized_gap"] = (fit.held_out-fit.target)/fit.scale
        fit.to_csv(root/"held_out_fit.csv",index_label="moment")
        save_summary_figure(root,report,fit)
        plot_surplus_comparison(held_out.values(), root / "plots", window=(first, last))
        evidence_reports(root,evidence,first,last)
        if args.evidence_sweep:
            historical = [({"policy":r.scenario,"immigration_rate":r.immigration_rate,"information":r.information_score,"seed":r.seed},
                           archived/r.run_directory) for r in pd.read_csv(archived/"summary.csv").itertuples()]
            hist_folder = root/"historical_evidence"
            hist_folder.mkdir()
            evidence_reports(hist_folder,historical,first,last)
        manifest.update(status="completed",validation_loss=validation.loss.mean())
    except BaseException as exc:
        manifest.update(status="failed",error=repr(exc))
        raise
    finally:
        manifest["elapsed_seconds"] = perf_counter()-started
        write_json(root/"experiment.json",manifest)
    print(f"Saved joint results to {root}",flush=True)


if __name__ == "__main__":
    main()
