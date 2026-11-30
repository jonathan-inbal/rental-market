import contextlib
import csv
import io
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common import ROOT, config, Simulation
from scripts.generate_data import generate, make_parser
from rental_abm.config import load_config, load_saved_config
from rental_abm.initialization import load_city
from rental_abm.market import market_snapshot


class MaintenanceMultipleInitializationTests(unittest.TestCase):
    def test_generator_defaults_and_stock_are_reproducible_across_rent_rules(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            cities=[]
            for mode in ('maintenance_multiple','reference'):
                args=make_parser().parse_args(['--output-dir',str(root/mode),'--apartments','20','--tenants','10',
                                              '--initial-rent-mode',mode])
                with contextlib.redirect_stdout(io.StringIO()):generate(args)
                with (root/mode/'apartments.csv').open() as f:rows=list(csv.DictReader(f))
                cities.append(rows)
            for multiple,reference in zip(*cities):
                self.assertEqual(float(multiple['maintenance_base_cost']),200)
                self.assertAlmostEqual(float(multiple['operating_cost']),200*(.75+.5*float(multiple['quality'])))
                self.assertAlmostEqual(float(multiple['last_rent']),5*float(multiple['operating_cost']))
                self.assertEqual({k:v for k,v in multiple.items() if k!='last_rent'},
                                 {k:v for k,v in reference.items() if k!='last_rent'})
            self.assertEqual((root/'maintenance_multiple/tenants.csv').read_bytes(),(root/'reference/tenants.csv').read_bytes())

    def test_matching_uses_multiple_and_stops_once_housed_then_replays(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary);folder=root/'city'
            args=make_parser().parse_args(['--output-dir',str(folder),'--apartments','24','--tenants','14',
                                          '--min-quality','1','--max-quality','1','--operating-cost','100'])
            with contextlib.redirect_stdout(io.StringIO()):generate(args)
            cfg=config('free_market',months=2,outside_option_mode='initial_average',maintenance_cost_model='affine')
            cfg=replace(cfg,run=replace(cfg.run,data_dir=str(folder),initialization='matching',
                                       initial_rent_maintenance_multiplier=10,initial_price_discovery=False))
            s=Simulation(cfg)
            first=[e for e in s.city.initialization_events if e['event']=='listing_priced']
            self.assertEqual(len(first),24)
            self.assertTrue(all(e['asking_rent']==1250 for e in first))
            self.assertEqual(len(s.city.leases),14)
            self.assertTrue(all(l.rent==1250 for l in s.city.leases.values()))
            self.assertTrue(all(a.asking_rent==1250 for a in s.city.available()))
            self.assertEqual(s.city.month,0)
            self.assertEqual(sum(l.cash for l in s.city.landlords.values()),0)
            self.assertFalse(any(e['event']=='initial_competitive_discount' for e in s.city.initialization_events))
            self.assertEqual(len(s.city.initial_market_rents),14)
            self.assertTrue(all(value==1250 for value in market_snapshot(s.city,cfg.pricing).values()))
            first_path=s.run(output_dir=root/'runs')
            second_path=Simulation(load_saved_config(first_path)).run(output_dir=root/'replays')
            for name in ('initial_state.json','final_state.json','monthly.csv','events.jsonl','tenants.csv','apartments.csv'):
                self.assertEqual((first_path/name).read_bytes(),(second_path/name).read_bytes(),name)

    def test_discounts_still_house_low_income_tenants_without_advancing_time(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary);folder=root/'city'
            args=make_parser().parse_args(['--output-dir',str(folder),'--apartments','24','--tenants','14',
                '--min-quality','1','--max-quality','1','--operating-cost','100','--demographic-mode','legacy_uniform',
                '--min-income','1000','--max-income','1000'])
            with contextlib.redirect_stdout(io.StringIO()):generate(args)
            cfg=config('free_market',maintenance_cost_model='affine')
            cfg=replace(cfg,run=replace(cfg.run,data_dir=str(folder),initialization='matching',
                                       initial_rent_maintenance_multiplier=10,initial_price_discovery=False))
            s=Simulation(cfg)
            self.assertEqual(len(s.city.leases),14)
            self.assertTrue(all(l.rent<1000 for l in s.city.leases.values()))
            self.assertTrue(all(l.rent>=125 for l in s.city.leases.values()))
            self.assertEqual(s.city.month,0)
            self.assertEqual(sum(l.cash for l in s.city.landlords.values()),0)
            self.assertTrue(any(e['event']=='initial_listing_discount' for e in s.city.initialization_events))

    def test_standard_config_has_new_initialization_and_validates_multiplier(self):
        cfg=load_config(ROOT/'configs/city_1000_units_600_households_360_months.toml')
        self.assertEqual(cfg.run.initial_rent_maintenance_multiplier,5)
        self.assertFalse(cfg.run.initial_price_discovery)
        city=load_city(cfg)
        self.assertEqual(len(city.tenants),600)
        for a in city.apartments.values():
            self.assertEqual(a.maintenance_base_cost,200)
            self.assertAlmostEqual(a.last_rent,5*a.operating_cost)
        for bad in (0,.99,float('nan'),float('inf')):
            with self.assertRaises(ValueError):replace(cfg,run=replace(cfg.run,initial_rent_maintenance_multiplier=bad)).validate()
