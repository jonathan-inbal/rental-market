import unittest
from dataclasses import asdict, replace
from tempfile import TemporaryDirectory
from pathlib import Path
import json
import csv
from unittest.mock import patch
from common import config, Simulation, balance
from rental_abm.metrics import monthly_metrics


class StateTests(unittest.TestCase):
    def test_plot_failure_is_reported_and_simulation_data_are_retained(self):
        with TemporaryDirectory() as root:
            path = Path(root)/'plot_failure'
            simulation = Simulation(config(months=1))
            with patch('rental_abm.plotting.plot_run', side_effect=RuntimeError('injected plotting failure')):
                with self.assertRaisesRegex(RuntimeError, 'injected plotting failure'):
                    simulation.run(output_dir=path)
            path = simulation.store.path
            manifest = json.loads((path/'manifest.json').read_text())
            self.assertEqual(manifest['status'], 'failed')
            self.assertEqual(manifest['simulation_status'], 'completed')
            self.assertEqual(manifest['visualization_status'], 'failed')
            self.assertEqual(manifest['last_completed_month'], 1)
            self.assertTrue((path/'monthly.csv').is_file())
            self.assertIn('injected plotting failure', (path/'run.log').read_text())

    def test_landlord_cash_and_escrow_accounting_over_months(self):
        s = Simulation(config())
        for _ in range(12):
            before = balance(s.city)
            row = s.step()
            expected = before + row['gross_rental_income'] - row['operating_costs'] - row['turnover_costs'] - row['buyout_payments']
            self.assertAlmostEqual(balance(s.city),expected,places=6)
            for t in s.city.tenants.values():
                if t.status != 'prospect':
                    self.assertAlmostEqual(s.rules.consumption(t.income_at(s.city.month),s.current_rent(t))+s.current_rent(t),t.income_at(s.city.month))

    def test_saved_run_replay(self):
        from rental_abm.config import load_saved_config
        with TemporaryDirectory() as root:
            first=Simulation(config(months=3)).run(output_dir=Path(root)/"first")
            second=Simulation(load_saved_config(first)).run(output_dir=Path(root)/"second")
            for file in ("monthly.csv","new_leases.csv","events.jsonl","tenants.csv","apartments.csv","landlords.csv"):
                self.assertEqual((first/file).read_bytes(),(second/file).read_bytes(),file)

    def test_forced_exit_without_credit(self):
        s = Simulation(config("free_market"))
        s.city.month = 1
        t=s.city.tenants["T1"]
        t.income=800
        s.city.leases["A1"].rent=1000
        s.city.apartments["A1"].last_rent=1000
        for a in s.city.available():
            a.asking_rent=10000
        s._ordinary_choices(set())
        self.assertEqual(t.status,"migrated_out")
        self.assertEqual(t.annuity_income_at(s.city.month),0)
        self.assertTrue(any(e["event"]=="relocation" and e["reason"]=="forced_exit" for e in s.events))
        s._settle()
        s.city.assert_invariants()

    def test_no_chained_move_into_released_apartment(self):
        s = Simulation(config())
        s.city.month = 1
        s.transactions.move("T1",None,700)
        self.assertNotIn("A1",{a.id for a in s.city.available()})
        s.city.month = 2
        self.assertIn("A1",{a.id for a in s.city.available()})

    def test_all_scenarios_and_reproducibility(self):
        for scenario in ("free_market","stabilized","buyout_reset"):
            a,b = Simulation(config(scenario)), Simulation(config(scenario))
            for _ in range(12):
                self.assertEqual(a.step(),b.step())
                self.assertEqual(a.events,b.events)
                a.city.assert_invariants()
            self.assertEqual(asdict(a.city),asdict(b.city))

    def test_buyout_execution_with_120_month_decision_horizon(self):
        s = Simulation(config(horizon=120))
        s.step()
        self.assertGreater(len(s.city.pending),0)
        s.step()
        self.assertTrue(any(e["event"]=="buyout_completed" for e in s.events))

    def test_rent_means_have_correct_denominators(self):
        s = Simulation(config("stabilized"))
        d = monthly_metrics(s.city,s.policy,"stabilized",[],{})
        self.assertAlmostEqual(d["avg_rent_overall"],(600+1500+1800)/3)
        self.assertEqual(d["avg_rent_stabilized"],1050)
        self.assertEqual(d["avg_rent_unregulated"],1800)
        self.assertIsNone(d["market_rent"])
        free = Simulation(config("free_market"))
        df = monthly_metrics(free.city,free.policy,"free_market",[],{})
        self.assertIsNone(df["avg_rent_stabilized"])

    def test_saved_outputs_are_complete_and_consistent(self):
        with TemporaryDirectory() as root:
            cfg = config(months=3)
            s = Simulation(cfg)
            path = s.run(output_dir=Path(root)/"run")
            for name in ["manifest.json","config_resolved.json","events.jsonl","monthly.csv",
                         "new_leases.csv","tenants.csv","apartments.csv","landlords.csv",
                         "initial_state.json","final_state.json","run.log"]:
                self.assertTrue((path/name).exists(),name)
            m = json.loads((path/'manifest.json').read_text())
            self.assertEqual(m['status'],'completed')
            self.assertEqual(m['last_completed_month'],3)
            self.assertEqual(m['visualization_status'], 'completed')
            self.assertTrue((path/'plots/rents.png').read_bytes().startswith(b'\x89PNG'))
            self.assertTrue((path/'plots/rents.pdf').read_bytes().startswith(b'%PDF'))
            with (path/'monthly.csv').open() as f: monthly=list(csv.DictReader(f))
            with (path/'new_leases.csv').open() as f: new=list(csv.DictReader(f))
            for row in monthly:
                values=[float(x['rent']) for x in new if x['month']==row['month']]
                self.assertEqual(int(row['new_lease_count']),len(values))
                if values:
                    self.assertAlmostEqual(float(row['market_rent']),sum(values)/len(values))
                else:
                    self.assertEqual(row['market_rent'],'')

    def test_partial_output_retained_after_error(self):
        with TemporaryDirectory() as root:
            s = Simulation(config(months=3))
            original = s.step
            def fail_second():
                if s.city.month == 1:
                    raise RuntimeError("injected test failure")
                return original()
            s.step = fail_second
            path = Path(root)/'failed'
            with self.assertRaises(RuntimeError):
                s.run(output_dir=path)
            path = s.store.path
            m=json.loads((path/'manifest.json').read_text())
            self.assertEqual(m['status'],'failed')
            self.assertEqual(m['last_completed_month'],1)
            self.assertIn('injected test failure',m['error'])
            self.assertTrue((path/'monthly.csv').exists())


if __name__ == "__main__":
    unittest.main()
