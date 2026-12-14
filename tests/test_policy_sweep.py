"""Check sweep dispatch and saved settings without advancing the simulation."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from functools import partial
from io import StringIO
import json
from multiprocessing import get_context
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd
from common import ROOT
from rental_abm.config import DEFAULT_CONFIG_PATH, STANDARD_TEST_SHARES, load_config
from rental_abm.storage import json_safe, write_json

sys.path.insert(0, str(ROOT / "scripts"))
import run_experiments as comparison
import run_parametric_study as study
import run_policy_sweep as sweep
import run_welfare_surface as surface


def opening_fixture(cfg):
    units = {str(i): SimpleNamespace(stabilized=False) for i in range(4)}
    return SimpleNamespace(city=SimpleNamespace(apartments=units, reserve_apartments={}, initial_market_rents=[],
                           initialization_events=[], score=cfg.economy.tenant_information_min, visits=0))


class FrozenPolicy:
    first_job = None

    def __init__(self, cfg, *, city):
        self.cfg = cfg
        self.city = city

    def run(self, *, source_config, output_dir):
        if FrozenPolicy.first_job is not None:
            # No worker can take a second job before every other worker enters its first.
            FrozenPolicy.first_job.wait(timeout=60)
            FrozenPolicy.first_job = None
        self.city.visits += 1
        path = output_dir / "frozen"
        path.mkdir(parents=True)
        write_json(path / "config_resolved.json", self.cfg.as_dict())
        write_json(path / "observed.json", dict(scenario=self.cfg.run.scenario, pid=os.getpid(), visits=self.city.visits,
                   opening_score=self.city.score, designations=[u.stabilized for u in self.city.apartments.values()]))
        return path


def frozen_row(path, elapsed):
    return dict(**json.loads((path / "observed.json").read_text()), elapsed_seconds=elapsed)


def install_frozen_worker(barrier):
    FrozenPolicy.first_job = barrier
    comparison.Simulation = FrozenPolicy
    sweep.comparison_row = frozen_row


def record_batch_inputs(paths, folder, window):
    write_json(folder / "report_inputs.json", [p.parent.name for p in paths])


class PolicySweepTests(unittest.TestCase):
    def test_single_policy_surface_defaults_and_overrides(self):
        with TemporaryDirectory() as root, patch.object(sweep, "available_cpus", return_value=10), \
                patch.object(sweep, "Simulation", side_effect=AssertionError("preview initialized a city")):
            for flags, expected in [
                ([], ["30 runs", "1 × 6 × 5", "10 workers", "360 months | seed 73129",
                      "Policies: buyout_reset (100%)", "3%, 5%, 7%, 9%, 11%, 13%",
                      "20%, 40%, 60%, 80%, 100%", "months 121–360"]),
                (["--scenario", "free_market", "--immigration-rates", ".03", ".09",
                  "--information-scores", ".2", ".6", "--surplus-window", "241", "360"],
                 ["4 runs", "Policies: free_market (0%)", "months 241–360"]),
            ]:
                output = StringIO()
                with patch.object(sys, "argv", ["surface", "--dry-run", "--save-dir", root, *flags]), \
                        redirect_stdout(output):
                    surface.main()
                for part in expected:
                    self.assertIn(part, output.getvalue())
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_parametric_study_previews_requested_grid_and_accepts_overrides(self):
        cases = [
            ([], ("60 runs", "10 workers", "900 opening rentals | 900 reserve units",
                  "360 months | seed 73129", "free_market (0%), stabilized (50%), buyout_reset (100%)",
                  "5%, 6%, 7%, 8%, 9%", "25%, 50%, 75%, 100%", "months 121–360")),
            (["--scenarios", "stabilized", "--workers", "2", "--seed", "12", "--months", "240",
              "--immigration-rates", ".055", ".08", "--information-scores", ".1", ".9",
              "--surplus-window", "200", "220"],
             ("4 runs", "2 workers", "240 months | seed 12", "stabilized (50%)", "5.5%, 8%",
              "10%, 90%", "months 200–220")),
        ]
        with TemporaryDirectory() as temp, patch.object(sweep, "available_cpus", return_value=10), \
                patch.object(sweep, "Simulation", side_effect=AssertionError("preview initialized a city")):
            for flags, expected in cases:
                out = StringIO()
                with patch.object(sys, "argv", ["study", "--dry-run", "--save-dir", temp, *flags]), redirect_stdout(out):
                    study.main()
                for text in expected:
                    self.assertIn(text, out.getvalue())
            for flags in (["--information-scores", ".5"], ["--months", "120"]):
                with patch.object(sys, "argv", ["study", "--save-dir", temp, *flags]), \
                        redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    study.main()
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_preview_resolves_default_custom_and_single_cell_without_creating_output(self):
        cases = [([], "80 runs", "10 workers", "360 months | seed 73129"),
                 (["--workers", "12"], "80 runs", "12 workers", "360 months | seed 73129"),
                 (["--immigration-rates", ".11", "--information-scores", ".4", "--workers", "50"],
                  "5 runs", "5 workers", "360 months | seed 73129"),
                 (["--config", str(ROOT / "configs/demo.toml"), "--workers", "2", "--scenarios", "free_market"],
                  "16 runs", "2 workers", "36 months | seed 123")]
        with TemporaryDirectory() as temp, patch.object(sweep, "available_cpus", return_value=10):
            for flags, count, workers, settings in cases:
                output = StringIO()
                with patch.object(sys, "argv", ["sweep", "--dry-run", "--save-dir", temp, *flags]), \
                        redirect_stdout(output), patch.object(sweep, "Simulation") as sim:
                    sweep.main()
                for expected in (count, workers, settings):
                    self.assertIn(expected, output.getvalue())
                sim.assert_not_called()
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_scaled_inputs_preserve_recipe_and_model_parameters(self):
        original = load_config(DEFAULT_CONFIG_PATH)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy(Path(original.run.data_dir) / "neighborhoods.csv", root)
            recipe = dict(seed=77, min_quality=4.25, max_quality=4.25, operating_cost=137,
                          central_desirability=6.5, initial_rent_maintenance_multiplier=5, initial_rent_mode="maintenance_multiple",
                          initial_rent_condition_premium=12., occupancy=.6)
            write_json(root / "generation_parameters.json", recipe)
            cfg = replace(original, run=replace(original.run, data_dir=str(root)),
                          economy=replace(original.economy, demographics=dict(pop_dist=[1, 0, 0, 0],
                                          income_means=[6200, 5000, 5000, 5000])))
            folder = sweep.resized_city_inputs(cfg, 37, 30, root / "inputs")
            settings = json.loads((folder / "generation_parameters.json").read_text())
            self.assertEqual((settings["seed"], settings["operating_cost"], settings["initial_rent_maintenance_multiplier"]),
                             (77, 137, 2))
            self.assertEqual((settings["initial_rent_mode"], settings["initial_rent_condition_premium"]),
                             ("condition_premium", 50.))
            units = pd.read_csv(folder / "apartments.csv")
            tenants = pd.read_csv(folder / "tenants.csv")
            self.assertEqual((len(units), len(tenants)), (37, 30))
            self.assertTrue(units.quality.eq(4.25).all())
            self.assertTrue((units.last_rent == units.operating_cost * 2).all())
            self.assertTrue(tenants.demographic_group.eq("A").all())
            self.assertAlmostEqual(tenants.income.mean(), 6200)

    def test_mismatched_saved_configuration_keeps_successful_conditions_and_marks_sweep_failed(self):
        def changed_settings(cfg, city, share, source, experiment, *, profile_workers=False):
            path, elapsed = comparison.run_policy(cfg, city, share, source, experiment, profile_workers=profile_workers)
            if cfg.run.scenario == "free_market":
                saved = json.loads((path / "config_resolved.json").read_text())
                saved["pricing"]["vacancy_deadline_months"] = 24
                write_json(path / "config_resolved.json", saved)
            return path, elapsed

        with TemporaryDirectory() as temp:
            root = Path(temp)
            pointer = root / "latest_policy_sweep.json"
            write_json(pointer, {"experiment_directory": "previous"})
            argv = ["sweep", "--save-dir", temp, "--scenarios", "free_market", "stabilized",
                    "--information-scores", ".5", "--immigration-rates", ".07"]
            with patch.object(sys, "argv", argv), patch.object(sweep, "Simulation", side_effect=opening_fixture), \
                    patch.object(comparison, "Simulation", FrozenPolicy), patch.object(sweep, "run_policy", changed_settings), \
                    patch.object(sweep, "comparison_row", frozen_row), patch.object(sweep, "ProcessPoolExecutor",
                    side_effect=lambda max_workers, mp_context: ThreadPoolExecutor(max_workers=max_workers)), \
                    redirect_stderr(StringIO()), redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, "1/2"):
                sweep.main()
            meta = json.loads(next(root.glob("policy_sweep_*/experiment.json")).read_text())
            self.assertEqual((meta["status"], meta["completed_runs"], meta["batches"][0]["status"]), ("failed", 1, "failed"))
            self.assertEqual(meta["failures"][0]["scenario"], "free_market")
            self.assertIn("Archived model settings", meta["failures"][0]["error"])
            self.assertEqual(json.loads(pointer.read_text()), {"experiment_directory": "previous"})

    def test_parallel_cells_match_serial_and_standard_comparison(self):
        workers = min(10, sweep.available_cpus())
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observed = []
            for limit in (1, workers):
                output = root / f"run_{len(observed)}"
                barrier = get_context("spawn").Barrier(limit)
                factory = partial(ProcessPoolExecutor, initializer=install_frozen_worker, initargs=(barrier,))
                argv = ["sweep", "--save-dir", str(output), "--immigration-rates", ".05", ".11",
                        "--information-scores", ".25", ".75", "--workers", str(limit), "--profile-workers"]
                with patch.object(sys, "argv", argv), patch.object(sweep, "ProcessPoolExecutor", factory), \
                        patch.object(sweep, "Simulation", side_effect=opening_fixture) as opening, \
                        patch.object(sweep, "save_batch_reports", record_batch_inputs), \
                        patch("rental_abm.sweep_reporting.save_sweep_reports"), redirect_stdout(StringIO()):
                    sweep.main()
                self.assertEqual(opening.call_count, 2)
                experiment = Path(json.loads((output / "latest_policy_sweep.json").read_text())["experiment_directory"])
                meta = json.loads((experiment / "experiment.json").read_text())
                self.assertEqual((meta["status"], meta["completed_runs"], meta["workers"]), ("completed", 20, limit))
                self.assertEqual(meta["stabilized_shares"], STANDARD_TEST_SHARES)
                self.assertEqual(list(experiment.glob("openings_*")), [])
                results, worker_ids = [], set()
                for batch in meta["batches"]:
                    folder = experiment / batch["path"]
                    self.assertEqual(batch["status"], "completed")
                    self.assertEqual(json.loads((folder / "report_inputs.json").read_text()), list(STANDARD_TEST_SHARES))
                    score = batch["information_score"]
                    parser, args, _ = comparison.parse_experiment_args(["--immigration-rate", str(batch["immigration_rate"]),
                        "--tenant-information", str(score), "--landlord-information", str(score)])
                    reference, _ = comparison.comparison_config(parser, args)
                    for scenario, share in STANDARD_TEST_SHARES.items():
                        path = folder / scenario / "frozen"
                        self.assertGreater((path / meta["worker_profile_file"]).stat().st_size, 0)
                        resolved = json.loads((path / "config_resolved.json").read_text())
                        expected = replace(reference, run=replace(reference.run, scenario=scenario, initial_stabilized_share=share))
                        self.assertEqual(resolved, json_safe(expected.as_dict()))
                        row = json.loads((path / "observed.json").read_text())
                        worker_ids.add(row.pop("pid"))
                        self.assertEqual((row["visits"], row["opening_score"], sum(row["designations"])), (1, score, 4*share))
                        results.append((resolved, row))
                self.assertEqual(len(worker_ids), limit)
                observed.append(results)
            self.assertEqual(*observed)
