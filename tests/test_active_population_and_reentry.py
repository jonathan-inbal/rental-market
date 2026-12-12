import contextlib
import csv
import io
import json
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation, balance
from scripts.generate_data import generate, make_parser
from rental_abm.config import load_config, load_saved_config
from rental_abm.entities import BuyoutIncomeStream
from rental_abm.metrics import monthly_metrics
from rental_abm.storage import json_safe


class ActivePopulationAndReentryTests(unittest.TestCase):
    def test_initial_city_contains_all_900_households_and_no_outside_pool(self):
        with TemporaryDirectory() as temporary:
            folder=Path(temporary)/'city'
            args=make_parser().parse_args(['--output-dir',str(folder),'--apartments','1000','--tenants','900'])
            with contextlib.redirect_stdout(io.StringIO()):
                generate(args)
            cfg=config(outside_option_mode='initial_average')
            cfg=replace(cfg,run=replace(cfg.run,data_dir=str(folder),initialization='matching'))
            s=Simulation(cfg)
            self.assertEqual(len(s.city.leases),900)
            self.assertEqual(len(s.city.tenants),900)
            self.assertTrue(all(t.status=='resident' for t in s.city.tenants.values()))
            self.assertEqual(s.city.archived_tenants,{})
            self.assertEqual(s.city.pending_moves,[])
            self.assertEqual(s.city.pending,[])
            self.assertTrue(all(t.income_at(0)>s.current_rent(t) for t in s.city.tenants.values()))
            self.assertGreater(s.city.initialization_events[-1]['clearing_rounds'],1)
        self.assertEqual(sum(l.cash for l in s.city.landlords.values()),0)

    def test_departure_is_frozen_once_and_receives_no_future_income_or_stream_updates(self):
        with TemporaryDirectory() as temporary:
            s=Simulation(config('free_market',months=14,outside_option_mode='initial_average'))
            t=s.city.tenants['T1']
            t.income=200
            t.head_age=30
            t.buyout_income_streams=[BuyoutIncomeStream(500,0,3)]
            path=s.run(output_dir=Path(temporary))
            self.assertNotIn('T1',s.city.tenants)
            archive=s.city.archived_tenants['T1']
            self.assertEqual(archive['tenant']['status'],'priced_out')
            self.assertEqual(archive['tenant']['departure_month'],2)
            self.assertEqual(archive['last_record']['month'],2)
            self.assertEqual(archive['last_record']['base_income'],200)
            self.assertEqual(archive['last_record']['annuity_income'],500)
            self.assertAlmostEqual(archive['last_record']['head_age'],30+2/12)
            with (path/'tenants.csv').open() as handle:
                rows=[r for r in csv.DictReader(handle) if r['tenant_id']=='T1']
            self.assertEqual([row["month"] for row in rows], ["0", "1", "2"])
            self.assertEqual([row["entry_month"] for row in rows], ["0", "0", "0"])
            self.assertEqual([row["exit_month"] for row in rows], ["", "", "2"])
            self.assertEqual(rows[-1]['status'],'priced_out')
            self.assertEqual(rows[-1]['rent'],'')
            self.assertEqual(rows[-1]['consumption'],'')
            self.assertEqual(rows[-1]['continuation_value'],'')
            events=[json.loads(line) for line in (path/'events.jsonl').read_text().splitlines()]
            self.assertFalse(any(e.get('tenant_id')=='T1' and e['month']>2 for e in events))
            frozen=deepcopy(archive)
            saved=json.loads((path/'final_state.json').read_text())
            self.assertEqual(saved['archived_tenants']['T1'],json_safe(frozen))
            self.assertNotIn('T1',saved['tenants'])

    def test_rejected_candidates_are_archived_not_kept_as_outside_agents(self):
        s=Simulation(config(immigration_rate=4))
        s.city.month=1
        s._immigration()
        tid=next(t.id for t in s.city.tenants.values() if t.immigration_source_id)
        s.rules.search=lambda *args,**kwargs: []
        s._ordinary_choices(set())
        s._archive_departures()
        self.assertNotIn(tid,s.city.tenants)
        self.assertEqual(s.city.archived_tenants[tid]['tenant']['status'],'entry_rejected')
        row=monthly_metrics(s.city,s.policy,s.config.run.scenario,s.events,{})
        self.assertEqual(row['immigration_candidates'],1)
        self.assertEqual(row['immigrant_rejections'],1)
        self.assertNotIn('outside_count',row)

    def test_withdrawn_unit_pays_carrying_cost_and_reenters_only_above_inflated_cost(self):
        s=Simulation(config('free_market'))
        a=s.city.apartments['A6']
        a.withdrawn=True
        a.operating_cost=260
        s.city.month=s.transactions.withdrawal_reentry_month(a)
        row=monthly_metrics(s.city,s.policy,s.config.run.scenario,[],{})
        self.assertEqual(row['operating_costs'],1250+s.config.economy.withdrawn_monthly_cost)
        before=balance(s.city)
        s._settle()
        self.assertAlmostEqual(balance(s.city)-before,row['operating_profit'])
        bills = [e for e in s.events if e['event']=='operating_cost_paid' and e['apartment_id']=='A6']
        self.assertEqual([(e['amount'], e['cost_type']) for e in bills], [(100., 'withdrawn')])
        s._reactivate_withdrawn({'N1':1000,'N2':200})  # quality=1.3 -> estimate=260: equality stays off market
        self.assertTrue(a.withdrawn)
        s._reactivate_withdrawn({'N1':1000,'N2':201})
        self.assertFalse(a.withdrawn)
        self.assertEqual(a.available_from,s.city.month)
        self.assertEqual(a.next_review_month,s.city.month+12)
        self.assertIsNone(a.last_listing_month)
        self.assertIn('A6',{a.id for a in s.city.available()})
        self.assertTrue(any(e['event']=='apartment_reentered' for e in s.events))
        self.assertEqual(monthly_metrics(s.city,s.policy,s.config.run.scenario,[],{})['operating_costs'],1510)

    def test_replay_preserves_frozen_archives_and_active_households(self):
        with TemporaryDirectory() as temporary:
            cfg=config('free_market',months=4,immigration_rate=4,outside_option_mode='initial_average')
            s=Simulation(cfg)
            s.city.tenants['T1'].income=200
            first=s.run(output_dir=Path(temporary)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(temporary)/'second')
            for name in ('monthly.csv','events.jsonl','tenants.csv','landlords.csv','apartments.csv','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)


if __name__=='__main__':
    unittest.main()
