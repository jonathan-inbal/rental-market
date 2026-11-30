import math
import unittest
from dataclasses import replace, asdict
from common import config, Simulation, balance
from rental_abm.entities import PendingMove
from rental_abm.market import market_snapshot
from rental_abm.transactions import TransactionError


class SearchPoolTests(unittest.TestCase):
    def prepare(self, scenario='buyout_reset', seed=123):
        cfg = config(scenario)
        cfg = replace(cfg, run=replace(cfg.run, seed=seed))
        s = Simulation(cfg)
        s.city.month = 1
        for a in s.city.available():
            a.asking_rent = 1000
        s.rules.landlord_valuation = lambda *args, **kwargs: 100
        return s

    def test_offers_do_not_search_or_reserve_before_shared_queue(self):
        s = self.prepare()
        calls = []
        s.rules.search = lambda *args, **kwargs: calls.append(True)
        offers = s._buyouts(market_snapshot(s.city, s.config.pricing), set())
        self.assertEqual(offers['T1'][0], 100)
        self.assertEqual(calls, [])
        self.assertEqual(s.city.reserved_ids(), set())
        event = next(e for e in s.events if e['event'] == 'buyout_offered')
        self.assertEqual(event['offered_payment'], event['bid'])

    def test_destination_maximizes_full_offer_utility_not_minimum_ask(self):
        s = self.prepare()
        def value(tenant, rent, quality, attributes, *, transfer=0, context=None, **kwargs):
            aid = context.apartment_id
            if aid == 'A1':
                return 100
            # A4: Ask=10, value at full offer=190.
            # A5: Ask=50, value at full offer=250; choose A5 despite its higher Ask.
            if aid == 'A4':
                return 90 + transfer
            if aid == 'A5':
                return -50 + 3 * transfer
            return -1000
        s.rules.valuation = value
        s._ordinary_choices(set(), {'T1': (100, 612)})
        self.assertEqual(len(s.city.pending), 1)
        deal = s.city.pending[0]
        self.assertEqual(deal.destination_id, 'A5')
        self.assertAlmostEqual(deal.ask, 50)
        self.assertAlmostEqual(deal.payment, 75)
        self.assertEqual(s.city.tenants['T1'].apartment_id, 'A1')
        self.assertIn('A5', s.city.reserved_ids())
        self.assertEqual(s.city.tenants['T1'].annuity_income_at(1), 0)
        s.city.month = 2
        s._execute_pending()
        self.assertEqual(s.city.tenants['T1'].apartment_id, 'A5')
        self.assertGreater(s.city.tenants['T1'].annuity_income_at(2), 0)
        s.city.assert_invariants()

    def test_tenant_stays_if_full_offer_cannot_improve_utility(self):
        s = self.prepare()
        s.rules.valuation = lambda *args, transfer=0, context=None, **kwargs: (
            100 if context.apartment_id == 'A1' else -100 + transfer)
        before = balance(s.city)
        s._ordinary_choices(set(), {'T1': (100, 612)})
        self.assertEqual(s.city.tenants['T1'].apartment_id, 'A1')
        self.assertEqual(s.city.pending, [])
        self.assertEqual(s.city.pending_moves, [])
        self.assertEqual(balance(s.city), before)

    def test_one_random_queue_includes_all_four_categories(self):
        orders = []
        for seed in range(4):
            s = self.prepare(seed=seed)
            s.city.apartments['A2'].next_review_month = 2
            s.city.leases['A2'].next_review_month = 2
            s.city.tenants['T3'].income = 1700  # distress despite no imminent review
            s.city.tenants['T4'].arrival_month = 1
            s.rules.valuation = lambda *args, **kwargs: 0
            s._ordinary_choices(set(), {'T1': (100, 612)})
            pool = next(e for e in s.events if e['event'] == 'search_pool')
            self.assertEqual(set(pool['tenant_ids']), {'T1', 'T2', 'T3', 'T4'})
            choices = [e['tenant_id'] for e in s.events if e['event'] == 'tenant_choice']
            self.assertEqual(choices, pool['tenant_ids'])
            orders.append(tuple(choices))
        self.assertGreater(len(set(orders)), 1)
        self.assertTrue(any(order[0] != 'T1' for order in orders))

    def test_residents_without_review_or_distress_do_not_search(self):
        s = self.prepare('free_market')
        s._ordinary_choices(set())
        pool = next(e for e in s.events if e['event'] == 'search_pool')
        self.assertEqual(pool['tenant_ids'], ['T1'])

    def test_first_in_queue_reserves_vacancy_for_buyout_or_ordinary_move(self):
        for first in ('T1', 'T2'):
            with self.subTest(first=first):
                s = self.prepare()
                s.city.apartments['A2'].next_review_month = 2
                s.city.leases['A2'].next_review_month = 2
                class FixedOrder:
                    def permutation(self, values):
                        return [first, 'T2' if first == 'T1' else 'T1']
                s.order_rng = FixedOrder()
                def value(tenant, rent, quality, attrs, *, transfer=0, context=None, **kwargs):
                    if context.apartment_id == tenant.apartment_id:
                        return 0
                    return 10 + transfer if context.apartment_id == 'A4' else -1000
                s.rules.valuation = value
                s._ordinary_choices(set(), {'T1': (100, 612)})
                commitments = [*s.city.pending, *s.city.pending_moves]
                self.assertEqual(len(commitments), 1)
                self.assertEqual(commitments[0].tenant_id, first)
                self.assertEqual(commitments[0].destination_id, 'A4')
                self.assertEqual(s.city.reserved_ids(), {'A4'})
                s.city.assert_invariants()

    def test_pending_ordinary_move_executes_or_cancels_atomically(self):
        s = self.prepare('free_market')
        move = PendingMove('T1', 'A1', 'A4', 1000, 2)
        before = balance(s.city)
        s.transactions.schedule_move(move)
        self.assertEqual(balance(s.city), before)
        state = asdict(s.city)
        with self.assertRaises(TransactionError):
            s.transactions.move('T2', 'A4', 1000)
        self.assertEqual(asdict(s.city), state)
        s.city.month = 2
        moved = s._execute_pending()
        self.assertEqual(moved, {'T1'})
        self.assertEqual(s.city.tenants['T1'].apartment_id, 'A4')
        self.assertEqual(s.city.apartments['A1'].available_from, 3)
        s.city.assert_invariants()
        s = self.prepare('free_market')
        s.transactions.schedule_move(PendingMove('T1', 'A1', 'A4', 3000, 2))
        s.city.tenants['T1'].income = 2000
        s.city.month = 2
        self.assertEqual(s._execute_pending(), set())
        self.assertEqual(s.city.pending_moves, [])
        self.assertEqual(s.city.reserved_ids(), set())
        self.assertEqual(s.city.tenants['T1'].apartment_id, 'A1')


if __name__ == '__main__':
    unittest.main()
