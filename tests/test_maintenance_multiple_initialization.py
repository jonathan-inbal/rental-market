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
from rental_abm.initial_rents import initial_rent_targets
from rental_abm.market import market_snapshot


class MaintenanceMultipleInitializationTests(unittest.TestCase):
    def test_generator_defaults_and_stock_are_reproducible_across_rent_rules(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            cities=[]
            for mode in ('maintenance_multiple','reference','condition_premium'):
                args=make_parser().parse_args(['--output-dir',str(root/mode),'--apartments','20','--tenants','10',
                                              '--initial-rent-mode',mode])
                with contextlib.redirect_stdout(io.StringIO()):generate(args)
                with (root/mode/'apartments.csv').open() as f:rows=list(csv.DictReader(f))
                cities.append(rows)
            for multiple,reference,condition in zip(*cities, strict=True):
                self.assertEqual(float(multiple['maintenance_base_cost']),200)
                quality = float(multiple['quality'])
                expected = 495. if quality == 3. else 450. - max(0., quality-4.) * 50./6.
                self.assertAlmostEqual(float(multiple['operating_cost']),expected)
                self.assertAlmostEqual(float(multiple['last_rent']),2*float(multiple['operating_cost']))
                for unit in (reference, condition):
                    self.assertEqual({k:v for k,v in multiple.items() if k!='last_rent'},
                                     {k:v for k,v in unit.items() if k!='last_rent'})
            for mode in ('condition_premium','maintenance_multiple'):
                self.assertEqual((root/mode/'tenants.csv').read_bytes(),(root/'reference/tenants.csv').read_bytes())

    def test_condition_target_spread_center_and_floor(self):
        def targets(stock, premium):
            return initial_rent_targets(stock, mode="condition_premium", multiplier=2., condition_premium=premium)

        stock = [(3., 495.), (5., 400.), (7., 425.)]
        self.assertEqual(targets(stock, 50.), [780., 880., 980.])
        self.assertEqual(targets(stock, 0.), [880.] * 3)
        self.assertEqual(targets(stock, 75.), [730., 880., 1030.])
        self.assertEqual(targets([(1., 1000.), (9., 400.)], 200.), [1000., 2200.])
        self.assertEqual(targets([], 50.), [])
        self.assertEqual(targets([(5.7, 345.)], 50.), [690.])

    def test_assigned_contracts_keep_their_supplied_rents(self):
        cfg = config()
        with (Path(cfg.run.data_dir)/"apartments.csv").open() as stream:
            contracts = {row["id"]: float(row["last_rent"]) for row in csv.DictReader(stream)}
        city = load_city(replace(cfg, run=replace(cfg.run, initial_rent_maintenance_multiplier=2.,
                                                   initial_rent_condition_premium=150.)))
        self.assertTrue(city.leases)
        for unit_id, lease in city.leases.items():
            self.assertEqual(lease.rent, contracts[unit_id])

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

    def test_config_and_archive_select_the_opening_rule(self):
        cfg=load_config(ROOT/'configs/city_1000_units_600_households_360_months.toml')
        self.assertEqual(cfg.run.initial_rent_maintenance_multiplier,2)
        self.assertEqual(cfg.run.initial_rent_mode,"condition_premium")
        self.assertEqual(cfg.run.initial_rent_condition_premium,50.)
        self.assertFalse(cfg.run.initial_price_discovery)
        with TemporaryDirectory() as folder:
            path = Path(folder)/"config_resolved.json"
            settings = cfg.as_dict()
            settings["run"]["initial_rent_condition_premium"] = 75.
            path.write_text(json.dumps(settings))
            saved = load_saved_config(folder)
            self.assertEqual((saved.run.initial_rent_mode, saved.run.initial_rent_condition_premium), ("condition_premium", 75.))
            for key in ("initial_rent_mode", "initial_rent_condition_premium"):
                del settings["run"][key]
            path.write_text(json.dumps(settings))
            old_run = load_saved_config(folder).run
        self.assertEqual(old_run.initial_rent_mode, "maintenance_multiple")
        city=load_city(replace(cfg, run=replace(old_run, data_dir=cfg.run.data_dir)))
        self.assertEqual(len(city.tenants),600)
        for a in city.apartments.values():
            self.assertEqual(a.maintenance_base_cost,200)
            self.assertAlmostEqual(a.last_rent,2*a.operating_cost)
        for bad in (0,.99,float('nan'),float('inf')):
            with self.assertRaises(ValueError):replace(cfg,run=replace(cfg.run,initial_rent_maintenance_multiplier=bad)).validate()
        for bad in (-1, float('nan'), float('inf'), True, '50'):
            with self.assertRaisesRegex(ValueError,"initial_rent_condition_premium"):
                replace(cfg,run=replace(cfg.run,initial_rent_condition_premium=bad)).validate()
        with self.assertRaisesRegex(ValueError,"initial_rent_mode"):
            replace(cfg,run=replace(cfg.run,initial_rent_mode="unknown")).validate()
