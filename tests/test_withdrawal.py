import csv
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common import config, Simulation, balance
from rental_abm.config import load_saved_config
from rental_abm.entities import PendingMove
from rental_abm.market import market_snapshot
from rental_abm.metrics import monthly_metrics
from rental_abm.transactions import TransactionError


class WithdrawalTests(unittest.TestCase):
    def prepare(self, scenario='buyout_reset', price=200):
        s = Simulation(config(scenario))
        s.city.month = 1
        # Withdrawal requires actual local market evidence below maintenance,
        # rather than only a stubbed low pricing-rule proposal.
        for n in s.city.neighborhoods.values():n.reference_rent=150
        s.rules.pricing = lambda market, cost, ceiling, **kwargs: min(price, ceiling)
        return s

    def price(self, s):
        s._price_vacancies(market_snapshot(s.city, s.config.pricing))

    def test_vacant_loss_making_units_can_withdraw_in_every_policy(self):
        for scenario in ('buyout_reset', 'stabilized', 'free_market'):
            with self.subTest(scenario=scenario):
                s = self.prepare(scenario)
                self.price(s)
                self.assertTrue(s.city.apartments['A6'].withdrawn)
                self.assertTrue(s.city.apartments['A4'].withdrawn)
                self.assertFalse(s.city.apartments['A3'].withdrawn)  # occupied, unregulated
                self.assertFalse(s.city.apartments['A1'].withdrawn)  # occupied
                self.assertNotIn('A6', {a.id for a in s.city.available()})
                s.city.assert_invariants()

    def test_break_even_stays_and_only_a_below_cost_market_can_trigger_withdrawal(self):
        s = self.prepare(price=250)
        s.city.neighborhoods['N2'].reference_rent=250/1.3
        self.price(s)
        a = s.city.apartments['A6']
        self.assertFalse(a.withdrawn)
        s.city.month = 2
        self.price(s)
        self.assertEqual(a.asking_rent,250)
        self.assertFalse(a.withdrawn)
        s.city.neighborhoods['N2'].reference_rent=100/1.3
        s.city.month = 3
        self.price(s)
        self.assertTrue(a.withdrawn)
        self.assertEqual(a.asking_rent,0)
        event = next(e for e in s.events if e['event'] == 'apartment_withdrawn' and e['apartment_id']==a.id)
        self.assertAlmostEqual(event['market_estimate'],100)
        self.assertAlmostEqual(event['market_minus_maintenance'],-150)
        self.assertNotIn(a.id, {a.id for a in s.city.available()})

    def test_reservations_are_honored_and_withdrawn_units_cannot_be_leased(self):
        s = self.prepare(price=200)
        move = PendingMove('T1', 'A1', 'A6', 300, 2)
        s.transactions.schedule_move(move)
        s.city.apartments['A6'].operating_cost = 350  # Honor a previously valid reservation.
        self.price(s)
        self.assertFalse(s.city.apartments['A6'].withdrawn)
        s.city.month = 2
        s.transactions.execute_move(move)
        self.assertEqual(s.city.tenants['T1'].apartment_id, 'A6')
        s = self.prepare(price=200)
        self.price(s)
        with self.assertRaises(TransactionError):
            s.transactions.move('T1', 'A6', 200)

    def test_counts_distinguish_physical_vacancies_from_active_supply(self):
        s = self.prepare()
        self.price(s)
        m = monthly_metrics(s.city, s.policy, s.config.run.scenario, s.events, {})
        self.assertEqual(m['apartment_count'], 6)
        self.assertEqual(m['withdrawn_count'], 3)
        self.assertEqual(m['active_apartment_count'], 3)
        self.assertEqual(m['vacancy_count'], 3)
        self.assertEqual(m['market_vacancy_count'], 0)
        self.assertEqual(m['market_vacancy_rate'], 0.)
        self.assertEqual(sum(m['active_apartment_count_' + kind] for kind in ('stabilized', 'unregulated')), 3)
        for kind in ('stabilized', 'unregulated'):
            self.assertEqual(m['market_vacancy_count_' + kind], 0)
            self.assertEqual(m['market_vacancy_rate_' + kind],
                             0. if m['active_apartment_count_' + kind] else None)
        before = balance(s.city)
        s._settle()
        # Withdrawal removes both availability and the current maintenance charge.
        self.assertAlmostEqual(balance(s.city)-before, m['operating_profit'])

    def test_withdrawal_state_and_counts_are_saved_and_replayable(self):
        with TemporaryDirectory() as directory:
            s = Simulation(config(months=3))
            s.city.apartments['A6'].operating_cost = 100000
            p = s.run(output_dir=Path(directory)/'first')
            state = json.loads((p/'final_state.json').read_text())
            self.assertTrue(state['apartments']['A6']['withdrawn'])
            with (p/'apartments.csv').open() as f:
                rows = [r for r in csv.DictReader(f) if r['apartment_id'] == 'A6']
            self.assertEqual([(row["month"], row["withdrawn"]) for row in rows],
                             [("0", "False"), ("1", "True"), ("2", "True"), ("3", "True")])
            replay = Simulation(load_saved_config(p)).run(output_dir=Path(directory)/'replay')
            for filename in ('events.jsonl', 'monthly.csv', 'apartments.csv', 'final_state.json'):
                self.assertEqual((p/filename).read_bytes(), (replay/filename).read_bytes())


if __name__ == '__main__':
    unittest.main()
