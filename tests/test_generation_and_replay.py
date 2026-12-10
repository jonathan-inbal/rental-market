import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from common import ROOT, config, Simulation
from rental_abm.config import load_saved_config
from rental_abm.entities import BuyoutIncomeStream
from rental_abm.initialization import load_city, load_initial_state
sys.path.insert(0, str(ROOT / 'scripts'))
from generate_data import generate, make_parser


class GenerationAndReplayTests(unittest.TestCase):
    def test_month_zero_snapshot_rehydrates_template_and_resident_streams(self):
        city = load_city(config())
        tenant = city.tenants["T1"]
        tenant.buyout_income_streams = [BuyoutIncomeStream(120., 0, 3)]
        city.immigration_templates = [tenant]
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "initial_state.json"
            path.write_text(json.dumps(asdict(city)))
            restored = load_initial_state(path)
        for household in (restored.tenants["T1"], restored.immigration_templates[0]):
            self.assertEqual(household.annuity_income_at(2), 120.)
            self.assertEqual(household.annuity_income_at(3), 0.)

    def read_rows(self, path):
        with path.open() as f:
            return list(csv.DictReader(f))

    def generate_city(self, folder, apartments, tenants, *extra):
        args = make_parser().parse_args(['--output-dir', str(folder), '--apartments', str(apartments),
                                         '--tenants', str(tenants), '--demographic-mode', 'legacy_uniform',
                                         '--maintenance-model', 'linear', '--operating-cost', '175',
                                         '--initial-rent-mode', 'reference', *extra])
        with contextlib.redirect_stdout(io.StringIO()):
            return generate(args)

    def test_quality_bounds_and_linear_maintenance_costs(self):
        with tempfile.TemporaryDirectory() as root:
            folder = self.generate_city(Path(root) / 'city', 100, 0,
                                        '--min-quality', '.5', '--max-quality', '2',
                                        '--operating-cost', '350')
            apartments = self.read_rows(folder / 'apartments.csv')
            qualities = [float(row['quality']) for row in apartments]
            self.assertTrue(all(.5 <= q <= 2 for q in qualities))
            self.assertLess(min(qualities), .8)
            self.assertGreater(max(qualities), 1.5)
            for row in apartments:
                self.assertAlmostEqual(float(row['operating_cost']), 350 * float(row['quality']))
            folder = self.generate_city(Path(root) / 'fixed', 1, 0,
                                        '--min-quality', '2', '--max-quality', '2')
            row = self.read_rows(folder / 'apartments.csv')[0]
            self.assertEqual(float(row['quality']), 2)
            self.assertEqual(float(row['operating_cost']), 350)

    def test_invalid_quality_bounds_do_not_publish_output(self):
        with tempfile.TemporaryDirectory() as root:
            for i, (lower, upper) in enumerate((('0', '2'), ('2', '1'), ('nan', '2'), ('.5', 'inf'))):
                folder = Path(root) / str(i)
                with self.assertRaises(ValueError):
                    self.generate_city(folder, 1, 0, '--min-quality', lower, '--max-quality', upper)
                self.assertFalse(folder.exists())

    def test_exact_populations_and_empty_outputs_run_and_replay(self):
        with tempfile.TemporaryDirectory() as root:
            for apartments, tenants in ((0, 0), (1, 0), (1, 1), (6, 0), (6, 3), (6, 6), (121, 120)):
                with self.subTest(apartments=apartments, tenants=tenants):
                    base = Path(root) / f'{apartments}_{tenants}'
                    city_path = self.generate_city(base / 'inputs', apartments, tenants,
                                                   '--min-income', '12000', '--max-income', '15000')
                    cfg = config(months=3)
                    cfg = replace(cfg, run=replace(cfg.run, data_dir=str(city_path), initialization="matching"))
                    city = load_city(cfg)
                    self.assertEqual(len(city.apartments), apartments)
                    self.assertEqual(len(city.tenants), tenants)
                    self.assertEqual(len(city.leases), 0)
                    for name in ('tenants', 'apartments', 'landlords', 'neighborhoods'):
                        with (city_path / f'{name}.csv').open() as f:
                            self.assertTrue(csv.DictReader(f).fieldnames)
                    original = Simulation(cfg).run(output_dir=base / 'run')
                    replay = Simulation(load_saved_config(original)).run(output_dir=base / 'replay')
                    for name in ('monthly.csv', 'events.jsonl', 'tenants.csv', 'apartments.csv', 'landlords.csv'):
                        self.assertEqual((original / name).read_bytes(), (replay / name).read_bytes())
                    rows = self.read_rows(original / 'tenants.csv')
                    self.assertEqual(len(rows), tenants * 4)
                    if apartments == 0:
                        row = self.read_rows(original / 'monthly.csv')[0]
                        self.assertEqual(row['vacancy_rate'], '')

    def test_invalid_dimensions_do_not_publish_files(self):
        with tempfile.TemporaryDirectory() as root:
            for apartments, tenants in ((-1, 0), (0, 1), (2, -1), (2, 3)):
                folder = Path(root) / f'{apartments}_{tenants}'
                with self.subTest(apartments=apartments, tenants=tenants), self.assertRaises(ValueError):
                    self.generate_city(folder, apartments, tenants)
                self.assertFalse(folder.exists())

    def test_zero_occupancy_and_explicit_future_entrants(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'empty'
            args = make_parser().parse_args(['--output-dir', str(folder), '--apartments', '2',
                                             '--occupancy', '0.1'])
            with contextlib.redirect_stdout(io.StringIO()):
                generate(args)
            self.assertEqual(self.read_rows(folder / 'tenants.csv'), [])
            folder = self.generate_city(Path(root) / 'entrants', 2, 0,
                                        '--months', '2', '--entries-per-month', '1')
            rows = self.read_rows(folder / 'tenants.csv')
            self.assertEqual([r['arrival_month'] for r in rows], ['1', '2'])

    def test_custom_city_replay_preserves_state_and_iteration_order_without_csvs(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = config(months=5)
            city = load_city(cfg)
            city.tenants['T1'].income = 9999
            city.tenants['T1'].demographic_group = 'C'
            city.tenants['T1'].head_age = 52
            city.tenants['T1'].buyout_income_streams = [BuyoutIncomeStream(123, 0, 3)]
            city.apartments['A4'].asking_rent = 1500
            city.apartments['A4'].last_listing_month = 0
            city.apartments = dict(reversed(list(city.apartments.items())))
            city.tenants = dict(reversed(list(city.tenants.items())))
            cfg = replace(cfg, run=replace(cfg.run, data_dir=str(Path(root) / 'no-csvs')))
            first = Simulation(cfg, city=city).run(output_dir=Path(root) / 'first')
            restored = Simulation(load_saved_config(first))
            self.assertEqual(restored.city.tenants['T1'].income, 9999)
            self.assertEqual(restored.city.tenants['T1'].annuity_income_at(0), 123)
            self.assertEqual(list(restored.city.apartments), list(city.apartments))
            second = restored.run(output_dir=Path(root) / 'second')
            for name in ('monthly.csv', 'events.jsonl', 'tenants.csv', 'apartments.csv', 'landlords.csv',
                         'new_leases.csv', 'initial_state.json', 'final_state.json'):
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes(), name)

    def test_legacy_csv_only_archives_can_still_replay(self):
        with tempfile.TemporaryDirectory() as root:
            saved = Simulation(config(months=1)).run(output_dir=Path(root) / 'first')
            (saved / 'initial_state.json').unlink()
            cfg = load_saved_config(saved)
            self.assertIsNone(cfg.run.initial_state_path)
            self.assertEqual(len(Simulation(cfg).city.apartments), 6)


if __name__ == '__main__':
    unittest.main()
