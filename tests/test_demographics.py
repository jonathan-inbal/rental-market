import csv
import json
from pathlib import Path
import tempfile
import unittest
import sys
import shutil
from dataclasses import replace
import numpy as np
from common import ROOT, config, Simulation
from rental_abm.demographics import DemographicSpec, draw_tenants, age_band, AGE_BANDS
from rental_abm.initialization import load_city
from rental_abm.config import load_config
sys.path.insert(0, str(ROOT / "scripts"))
from generate_demographics import generate


class DemographicsTests(unittest.TestCase):
    def test_empty_city_demographic_generation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            shutil.copytree(ROOT / 'data/example', source)
            (source / 'tenants.csv').write_text('id,income,alpha,theta,apartment_id,arrival_month\n')
            cfg = root / 'source.toml'
            cfg.write_text((ROOT / 'configs/example.toml').read_text().replace('../data/example', str(source)))
            out, released = generate(cfg, root / 'generated', DemographicSpec(), 789)
            self.assertEqual(released, 0)
            self.assertEqual(len(load_city(load_config(out / 'run.toml')).tenants), 0)
            with (out / 'demographics_age_summary.csv').open() as f:
                records = list(csv.DictReader(f))
            self.assertEqual(len(records), 4 * len(AGE_BANDS))
            self.assertTrue(all(int(r['count']) == 0 for r in records))

    def test_census_age_band_boundaries(self):
        self.assertEqual(age_band(18), '18-24')
        for age, label in ((24.999, '18-24'), (25, '25-34'), (35, '35-44'),
                           (45, '45-54'), (55, '55-59'), (60, '60-64'),
                           (65, '65-74'), (75, '75-84'), (85, '85+'), (110, '85+')):
            self.assertEqual(age_band(age), label)
        for age in (14, 15, 17, 17.999, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                age_band(age)

    def test_realized_means_match_targets_with_age_profiles(self):
        spec = DemographicSpec(age_income_multipliers=((.6, .8, 1.1, 1.3, 1.2, 1., .8, .7, .6),)*4)
        data = draw_tenants(2500, spec, 92)
        for g, label in enumerate('ABCD'):
            subset = [t for t in data if t['demographic_group'] == label]
            self.assertAlmostEqual(np.mean([t['income'] for t in subset]), spec.income_means[g], places=9)
            self.assertTrue(all(t['income'] >= spec.income_floor for t in subset))
            self.assertTrue(all(t['age_band'] == age_band(t['head_age']) for t in subset))
        one = draw_tenants(1, DemographicSpec(pop_dist=(1,0,0,0)), 1)
        self.assertEqual(one[0]['income'], 5000)
        self.assertEqual(draw_tenants(0, spec, 1), [])

    def test_age_income_profiles_change_relative_income_without_changing_group_mean(self):
        base = draw_tenants(6000, DemographicSpec(pop_dist=(1,0,0,0)), 52)
        profile = ((.5, .5, .5, 2., 2., 2., .5, .5, .5),)*4
        changed = draw_tenants(6000, DemographicSpec(pop_dist=(1,0,0,0), age_income_multipliers=profile), 52)
        young = lambda rows: np.mean([t['income'] for t in rows if t['head_age'] < 45])
        middle = lambda rows: np.mean([t['income'] for t in rows if 45 <= t['head_age'] < 65])
        self.assertGreater(middle(changed)/young(changed), 2 * middle(base)/young(base))
        self.assertAlmostEqual(np.mean([t['income'] for t in changed]), 5000, places=9)
        for invalid in (((1.,)*8,)*4, ((0.,)*9,)*4, ((float('nan'),)*9,)*4):
            with self.assertRaises(ValueError):
                draw_tenants(10, DemographicSpec(age_income_multipliers=invalid), 1)

    def test_repeatability_and_normalized_weights(self):
        a = draw_tenants(100, DemographicSpec(pop_dist=(4, 3, 2, 1)), 23)
        b = draw_tenants(100, DemographicSpec(pop_dist=(.4, .3, .2, .1)), 23)
        self.assertEqual(a, b)
        self.assertEqual(draw_tenants(0, seed=1), [])
        self.assertEqual(set(t['demographic_group'] for t in draw_tenants(20, DemographicSpec(pop_dist=(0, 0, 1, 0)), 1)), {'C'})

    def test_population_moments_and_copula(self):
        spec = DemographicSpec(age_income_rho=(.6, .6, .6, .6))
        data = draw_tenants(60000, spec, 391)
        for g, label in enumerate('ABCD'):
            subset = [t for t in data if t['demographic_group'] == label]
            ages = np.array([t['head_age'] for t in subset])
            incomes = np.array([t['income'] for t in subset])
            self.assertTrue(((ages >= spec.age_min) & (ages <= spec.age_max)).all())
            self.assertTrue((incomes > spec.income_floor).all())
            self.assertLess(abs(len(subset)/len(data) - spec.probabilities()[g]), .01)
            self.assertLess(abs(ages.mean() - spec.age_means[g]), .6)
            self.assertLess(abs(incomes.mean()/spec.income_means[g] - 1), .04)
            self.assertGreater(np.corrcoef(ages, np.log(incomes-spec.income_floor))[0, 1], .5)

    def test_bad_parameters(self):
        for kw in ({'pop_dist': (0, 0, 0, 0)}, {'pop_dist': (1, -1, 1, 1)},
                   {'pop_dist': (1, 2, 3)}, {'age_means': (18, 40, 40, 40)},
                   {'income_means': (900, 4000, 4000, 4000)},
                   {'income_log_sigma': (0, .5, .5, .5)},
                   {'age_concentration': (float('nan'), 10, 10, 10)},
                   {'age_income_rho': (1, 0, 0, 0)}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                draw_tenants(10, DemographicSpec(**kw))
        with self.assertRaises(ValueError):
            draw_tenants(-1)

    def test_old_inputs_remain_valid(self):
        city = load_city(config())
        self.assertTrue(all(t.demographic_group is None and t.head_age is None for t in city.tenants.values()))

    def test_generation_and_all_policies_log_demographics(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            out, count = generate(ROOT/'configs/demo.toml', root/'city', DemographicSpec(), 789, 'release')
            self.assertEqual(count, 0)  # Matching does not release preassigned incumbents.
            cfg = load_config(out/'run.toml')
            self.assertEqual(Path(cfg.run.data_dir), out)
            self.assertEqual(Path(cfg.run.save_dir), ROOT/'save')
            city = load_city(cfg)
            original = load_city(load_config(ROOT/'configs/demo.toml'))
            self.assertEqual(set(city.tenants), set(original.tenants))
            for t in city.tenants.values():
                self.assertEqual(t.annuity_income_at(0), 0)
                self.assertEqual(t.theta, original.tenants[t.id].theta)
            for scenario in ('free_market', 'stabilized', 'buyout_reset'):
                # Isolate demographic integration from the separately tested
                # commute penalty, which can make initial housing infeasible.
                run_cfg = replace(cfg, economy=replace(cfg.economy, commuting_enabled=False),
                                  run=replace(cfg.run, scenario=scenario, months=3, save_dir=str(root/'save')))
                saved = Simulation(run_cfg).run()
                with (saved/'tenants.csv').open() as f:
                    records = list(csv.DictReader(f))
                first = records[0]
                self.assertEqual(first['demographic_group'], city.tenants[first['tenant_id']].demographic_group)
                # City-choice initialization can emit a rejected candidate's
                # frozen month-zero record before the first monthly residents.
                self.assertAlmostEqual(float(first['head_age']), city.tenants[first['tenant_id']].head_age+int(first['month'])/12)
                self.assertEqual(first['age_band'], age_band(float(first['head_age'])))
                self.assertEqual((saved/'inputs/demographics_generation.json').read_bytes(), (out/'demographics_generation.json').read_bytes())
                self.assertEqual((saved/'inputs/demographics_age_summary.csv').read_bytes(), (out/'demographics_age_summary.csv').read_bytes())
                self.assertEqual(json.loads((saved/'manifest.json').read_text())['status'], 'completed')
            with self.assertRaises(FileExistsError):
                generate(ROOT/'configs/demo.toml', out, DemographicSpec(), 789, 'release')

    def test_affordability_failures_do_not_publish_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary)/'invalid'
            legacy = Path(temporary)/'assigned.toml'
            legacy.write_text((ROOT/'configs/demo.toml').read_text()
                              .replace('initialization = "matching"', 'initialization = "assigned"')
                              .replace('outside_option_mode = "initial_average"', 'outside_option_mode = "fixed"')
                              .replace('../data/demo', str(ROOT/'data/demo')))
            with self.assertRaisesRegex(ValueError, 'incumbents'):
                generate(legacy, out, DemographicSpec(pop_dist=(.4,.3,.2,.1)), 789)
            self.assertFalse(out.exists())
            low = DemographicSpec(income_floor=0, income_means=(100, 100, 100, 100), income_log_sigma=(.01, .01, .01, .01))
            with self.assertRaisesRegex(ValueError, 'Outside option'):
                generate(legacy, out, low, 789, 'release')
            self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
