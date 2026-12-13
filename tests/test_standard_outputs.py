import csv
from contextlib import redirect_stdout
from io import StringIO
import json
import hashlib
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from common import ROOT, config, Simulation
from rental_abm.config import DEFAULT_CONFIG_PATH


class StandardOutputTests(unittest.TestCase):
    def test_buffered_histories_are_visible_at_monthly_checkpoint(self):
        import numpy as np
        from rental_abm.initialization import load_city
        from rental_abm.storage import RunStore

        cfg = config()
        city = load_city(cfg)
        with TemporaryDirectory() as folder:
            store = RunStore(cfg, output_dir=folder)
            try:
                native = store.manifest["native_kernels_available"]
                self.assertEqual(native.keys(), {"lease_calendar", "condition_curve_pooling", "successor_listing_calendar"})
                for name in ("_calendar_accel.c", "_pricing_accel.c"):
                    self.assertTrue((store.path / "source_code" / "src" / "rental_abm" / name).is_file())
                store.emit({"event": "sample_observed", "month": 1})
                store.append("sample.csv", {"month": 1, "amount": 20})
                store.checkpoint(1, {"occupied_count": 1, "new_lease_count": 0, "buyouts_completed": 0})
                self.assertEqual(json.loads((store.path / "events.jsonl").read_text()),
                                 {"event_id": 1, "event": "sample_observed", "month": 1})
                store.emit({"event": "choices", "scores": (np.int64(3), float("-inf"), np.float32(1.5))})
                store.events.flush()
                self.assertEqual(json.loads((store.path / "events.jsonl").read_text().splitlines()[-1]),
                                 {"event_id": 2, "event": "choices", "scores": [3, None, 1.5]})
                with (store.path / "sample.csv").open() as handle:
                    self.assertEqual(list(csv.DictReader(handle)), [{"month": "1", "amount": "20"}])
            finally:
                store.finish(city)

    def test_default_comparison_preset_and_explicit_overrides(self):
        from scripts.run_experiments import parse_experiment_args
        expected = {"free_market": 0., "stabilized": .5, "buyout_reset": 1., "buyout_reset_half": .5, "stabilized_full": 1.}

        for argv in ([], ["--workers", "1", "--save-dir", "elsewhere"],
                     ["--tenant-information", ".6", "--landlord-information", ".4"],
                     ["--replications", "2"]):
            _, args, standard = parse_experiment_args(argv)
            self.assertTrue(standard)
            self.assertEqual(args.policy_shares, expected)
            self.assertEqual(args.scenarios, list(expected))
            self.assertEqual((args.immigration_rate, args.months, args.seed, args.vacancy_belief_rule),
                             (.07, 360, 73129, "adaptive_heuristic"))
        for argv in (["--months", "480", "--seed", "42"], ["--standard-test", "--months", "480", "--seed", "42"]):
            _, args, standard = parse_experiment_args(argv)
            self.assertTrue(standard)
            self.assertEqual(args.policy_shares, expected)
            self.assertEqual((args.months, args.seed, args.immigration_rate), (480, 42, .07))
        _, args, standard = parse_experiment_args(["--config", "custom.toml"])
        self.assertTrue(standard)
        self.assertEqual(args.scenarios, list(expected))
        self.assertEqual((args.config, args.months, args.seed, args.immigration_rate, args.vacancy_belief_rule),
                         (Path("custom.toml"), None, None, None, None))
        _, args, standard = parse_experiment_args(["--scenarios", "stabilized", "buyout_reset"])
        self.assertFalse(standard)
        self.assertEqual(args.scenarios, ["stabilized", "buyout_reset"])
        for option, last in [("--four-policies", "stabilized_full"), ("--sweep-coverage", "buyout_reset")]:
            _, args, standard = parse_experiment_args([option])
            self.assertFalse(standard)
            self.assertEqual(args.scenarios[-1], last)
            self.assertNotIn("buyout_reset_half", args.policy_shares)

    def test_preview_uses_resolved_settings_without_starting_or_writing_a_run(self):
        from scripts import run_experiments as runner

        with TemporaryDirectory() as temp:
            argv = ["runner", "--config", str(ROOT / "configs/demo.toml"), "--immigration-rate", ".11",
                    "--workers", "2", "--save-dir", temp, "--dry-run"]
            output = StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output), patch.object(runner, "Simulation") as sim, \
                    patch.object(runner, "run_policy_batch") as dispatch:
                runner.main()
            self.assertIn("5 policies | 11% annual immigration | 36 months | seed 123 | 2 workers", output.getvalue())
            self.assertIn("buyout_reset (initially stabilized: 100%)", output.getvalue())
            self.assertIn("buyout_reset_half (initially stabilized: 50%)", output.getvalue())
            sim.assert_not_called()
            dispatch.assert_not_called()
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_standard_folder_uses_effective_settings_and_local_time(self):
        from scripts import run_experiments as runner

        with TemporaryDirectory() as temp:
            # Replace initialization and every worker with inert stand-ins.
            with patch.object(runner, "Simulation"), patch.object(runner, "run_policy_batch",
                    side_effect=lambda configs, city, shares, source, root, workers, *, profile_workers=False:
                        [(root / cfg.run.scenario, 0.) for cfg in reversed(configs)]), \
                    patch.object(runner, "comparison_row", side_effect=lambda path, t:
                        {"scenario": path.name, "run_directory": path.name}), \
                    patch.object(runner, "save_matched_accounts"), patch("rental_abm.plotting.plot_comparison"), \
                    patch.object(runner, "datetime") as clock, \
                    patch.object(runner, "available_cpus", return_value=10), \
                    patch.object(sys, "argv", ["runner", "--save-dir", temp, "--immigration-rate", "0.11"]):
                clock.now.return_value = datetime(2026, 12, 9, 18, 45, 30)
                runner.main()
                runner.main()
                clock.now.assert_called_with()
            base = Path(temp) / "standard_test_5policies_11pct_immigration_360months_2026-12-09--18-45-30"
            second = base.with_name(base.name + "_001")
            for folder in (base, second):
                manifest = json.loads((folder / "experiment.json").read_text())
                self.assertEqual(manifest["runs"], ["free_market", "stabilized", "buyout_reset", "buyout_reset_half", "stabilized_full"])
                self.assertEqual(manifest["workers"], 5)
                self.assertEqual((manifest["immigration_rate"], manifest["base_seed"], manifest["months"]),
                                 (.11, 73129, 360))
                self.assertEqual(manifest["stabilized_shares"], {"free_market": 0., "stabilized": .5,
                                 "buyout_reset": 1., "buyout_reset_half": .5, "stabilized_full": 1.})
            pointer = json.loads((Path(temp) / "latest_comparison.json").read_text())
            self.assertEqual(Path(pointer["experiment_directory"]), second.resolve())

    def test_custom_output_root_always_gets_a_fresh_timestamped_run_even_on_collision(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            sentinel = root/'keep.txt'
            sentinel.write_text('existing output stays intact')
            with patch('rental_abm.storage.datetime') as clock:
                clock.now.return_value = datetime(2026, 11, 14, 18, 0, tzinfo=timezone.utc)
                first = Simulation(config(months=1)).run(output_dir=root)
                original = (first/'monthly.csv').read_bytes()
                second = Simulation(config(months=1)).run(output_dir=root)
            self.assertEqual(first.parent, root)
            self.assertEqual(second.parent, root)
            self.assertNotEqual(first, second)
            self.assertEqual(second.name, first.name+'_001')
            self.assertEqual((first/'monthly.csv').read_bytes(), original)
            self.assertEqual(sentinel.read_text(), 'existing output stays intact')
            self.check_run(first)
            self.check_run(second)
            manifest = json.loads((first/'manifest.json').read_text())
            self.assertTrue(first.name.startswith(manifest['started_at']))
            self.assertEqual(manifest['output_directory'], str(first.resolve()))

    def test_cli_runs_and_comparisons_create_graphs_without_plot_flag(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (ROOT/'configs/example.toml').read_text()
            source = source.replace('months = 36', 'months = 1\nreport_burn_in_months = 0', 1)
            source = source.replace('../data/example', str(ROOT/'data/example'))
            source = source.replace('../save', str(root/'runs'))
            cfg = root/'run.toml'
            cfg.write_text(source)
            single = subprocess.run([sys.executable, str(ROOT/'scripts/run_simulation.py'), '--config', str(cfg),
                                     '--inflation-rate', '.02', '--immigration-rate', '0'],
                                    cwd=ROOT, capture_output=True, text=True, check=True)
            self.assertIn('Saved graphs:', single.stdout)
            runs = [p for p in (root/'runs').iterdir() if p.is_dir()]
            self.assertEqual(len(runs), 1)
            self.check_run(runs[0])
            settings=json.loads((runs[0]/'config_resolved.json').read_text())['economy']
            self.assertEqual(settings['inflation_rate'],.02)
            self.assertEqual(settings['immigration_rate'],0)
            subprocess.run([sys.executable, str(ROOT/'scripts/run_experiments.py'), '--config', str(cfg),
                            '--save-dir', str(root/'experiments'), '--inflation-rate', '.02', '--immigration-rate', '0'],
                           cwd=ROOT, capture_output=True, text=True, check=True)
            experiment = Path(json.loads((root/'experiments'/'latest_comparison.json').read_text())['experiment_directory'])
            manifest = json.loads((experiment/'experiment.json').read_text())
            self.assertEqual(manifest['status'], 'completed')
            self.assertEqual(len(manifest['runs']), 5)
            for name in manifest['runs']:
                self.check_run(experiment/name)
                settings=json.loads((experiment/name/'config_resolved.json').read_text())['economy']
                self.assertEqual(settings['inflation_rate'],.02)
                self.assertEqual(settings['immigration_rate'],0)
            for name in ('rents_comparison.png', 'rents_comparison.pdf', 'rent_comparison.csv',
                         'quality_comparison.png', 'quality_comparison.pdf', 'quality_comparison.csv',
                         'condition_by_stock_comparison.png', 'condition_by_stock_comparison.pdf', 'condition_by_stock_comparison.csv',
                         'surplus_comparison.png', 'surplus_comparison.pdf', 'surplus_comparison.csv'):
                self.assertGreater((experiment/'plots'/name).stat().st_size, 0)

    def test_standard_sweep_uses_model_settings_and_regenerates_cumulative_reports(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = ROOT/"scripts/run_policy_sweep.py"
            config_path = DEFAULT_CONFIG_PATH
            subprocess.run(
                [sys.executable, str(script), "--config", str(config_path), "--units", "37", "--months", "2",
                 "--immigration-rates", ".09", "--information-scores", ".5", "--save-dir", str(root)],
                cwd=ROOT, capture_output=True, text=True, check=True)
            experiment = Path(json.loads((root/"latest_policy_sweep.json").read_text())["experiment_directory"])
            manifest_path = experiment/"experiment.json"
            manifest = json.loads(manifest_path.read_text())
            self.assertEqual(manifest["status"], "completed")
            self.assertEqual(len(manifest["runs"]), 5)
            self.assertEqual(manifest["stabilized_shares"], dict(free_market=0., stabilized=.5, buyout_reset=1.,
                                                               buyout_reset_half=.5, stabilized_full=1.))
            expected = dict(monthly_nonhousing_expenses=300, income_reference_mode="initial",
                            suburbs_occupancy_base="all_units", renovation_valuation_mode="incremental", renovation_horizon_months=120,
                            suburbs_pricing_mode="median_ratio", suburbs_maintenance_floor_enabled=False,
                            surplus_utility_reference="suburbs", immigration_rate=.09, buyout_no_deal="ordinary_choice",
                            suburbs_rent_index="active_market_rents", renovation_evidence="shared_profit",
                            lifecycle_enabled=True, utility_quality_reference=1.)
            for name in manifest["runs"]:
                run = experiment/name
                resolved = json.loads((run/"config_resolved.json").read_text())
                self.assertEqual(resolved["components"]["utility"], "income_sensitive")
                self.assertEqual({key: resolved["economy"][key] for key in expected}, expected)
                self.assertEqual((run/"config_source.toml").read_bytes(), config_path.read_bytes())
                self.assertEqual(resolved["pricing"]["withdrawal_rule"], "vacancy_wait_review")
                diag = json.loads((run/"initialization_diagnostics.json").read_text())
                self.assertEqual(diag["suburbs_preferred_count"], 0)
                self.assertEqual(diag["resident_count"], 26)  # 70% of 37, rounded.
                self.assertEqual(resolved["run"]["initial_listing_limit"], 40)
                for report in ("welfare_totals.json", "monthly_surplus.csv", "nyc_calibration.csv",
                               "mobility_by_age_tenure.csv", "renovation_forecast_errors.csv"):
                    self.assertTrue((run/report).is_file())
                self.assertTrue((run.parents[1]/"matched_monthly_accounts.csv").is_file())
                snapshot = json.loads((run/"initial_state.json").read_text())
                self.assertNotIn("income", snapshot["outside_benchmark"])
                with (run/"monthly.csv").open() as handle:
                    months = list(csv.DictReader(handle))
                    for month in months:
                        self.assertEqual(float(month["utility_income_reference"]), snapshot["initial_mean_income"])
                        self.assertNotIn("suburbs_reference_income", month)
                        self.assertAlmostEqual(float(month["suburbs_rent"]),
                                               float(month["suburbs_city_median_rent_reference"])
                                               *float(month["suburbs_target_rent_ratio"]))
                        self.assertEqual(int(month["exits"]),int(month["suburbs_exits"])+int(month["priced_out_exits"]))
                with (run/"tenants.csv").open() as handle:
                    settled = [row for row in csv.DictReader(handle)
                               if row["month"] == "2" and row["status"] == "resident"]
                self.assertTrue(settled)
                for tenant in settled:
                    self.assertAlmostEqual(float(tenant["utility_consumption"]),
                                           float(tenant["income"])-float(tenant["rent"])-300)
                    self.assertAlmostEqual(float(tenant["suburbs_spending"]),
                                           float(tenant["income"])-float(months[-1]["suburbs_rent"])-300)
                events = [json.loads(line) for line in (run/"events.jsonl").read_text().splitlines()
                          if '"event": "suburbs_rent_updated"' in line]
                self.assertTrue(events)
                self.assertTrue(all(event["pricing_stock_count"] == 37 for event in events))
            table = experiment/"cumulative_surplus.csv"
            image = experiment/"plots/cumulative_surplus_09pct.png"
            original_table = table.read_bytes()
            original_manifest = manifest_path.read_bytes()
            image.unlink()
            subprocess.run([sys.executable, str(script), "--report-only", str(experiment)],
                           cwd=ROOT, capture_output=True, text=True, check=True)
            self.assertEqual(table.read_bytes(), original_table)
            self.assertEqual(manifest_path.read_bytes(), original_manifest)
            self.assertTrue(image.read_bytes().startswith(b"\x89PNG"))

    def check_run(self, path):
        self.assertRegex(path.name, r'^\d{8}T\d{6}_\d{6}Z_(free_market|stabilized(?:_full)?|buyout_reset(?:_half)?)_seed\d+(_\d+)?$')
        manifest = json.loads((path/'manifest.json').read_text())
        self.assertEqual(manifest['status'], 'completed')
        self.assertEqual(manifest['visualization_status'], 'completed')
        source=json.loads((path/'source_code_manifest.json').read_text())
        self.assertEqual(manifest['source_code_sha256'],source['sha256'])
        for name,digest in source['files'].items():
            self.assertEqual(hashlib.sha256((path/'source_code'/name).read_bytes()).hexdigest(),digest)
        self.assertTrue((path/'initialization_diagnostics.json').is_file())
        self.assertTrue((path/'initial_tenants.csv').is_file())
        required={'plots/rents.png','plots/rents.pdf','plots/population.png','plots/population.pdf','plots/renovations.png','plots/renovations.pdf'}
        required.update({'plots/neighborhood_composition.png', 'plots/neighborhood_composition.pdf'})
        for name in ("neighborhood_age_composition", "renovations_by_unit_type", "resident_income", "quality_by_unit_type",
                     "condition_by_stock"):
            required.update({f"plots/{name}.png", f"plots/{name}.pdf"})
            self.assertIn(f"plots/{name}.csv", manifest["plot_data"])
        self.assertTrue((path/'plots/neighborhood_composition.csv').is_file())
        self.assertEqual(manifest['neighborhood_composition'], 'plots/neighborhood_composition.csv')
        self.assertTrue(required.issubset(manifest['plots']))
        for name in manifest['plots']:self.assertGreater((path/name).stat().st_size,0)
        self.assertTrue((path/'plots/population.png').read_bytes().startswith(b'\x89PNG'))
        self.assertTrue((path/'plots/population.pdf').read_bytes().startswith(b'%PDF'))
        self.assertTrue((path/'monthly.csv').is_file())
        self.assertTrue((path/'plots/rents.png').read_bytes().startswith(b'\x89PNG'))
        self.assertTrue((path/'plots/rents.pdf').read_bytes().startswith(b'%PDF'))


if __name__ == '__main__':
    unittest.main()
