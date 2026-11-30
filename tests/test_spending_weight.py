import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation
from rental_abm.config import load_saved_config


class SpendingWeightTests(unittest.TestCase):
    def simulation(self, weight, utility):
        cfg=config(spending_utility_multiplier=weight,income_preference_sensitivity=0)
        cfg=replace(cfg,components=replace(cfg.components,utility=utility))
        return Simulation(cfg)

    def test_rent_sensitivity_doubles_without_changing_quality_sensitivity(self):
        for utility in ('log_housing','income_sensitive'):
            one,two=(self.simulation(weight,utility) for weight in (1,2))
            t1,t2=one.city.tenants['T1'],two.city.tenants['T1']
            u1,u2=one.rules.utility,two.rules.utility
            rent_effect1=u1(t1,2000,2,{'amenity':1})-u1(t1,3000,2,{'amenity':1})
            rent_effect2=u2(t2,2000,2,{'amenity':1})-u2(t2,3000,2,{'amenity':1})
            self.assertAlmostEqual(rent_effect2,2*rent_effect1)
            self.assertAlmostEqual(u1(t1,2000,3,{})-u1(t1,2000,2,{}),
                                   u2(t2,2000,3,{})-u2(t2,2000,2,{}))

    def test_stronger_spending_weight_can_reverse_a_quality_rent_tradeoff(self):
        for utility in ('log_housing','income_sensitive'):
            for weight,prefer_expensive in ((1,True),(2,False)):
                s=self.simulation(weight,utility);t=s.city.tenants['T1']
                t.income=6000;t.alpha=.35
                s.city.apartments['A1'].quality=1
                s.city.apartments['A6'].quality=3
                s.city.neighborhoods['N2'].attributes=dict(s.city.neighborhoods['N1'].attributes)
                cheap=s.value(t,'A1',3000);expensive=s.value(t,'A6',4000)
                self.assertEqual(expensive>cheap,prefer_expensive)
                s.city.month=1
                s.transactions._check_move(t.id,'A6',4000)
                self.assertEqual(s.budget_consumption(t,4000),2000)

    def test_config_validation(self):
        for bad in (0,-1,float('inf'),float('nan')):
            with self.assertRaises(ValueError):config(spending_utility_multiplier=bad).validate()

    def test_weight_is_preserved_by_replay(self):
        with TemporaryDirectory() as temporary:
            s=self.simulation(2,'income_sensitive')
            s.config=replace(s.config,run=replace(s.config.run,months=2))
            first=s.run(output_dir=Path(temporary)/'first')
            replay=load_saved_config(first)
            self.assertEqual(replay.economy.spending_utility_multiplier,2)
            second=Simulation(replay).run(output_dir=Path(temporary)/'second')
            for name in ('monthly.csv','tenants.csv','events.jsonl','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
