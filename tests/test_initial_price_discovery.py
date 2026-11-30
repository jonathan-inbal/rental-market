import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from common import config, Simulation, ROOT
from scripts.generate_data import generate, make_parser
from rental_abm.config import load_config, load_saved_config
from rental_abm.market import market_snapshot
from rental_abm.renovations import renovation_reference_rents


class InitialDiscoveryTests(unittest.TestCase):
    def make_config(self, root, enabled=True):
        folder=Path(root)/'city'
        args=make_parser().parse_args(['--output-dir',str(folder),'--apartments','24','--tenants','14',
            '--min-quality','1','--max-quality','1','--operating-cost','100','--maintenance-model','linear','--demographic-mode','legacy_uniform'])
        with contextlib.redirect_stdout(io.StringIO()):generate(args)
        cfg=config('free_market',months=2,neighborhood_income_feedback_start_month=1)
        return replace(cfg,run=replace(cfg.run,data_dir=str(folder),initialization='matching',initial_price_discovery=enabled))

    def test_competition_sets_prices_before_clock_or_cashflows_advance(self):
        with TemporaryDirectory() as root:
            cfg=self.make_config(root)
            old=Simulation(replace(cfg,run=replace(cfg.run,initial_price_discovery=False)))
            s=Simulation(cfg)
            self.assertEqual(len(s.city.leases),14)
            self.assertEqual(s.city.month,0)
            self.assertEqual(sum(l.cash for l in s.city.landlords.values()),0)
            self.assertLess(sum(l.rent for l in s.city.leases.values()),sum(l.rent for l in old.city.leases.values()))
            self.assertTrue(all(abs(l.rent-100)<1e-5 for l in s.city.leases.values()))
            self.assertTrue(all(n.attributes['desirability']==5 for n in s.city.neighborhoods.values()))
            initial_terms={}
            for ev in s.city.initialization_events:
                if ev['event']=='initial_lease_started':initial_terms.setdefault(ev['tenant_id'],ev['initial_term_months'])
            for l in s.city.leases.values():self.assertEqual(l.next_review_month,initial_terms[l.tenant_id])
            self.assertEqual(len(s.city.initial_market_rents),14)
            self.assertEqual(s.city.rental_history,[])
            self.assertTrue(all(abs(v-100)<1e-5 for v in market_snapshot(s.city,cfg.pricing).values()))
            s.city.month=1
            self.assertTrue(all(abs(v-100)<1e-5 for v in renovation_reference_rents(s.city,cfg.economy).values()))

    def test_vectorized_scores_equal_frozen_valuation(self):
        cfg=load_config(ROOT/'configs/city_1000_units_600_households_360_months.toml')
        # Avoid full discovery here: the comparison tests the optimized valuation itself.
        cfg=replace(cfg,run=replace(cfg.run,initial_price_discovery=False))
        s=Simulation(cfg)
        t=next(iter(s.city.tenants.values()))
        options=[(a.id,a.operating_cost+10) for a in list(s.city.apartments.values())[:20]]
        fast=s._initial_city_scores(t,options)
        for value,(aid,rent) in zip(fast,options):self.assertAlmostEqual(value,s.value(t,aid,rent),places=10)

    def test_inflation_sets_continuing_stabilized_cap(self):
        s=Simulation(config(stabilized_cap_mode='inflation',inflation_rate=.03,annual_cap=.02))
        a=s.city.apartments['A1'];s.city.month=a.next_review_month
        self.assertEqual(s.policy.annual_cap,.03)
        self.assertAlmostEqual(s.policy.maximum_legal_rent(a,s.city.month,new_lease=False),a.last_rent*1.03)
        fixed=Simulation(config(stabilized_cap_mode='fixed',inflation_rate=.03,annual_cap=.02))
        self.assertEqual(fixed.policy.annual_cap,.02)

    def test_replay_preserves_settled_initial_history_and_references(self):
        with TemporaryDirectory() as root:
            cfg=self.make_config(root)
            first=Simulation(cfg).run(output_dir=Path(root)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(root)/'second')
            for name in ('initial_state.json','monthly.csv','tenants.csv','events.jsonl','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)

    def test_income_feedback_begins_after_month_zero(self):
        with TemporaryDirectory() as root:
            s=Simulation(self.make_config(root))
            self.assertTrue(all(n.income_adjustment==0 for n in s.city.neighborhoods.values()))
            s.city.month=1;s._refresh_neighborhoods()
            self.assertTrue(any(abs(n.income_adjustment)>1e-8 for n in s.city.neighborhoods.values() if n.mean_income))
