"""Sweep the standard five policies across immigration rates and information scores."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime
from itertools import groupby, product
import json
from math import floor, isfinite
from multiprocessing import get_context
from pathlib import Path
import pickle
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

import pandas as pd
from generate_data import DEFAULT_OCCUPANCY, apply_stock_settings, generate, make_parser
from run_experiments import (available_cpus, comparison_config, parse_experiment_args,
                             run_policy, worker_thread_defaults)
from rental_abm import __version__
from rental_abm.config import STANDARD_TEST_SHARES, SWEEP_STABILIZED_SHARES
from rental_abm.demographics import census_spec
from rental_abm.information import fixed_information_scores
from rental_abm.policy_comparison import save_matched_accounts
from rental_abm.reporting import comparison_row
from rental_abm.simulation import Simulation
from rental_abm.storage import create_output_directory, json_safe, write_json
from rental_abm.welfare import PRODUCER_SURPLUS_BASIS


def run_condition(config, city, scenario, rate, score, experiment, batch, source_config, share=None, *, profile_workers=False):
    if share is None:
        share = STANDARD_TEST_SHARES[scenario]
    applied = replace(config, run=replace(config.run, scenario=scenario, initial_stabilized_share=share),
                      economy=replace(config.economy, immigration_rate=rate))
    output, elapsed = run_policy(applied, city, share, source_config, experiment / batch / scenario,
                                 profile_workers=profile_workers)
    if json.loads((output / "config_resolved.json").read_text()) != json_safe(applied.as_dict()):
        raise ValueError(f"Archived model settings differ from the requested sweep condition in {output}")
    result = comparison_row(output, elapsed)
    result.update(immigration_rate=rate, information_score=score, batch=batch,
                  run_directory=output.relative_to(experiment).as_posix())
    return result


def resized_city_inputs(config, units, households, output):
    """Change stock and roster counts while retaining the selected city's generation recipe."""
    data = Path(config.run.data_dir)
    generator = make_parser().parse_args(["--output-dir", str(output)])
    recipe_path = data / "generation_parameters.json"
    recipe = json.loads(recipe_path.read_text()) if recipe_path.is_file() else {}
    for field, value in recipe.items():
        if field != "output_dir" and field in vars(generator):
            setattr(generator, field, value)
    generator.neighborhoods = len(pd.read_csv(data / "neighborhoods.csv", usecols=["id"]))
    generator.apartments, generator.tenants, generator.occupancy = units, households, None
    generator.months = config.run.months
    apply_stock_settings(generator, config)
    demographics = {"income_means": generator.group_income_means, **recipe.get("demographic_spec", {}),
                    **config.economy.demographics}
    spec = census_spec(**demographics)
    generator.group_income_means = spec.income_means
    return generate(generator, demographic_spec=spec)


def run_from_opening(config, snapshot, scenario, rate, score, experiment, batch, source_config, share, *, profile_workers=False):
    # Only read the private snapshot just written by this sweep's coordinator.
    with snapshot.open("rb") as stream:
        city = pickle.load(stream)
    return run_condition(config, city, scenario, rate, score, experiment, batch, source_config, share,
                         profile_workers=profile_workers)


def submit_sweep(pool, config, manifest, experiment, source_config, scratch, *, profile_workers=False):
    tasks = {}
    by_score = groupby(manifest["batches"], key=lambda batch: batch["information_score"])
    for index, (score, batches) in enumerate(by_score):
        economy = fixed_information_scores(config.economy, tenant=score, landlord=score)
        condition = replace(config, economy=economy,
                            run=replace(config.run, reassign_information_roles=("tenant", "landlord")))
        snapshot = scratch / f"opening_{index}.pkl"
        try:
            with snapshot.open("wb") as stream:
                pickle.dump(Simulation(condition).city, stream, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as exc:
            for batch in batches:
                batch["status"] = "failed"
            manifest["failures"].append(dict(information_score=score, stage="initialization", error=repr(exc)))
            print(f"Failed initialization at information score {score:g}: {exc}", file=sys.stderr, flush=True)
            continue
        for batch in batches:
            for scenario, share in manifest["stabilized_shares"].items():
                future = pool.submit(run_from_opening, condition, snapshot, scenario, batch["immigration_rate"],
                                     score, experiment, batch["path"], source_config, share, profile_workers=profile_workers)
                tasks[future] = (batch, scenario)
            batch["status"] = "submitted"
    return tasks


def save_batch_reports(paths, folder, window):
    from rental_abm.plotting import plot_comparison
    save_matched_accounts(paths, folder)
    plot_comparison(paths, folder / "plots", surplus_window=window)


def main(*, response_surface=False, single_surface=None):
    single = single_surface is not None
    response_surface = response_surface or single
    description = ("Compare policies on a 3D social-welfare surface over immigration and information."
                   if response_surface else __doc__)
    parser = argparse.ArgumentParser(description=description)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--config", type=Path, help="Use the model settings from this city TOML")
    source.add_argument("--report-only", type=Path, help="Regenerate reports in a completed experiment from its saved summary")
    parser.add_argument("--units", type=int, help="Override the number of units in the input city")
    parser.add_argument("--units-per-landlord", type=int, help="Override the configured number of units per landlord")
    parser.add_argument("--months", type=int, help="Simulated months (default: 360)")
    parser.add_argument("--surplus-window", nargs=2, type=int, metavar=("FIRST", "LAST"),
                        help="Also report cumulative surplus over these settlement months, including both endpoints")
    parser.add_argument("--seed", type=int, help="Override the standard comparison or supplied TOML seed")
    parser.add_argument("--save-dir", type=Path, help="Override the configured save directory")
    parser.add_argument("--immigration-rates", type=float, nargs="+",
                        default=[.05, .06, .07, .08, .09] if response_surface else [.01, .03, .05, .07],
                        help="Annual potential arrivals as fractions of the opening population")
    parser.add_argument("--information-scores", type=float, nargs="+", default=[.25, .5, .75, 1.],
                        help="Common information scores for tenants and landlords")
    if single:
        parser.add_argument("--scenario", dest="scenarios", nargs=1, choices=STANDARD_TEST_SHARES,
                            help="Select one standard policy with its standard coverage")
        parser.set_defaults(**single_surface)
    else:
        parser.add_argument("--scenarios", nargs="+", choices=STANDARD_TEST_SHARES,
                            default=list(SWEEP_STABILIZED_SHARES) if response_surface else None,
                            help="Select a subset of the five standard policies, retaining their respective coverage")
    worker_default = "up to ten available CPUs" if response_surface else "the available CPU count"
    parser.add_argument("--workers", type=int,
                        help=f"Worker processes across the grid. Defaults to {worker_default}. An explicit value can oversubscribe them.")
    parser.add_argument("--profile-workers", action="store_true", help="Save a performance.pstats call profile for each policy condition")
    parser.add_argument("--dry-run", action="store_true", help="Preview the resolved sweep without initializing cities or writing results")
    args = parser.parse_args()
    if args.report_only:
        if args.dry_run:
            parser.error("Choose --report-only or --dry-run")
        experiment = args.report_only.resolve()
        manifest = json.loads((experiment/"experiment.json").read_text())
        if manifest.get("status") != "completed":
            parser.error("--report-only requires a completed sweep")
        if response_surface:
            manifest["response_surface"] = True
        if args.surplus_window is not None:
            if not 1 <= args.surplus_window[0] <= args.surplus_window[1] <= manifest["months"]:
                parser.error("--surplus-window must lie within the simulated settlement months")
            manifest["surplus_window"] = args.surplus_window
        from rental_abm.sweep_reporting import save_sweep_reports
        summary = pd.read_csv(experiment / "summary.csv", float_precision="round_trip")
        if single:
            from rental_abm.sweep_reporting import save_welfare_surface
            save_welfare_surface(summary, experiment, manifest)
            print(f"Saved welfare surface in {experiment}")
            return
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
    # Use the standard launcher's resolver so future changes to the comparison
    # defaults also reach sweeps. Grid values override only their own dimensions.
    model_args = []
    for option in ("config", "months", "seed"):
        value = getattr(args, option)
        if value is not None:
            model_args.extend([f"--{option}", str(value)])
    comparison_parser, comparison, _ = parse_experiment_args(model_args)
    if (args.months is not None and args.months < 1) or (args.seed is not None and args.seed < 0):
        parser.error("months must be positive and seed must be nonnegative")
    config, _ = comparison_config(comparison_parser, comparison)
    source_config = comparison.config.resolve()
    if args.surplus_window and not 1 <= args.surplus_window[0] <= args.surplus_window[1] <= config.run.months:
        parser.error("--surplus-window must lie within the simulated settlement months")
    if config.run.initial_state_path:
        parser.error("--config must use raw city inputs so the sweep can initialize each information score")
    configured_units = len(pd.read_csv(Path(config.run.data_dir)/"apartments.csv", usecols=["id"]))
    if args.units is None:
        args.units = configured_units
    if args.units_per_landlord is None:
        args.units_per_landlord = config.run.units_per_landlord
    if (args.units < 1 or (args.units_per_landlord is not None and args.units_per_landlord < 1)
            or (args.workers is not None and args.workers < 1)):
        parser.error("units, units-per-landlord and workers must be positive")
    for values, name in ((args.immigration_rates, "immigration rates"), (args.information_scores, "information scores")):
        if any(not isfinite(v) or not 0 <= v <= 1 for v in values) or len(set(values)) != len(values):
            parser.error(f"{name} must be distinct fractions in [0, 1]")
    rates, information = sorted(args.immigration_rates), sorted(args.information_scores)
    if response_surface:
        if len(rates) < 2 or len(information) < 2:
            parser.error("A response surface requires at least two rates and two information scores")
        first, last = args.surplus_window or (1, config.run.months)
        first = max(first, config.run.report_burn_in_months + 1)
        if first > last:
            parser.error("A response surface needs at least one month after the settling period")
    policies = args.scenarios or comparison.scenarios
    if len(policies) != len(set(policies)):
        parser.error("Choose each policy once")
    shares = {policy: comparison.policy_shares[policy] for policy in policies}
    batches = [dict(path=f"batch_{n:02d}", information_score=score, immigration_rate=rate, status="pending")
               for n, (score, rate) in enumerate(product(information, rates), 1)]
    count = len(policies) * len(batches)
    cpus = available_cpus()
    worker_limit = min(count, 61) if sys.platform == "win32" else count
    default_workers = min(10, cpus) if response_surface else cpus
    workers = min(args.workers or default_workers, worker_limit)
    arrivals = pd.read_csv(Path(config.run.data_dir) / "tenants.csv", usecols=["arrival_month"])
    households = int(arrivals.arrival_month.eq(0).sum())
    if args.units != configured_units:
        occupancy = households / configured_units if configured_units else DEFAULT_OCCUPANCY
        households = floor(occupancy * args.units + .5)
    config = replace(config, run=replace(config.run, units_per_landlord=args.units_per_landlord))
    config.validate()
    print(f"{count} runs | policies × immigration rates × information scores: {len(policies)} × {len(rates)} × {len(information)} | "
          f"{workers} workers across batches ({cpus} available CPUs)")
    print(f"{args.units} opening rentals | {config.run.reserve_units_per_initial_unit * args.units} reserve units | "
          f"{households} opening households | {config.run.months} months | seed {config.run.seed} | {config.pricing.vacancy_belief_rule}")
    print("Policies: " + ", ".join(f"{s} ({share:.0%})" for s, share in shares.items()))
    print(f"Landlord pricing: {config.pricing.quote_reference_rule} / {config.pricing.opening_decision_rule}")
    if config.economy.conversion_only_reserves and config.run.reserve_units_per_initial_unit:
        print(f"Reserve reviews every {config.economy.reserve_appraisal_interval_months} months | monthly investment order: {config.economy.investment_priority} | funding: {config.economy.capital_allocation_rule}")
    print("Annual immigration: " + ", ".join(f"{100*r:g}%" for r in rates))
    print("Tenant and landlord information: " + ", ".join(f"{100*s:g}%" for s in information), flush=True)
    if response_surface:
        print(f"Welfare surface: one panel per policy, cumulative consumer + producer surplus in months {first}–{last}", flush=True)
    if args.dry_run:
        return
    root = args.save_dir.resolve() if args.save_dir else Path(config.run.save_dir)
    timestamp = datetime.now().strftime("%Y-%m-%d--%H-%M-%S")
    prefix = "parametric_study" if response_surface else "policy_sweep"
    if single:
        prefix = "welfare_surface"
        name = f"{prefix}_{policies[0]}_{count}runs_{timestamp}"
    else:
        name = f"{prefix}_{args.units}_{len(policies)}policies_{timestamp}"
    experiment = create_output_directory(root, name)
    started = perf_counter()
    manifest = dict(status="running", package_version=__version__, units=args.units,
                    units_per_landlord=args.units_per_landlord, expected_runs=count,
                    immigration_rates=rates, information_scores=information, scenarios=policies, stabilized_shares=shares,
                    workers=workers, available_cpus=cpus, requested_workers=args.workers,
                    vacancy_belief_rule=config.pricing.vacancy_belief_rule,
                    quote_reference_rule=config.pricing.quote_reference_rule, opening_decision_rule=config.pricing.opening_decision_rule,
                    condition_upside_weight=config.pricing.condition_upside_weight,
                    reserve_appraisal_interval_months=config.economy.reserve_appraisal_interval_months,
                    investment_priority=config.economy.investment_priority,
                    capital_allocation_rule=config.economy.capital_allocation_rule,
                    surplus_window=args.surplus_window,
                    producer_surplus_basis=PRODUCER_SURPLUS_BASIS,
                    source_config=str(source_config), matched_opening_city_by="information_score",
                    batch_comparison_plots="standard", batches=batches, runs=[], completed_runs=0, failures=[])
    if args.profile_workers:
        manifest["worker_profile_file"] = "performance.pstats"
    if response_surface:
        manifest["response_surface"] = True
    if single:
        manifest.update(scenario=policies[0], stabilized_share=shares[policies[0]], batch_comparison_plots=None)
    manifest_path = experiment/"experiment.json"
    write_json(manifest_path, manifest)
    print(f"Saving sweep in {experiment}", flush=True)
    records = {}
    try:
        if args.units != configured_units:
            inputs = resized_city_inputs(config, args.units, households, experiment / "inputs")
            config = replace(config, run=replace(config.run, data_dir=str(inputs)))
        manifest.update(months=config.run.months, report_burn_in_months=config.run.report_burn_in_months, seed=config.run.seed,
                        surplus_utility_reference=config.economy.surplus_utility_reference,
                        buyout_surplus_accounting=config.economy.buyout_surplus_accounting,
                        income_reference_mode=config.economy.income_reference_mode,
                        monthly_nonhousing_expenses=config.economy.monthly_nonhousing_expenses,
                        suburbs_occupancy_base=config.economy.suburbs_occupancy_base,
                        renovation_valuation_mode=config.economy.renovation_valuation_mode)
        write_json(manifest_path, manifest)
        order = [(batch["path"], scenario) for batch in batches for scenario in policies]
        with (TemporaryDirectory(prefix="openings_", dir=experiment) as scratch,
              worker_thread_defaults(), ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool):
            tasks = submit_sweep(pool, config, manifest, experiment, source_config, Path(scratch),
                                 profile_workers=args.profile_workers)
            write_json(manifest_path, manifest)
            reports = {}
            for task in as_completed(tasks):
                batch, scenario = tasks[task]
                folder = batch["path"]
                try:
                    row = task.result()
                except Exception as exc:
                    batch["status"] = "failed"
                    manifest["failures"].append(dict(batch=folder, scenario=scenario, error=repr(exc)))
                    print(f"Failed {folder} / {scenario}: {exc}", file=sys.stderr, flush=True)
                else:
                    records[folder, scenario] = row
                    ordered = [records[key] for key in order if key in records]
                    manifest["runs"] = [r["run_directory"] for r in ordered]
                    manifest["completed_runs"] = len(ordered)
                    pd.DataFrame(ordered).sort_values(["immigration_rate", "information_score"], kind="stable").to_csv(
                        experiment / "summary.csv", index=False)
                    print(f"{len(ordered)}/{count} complete | {folder} / {scenario} ({row['elapsed_seconds']:.1f}s)", flush=True)
                    if single:
                        # Simulation.run already produced the individual figures.
                        batch["status"] = "completed"
                    elif all((folder, policy) in records for policy in policies):
                        paths = [experiment / records[folder, policy]["run_directory"] for policy in policies]
                        batch["status"] = "reporting"
                        reports[pool.submit(save_batch_reports, paths, experiment / folder, args.surplus_window)] = batch
                write_json(manifest_path, manifest)
            for task in as_completed(reports):
                batch = reports[task]
                try:
                    task.result()
                    batch["status"] = "completed"
                except Exception as exc:
                    batch["status"] = "failed"
                    manifest["failures"].append(dict(batch=batch["path"], report="batch_reports", error=repr(exc)))
                write_json(manifest_path, manifest)
        if manifest["failures"] or len(records) != count:
            raise RuntimeError(f"Completed {len(records)}/{count} policy runs. See {manifest_path} for failures.")
        from rental_abm.sweep_reporting import save_sweep_reports, save_welfare_surface
        summary = pd.DataFrame([records[key] for key in order])
        if single:
            save_welfare_surface(summary, experiment, manifest)
        else:
            save_sweep_reports(summary, experiment, manifest, batch_plots=False)
    except BaseException as exc:
        manifest.update(status="failed", error=repr(exc), elapsed_seconds=perf_counter() - started)
        write_json(manifest_path, manifest)
        raise
    manifest.update(status="completed", elapsed_seconds=perf_counter() - started)
    write_json(manifest_path, manifest)
    write_json(root/f"latest_{prefix}.json", dict(experiment_directory=str(experiment),
                                                  completed_runs=len(records), summary=str(experiment/"summary.csv")))
    print(f"Saved {len(records)} conditions to {experiment} ({manifest['elapsed_seconds']:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
