"""Sweep a shared information score and potential immigration under one policy and seed."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pandas as pd

from run_policy_sweep import run_condition
from rental_abm import __version__
from rental_abm.config import DEFAULT_CONFIG_PATH, SWEEP_STABILIZED_SHARES, load_config
from rental_abm.simulation import Simulation
from rental_abm.storage import write_json
from rental_abm.sweep_reporting import save_welfare_surface


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--scenario", choices=SWEEP_STABILIZED_SHARES, default="buyout_reset")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--information-scores", nargs="+", type=float, default=[.2, .4, .6, .8])
    parser.add_argument("--immigration-rates", nargs="+", type=float, default=[.05, .07, .09, .11])
    parser.add_argument("--surplus-window", nargs=2, type=int, metavar=("FIRST", "LAST"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--save-dir", type=Path)
    parser.add_argument("--report-only", type=Path, help="Regenerate the surface from a completed sweep folder")
    args = parser.parse_args()
    if args.report_only:
        folder = args.report_only.resolve()
        manifest = json.loads((folder / "experiment.json").read_text())
        save_welfare_surface(pd.read_csv(folder / "summary.csv", float_precision="round_trip"), folder, manifest)
        return
    cfg = load_config(args.config)
    if cfg.run.initial_state_path:
        parser.error("Use raw inputs to assign each arm's information scores before initialization")
    scores, rates = sorted(args.information_scores), sorted(args.immigration_rates)
    for levels in (scores, rates):
        if len(set(levels)) != len(levels) or len(levels) < 2 or not all(0 <= v <= 1 for v in levels):
            parser.error("Each axis needs at least two distinct fractions in [0,1]")
    first, last = args.surplus_window or (max(1, cfg.run.months-119), cfg.run.months)
    first = max(first, cfg.run.report_burn_in_months + 1)
    if args.workers < 1 or not 1 <= first <= last <= cfg.run.months:
        parser.error("Choose positive workers and a window within the simulation")
    seed = cfg.run.seed if args.seed is None else args.seed
    share = SWEEP_STABILIZED_SHARES[args.scenario]
    cfg = replace(cfg, run=replace(cfg.run, seed=seed, scenario=args.scenario, initial_stabilized_share=share))
    cfg.validate()
    folder = (args.save_dir or Path(cfg.run.save_dir)).resolve() / (
        "welfare_surface_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    folder.mkdir(parents=True, exist_ok=False)
    manifest = dict(status="running", package_version=__version__, seed=seed, scenario=args.scenario,
                    stabilized_share=share, months=cfg.run.months, report_burn_in_months=cfg.run.report_burn_in_months, surplus_window=[first, last],
                    information_scores=scores, immigration_rates=rates, expected_runs=len(rates)*len(scores),
                    source_config=str(args.config.resolve()), completed_runs=0)
    write_json(folder / "experiment.json", manifest)
    print(f"Started {manifest['expected_runs']} runs in {folder}", flush=True)
    rows = []
    started = perf_counter()
    try:
        with ProcessPoolExecutor(max_workers=min(args.workers, manifest["expected_runs"])) as pool:
            jobs = []
            for i, score in enumerate(scores):
                economy = replace(cfg.economy, tenant_information_rule="uniform", tenant_information_min=score,
                                  tenant_information_max=score, landlord_information_rule="uniform",
                                  landlord_information_min=score, landlord_information_max=score)
                condition = replace(cfg, economy=economy)
                opening = Simulation(condition).city
                for j, rate in enumerate(rates):
                    jobs.append(pool.submit(run_condition, condition, opening, args.scenario, rate, score,
                                            folder, f"cell_{i+1}_{j+1}", args.config.resolve(), share))
            for job in as_completed(jobs):
                row = job.result()
                rows.append(row)
                summary = pd.DataFrame(rows).sort_values(["immigration_rate", "information_score"])
                summary.to_csv(folder / "summary.csv", index=False)
                manifest["completed_runs"] = len(rows)
                write_json(folder / "experiment.json", manifest)
                print(f"{len(rows)}/{len(jobs)} saved: information {row['information_score']:g},"
                      f" immigration {row['immigration_rate']:.0%}", flush=True)
        save_welfare_surface(summary, folder, manifest)
        manifest["status"] = "completed"
    except BaseException as exc:
        manifest.update(status="failed", error=repr(exc))
        raise
    finally:
        manifest["elapsed_seconds"] = perf_counter() - started
        write_json(folder / "experiment.json", manifest)
    print(f"Saved response surface in {folder}", flush=True)


if __name__ == "__main__":
    main()
