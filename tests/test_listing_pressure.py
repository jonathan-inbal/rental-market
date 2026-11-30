from dataclasses import replace
from math import exp, log
import unittest
import json
import numpy as np

from common import Simulation
from test_posted_rent_pricing import settings
from rental_abm.listing_pressure import LocalInventory, discounted_months, predicted_wait


class ListingPressureTests(unittest.TestCase):
    def test_neighborhood_inventory_before_quotes_excludes_self(self):
        sim = Simulation(settings())
        u = sim.city.apartments["A1"]
        new = replace(u,id="new",listing_start_month=None,last_listing_month=None,asking_rent=0.)
        old = replace(u,id="old",listing_start_month=4,last_listing_month=8,asking_rent=1100.)
        other = replace(old,id="other",neighborhood_id="different",asking_rent=10000.)
        snapshot = LocalInventory([new, old, other],9)
        old.asking_rent=9000.
        self.assertEqual(snapshot.signals(new,800.), (0,5,1,1100.))
        self.assertEqual(snapshot.signals(old,800.), (5,0,1,800.))
        self.assertEqual(snapshot.signals(other,800.), (5,0.,0,800.))
        weights=(0,1,1,1,1,1,0,0)
        self.assertGreater(predicted_wait(weights,1200.,800.,(1,4,2,1100.),5.),
                           predicted_wait(weights,800.,800.,(0,1,1,1100.),5.))
        self.assertIsNone(predicted_wait(weights,0.,800.,(0,0,0,800.),5.))
        fitted=np.array([.3,1.,.05,.03,1.46,1.,-.8,-1.1])
        self.assertEqual(predicted_wait(fitted,1457.,1200.,(8,13,21,1000.),5.5),
                         predicted_wait(json.loads(json.dumps(fitted.tolist())),1457.,1200.,(8,13,21,1000.),5.5))

    def test_quote_markup_grace_then_monthly_cuts_and_reset(self):
        cfg=settings()
        cfg=replace(cfg,pricing=replace(cfg.pricing,opening_listing_markup=.05,vacancy_markdown_after_months=3,
            vacancy_discount_rate=.02,vacancy_wait_weights=(0.,)*8,vacancy_rent_intercept=0.,
            vacancy_rent_wait_discount=.01))
        sim=Simulation(cfg)
        u=sim.city.apartments['A6']
        u.asking_rent=0.
        u.last_listing_month=u.listing_start_month=None
        u.last_rent=2000.
        u.operating_cost=100.
        prices=[]
        for m in (10,11,12,13,14):
            sim.city.month=m
            sim._price_vacancies({})
            quote=next(e for e in reversed(sim.events) if e['event']=='listing_priced' and e['apartment_id']==u.id)
            self.assertEqual(quote['expected_wait_at_quote'],6.)
            if m==10:
                self.assertAlmostEqual(quote['asking_rent'],quote['market_estimate']*exp(-.06)*1.05)
            prices.append(quote['asking_rent'])
        self.assertEqual(prices[:3],[prices[0]]*3)
        self.assertAlmostEqual(prices[3],prices[0]*.98)
        self.assertAlmostEqual(prices[4],prices[3]*.98)
        self.assertEqual(discounted_months(20,16,16,3),2)
        self.assertEqual(discounted_months(22,21,21,3),0)

    def test_opening_state_quote_counts_toward_grace_without_spell_timestamp(self):
        cfg=settings()
        cfg=replace(cfg,pricing=replace(cfg.pricing,vacancy_markdown_after_months=3))
        sim=Simulation(cfg)
        sim.city.month=1
        u=sim.city.apartments["A6"]
        u.available_from=1
        u.asking_rent=1800.
        u.last_listing_month=0
        u.listing_start_month=None
        u.operating_cost=100.
        for month, expected in [(1,1800.),(2,1800.),(3,1800.*.98)]:
            sim.city.month=month
            sim._price_vacancies({})
            self.assertEqual(u.listing_start_month,0)
            self.assertAlmostEqual(u.asking_rent,expected)

    def test_pressure_quote_obeys_floor_and_regulated_vacancy_cap(self):
        for policy in ('free_market','stabilized'):
            cfg=settings(policy)
            cfg=replace(cfg,pricing=replace(cfg.pricing,vacancy_wait_weights=(0.,)*8,
                                            vacancy_rent_intercept=log(5), opening_listing_markup=.05))
            sim=Simulation(cfg)
            sim.city.month=8
            u=next(iter(sim.city.available()))
            u.last_listing_month=u.listing_start_month=None
            if policy=='stabilized':
                u.stabilized=True
                u.last_rent=350.
            u.operating_cost=2000.
            sim._price_vacancies({})
            if policy=='stabilized':
                self.assertLessEqual(u.asking_rent,sim.policy.maximum_legal_rent(u,8,new_lease=True))
            else:
                self.assertGreaterEqual(u.asking_rent,2400.)
