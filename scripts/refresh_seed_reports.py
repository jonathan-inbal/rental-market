"""Refresh a completed seed sweep from saved histories, without advancing the model."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pandas as pd
from run_seed_sweep import read_batch
from rental_abm.calibration import save_calibration
from rental_abm.config import load_saved_config
from rental_abm.forecast_diagnostics import logged_profit_offers, save_profit_scores
from rental_abm.plotting import plot_run, plot_comparison
from rental_abm.policy_comparison import save_matched_accounts, save_paired_intervals
from rental_abm.reporting import comparison_row, report_window
from rental_abm.seed_comparison import (plot_average_rent, plot_free_market_rent_vacancy, plot_stacked_welfare, save_seed_comparison,
                                       save_seed_variation, save_window_tables)
from rental_abm.storage import write_json
from rental_abm.welfare import save_welfare


def refresh_run(path):
    config = load_saved_config(path)
    if config.components.consumption == "income_budget" and config.components.utility in ("log_housing", "income_sensitive"):
        totals = save_welfare(path, config, write_monthly=not (path / "monthly_surplus.csv").is_file())
        write_json(path / "welfare_totals.json", totals)
    if config.economy.utility_quality_reference is not None:
        save_calibration(path)
    elif (path / "landlord_profit_forecast_errors.csv").is_file():
        save_profit_scores(path, logged_profit_offers(path), config.pricing.opening_horizon_months,
                           config.economy.annual_discount_rate, config.run.months)
    plot_run(path)
    meta = json.loads((path / "manifest.json").read_text())
    if "error" in meta:
        meta["previous_reporting_error"] = meta.pop("error")
    plots = path / "plots"
    window = report_window(config.run.report_burn_in_months, config.run.months)
    meta.update(**window, status="completed", visualization_status="completed",
                reports_updated_at=datetime.now(timezone.utc).isoformat(),
                plots=sorted("plots/" + f.name for f in plots.iterdir() if f.suffix in (".png", ".pdf")),
                plot_data=sorted("plots/" + f.name for f in plots.glob("*.csv")))
    if (plots / "neighborhood_composition.csv").exists():
        meta["neighborhood_composition"] = "plots/neighborhood_composition.csv"
    write_json(path / "manifest.json", meta)


def refresh_sweep(root, workers):
    manifest = json.loads((root / "sweep.json").read_text())
    if manifest["status"] == "running":
        raise ValueError("Wait for the sweep to finish before refreshing its reports")
    seeds, rates, shares = manifest["seeds"], manifest["immigration_rates"], manifest["stabilized_shares"]
    expected = set(product(seeds, rates, shares))
    runs = {}
    for f in root.glob("seed_*/immigration_*/comparison_*/*/config_resolved.json"):
        path = f.parent
        cfg = json.loads(f.read_text())
        meta = json.loads((path / "manifest.json").read_text())
        key = cfg["run"]["seed"], cfg["economy"]["immigration_rate"], cfg["run"]["scenario"]
        if (meta.get("simulation_status") != "completed" or meta["last_completed_month"] != manifest["months"]
                or cfg["run"]["initial_stabilized_share"] != shares[key[2]] or key in runs):
            raise ValueError(f"Missing or inconsistent completed simulation in {path}")
        runs[key] = path
    if set(runs) != expected:
        raise ValueError("Saved simulations do not cover the requested grid")
    paths = [runs[k] for k in product(seeds, rates, shares)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, _ in enumerate(pool.map(refresh_run, paths), 1):
            print(f"Updated reports for {i}/{len(paths)} runs", flush=True)
    refresh_sweep_tables(root, manifest, runs)


def refresh_sweep_tables(root, manifest, runs):
    seeds, rates, shares = manifest["seeds"], manifest["immigration_rates"], manifest["stabilized_shares"]
    paths = [runs[k] for k in product(seeds, rates, shares)]
    records = []
    for path in paths:
        meta = json.loads((path.parent / "experiment.json").read_text())
        elapsed = meta["run_elapsed_seconds"].get(path.name)
        records.append({**comparison_row(path, elapsed), "immigration_rate": meta["immigration_rate"],
                        "run_directory": str(path.relative_to(root))})
    rows = pd.DataFrame(records).sort_values(["seed", "immigration_rate", "scenario"])
    windows = rows[["report_burn_in_months", "months"]].drop_duplicates()
    if len(windows) != 1:
        raise ValueError("The seed sweep must have a shared reporting window")
    burn_in, horizon = map(int, windows.iloc[0])
    window = report_window(burn_in, horizon)
    for directory, group in rows.groupby(rows.run_directory.map(lambda p: (root / p).parent)):
        subset = group.drop(columns="immigration_rate").assign(run_directory=group.run_directory.map(lambda p: Path(p).name))
        subset.to_csv(directory / "summary.csv", index=False)
        meta = json.loads((directory / "experiment.json").read_text())
        for seed in subset.seed.unique():
            seed_folder = directory / f"seed_{seed}"
            seed_folder.mkdir(exist_ok=True)
            if "free_market" in meta["scenarios"] and not (seed_folder / "matched_monthly_accounts.csv").is_file():
                save_matched_accounts([directory / p for p in subset.loc[subset.seed.eq(seed), "run_directory"]], seed_folder)
            for path in seed_folder.rglob("matched_monthly_accounts.csv"):
                # Matched accounts have already valued each cohort's complete history.
                # A previously shortened file cannot recover months from a broader window.
                accounts = pd.read_csv(path, float_precision="round_trip")
                expected = list(range(burn_in + 1, horizon + 1))
                for policy in accounts.policy.unique():
                    observed = accounts.loc[accounts.policy.eq(policy) & accounts.month.gt(burn_in), "month"]
                    if sorted(observed) != expected:
                        raise ValueError(f"Missing matched accounts for {policy} in {path}")
                accounts.loc[accounts.month.gt(burn_in)].to_csv(path, index=False)
        save_paired_intervals(subset, directory, meta["scenarios"][0])
        plot_comparison([directory / p for p in subset.run_directory], directory / "plots")
        meta.update(**window, runs=subset.run_directory.tolist(), status="completed")
        write_json(directory / "experiment.json", meta)
        write_json(directory.parent / "latest_comparison.json", dict(experiment_directory=str(directory),
                   package_version=meta["package_version"], source_config=meta["source_config"],
                   summary=str(directory / "summary.csv"), plots=str(directory / "plots")))
    hashes = {str(seed): {} for seed in seeds}
    for seed, rate in product(seeds, rates):
        batch = runs[seed, rate, next(iter(shares))].parent.parent
        read_batch(batch, root, seed, rate, horizon, hashes[str(seed)], shares)
    rows.to_csv(root / "summary.csv", index=False)
    seeds, rates, policies = manifest["seeds"], manifest["immigration_rates"], list(manifest["stabilized_shares"])
    if len(seeds) == 2 and len(policies) == 4:
        save_seed_comparison(rows, seeds, rates, root)
        if horizon >= 120 and horizon > burn_in:
            first = max(burn_in + 1, horizon - 119)
            plot_stacked_welfare(save_window_tables(rows, seeds, rates, root, first, horizon))
            plot_average_rent(root / f"housing_months_{first}_{horizon}.csv")
            plot_free_market_rent_vacancy(rows, root, first, horizon)
    else:
        policies.sort(key=lambda p: (p != "free_market", p))
        save_seed_variation(rows, seeds, rates, policies, root)
    manifest.update(**window, completed_runs=len(rows), status="completed", opening_state_sha256_by_seed_and_policy=hashes,
                    reports_updated_at=datetime.now(timezone.utc).isoformat())
    write_json(root / "sweep.json", manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("workers must be positive")
    refresh_sweep(args.sweep.resolve(), args.workers)
