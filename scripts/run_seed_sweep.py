"""Run standard policy comparisons across immigration rates and matched random seeds."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from random import SystemRandom
import subprocess
import sys
from time import perf_counter

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
import pandas as pd

from generate_demographics import generate
from rental_abm.config import DEFAULT_CONFIG_PATH, STANDARD_TEST_SHARES, FOUR_POLICY_SHARES, load_config
from rental_abm.demographics import census_spec
from rental_abm.seed_comparison import plot_average_rent, plot_free_market_rent_vacancy, plot_stacked_welfare, save_seed_comparison, save_seed_variation, save_window_tables
from rental_abm.storage import write_json


def read_batch(directory, root, seed, rate, months, opening_hashes, shares):
    pointer = json.loads((directory / "latest_comparison.json").read_text())
    experiment = Path(pointer["experiment_directory"])
    meta = json.loads((experiment / "experiment.json").read_text())
    rows = pd.read_csv(experiment / "summary.csv")
    if (meta["status"] != "completed" or meta["stabilized_shares"] != shares
            or len(rows) != len(shares) or set(rows.scenario) != shares.keys()
            or not rows.seed.eq(seed).all() or not rows.months.eq(months).all()):
        raise ValueError(f"Incomplete or mismatched policy batch in {experiment}")
    for i, row in rows.iterrows():
        path = experiment / row.run_directory
        resolved = json.loads((path / "config_resolved.json").read_text())
        if resolved["economy"]["immigration_rate"] != rate or resolved["run"]["initial_stabilized_share"] != shares[row.scenario]:
            raise ValueError(f"Resolved settings differ from the requested cell in {path}")
        digest = hashlib.sha256((path / "initial_state.json").read_bytes()).hexdigest()
        if opening_hashes.setdefault(row.scenario, digest) != digest:
            raise ValueError(f"The opening state changed across rates for seed {seed}, {row.scenario}")
        rows.at[i, "run_directory"] = str(path.relative_to(root))
    rows.insert(0, "immigration_rate", rate)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    seed_args = parser.add_mutually_exclusive_group(required=True)
    seed_args.add_argument("--seeds", nargs="+", type=int)
    seed_args.add_argument("--random-seeds", type=int, metavar="COUNT", help="Draw distinct random seeds and record them before the run")
    parser.add_argument("--immigration-rates", nargs="+", required=True, type=float,
                        help="Annual potential arrivals as fractions, e.g. 0.03 0.05")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--months", type=int, default=360)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--parallel-batches", type=int, default=1, help="Number of policy comparisons to run concurrently")
    parser.add_argument("--buyout-vs-market", action="store_true", help="Compare the free market and 100% stabilized with buyouts")
    parser.add_argument("--four-policies", action="store_true", help="Use the historical four-policy design")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--save-dir", type=Path)
    args = parser.parse_args()
    seeds = args.seeds
    if args.random_seeds is not None:
        if not 2 <= args.random_seeds < 2**31:
            parser.error("Choose at least two random seeds and fewer than 2^31")
        seeds = SystemRandom().sample(range(1, 2**31), args.random_seeds)
    if min(seeds) < 0 or len(seeds) < 2 or len(set(seeds)) != len(seeds):
        parser.error("Choose at least two distinct nonnegative seeds")
    rates = sorted(args.immigration_rates)
    if len(set(rates)) != len(rates) or any(not 0 <= rate <= 1 for rate in rates):
        parser.error("Choose distinct immigration rates in [0, 1]")
    cfg = load_config(args.config)
    if cfg.run.initial_state_path or cfg.run.initialization != "matching":
        parser.error("A fresh matched city requires an applicant CSV and month-zero matching")
    if min(args.workers, args.months, args.parallel_batches) < 1:
        parser.error("Months, workers and parallel batches must be positive")
    if args.buyout_vs_market and args.four_policies:
        parser.error("Choose only one policy design")
    shares = FOUR_POLICY_SHARES if args.four_policies else STANDARD_TEST_SHARES
    coverage = ["--four-policies"] if args.four_policies else []
    if args.buyout_vs_market:
        shares = {s: shares[s] for s in ("free_market", "buyout_reset")}
        coverage = ["--sweep-coverage", "--scenarios", *shares]
    window = [max(args.months-119, cfg.run.report_burn_in_months+1), args.months]
    print(f"Policies: {', '.join(shares)} | pricing: {cfg.pricing.quote_reference_rule} / {cfg.pricing.opening_decision_rule} | final window: {window}")
    if args.dry_run:
        return
    stamp = datetime.now().strftime("%Y-%m-%d--%H-%M-%S-%f")
    root = (args.save_dir or Path(cfg.run.save_dir)).resolve() / f"seed_sweep_{len(shares)}policies_{stamp}"
    root.mkdir(parents=True)
    paired = len(seeds) == 2 and not args.buyout_vs_market
    manifest = dict(status="running", seeds=seeds, immigration_rates=rates, months=args.months,
                    scenarios=list(shares), final_window=window, quote_reference_rule=cfg.pricing.quote_reference_rule,
                    opening_decision_rule=cfg.pricing.opening_decision_rule,
                    report_burn_in_months=cfg.run.report_burn_in_months, stabilized_shares=shares, source_config=str(args.config.resolve()),
                    population_draw="Applicant ages, groups and incomes redrawn once with each simulation seed",
                    seed_comparison_statistic=("Percent change relative to first seed; CSV also records raw differences"
                                               if paired else "100 * sample standard deviation (ddof=1) / arithmetic mean across seeds"),
                    opening_state_sha256_by_seed_and_policy={}, completed_runs=0)
    write_json(root / "sweep.json", manifest)
    print(f"Sweep: {root}", flush=True)
    env = dict(os.environ, PYTHONHASHSEED="0")
    frames = []
    started = perf_counter()
    try:
        with ThreadPoolExecutor(max_workers=args.parallel_batches) as pool:
            jobs = {}
            for seed in seeds:
                directory = root / f"seed_{seed}"
                inputs, _ = generate(args.config, directory / "inputs", census_spec(**cfg.economy.demographics), seed)
                manifest["opening_state_sha256_by_seed_and_policy"][str(seed)] = {}
                for rate in rates:
                    batch = directory / f"immigration_{100*rate:.8g}pct"
                    command = [sys.executable, "-u", str(PROJECT / "scripts/run_experiments.py"),
                               "--config", str(inputs / "run.toml"), "--seed", str(seed),
                               "--months", str(args.months), "--immigration-rate", str(rate),
                               "--workers", str(args.workers), *coverage, "--save-dir", str(batch)]
                    jobs[pool.submit(subprocess.run, command, check=True, env=env)] = (seed, rate, batch)
            for job in as_completed(jobs):
                job.result()
                seed, rate, batch = jobs[job]
                hashes = manifest["opening_state_sha256_by_seed_and_policy"][str(seed)]
                frames.append(read_batch(batch, root, seed, rate, args.months, hashes, shares))
                summary = pd.concat(frames, ignore_index=True).sort_values(["seed", "immigration_rate", "scenario"])
                summary.to_csv(root / "summary.csv", index=False)
                manifest["completed_runs"] = len(summary)
                write_json(root / "sweep.json", manifest)
                print(f"Verified {len(summary)} policy runs, through seed {seed} at {100*rate:g}%", flush=True)
        if paired:
            save_seed_comparison(summary, seeds, rates, root)
            if args.months >= 120 and args.months > cfg.run.report_burn_in_months:
                first = max(args.months - 119, cfg.run.report_burn_in_months + 1)
                welfare_csv = save_window_tables(summary, seeds, rates, root, first, args.months)
                plot_stacked_welfare(welfare_csv)
                plot_average_rent(root / f"housing_months_{first}_{args.months}.csv")
                plot_free_market_rent_vacancy(summary, root, first, args.months)
        else:
            save_seed_variation(summary, seeds, rates, list(shares), root)
        manifest["status"] = "completed"
    except BaseException:
        manifest["status"] = "failed"
        raise
    finally:
        manifest["elapsed_seconds"] = perf_counter() - started
        write_json(root / "sweep.json", manifest)
    print(f"Saved sweep and paired comparison: {root}", flush=True)


if __name__ == "__main__":
    main()
