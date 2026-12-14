"""Compare the five standard policies across immigration rates at 50% information."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from multiprocessing import get_context
from pathlib import Path
from time import perf_counter

import pandas as pd

import run_experiments as standard
from rental_abm import __version__
from rental_abm.config import STANDARD_TEST_SHARES
from rental_abm.storage import create_output_directory, write_json


RATES = (.04, .06, .08, .10, .12)
INFORMATION = .50


def comparison_args(rate, workers):
    return ["--standard-test", "--immigration-rate", str(rate), "--workers", str(workers),
            "--tenant-information", str(INFORMATION), "--landlord-information", str(INFORMATION)]


def run_rate(root, rate, workers):
    # Each comparison has its own five-policy folder. Only the parent writes the
    # experiment index, so two simultaneous comparisons cannot overwrite it.
    args = comparison_args(rate, workers) + ["--save-dir", str(root)]
    return standard.main(args, publish_latest=False)


def report(root):
    from rental_abm.sweep_reporting import save_grouped_surplus

    manifest = json.loads((root / "experiment.json").read_text())
    tables = []
    for rate in manifest["immigration_rates"]:
        folder = root / manifest["comparisons"][str(rate)]
        batch = json.loads((folder / "experiment.json").read_text())
        if (batch["status"] != "completed" or batch["immigration_rate"] != rate
                or batch["stabilized_shares"] != manifest["stabilized_shares"]
                or batch["base_seed"] != manifest["seed"] or batch["months"] != manifest["months"]
                or batch["report_burn_in_months"] != manifest["report_burn_in_months"]):
            raise ValueError(f"Inconsistent comparison in {folder}")
        rows = pd.read_csv(folder / "summary.csv", float_precision="round_trip")
        rows["run_directory"] = [f"{folder.name}/{child}" for child in rows.run_directory]
        rows["immigration_rate"] = rate
        rows["information_score"] = manifest["information_score"]
        tables.append(rows)
    summary = pd.concat(tables, ignore_index=True)
    save_grouped_surplus(summary, root, manifest)
    summary.to_csv(root / "summary.csv", index=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Check all five configurations without running")
    mode.add_argument("--report-only", type=Path, help="Rebuild the grouped charts from an experiment folder")
    parser.add_argument("--save-dir", type=Path, help="Directory in which to create experiment 1")
    parser.add_argument("--workers", type=int, default=min(10, standard.available_cpus()),
                        help="Total simulation worker budget across comparisons (default up to 10)")
    args = parser.parse_args(argv)
    if args.report_only:
        report(args.report_only.resolve())
        return
    if args.workers < 1:
        parser.error("--workers must be positive")
    workers = min(args.workers, len(STANDARD_TEST_SHARES))
    parallel = min(len(RATES), args.workers // workers)
    resolver, settings, _ = standard.parse_experiment_args(comparison_args(RATES[0], workers))
    config, _ = standard.comparison_config(resolver, settings)
    print(f"Experiment 1 | {len(RATES) * len(settings.scenarios)} runs | "
          f"{parallel} comparisons at once × {workers} simulation workers | "
          f"tenant and landlord information {INFORMATION:.0%}", flush=True)
    if args.dry_run:
        for rate in RATES:
            standard.main(comparison_args(rate, workers) + ["--dry-run"])
        return
    parent = args.save_dir.resolve() if args.save_dir else Path(config.run.save_dir)
    root = create_output_directory(parent, "experiment 1")
    print(f"Saving in {root}", flush=True)
    started = perf_counter()
    manifest = dict(status="running", package_version=__version__, seed=config.run.seed,
                    months=config.run.months, report_burn_in_months=config.run.report_burn_in_months,
                    immigration_rates=RATES, information_score=INFORMATION, stabilized_shares=settings.policy_shares,
                    workers=parallel * workers, comparisons={})
    index = root / "experiment.json"
    write_json(index, manifest)
    try:
        with (standard.worker_thread_defaults(),
              ProcessPoolExecutor(max_workers=parallel, mp_context=get_context("spawn")) as pool):
            jobs = {pool.submit(run_rate, root, rate, workers): rate for rate in RATES}
            errors = {}
            for future in as_completed(jobs):
                rate = jobs[future]
                try:
                    manifest["comparisons"][str(rate)] = future.result().name
                except Exception as exc:
                    errors[str(rate)] = repr(exc)
                    manifest["failures"] = errors
                write_json(index, manifest)
            if errors:
                raise RuntimeError(f"Comparison failures in {root}: {errors}")
        report(root)
    except BaseException as exc:
        manifest.update(status="failed", error=repr(exc))
        raise
    else:
        manifest["status"] = "completed"
    finally:
        manifest["elapsed_seconds"] = perf_counter() - started
        write_json(index, manifest)
    print(f"Saved {root} in {manifest['elapsed_seconds'] / 60:.1f} minutes", flush=True)


if __name__ == "__main__":
    main()
