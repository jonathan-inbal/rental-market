import json
import csv
import math
import unittest
from dataclasses import replace
from tempfile import TemporaryDirectory
from pathlib import Path
from common import config, Simulation
from rental_abm.config import load_saved_config


class SuburbsMaintenanceFloorTests(unittest.TestCase):
    def simulation(self, **overrides):
        return Simulation(config(outside_option_mode='initial_average',suburbs_maintenance_floor_enabled=True,
                                 suburbs_occupancy_base='on_market',
                                 suburbs_rent_adjustment_speed=1.0, **overrides))

    def test_reference_unit_cost_is_derived_and_limits_price_decreases(self):
        s=self.simulation()
        expected=sum(a.operating_cost for a in s.city.apartments.values())/len(s.city.apartments)
        self.assertAlmostEqual(s.city.suburbs_maintenance_cost,expected)
        s.city.suburbs_rent=expected
        s.city.month=1;s._update_suburbs_rent()
        self.assertEqual(s.outside_rent,expected)
        self.assertTrue(s.events[-1]['floor_binding'])
        self.assertLess(s.events[-1]['proposed_rent'],expected)
        # The floor does not prevent upward feedback above the threshold.
        s.config=replace(s.config,economy=replace(s.config.economy,suburbs_target_occupancy=.4))
        s.city.month=2;s._update_suburbs_rent()
        self.assertGreater(s.outside_rent,expected)

    def test_floor_inflates_monthly_and_applies_without_an_active_city_market(self):
        s=self.simulation(inflation_rate=.03,suburbs_initial_maintenance_cost=250)
        s.city.suburbs_rent=250
        s.city.leases.clear()
        for t in s.city.tenants.values():t.apartment_id=None;t.status='prospect'
        for a in s.city.apartments.values():a.withdrawn=True
        for month in range(1,13):
            s.city.month=month;s._inflate_maintenance();s._update_suburbs_rent()
            self.assertAlmostEqual(s.outside_rent,250*1.03**(month/12))
        self.assertAlmostEqual(s.city.suburbs_maintenance_cost,257.5)
        self.assertIsNone(s.city.suburbs_pricing_occupancy)

    def test_positive_feedback_does_not_double_count_floor_inflation(self):
        s=self.simulation(inflation_rate=.03,suburbs_target_occupancy=.49,
                          suburbs_initial_maintenance_cost=250)
        s.city.suburbs_rent=250;s.city.month=1
        s._inflate_maintenance();s._update_suburbs_rent()
        self.assertAlmostEqual(s.outside_rent,250*1.03**(1/12))
        self.assertTrue(s.events[-1]['floor_binding'])

    def test_override_initial_floor_validation_and_replay(self):
        for bad in (-1,float('nan'),float('inf')):
            with self.assertRaises(ValueError):config(suburbs_initial_maintenance_cost=bad).validate()
        with TemporaryDirectory() as temporary:
            cfg=config(months=2,outside_option_mode='initial_average',suburbs_maintenance_floor_enabled=True,
                       suburbs_initial_maintenance_cost=3000,suburbs_rent_adjustment_speed=1.0,inflation_rate=.03)
            s=Simulation(cfg)
            self.assertEqual(s.outside_rent,3000)
            first=s.run(output_dir=Path(temporary)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(temporary)/'second')
            for name in ('initial_state.json','final_state.json','monthly.csv','tenants.csv','events.jsonl'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            with (first/'monthly.csv').open() as f:rows=list(csv.DictReader(f))
            for row in rows:self.assertGreaterEqual(float(row['suburbs_rent']),float(row['suburbs_maintenance_cost']))
