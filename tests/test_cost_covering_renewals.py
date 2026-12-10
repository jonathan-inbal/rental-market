import unittest
from dataclasses import asdict
from common import config, Simulation
from rental_abm.market import market_snapshot
from rental_abm.metrics import monthly_metrics
from rental_abm.transactions import TransactionError


class CostCoveringRenewalTests(unittest.TestCase):
    def test_expected_nonrenewal_can_be_reserved_ahead_and_counts_as_forced_move(self):
        s=self.prepare_expiry()
        s.city.month=11
        s._ordinary_choices(set())
        self.assertEqual(len(s.city.pending_moves),1)
        move=s.city.pending_moves[0]
        self.assertEqual(move.tenant_id,'T3')
        self.assertEqual(move.reason,'nonrenewal_move')
        s.city.month=12
        s._execute_pending()
        s._reviews()
        self.assertTrue(s.city.apartments['A3'].withdrawn)
        m=monthly_metrics(s.city,s.policy,s.config.run.scenario,s.events,{})
        self.assertEqual(m['forced_moves'],1)
        self.assertEqual(m['entries'],0)
        self.assertEqual(s.city.tenants['T3'].status,'resident')

    def prepare_expiry(self):
        s=Simulation(config('free_market'))
        s.city.month=12
        for a in s.city.apartments.values():
            if a.id!='A3':
                a.next_review_month=100
                if a.id in s.city.leases:
                    s.city.leases[a.id].next_review_month=100
        s.rules.pricing=lambda *args, **kwargs: 200
        s.city.apartments['A3'].operating_cost=2000
        s.city.neighborhoods['N1'].reference_rent=100
        for a in s.city.available():
            a.asking_rent=300
        return s

    def test_renewal_can_raise_rent_to_a_cost_covering_quote(self):
        s=self.prepare_expiry()
        s.city.apartments['A3'].operating_cost=250
        s.city.apartments['A3'].last_rent=200
        s.city.leases['A3'].rent=200
        s.rules.pricing=lambda *args,**kwargs: 300
        s._reviews()
        self.assertEqual(s.city.leases['A3'].rent,300)
        self.assertEqual(s.city.leases['A3'].next_review_month,24)
        self.assertFalse(s.city.apartments['A3'].withdrawn)
        self.assertEqual(s.city.displaced_sources,{})

    def test_nonrenewal_displaces_tenant_into_same_month_search_with_correct_accounting(self):
        s=self.prepare_expiry()
        s._reviews()
        self.assertTrue(s.city.apartments['A3'].withdrawn)
        self.assertEqual(s.city.displaced_sources,{'T3':'A3'})
        self.assertIsNone(s.city.tenants['T3'].apartment_id)
        s._ordinary_choices(set())
        self.assertEqual(s.city.tenants['T3'].status,'resident')
        self.assertNotEqual(s.city.tenants['T3'].apartment_id,'A3')
        self.assertEqual(s.city.displaced_sources,{})
        m=monthly_metrics(s.city,s.policy,s.config.run.scenario,s.events,{})
        self.assertEqual(m['forced_moves'],1)
        self.assertEqual(m['moves_within_city'],1)
        self.assertEqual(m['entries'],0)
        self.assertEqual(m['occupied_withdrawals'],1)
        s.city.assert_invariants()

    def test_nonrenewal_can_force_exit_when_no_city_apartment_is_feasible(self):
        s=self.prepare_expiry()
        s._reviews()
        for a in s.city.available():
            a.asking_rent=10000
        s._ordinary_choices(set())
        self.assertEqual(s.city.tenants['T3'].status,'migrated_out')
        m=monthly_metrics(s.city,s.policy,s.config.run.scenario,s.events,{})
        self.assertEqual(m['forced_exits'],1)
        self.assertEqual(m['exits'],1)
        self.assertEqual(m['entries'],0)
        self.assertEqual(s.city.displaced_sources,{})
        s._settle()
        s.city.assert_invariants()

    def test_no_early_termination_of_existing_contract(self):
        s=self.prepare_expiry()
        s.city.month=11
        before=asdict(s.city)
        with self.assertRaisesRegex(TransactionError,'only at lease expiry'):
            s.transactions.withdraw_apartment('A3',200,'test')
        self.assertEqual(asdict(s.city),before)
        s._reviews()
        self.assertIn('A3',s.city.leases)

    def test_stabilized_vacancies_use_legal_market_rent_and_existing_leases_remain_protected(self):
        s=Simulation(config('stabilized'))
        s.city.month=1
        s.city.apartments['A4'].operating_cost=2000
        s.rules.pricing=lambda market,cost,ceiling,**kwargs: min(100,ceiling)
        s._price_vacancies(market_snapshot(s.city,s.config.pricing))
        self.assertTrue(s.city.apartments['A4'].withdrawn)
        self.assertEqual(s.city.apartments['A5'].asking_rent,250)
        s=Simulation(config('buyout_reset'))
        s.city.month=1
        s.city.apartments['A4'].operating_cost=2000
        s.rules.pricing=lambda *args,**kwargs:100
        s.city.neighborhoods['N2'].reference_rent=3000
        s._price_vacancies(market_snapshot(s.city,s.config.pricing))
        self.assertEqual(s.city.apartments['A4'].asking_rent,2000)
        s.city.apartments['A1'].operating_cost=2000
        s.city.month=2
        s._reviews()
        self.assertAlmostEqual(s.city.leases['A1'].rent,612)
        self.assertFalse(s.city.apartments['A1'].withdrawn)

    def test_transactions_reject_below_cost_quotes_except_when_legally_capped(self):
        s=Simulation(config('free_market'))
        s.city.month=1
        with self.assertRaisesRegex(TransactionError,'below maintenance'):
            s.transactions.move('T1','A6',200)
        s=Simulation(config('stabilized'))
        s.city.month=1
        s.city.apartments['A4'].operating_cost=2000
        with self.assertRaisesRegex(TransactionError,'below maintenance'):
            s.transactions.move('T1','A4',1000)
        s.transactions.move('T1','A4',1150)
        self.assertEqual(s.city.leases['A4'].rent,1150)

    def test_next_month_quotes_cover_known_maintenance_inflation(self):
        s=Simulation(config('free_market',inflation_rate=.12))
        s.city.month=1
        for a in s.city.available():
            a.asking_rent=250
        s.rules.valuation=lambda *args,context=None,**kwargs: 100 if context.apartment_id=='A6' else 0
        s._ordinary_choices(set())
        move=s.city.pending_moves[0]
        self.assertEqual(move.destination_id,'A6')
        expected=250*(1+s.config.economy.monthly_inflation_rate)
        self.assertAlmostEqual(move.destination_rent,expected)
        s.city.month=2
        s._inflate_maintenance()
        s._execute_pending()
        self.assertGreaterEqual(s.city.leases['A6'].rent+1e-8,s.city.apartments['A6'].operating_cost)


if __name__=='__main__':
    unittest.main()
