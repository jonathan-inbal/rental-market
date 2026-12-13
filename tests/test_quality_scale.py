import csv
import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from statistics import fmean
from dataclasses import replace
from common import config, Simulation, ROOT
from scripts.generate_data import make_parser, generate
from rental_abm.config import load_config
from rental_abm.entities import RentalRecord
from rental_abm.renovations import renovation_options


class QualityScaleTests(unittest.TestCase):
    def test_generator_accepts_a_ten_point_range_and_preserves_the_rescaling_relationship(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            for name, extra in [('old',['--min-quality','.5','--max-quality','5',
                                       '--operating-cost','350','--min-reference-rent','1000',
                                       '--max-reference-rent','2200']),('new',['--min-quality','1','--max-quality','10',
                                                                             '--operating-cost','175'])]:
                args=make_parser().parse_args(['--output-dir',str(root/name),'--apartments','1000','--tenants','900','--maintenance-model','linear','--initial-rent-mode','reference',*extra])
                with contextlib.redirect_stdout(io.StringIO()):generate(args)
            def rows(name, table):
                with (root/name/table).open() as f:return list(csv.DictReader(f))
            previous,current=rows('old','apartments.csv'),rows('new','apartments.csv')
            for a,b in zip(previous,current):
                self.assertTrue(1<=float(b['quality'])<=10)
                self.assertAlmostEqual(float(b['quality']),2*float(a['quality']))
                self.assertEqual(a['operating_cost'],b['operating_cost'])
                self.assertEqual(a['last_rent'],b['last_rent'])
            self.assertAlmostEqual(sum(float(r['quality']) for r in current)/1000,5.667059578652,delta=.2)
            self.assertEqual(rows('old','tenants.csv'),rows('new','tenants.csv'))

    def test_default_generation_uses_three_to_seven_and_prices_from_resulting_quality(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)/"city"
            args = make_parser().parse_args(["--output-dir", str(folder), "--apartments", "1000", "--tenants", "0"])
            with contextlib.redirect_stdout(io.StringIO()):
                generate(args)
            with (folder/"apartments.csv").open() as handle:
                units = list(csv.DictReader(handle))
            qualities = [float(unit["quality"]) for unit in units]
            self.assertTrue(all(3 <= quality <= 7 for quality in qualities))
            self.assertLess(min(qualities), 3.05)
            self.assertGreater(max(qualities), 6.95)
            self.assertAlmostEqual(sum(qualities)/len(qualities), 5, delta=.15)
            self.assertEqual(args.initial_rent_mode, "condition_premium")
            mean_upkeep = fmean(float(unit["operating_cost"]) for unit in units)
            mean_condition = fmean(qualities)
            for unit, quality in zip(units, qualities):
                expected = 495. if quality == 3. else 450. - max(0., quality-4.) * 50./6.
                self.assertAlmostEqual(float(unit["operating_cost"]), expected)
                self.assertAlmostEqual(float(unit["last_rent"]), 2 * mean_upkeep + 50 * (quality - mean_condition))

    def test_only_full_upgrades_that_fit_ten_point_limit_are_offered(self):
        cfg=config('free_market',renovation_enabled=True,minimum_quality=1,maximum_quality=10)
        s=Simulation(cfg);s.city.month=1
        s.city.rental_history=[RentalRecord(0,'x','A4','N2',1000,1,False)]
        a=s.city.apartments['A6'];s.city.landlords[a.owner_id].cash=1e6
        for quality,expected in [(7,[1,2]),(8,[1,2]),(9,[1]),(9.5,[]),(10,[])]:
            a.quality=quality
            self.assertEqual([o.gain for o in renovation_options(s.city,a,cfg.economy,s.policy)],expected)
        s.config=replace(cfg,economy=replace(cfg.economy,maximum_quality=12))
        self.assertEqual([o.gain for o in renovation_options(s.city,a,s.config.economy,s.policy)],[1,2])

    def test_new_quality_bounds_and_degradation_floor(self):
        cfg=load_config(ROOT/'configs/city_1000_units_900_households_360_months.toml')
        self.assertEqual((cfg.economy.minimum_quality,cfg.economy.maximum_quality),(1,10))
        s=Simulation(config(degradation_enabled=True,minimum_quality=1,maximum_quality=10))
        a=s.city.apartments['A6'];a.quality=1.5;a.operating_cost=262.5
        s.city.month=120;s._degrade_quality()
        self.assertEqual(a.quality,1)
        self.assertEqual(a.operating_cost,175)
        for maximum in (.5,float('inf'),float('nan')):
            with self.assertRaises(ValueError):config(minimum_quality=1,maximum_quality=maximum).validate()
