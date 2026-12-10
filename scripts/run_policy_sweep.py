"""Run matched three-policy batches across immigration and information settings."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timezone
from itertools import product
import json
from math import floor, isfinite
from pathlib import Path
import sys
from time import perf_counter

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

import pandas as pd
from generate_data import apply_maintenance_settings, generate, make_parser
from rental_abm import __version__
from rental_abm.config import DEFAULT_CONFIG_PATH, SCENARIOS, SWEEP_STABILIZED_SHARES as STABILIZED_SHARES, load_config
from rental_abm.initialization import apply_stabilization_to_opening_city
from rental_abm.reporting import comparison_row
from rental_abm.simulation import Simulation
from rental_abm.storage import write_json
from rental_abm.welfare import PRODUCER_SURPLUS_BASIS

def run_condition(config, city, scenario, rate, score, experiment, batch, source_config):
    applied = replace(config, run=replace(config.run, scenario=scenario,
                                          initial_stabilized_share=STABILIZED_SHARES[scenario]),
                      economy=replace(config.economy, immigration_rate=rate))
    apply_stabilization_to_opening_city(city, applied.run.initial_stabilized_share, applied.run.seed)
    started = perf_counter()
    output = Simulation(applied, city=city).run(source_config=source_config, output_dir=experiment/batch/scenario)
    result = comparison_row(output, perf_counter() - started)
    result.update(immigration_rate=rate, information_score=score, batch=batch,
                  run_directory=output.relative_to(experiment).as_posix())
    return result


def base_settings(config, args, configured_units, experiment):
    data = config.run.data_dir
    if args.units != configured_units:
        target = floor(.6 * args.units + .5)
        generator = make_parser().parse_args(["--output-dir", str(experiment / "inputs"),
                                             "--apartments", str(args.units), "--tenants", str(target),
                                             "--months", str(args.months or config.run.months)])
        if config.run.initial_rent_maintenance_multiplier is not None:
            generator.initial_rent_maintenance_multiplier = config.run.initial_rent_maintenance_multiplier
        apply_maintenance_settings(generator, config.economy)
        data = str(generate(generator))
    return replace(config, run=replace(config.run, data_dir=data, units_per_landlord=args.units_per_landlord,
                                      months=args.months or config.run.months,
                                      seed=config.run.seed if args.seed is None else args.seed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Base TOML configuration")
    source.add_argument("--report-only", type=Path, help="Regenerate reports in a completed experiment from its saved summary")
    parser.add_argument("--units", type=int, help="Override the number of units in the input city")
    parser.add_argument("--units-per-landlord", type=int, help="Override the configured number of units per landlord")
    parser.add_argument("--months", type=int, help="Simulated months (default: 360)")
    parser.add_argument("--surplus-window", nargs=2, type=int, metavar=("FIRST", "LAST"),
                        help="Also report cumulative surplus over these settlement months, including both endpoints")
    parser.add_argument("--seed", type=int, help="Simulation seed (default: 123)")
    parser.add_argument("--save-dir", type=Path, help="Override the configured save directory")
    parser.add_argument("--immigration-rates", type=float, nargs="+", default=[.01, .03, .05, .07],
                        help="Annual potential arrivals as fractions of the opening population")
    parser.add_argument("--information-scores", type=float, nargs="+", default=[.25, .5, .75, 1.],
                        help="Common information scores for tenants and landlords")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=3,
                        help="Concurrent policies within each batch")
    args = parser.parse_args()
    if args.report_only:
        experiment = args.report_only.resolve()
        manifest = json.loads((experiment/"experiment.json").read_text())
        if manifest.get("status") != "completed":
            parser.error("--report-only requires a completed sweep")
        if args.surplus_window is not None:
            if not 1 <= args.surplus_window[0] <= args.surplus_window[1] <= manifest["months"]:
                parser.error("--surplus-window must lie within the simulated settlement months")
            manifest["surplus_window"] = args.surplus_window
        from rental_abm.sweep_reporting import save_sweep_reports
        summary = pd.read_csv(experiment / "summary.csv", float_precision="round_trip")
        if "report_first_month" not in summary:
            # Earlier summaries include settlement months inside the current burn-in.
            rows = [{**row, **comparison_row(experiment / row["run_directory"], row["elapsed_seconds"]),
                     "run_directory": row["run_directory"]} for row in summary.to_dict("records")]
            summary = pd.DataFrame(rows).drop(columns="initial_resident_base_income", errors="ignore")
            summary.to_csv(experiment / "summary.csv", index=False)
        manifest["report_burn_in_months"] = int(summary.report_burn_in_months.iloc[0])
        save_sweep_reports(summary, experiment, manifest)
        print(f"Saved reports in {experiment / 'plots'}")
        return
    source_config = args.config.resolve()
    config = load_config(source_config)
    if args.surplus_window and not 1 <= args.surplus_window[0] <= args.surplus_window[1] <= (args.months or config.run.months):
        parser.error("--surplus-window must lie within the simulated settlement months")
    if config.run.initial_state_path:
        parser.error("--config must use raw city inputs so the sweep can initialize each information score")
    configured_units = len(pd.read_csv(Path(config.run.data_dir)/"apartments.csv", usecols=["id"]))
    if args.units is None:
        args.units = configured_units
    if args.units_per_landlord is None:
        args.units_per_landlord = config.run.units_per_landlord
    if (args.units < 1 or (args.units_per_landlord is not None and args.units_per_landlord < 1)
            or (args.months is not None and args.months < 1)):
        parser.error("units, units-per-landlord and months must be positive")
    if args.seed is not None and args.seed < 0:
        parser.error("seed must be nonnegative")
    for values, name in ((args.immigration_rates, "immigration rates"), (args.information_scores, "information scores")):
        if any(not isfinite(v) or not 0 <= v <= 1 for v in values) or len(set(values)) != len(values):
            parser.error(f"{name} must be distinct fractions in [0, 1]")
    rates, information = sorted(args.immigration_rates), sorted(args.information_scores)
    conditions = list(product(information, rates))
    count = len(SCENARIOS) * len(conditions)
    root = args.save_dir.resolve() if args.save_dir else Path(config.run.save_dir)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    experiment = root / f"policy_sweep_{args.units}_{timestamp}"
    experiment.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    manifest = dict(status="running", package_version=__version__, units=args.units,
                    units_per_landlord=args.units_per_landlord, expected_runs=count,
                    immigration_rates=rates, information_scores=information, stabilized_shares=STABILIZED_SHARES,
                    surplus_window=args.surplus_window,
                    producer_surplus_basis=PRODUCER_SURPLUS_BASIS,
                    source_config=str(source_config), matched_opening_city_by="information_score",
                    batches=[], runs=[], failures=[])
    manifest_path = experiment/"experiment.json"
    write_json(manifest_path, manifest)
    print(f"Started {count} runs in {len(conditions)} three-policy batches\n{experiment}", flush=True)
    rows = []
    try:
        config = base_settings(config, args, configured_units, experiment)
        manifest.update(months=config.run.months, report_burn_in_months=config.run.report_burn_in_months, seed=config.run.seed,
                        surplus_utility_reference=config.economy.surplus_utility_reference,
                        buyout_surplus_accounting=config.economy.buyout_surplus_accounting,
                        income_reference_mode=config.economy.income_reference_mode,
                        monthly_nonhousing_expenses=config.economy.monthly_nonhousing_expenses,
                        suburbs_occupancy_base=config.economy.suburbs_occupancy_base,
                        renovation_valuation_mode=config.economy.renovation_valuation_mode)
        current_score = None
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for number, (score, rate) in enumerate(conditions, 1):
                if current_score != score:
                    economy = replace(config.economy,
                                      tenant_information_rule="uniform", tenant_information_min=score, tenant_information_max=score,
                                      landlord_information_rule="uniform", landlord_information_min=score, landlord_information_max=score)
                    batch_config = replace(config, economy=economy)
                    initial = Simulation(batch_config).city
                    current_score = score
                folder = f"batch_{number:02d}"
                batch = dict(path=folder, immigration_rate=rate, information_score=score, status="running")
                manifest["batches"].append(batch)
                write_json(manifest_path, manifest)
                print(f"Batch {number}/{len(conditions)} | immigration {rate:.2%} | information {score:.2%}", flush=True)
                tasks = {pool.submit(run_condition, batch_config, initial, scenario, rate, score, experiment, folder, source_config):
                         scenario for scenario in SCENARIOS}
                for task in as_completed(tasks):
                    scenario = tasks[task]
                    try:
                        row = task.result()
                    except Exception as exc:
                        manifest["failures"].append(dict(batch=folder, scenario=scenario, error=repr(exc)))
                        batch["status"] = "failed"
                        print(f"Failed {folder} / {scenario}: {exc}", file=sys.stderr, flush=True)
                    else:
                        rows.append(row)
                        manifest["runs"].append(row["run_directory"])
                        pd.DataFrame(rows).sort_values(["immigration_rate", "information_score", "scenario"]).to_csv(
                            experiment/"summary.csv", index=False)
                        print(f"{len(rows)}/{count} complete | {folder} / {scenario} "
                              f"({row['elapsed_seconds']:.1f}s)", flush=True)
                    write_json(manifest_path, manifest)
                if batch["status"] == "running":
                    from rental_abm.policy_comparison import save_matched_accounts
                    completed = [experiment/r["run_directory"] for r in rows if r["batch"] == folder]
                    save_matched_accounts(completed, experiment/folder)
                    batch["status"] = "completed"
                write_json(manifest_path, manifest)
        if rows:
            from rental_abm.sweep_reporting import save_sweep_reports
            save_sweep_reports(pd.DataFrame(rows), experiment, manifest)
        if len(rows) != count:
            raise RuntimeError(f"Completed {len(rows)} of {count} conditions. See {manifest_path} for failures.")
    except BaseException as exc:
        manifest.update(status="failed", error=repr(exc), elapsed_seconds=perf_counter() - started)
        write_json(manifest_path, manifest)
        raise
    manifest.update(status="completed", elapsed_seconds=perf_counter() - started)
    write_json(manifest_path, manifest)
    write_json(root/"latest_policy_sweep.json", dict(experiment_directory=str(experiment),
                                                    completed_runs=len(rows), summary=str(experiment/"summary.csv")))
    print(f"Saved {len(rows)} conditions to {experiment} ({manifest['elapsed_seconds']:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
