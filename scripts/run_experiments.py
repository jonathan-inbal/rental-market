"""Compare policies using matched seeds and identical initial/exogenous inputs."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from copy import deepcopy
from multiprocessing import get_context
from time import perf_counter
from rental_abm.reporting import comparison_row
import pandas as pd
from rental_abm.config import (load_config, ALL_SCENARIOS, SCENARIOS, DEFAULT_CONFIG_PATH, SWEEP_STABILIZED_SHARES,
                               FOUR_POLICY_SHARES, FIXED_POLICY_SHARES, MATCHED_BUYOUT_SCENARIOS, STANDARD_TEST_SHARES)
from rental_abm import __version__
from rental_abm.simulation import Simulation
from rental_abm.vacancy_beliefs import RULES as VACANCY_BELIEF_RULES
from rental_abm.storage import create_output_directory, write_json
from rental_abm.initialization import apply_stabilization_to_opening_city
from rental_abm.policy_comparison import save_matched_accounts, save_paired_intervals


def available_cpus():
    if hasattr(os, "process_cpu_count"):
        return os.process_cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


@contextmanager
def worker_thread_defaults():
    """Spawned children read these before importing NumPy and SciPy."""
    names = ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
             "OMP_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS")
    missing = [name for name in names if name not in os.environ]
    try:
        for name in missing:
            os.environ[name] = "1"
        yield
    finally:
        for name in missing:
            del os.environ[name]


def run_policy(config, opening, share, source_config, experiment):
    if share is not None:
        config = replace(config,run=replace(config.run,initial_stabilized_share=share))
        apply_stabilization_to_opening_city(opening,share,config.run.seed)
    started = perf_counter()
    path = Simulation(config,city=opening).run(source_config=source_config,output_dir=experiment)
    return path,perf_counter()-started


def run_policy_batch(configs, initial, shares, source_config, experiment, workers):
    if workers == 1:
        for cfg in configs:
            yield run_policy(cfg,deepcopy(initial),shares.get(cfg.run.scenario),source_config,experiment)
        return
    # Each child receives a private, serialized copy of the same opening city.
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        with worker_thread_defaults():
            futures = [pool.submit(run_policy,cfg,initial,shares.get(cfg.run.scenario),source_config,experiment)
                       for cfg in configs]
        failed = []
        for future in as_completed(futures):
            if future.exception() is None:
                yield future.result()
            else:
                failed.append(future)
        if failed:
            failed[0].result()  # Preserve the worker traceback after recording successful runs.


# Supply only experiment settings. Policy mechanics and project menus come from the city TOML.
STANDARD_TEST_ARGS = ("--immigration-rate", "0.07", "--months", "360",
                      "--seed", "73129", "--vacancy-belief-rule", "adaptive_heuristic")


def parse_experiment_args(argv):
    execution = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    execution.add_argument("--standard-test", action="store_true",
                           help="Use the default matched 5-policy, 900-unit, 7%%, 360-month experiment")
    execution.add_argument("--workers", type=int,
                           help="Maximum concurrent policies per seed (default one per policy up to the available CPUs)")
    execution.add_argument("--save-dir", type=Path, help="Parent directory for a new timestamped experiment and its timestamped runs")
    execution.add_argument("--plot", action="store_true", help="Accepted for compatibility; graphs are always generated")
    parser = argparse.ArgumentParser(description=__doc__, parents=[execution])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--data-dir", type=Path, help="Opening city input CSV directory (overrides TOML)")
    parser.add_argument("--replications", type=int, default=1)
    parser.add_argument("--scenarios", nargs="+", choices=ALL_SCENARIOS)
    coverage = parser.add_mutually_exclusive_group()
    coverage.add_argument("--matched-buyouts", action="store_true", help="Add an equal-coverage vacancy-reset control")
    coverage.add_argument("--sweep-coverage", action="store_true", help="Apply the three-policy sweep's 0/50/100 percent stabilization shares to the shared opening city")
    coverage.add_argument("--four-policies", action="store_true",
                          help="Compare the sweep's three policies plus 100 percent perpetual stabilization without buyouts")
    parser.add_argument("--matched-coverage", type=float, default=1.)
    parser.add_argument("--renovation-tenancy", choices=("displace","vacant_only"))
    parser.add_argument("--tenant-information", type=float)
    parser.add_argument("--landlord-information", type=float)
    parser.add_argument("--vacancy-belief-rule", choices=VACANCY_BELIEF_RULES)
    parser.add_argument("--months", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--shared-initialization", action=argparse.BooleanOptionalAction, default=None,
                        help="Override run.comparison_shared_initialization (shared by default in the active baseline)")
    parser.add_argument("--annual-discount-rate", type=float, help="Shared effective annual rate; 0.07 means 7%% (overrides TOML)")
    parser.add_argument("--buyout-payout-years", type=float, help="Buyout income duration in years; must correspond to whole months (overrides TOML)")
    parser.add_argument("--buyout-landlord-years", type=float, help="Years of incremental rent included in the landlord's buyout valuation")
    parser.add_argument("--initial-stabilized-share", type=float, help="Fraction of units initially designated for stabilization (0.50 means 50%%)")
    parser.add_argument("--inflation-rate", type=float, help="Optional annual price-level change; the standard constant-dollar baseline uses zero")
    parser.add_argument("--immigration-rate", type=float, help="Annual arrivals / initial households; 0.005 means 0.5%%")
    # Changing the output directory or worker count alone keeps the same experiment.
    options, model_args = execution.parse_known_args(argv)
    standard_test = options.standard_test or not model_args
    args = parser.parse_args([*STANDARD_TEST_ARGS, *argv] if standard_test else argv)
    # The historical sweep and --four-policies have their own published policy sets.
    if args.four_policies:
        shares = FOUR_POLICY_SHARES
    elif args.sweep_coverage:
        shares = SWEEP_STABILIZED_SHARES
    elif standard_test and not args.matched_buyouts:
        shares = STANDARD_TEST_SHARES
    else:
        shares = {}
    args.scenarios = args.scenarios or list(shares or (MATCHED_BUYOUT_SCENARIOS if args.matched_buyouts else SCENARIOS))
    if shares and (set(args.scenarios) - shares.keys() or args.initial_stabilized_share is not None):
        parser.error("The selected policy preset supplies the stabilization share for each of its scenarios")
    if args.initial_stabilized_share is not None:
        for scenario in args.scenarios:
            if scenario in FIXED_POLICY_SHARES and args.initial_stabilized_share != FIXED_POLICY_SHARES[scenario]:
                parser.error(f"{scenario} requires {FIXED_POLICY_SHARES[scenario]:.0%} coverage")
    args.policy_shares = shares
    return parser, args, standard_test


def main():
    parser, args, standard_test = parse_experiment_args(sys.argv[1:])
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be positive")
    workers = min(args.workers or available_cpus(), len(args.scenarios))
    if args.four_policies and set(args.scenarios)!=FOUR_POLICY_SHARES.keys():
        parser.error("--four-policies applies its four specified policy shares")
    if args.matched_buyouts and not {"vacancy_reset","buyout_reset"} <= set(args.scenarios):
        parser.error("matched buyouts requires the reset arms with and without buyouts")
    if not 0 <= args.matched_coverage <= 1:
        parser.error("matched coverage must be in [0,1]")
    if args.replications < 1 or len(set(args.scenarios)) != len(args.scenarios):
        parser.error("replications must be positive; scenarios must be unique")
    cfg = load_config(args.config)
    if args.data_dir:
        cfg = replace(cfg, run=replace(cfg.run, data_dir=str(args.data_dir.resolve())))
    cfg = replace(cfg, run=replace(cfg.run, **{k:getattr(args,k) for k in ("months","seed") if getattr(args,k) is not None}))
    if args.renovation_tenancy:
        cfg = replace(cfg,economy=replace(cfg.economy,renovation_tenancy=args.renovation_tenancy))
    for role in ("tenant","landlord"):
        value = getattr(args,role+"_information")
        if value is not None:
            cfg = replace(cfg,economy=replace(cfg.economy,**{role+"_information_"+k:v for k,v in
                          (("rule","uniform"),("min",value),("max",value))}))
    if args.initial_stabilized_share is not None:
        if cfg.run.initial_state_path:
            parser.error("--initial-stabilized-share cannot change a saved initial state")
        cfg = replace(cfg, run=replace(cfg.run, initial_stabilized_share=args.initial_stabilized_share))
    shared_initialization = cfg.run.comparison_shared_initialization if args.shared_initialization is None else args.shared_initialization
    if (args.policy_shares or args.matched_buyouts) and not shared_initialization:
        parser.error("Policy coverage comparisons require a shared initialized city")
    if args.annual_discount_rate is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, annual_discount_rate=args.annual_discount_rate))
    if args.buyout_payout_years is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, buyout_payout_years=args.buyout_payout_years))
    if args.buyout_landlord_years is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, buyout_landlord_years=args.buyout_landlord_years))
    for name in ("inflation_rate", "immigration_rate"):
        if getattr(args, name) is not None:
            cfg = replace(cfg, economy=replace(cfg.economy, **{name: getattr(args, name)}))
    if args.vacancy_belief_rule:
        cfg = replace(cfg, pricing=replace(cfg.pricing, vacancy_belief_rule=args.vacancy_belief_rule))
    cfg.validate()
    root = args.save_dir.resolve() if args.save_dir else Path(cfg.run.save_dir)
    if standard_test:
        timestamp = datetime.now().strftime("%Y-%m-%d--%H-%M-%S")
        name = (f"standard_test_{len(args.scenarios)}policies_{100*cfg.economy.immigration_rate:g}pct_immigration_"
                f"{cfg.run.months}months_{timestamp}")
    else:
        name = "comparison_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    experiment = create_output_directory(root, name)
    manifest = dict(comparison_preset="standard_test" if standard_test else None, matched_buyouts=args.matched_buyouts, matched_coverage=args.matched_coverage, status="running", replications=args.replications, scenarios=args.scenarios,
                    base_seed=cfg.run.seed, workers=workers, runs=[], run_elapsed_seconds={},
                    shared_initialization=shared_initialization,
                    initialization_scenario=cfg.run.scenario if shared_initialization else None,
                    package_version=__version__, source_config=str(args.config.resolve()),
                    initialization_elapsed_seconds={},
                    initial_stabilized_share=cfg.run.initial_stabilized_share,
                    vacancy_belief_rule=cfg.pricing.vacancy_belief_rule,
                    immigration_rate=cfg.economy.immigration_rate,
                    inflation_rate=cfg.economy.inflation_rate,
                    stabilized_annual_cap=cfg.economy.inflation_rate if cfg.economy.stabilized_cap_mode == "inflation" else cfg.economy.annual_cap)
    manifest["report_burn_in_months"] = cfg.run.report_burn_in_months
    shares = args.policy_shares
    if args.matched_buyouts:
        shares = {"free_market":0., "stabilized":cfg.run.initial_stabilized_share,
                  "vacancy_reset":args.matched_coverage, "buyout_reset":args.matched_coverage, **FIXED_POLICY_SHARES}
    if shares:
        manifest["stabilized_shares"] = {s:shares[s] for s in args.scenarios}
    write_json(experiment / "experiment.json", manifest)
    paths = []
    rows = []
    started = perf_counter()
    try:
        for repeat in range(args.replications):
            initial = None
            seed = cfg.run.seed+repeat
            if shared_initialization:
                init_start = perf_counter()
                init_cfg = replace(cfg, run=replace(cfg.run, seed=seed))
                initial = Simulation(init_cfg).city
                manifest["initialization_elapsed_seconds"][str(init_cfg.run.seed)] = perf_counter()-init_start
                write_json(experiment / "experiment.json", manifest)
                print(f"Shared initialization: {len(initial.leases)} residents, seed {init_cfg.run.seed}", flush=True)
            configs = [replace(cfg,run=replace(cfg.run,scenario=s,seed=seed)) for s in args.scenarios]
            completed = {}
            for path,elapsed in run_policy_batch(configs,initial,shares,args.config,experiment,workers):
                row = comparison_row(path,elapsed)
                completed[row["scenario"]] = row
                # Keep the output order stable even when workers finish in a different order.
                batch = [completed[s] for s in args.scenarios if s in completed]
                manifest["runs"] = [r["run_directory"] for r in rows+batch]
                manifest["run_elapsed_seconds"][path.name] = elapsed
                pd.DataFrame(rows+batch).to_csv(experiment / "summary.csv", index=False)
                write_json(experiment / "experiment.json", manifest)
                print(f"Saved {path.name} ({elapsed:.2f} seconds)", flush=True)
            rows.extend(batch)
            seed_paths = [experiment/r["run_directory"] for r in batch]
            paths.extend(seed_paths)
            if shared_initialization:
                folder = experiment/f"seed_{seed}"
                folder.mkdir()
                names = set(args.scenarios)
                if "free_market" in names:
                    save_matched_accounts(seed_paths,folder)
                if {"buyout_reset","vacancy_reset"} <= names:
                    pair = [p for p in seed_paths if json.loads((p/"config_resolved.json").read_text())["run"]["scenario"] in ("buyout_reset","vacancy_reset")]
                    sub = folder/"buyout_pair"
                    sub.mkdir()
                    save_matched_accounts(pair,sub,reference_name="vacancy_reset")
        if shared_initialization and rows and "consumer_surplus" in rows[0]:
            control = "vacancy_reset" if args.matched_buyouts else args.scenarios[0]
            save_paired_intervals(pd.DataFrame(rows),experiment,control)
        from rental_abm.plotting import plot_comparison
        print(f"Saved comparison: {plot_comparison(paths, experiment / 'plots')}")
    except BaseException:
        manifest["status"] = "failed"
        manifest["elapsed_seconds"] = perf_counter()-started
        write_json(experiment / "experiment.json", manifest)
        raise
    manifest["status"] = "completed"
    manifest["elapsed_seconds"] = perf_counter()-started
    write_json(experiment / "experiment.json", manifest)
    write_json(root/"latest_comparison.json",dict(experiment_directory=str(experiment.resolve()),
        package_version=__version__,source_config=str(args.config.resolve()),
        summary=str((experiment/"summary.csv").resolve()),plots=str((experiment/"plots").resolve())))
    print(f"Saved experiment: {experiment} ({manifest['elapsed_seconds']:.2f} seconds)")


if __name__ == "__main__":
    main()
