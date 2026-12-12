from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from common import config,Simulation
from rental_abm.config import load_config,load_saved_config,DEFAULT_CONFIG_PATH
from rental_abm.transactions import TransactionError


class MarketSupportedWithdrawalTests(unittest.TestCase):
    def test_two_percent_markdowns_stop_at_cost_when_market_supports_the_unit(self):
        s=Simulation(config('free_market'));a=s.city.apartments['A6'];a.operating_cost=100
        s.rules.pricing=lambda *args,**kwargs:1000
        snapshot={'N1':2000,'N2':2000}
        for month in range(1,201):
            s.city.month=month;s._price_vacancies(snapshot)
            self.assertFalse(a.withdrawn)
            self.assertGreaterEqual(a.asking_rent,100)
            if month==2:self.assertAlmostEqual(a.asking_rent,980)
            if month==3:self.assertAlmostEqual(a.asking_rent,960.4)
        self.assertEqual(a.asking_rent,100)
        self.assertFalse(any(e['event']=='apartment_withdrawn' for e in s.events))

    def test_low_fresh_pricing_proposal_cannot_withdraw_a_supported_unit(self):
        s=Simulation(config('free_market'));s.city.month=1
        a=s.city.apartments['A6'];a.operating_cost=200
        s.rules.pricing=lambda *args,**kwargs:100
        s._price_vacancies({'N1':2000,'N2':2000})
        self.assertFalse(a.withdrawn)
        self.assertEqual(a.asking_rent,200)

    def test_genuine_below_cost_market_can_withdraw_and_records_evidence(self):
        s=Simulation(config('free_market'));s.city.month=1
        a=s.city.apartments['A6'];a.operating_cost=100
        s.rules.pricing=lambda *args,**kwargs:80
        s._price_vacancies({'N1':20,'N2':20})
        self.assertTrue(a.withdrawn)
        event=next(e for e in s.events if e['event']=='apartment_withdrawn' and e['apartment_id']==a.id)
        self.assertEqual(event['withdrawal_rule'],'market_support')
        self.assertEqual(event['market_estimate'],a.quality*20)
        self.assertLess(event['market_minus_maintenance'],0)
        self.assertIsNone(event['previous_contract_rent'])

    def test_profitable_existing_tenancy_receives_a_viable_renewal(self):
        s=Simulation(config('free_market'));s.city.month=12
        with self.assertRaisesRegex(TransactionError,'requires a unit-specific market estimate'):
            s.transactions.withdraw_apartment('A6',100,'test')
        a=s.city.apartments['A3'];a.operating_cost=250
        for n in s.city.neighborhoods.values():n.reference_rent=20
        s.rules.pricing=lambda *args,**kwargs:50
        s._reviews()
        self.assertFalse(a.withdrawn)
        self.assertEqual(s.city.leases[a.id].rent,1800)
        self.assertEqual(a.next_review_month,24)
        self.assertNotIn('T3',s.city.displaced_sources)

    def test_transaction_guard_blocks_withdrawal_when_market_or_existing_rent_covers_cost(self):
        s=Simulation(config('free_market'));s.city.month=12
        with self.assertRaisesRegex(TransactionError,'below-cost unit-specific'):
            s.transactions.withdraw_apartment('A6',100,'test',market_estimate=2000)
        with self.assertRaisesRegex(TransactionError,'cost-covering existing tenancy'):
            s.transactions.withdraw_apartment('A3',100,'test',market_estimate=100)

    def test_new_defaults_are_saved_and_legacy_archives_keep_their_assumptions(self):
        cfg=load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(cfg.pricing.markdown_milestones, ((6, .10), (12, .05)))
        self.assertEqual(cfg.pricing.withdrawal_rule,'vacancy_wait_review')
        self.assertEqual((cfg.pricing.vacancy_floor_multiple, cfg.pricing.vacancy_deadline_months), (1.2, 12))
        with TemporaryDirectory() as temporary:
            saved=Simulation(config(months=1)).run(output_dir=temporary)
            p=saved/'config_resolved.json';raw=json.loads(p.read_text());raw['pricing'].pop('withdrawal_rule')
            p.write_text(json.dumps(raw))
            self.assertEqual(load_saved_config(saved).pricing.withdrawal_rule,'legacy_quote')

    def test_current_competitive_leases_prevent_stale_low_estimates_from_withdrawing_units(self):
        s=Simulation(config('free_market'));s.city.month=1
        for aid in ('A1','A2','A3'):s.city.apartments[aid].neighborhood_id='N2'
        a=s.city.apartments['A6'];a.operating_cost=100
        s.rules.pricing=lambda *args,**kwargs:80
        s._price_vacancies({'N1':20,'N2':20})
        self.assertFalse(a.withdrawn)
        self.assertEqual(a.asking_rent,100)
        a.withdrawn=True
        s.city.month = s.transactions.withdrawal_reentry_month(a)
        s._reactivate_withdrawn({'N1':20,'N2':20})
        self.assertFalse(a.withdrawn)
        event=next(e for e in s.events if e['event']=='apartment_reentered')
        self.assertGreater(event['market_estimate'],a.operating_cost)
        self.assertLess(event['pricing_market_estimate'],a.operating_cost)

    def test_stabilized_contracts_are_excluded_from_competitive_support_evidence(self):
        s=Simulation(config('stabilized'));s.city.month=1
        for aid in ('A1','A2','A3'):s.city.apartments[aid].neighborhood_id='N2'
        a=s.city.apartments['A6'];a.operating_cost=100
        s.rules.pricing=lambda *args,**kwargs:80
        # Two protected leases plus one competitive lease are insufficient
        # evidence when minimum_observations is three.
        s._price_vacancies({'N1':20,'N2':20})
        self.assertTrue(a.withdrawn)
