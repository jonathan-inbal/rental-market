import csv
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common import ROOT, config, Simulation
from rental_abm.config import load_config
from rental_abm.initialization import load_city


class ConstantDollarComparisonTests(unittest.TestCase):
    def test_stabilized_share_assigns_an_exact_seeded_subset(self):
        cfg = config()
        self.assertEqual(load_config(ROOT/'configs/city_1000_units_600_households_360_months.toml').run.initial_stabilized_share, .5)
        selected = []
        for share, count in ((0, 0), (.25, 2), (.5, 3), (1, 6)):
            configured = replace(cfg, run=replace(cfg.run, initial_stabilized_share=share))
            units = load_city(configured).apartments
            eligible = {unit.id for unit in units.values() if unit.stabilized}
            self.assertEqual(len(eligible), count)
            self.assertEqual(eligible, {unit.id for unit in load_city(configured).apartments.values() if unit.stabilized})
            if selected:
                self.assertLess(selected[-1], eligible)
            selected.append(eligible)
        for bad_share in (-.1, 1.1, float("nan"), True, "50%"):
            with self.assertRaisesRegex(ValueError, "initial_stabilized_share"):
                replace(cfg, run=replace(cfg.run, initial_stabilized_share=bad_share)).validate()

    def test_standard_baseline_has_no_price_level_or_base_income_growth(self):
        cfg = load_config(ROOT/'configs/city_1000_units_600_households_360_months.toml')
        self.assertEqual(cfg.economy.inflation_rate, 0)
        self.assertFalse(cfg.economy.income_inflation_enabled)
        self.assertEqual(cfg.economy.stabilized_cap_mode, 'fixed')
        self.assertEqual(cfg.economy.annual_cap, 0)
        self.assertEqual(cfg.income_changes, ())
        small = replace(config('stabilized', inflation_rate=0, income_inflation_enabled=False,
                               annual_cap=0, stabilized_cap_mode='fixed'), income_changes=())
        s = Simulation(small)
        incomes = {t.id: t.income for t in s.city.tenants.values()}
        costs = {a.id: a.operating_cost for a in s.city.apartments.values()}
        for month in range(1, 361):
            s.city.month = month
            s._inflate_maintenance()
            s._inflate_incomes()
            s._income_changes()
        self.assertEqual({t.id: t.income for t in s.city.tenants.values()}, incomes)
        self.assertEqual({a.id: a.operating_cost for a in s.city.apartments.values()}, costs)
        self.assertEqual(s.city.income_price_index, 1)
        self.assertFalse(any(e['event'] in ('incomes_inflated','maintenance_inflated','income_changed') for e in s.events))
        for a in s.city.apartments.values():
            if s.policy.regulated(a):
                self.assertEqual(s.policy.maximum_legal_rent(a, 360, new_lease=False), a.last_rent)

    def test_shared_comparison_has_identical_starts_and_arrivals_and_zero_cap(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (ROOT/'configs/example.toml').read_text().split('[[income_changes]]')[0]
            source = source.replace('months = 36', 'months = 4')
            source = source.replace('initial_stabilized_share = "input"', 'initial_stabilized_share = 0.50')
            source = source.replace('inflation_rate = 0.03', 'inflation_rate = 0.0')
            source = source.replace('annual_cap = 0.02', 'annual_cap = 0.0')
            source = source.replace('[economy]', '[economy]\nincome_inflation_enabled = false\nrenovation_enabled = false\ndegradation_enabled = false')
            source = source.replace('../data/example', str(ROOT/'data/example'))
            source = source.replace('../save', str(root/'runs'))
            cfg = root/'run.toml'; cfg.write_text(source)
            # This check shares the same 50% designation across its three policies.
            subprocess.run([sys.executable, str(ROOT/'scripts/run_experiments.py'), '--config', str(cfg),
                            '--scenarios', 'free_market', 'stabilized', 'buyout_reset', '--immigration-rate', '4'],
                           cwd=ROOT, check=True, capture_output=True, text=True)
            experiment = next((root/'runs').glob('comparison_*'))
            manifest = json.loads((experiment/'experiment.json').read_text())
            self.assertEqual(manifest['status'], 'completed')
            self.assertTrue(manifest['shared_initialization'])
            self.assertEqual(manifest['initial_stabilized_share'], .5)
            self.assertEqual(manifest['inflation_rate'], 0)
            self.assertEqual(manifest['stabilized_annual_cap'], 0)
            initial_states = []
            arrival_signatures = []
            for name in manifest['runs']:
                run = experiment/name
                initial_states.append((run/'initial_state.json').read_bytes())
                diagnostics = json.loads((run/'initialization_diagnostics.json').read_text())
                self.assertEqual(diagnostics['initial_eligible_unit_count'], 3)
                events = [json.loads(line) for line in (run/'events.jsonl').read_text().splitlines()]
                self.assertFalse(any(e['event'] in ('incomes_inflated','maintenance_inflated','income_changed') for e in events))
                arrival_signatures.append([{k:e[k] for k in ('month','tenant_id','demographic_group','base_income','arrival_age')}
                                           for e in events if e['event']=='immigrant_spawned'])
                with (run/'monthly.csv').open() as f:
                    rows=list(csv.DictReader(f))
                self.assertTrue(all(float(row['income_price_index'])==1 and float(row['stabilized_annual_cap'])==0 for row in rows))
                scenario=json.loads((run/'config_resolved.json').read_text())['run']['scenario']
                self.assertEqual(diagnostics['initial_regulated_unit_count'], 0 if scenario == 'free_market' else 3)
                if scenario=='free_market':
                    self.assertTrue(all(int(row['stabilized_lease_count'])==0 for row in rows))
                if scenario!='buyout_reset':
                    self.assertTrue(all(int(row['buyouts_completed'])==0 for row in rows))
                if scenario=='stabilized':
                    initial=json.loads(initial_states[-1])['apartments']
                    with (run/'apartments.csv').open() as f:
                        for row in csv.DictReader(f):
                            if row['regulated']=='True' and row['contract_rent']:
                                self.assertLessEqual(float(row['contract_rent']), initial[row['apartment_id']]['last_rent']+1e-8)
            self.assertTrue(all(state==initial_states[0] for state in initial_states))
            self.assertEqual(sum(unit['stabilized'] for unit in json.loads(initial_states[0])['apartments'].values()), 3)
            self.assertTrue(all(events==arrival_signatures[0] for events in arrival_signatures))
            self.assertEqual(len(arrival_signatures[0]), 4)
            with (experiment/'summary.csv').open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), 3)
            for filename in ('rents_comparison.png','activity_comparison.png','rent_comparison.csv','activity_comparison.csv'):
                self.assertGreater((experiment/'plots'/filename).stat().st_size, 0)
