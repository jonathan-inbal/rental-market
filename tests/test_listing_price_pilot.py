from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

import pandas as pd
from common import ROOT, config

sys.path.insert(0, str(ROOT / "analysis/listing_price_pilot"))
from branches import FIRST, ListingExperiment, MatchedOrder, event_digest, select_listings
from diagnostic import TrialCity
from renovation_pairs import settlement, summarize_branch
from test_shared_landlord_profit import fixture
from trial_results import control_digest


class ListingPricePilotTests(unittest.TestCase):
    def test_focal_price_is_exact_and_control_uses_the_standard_opening_draw(self):
        baseline, unit = fixture()
        baseline._price_with_appraisal([unit])
        for specified, expected in ((None, unit.asking_rent), (500., 500.)):
            base, subject = fixture()
            trial = TrialCity.__new__(TrialCity)
            trial.__dict__.update(vars(base))
            trial.focal = (trial.city.month, subject.id)
            trial.trial_price = specified
            trial._price_vacancies({})
            post = trial.city.posted_rents[trial.city.month][subject.id]
            self.assertEqual(post.rent, expected)
            self.assertIsNone(post.lowest_rent)
            self.assertIs(trial.forecast_at_origin, trial.appraisal.forecast(subject))

    def test_paired_cash_discounts_invoices_on_commitment_and_outside_use_only_when_withdrawn(self):
        unit=SimpleNamespace(state="renovating",quality=1.,withdrawn=False,on_market=False,renovation_end_month=12)
        sim=SimpleNamespace(city=SimpleNamespace(month=11,apartments={"A":unit},leases={}),
                            config=SimpleNamespace(economy=SimpleNamespace(monthly_discount_factor=.9,monthly_inflation_rate=0.)),
                            events=[dict(event="renovation_started",apartment_id="A",cost=15000.),
                                    dict(event="operating_cost_paid",apartment_id="A",amount=1000.)])
        first=settlement(sim,"A",0,600.)
        self.assertEqual(first["cash_pv"],-15900.)
        self.assertEqual(first["outside_use_pv"],0.)
        sim.city.month=12
        unit.state,unit.withdrawn,unit.renovation_end_month="withdrawn",True,None
        sim.events=[]
        second=settlement(sim,"A",1,600.)
        report=summarize_branch(pd.DataFrame([first,second]))
        self.assertEqual(report["months_to_first_rent"],2)
        self.assertEqual(report["ever_paid"],0)
        self.assertEqual(report["construction_months"],1)
        self.assertEqual(report["months_to_first_renovation"],0)
        self.assertAlmostEqual(report["economic_value_pv"],-15900.+.81*600)

    def test_archived_event_hash_retains_economic_amounts(self):
        original=[dict(event="reserve_activated",incremental_profit_pv=800.)]
        enriched=[dict(**original[0],rental_outside_use_pv=0.)]
        self.assertEqual(control_digest(enriched,True),event_digest(original))
        self.assertNotEqual(control_digest(enriched,False),event_digest(original))
        enriched[0]["incremental_profit_pv"]+=1
        self.assertNotEqual(control_digest(enriched,True),event_digest(original))

    def test_common_draws_preserve_order_and_visibility_of_remaining_options(self):
        ids = [f"A{i:02}" for i in range(40)]
        city = SimpleNamespace(month=FIRST)
        sim = SimpleNamespace(city=city, config=config(), unit_index={k: i for i, k in enumerate(ids)})
        tenant = SimpleNamespace(id="T1", information_score=.5)
        options = [SimpleNamespace(id=k) for k in ids]
        def visible(options):
            return {a.id for a in ListingExperiment._visible_units(sim, tenant, options, None)}
        first = visible(options)
        self.assertEqual(len(first), 20)
        self.assertEqual(first, visible(options[::-1]))
        removed = next(iter(first))
        after = visible([item for item in options if item.id != removed])
        self.assertTrue(first - {removed} <= after)
        order = MatchedOrder(95843, FIRST)
        self.assertEqual([i for i in order.permutation(ids) if i != removed],
                         order.permutation([i for i in ids if i != removed]))

    def test_stratified_draw_uses_distinct_units(self):
        pool = pd.DataFrame([dict(unit=str(i), month=FIRST+m, vacancy=i/100)
                             for m in range(3) for i in range(60)])
        sample = select_listings(pool, 95843)
        self.assertEqual(sample.groupby("band", observed=True).size().tolist(), [10, 10, 10])
        self.assertEqual(sample.unit.nunique(), 30)
