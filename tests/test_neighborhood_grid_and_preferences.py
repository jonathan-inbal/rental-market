import contextlib
import io
import csv
import json
import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation
from scripts.generate_data import generate, make_parser
from rental_abm.config import load_saved_config
from rental_abm.entities import Neighborhood, BuyoutIncomeStream
from rental_abm.initialization import load_city
from rental_abm.decisions.valuation import minimum_ask


class NeighborhoodAndPreferenceTests(unittest.TestCase):
    def test_empty_city_uses_neutral_weights_not_an_initial_income_reference(self):
        s=self.setup_city()
        s.city.month=1
        s.city.leases.clear()
        for t in s.city.tenants.values():
            t.status='prospect';t.apartment_id=None;t.arrival_month=2
        s._refresh_neighborhoods()
        self.assertIsNone(s.city.current_mean_income)
        self.assertTrue(all(n.income_adjustment==0 for n in s.city.neighborhoods.values()))
        t=s.city.tenants['T1']
        self.assertEqual(s.rules.utility.weights(t,1000),s.rules.utility.weights(t,10000))
        s.city.assert_invariants()

    def setup_city(self, **settings):
        cfg=config(outside_option_mode='initial_average', **settings)
        cfg=replace(cfg,components=replace(cfg.components,utility='income_sensitive'))
        city=load_city(cfg)
        city.neighborhoods={f'N{k+1}':Neighborhood(f'N{k+1}',1000,{'desirability':7 if k==4 else 5},
                                                grid_x=k%3,grid_y=k//3,base_desirability=7 if k==4 else 5)
                            for k in range(9)}
        city.apartments['A1'].neighborhood_id='N1'
        city.apartments['A2'].neighborhood_id='N5'
        city.apartments['A3'].neighborhood_id='N9'
        for k,t in enumerate(city.tenants.values()):
            t.theta={'desirability':.4}
            t.alpha=.4
            if t.status=='resident':t.income=2000+2000*k
        return Simulation(cfg,city=city)

    def test_default_generator_is_nine_square_cells_with_equal_bases(self):
        with TemporaryDirectory() as temporary:
            folder=Path(temporary)/'city'
            args=make_parser().parse_args(['--output-dir',str(folder),'--apartments','9','--tenants','0'])
            with contextlib.redirect_stdout(io.StringIO()):generate(args)
            with (folder/'neighborhoods.csv').open() as f:rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),9)
            self.assertEqual({(int(n['grid_x']),int(n['grid_y'])) for n in rows},{(x,y) for x in range(3) for y in range(3)})
            for n in rows:
                expected=5
                self.assertEqual(float(n['base_desirability']),expected)
                self.assertEqual(json.loads(n['attributes'])['desirability'],expected)

    def test_income_feedback_uses_current_residents_and_empty_cells_are_neutral(self):
        s=self.setup_city()
        self.assertEqual(s.city.current_mean_income,4000)
        self.assertAlmostEqual(s.city.neighborhoods['N1'].attributes['desirability'],5+math.log(.5))
        self.assertAlmostEqual(s.city.neighborhoods['N5'].attributes['desirability'],7)
        self.assertAlmostEqual(s.city.neighborhoods['N9'].attributes['desirability'],5+math.log(1.5))
        self.assertEqual(s.city.neighborhoods['N2'].attributes['desirability'],5)
        self.assertIsNone(s.city.neighborhoods['N2'].mean_income)
        # A nonresident's income must not change the city or local reference.
        s.city.tenants['T4'].income=1e9
        s._refresh_neighborhoods()
        self.assertEqual(s.city.current_mean_income,4000)

    def test_first_report_uses_income_after_matching_at_month_zero(self):
        simulation = self.setup_city(neighborhood_income_effect=2, neighborhood_income_feedback_after_matching=True)
        simulation.city.initialization_complete = False
        simulation._refresh_neighborhoods(emit=False)
        self.assertEqual(simulation.city.neighborhoods["N1"].attributes["desirability"], 5)
        initialized = Simulation(simulation.config, city=simulation.city)
        self.assertEqual(initialized.city.month, 0)
        self.assertAlmostEqual(initialized.city.neighborhoods["N1"].attributes["desirability"], 5+2*math.log(.5))
        self.assertAlmostEqual(initialized.city.neighborhoods["N9"].attributes["desirability"], 5+2*math.log(1.5))

    def test_condition_uses_admitted_stock_even_without_residents(self):
        sim = self.setup_city(neighborhood_condition_effect=.25, neighborhood_condition_reference=5.,
                              neighborhood_income_feedback_after_matching=True)
        city = sim.city
        unit = city.apartments["A1"]
        n = city.neighborhoods["N1"]
        unit.quality = 6.
        city.apartments["vacant"] = replace(unit, id="vacant", quality=8.)
        city.apartments["withdrawn"] = replace(unit, id="withdrawn", quality=2., withdrawn=True)
        project = replace(unit, id="project", quality=0., renovation_target=8.,
                          reserve_stock=True, reserve_first_entry_month=0, renovation_end_month=8)
        city.apartments["project"] = project
        city.reserve_apartments["dormant"] = replace(project, id="dormant", reserve_first_entry_month=None,
                                                     renovation_end_month=None, renovation_target=None)
        sim._refresh_neighborhoods()
        self.assertEqual((n.mean_condition, n.condition_adjustment), (4., -.25))
        self.assertAlmostEqual(n.attributes["desirability"], 5 + math.log(.5) - .25)
        self.assertIsNone(city.neighborhoods["N8"].mean_condition)
        self.assertEqual(city.neighborhoods["N8"].condition_adjustment, 0.)

        # An upgrade appears at actual completion. Occupancy affects the income term only.
        project.quality = project.renovation_target
        project.renovation_end_month = None
        city.leases.clear()
        sim._refresh_neighborhoods()
        self.assertEqual(n.mean_condition, 6.)
        self.assertEqual((n.income_adjustment, n.attributes["desirability"]), (0., 5.25))
        self.assertEqual(sim.bundle("A1")[1]["desirability"], 5.25)
        city.initialization_complete = False
        sim._refresh_neighborhoods()
        self.assertEqual(n.attributes["desirability"], 5.25)

    def test_uniform_income_growth_changes_neither_relative_desirability_nor_weights(self):
        s=self.setup_city()
        t=s.city.tenants['T3']
        old={n.id:n.attributes['desirability'] for n in s.city.neighborhoods.values()}
        weights=s.rules.utility.weights(t,t.income_at(0))
        for lease in s.city.leases.values():s.city.tenants[lease.tenant_id].income*=2
        s._refresh_neighborhoods()
        self.assertEqual(s.city.current_mean_income,8000)
        self.assertEqual(weights,s.rules.utility.weights(t,t.income_at(0)))
        for n in s.city.neighborhoods.values():self.assertAlmostEqual(n.attributes['desirability'],old[n.id])

    def test_quality_and_desirability_premiums_increase_with_total_income(self):
        s=self.setup_city()
        t=s.city.tenants['T1'];u=s.rules.utility
        q=lambda income:u.with_income(t,1000,1.4,{'desirability':6},income)-u.with_income(t,1000,1,{'desirability':6},income)
        d=lambda income:u.with_income(t,1000,1,{'desirability':7},income)-u.with_income(t,1000,1,{'desirability':5},income)
        self.assertGreater(q(8000),q(4000));self.assertGreater(d(8000),d(4000))
        at_mean=u.weights(t,4000)
        self.assertAlmostEqual(at_mean[0],t.alpha)
        self.assertEqual(at_mean[1],t.theta)
        before=u.weights(t,t.income_at(0))[0]
        t.buyout_income_streams=[BuyoutIncomeStream(2000,0,12)]
        s._refresh_neighborhoods()
        self.assertGreater(u.weights(t,t.income_at(0))[0],before)
        self.assertAlmostEqual(s.city.neighborhoods['N1'].mean_income,4000)

    def test_outside_preferences_keep_actual_income_and_stream_expiration(self):
        s=self.setup_city(horizon=3)
        t=s.city.tenants['T3'];t.buyout_income_streams=[BuyoutIncomeStream(1000,0,1)]
        s._refresh_neighborhoods();b=s.city.outside_benchmark;r=s.config.economy.monthly_discount_rate
        expected=sum(s.rules.utility.with_income(t,t.income_at(k)-b.rent,b.quality,b.attributes,t.income_at(k))/(1+r)**(k+1) for k in range(3))
        self.assertAlmostEqual(s.value(t,None,s.outside_rent),expected)

    def test_buyout_value_remains_monotone_and_ask_solver_still_brackets(self):
        s=self.setup_city();t=s.city.tenants['T3']
        stay=s.value(t,'A3',1800)
        moving=lambda payment:s.value(t,'A3',2500,transfer=payment)
        values=[moving(b) for b in (0,1000,10000,50000,100000)]
        self.assertEqual(values,sorted(values))
        ask=minimum_ask(moving,stay,100000)
        self.assertIsNotNone(ask)
        self.assertGreaterEqual(moving(ask),stay-1e-8)
        self.assertLess(moving(max(0,ask-1)),stay)

    def test_parameters_are_configurable_and_nonnegative(self):
        s=self.setup_city(neighborhood_income_effect=0,income_preference_sensitivity=0)
        self.assertEqual(s.city.neighborhoods['N1'].attributes['desirability'],5)
        t=s.city.tenants['T3']
        self.assertEqual(s.rules.utility.weights(t,1000),s.rules.utility.weights(t,10000))
        for name in ('neighborhood_income_effect','neighborhood_condition_effect',
                     'neighborhood_condition_reference','income_preference_sensitivity'):
            for invalid in (-1,float('inf'),float('nan')):
                with self.assertRaises(ValueError):config(**{name:invalid}).validate()

    def test_spatial_logs_maps_and_replay_preserve_dynamic_scores(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary);folder=root/'city'
            args=make_parser().parse_args(['--output-dir',str(folder),'--apartments','30','--tenants','27','--demographic-mode','legacy_uniform','--maintenance-model','linear','--operating-cost','175','--initial-rent-mode','reference'])
            with contextlib.redirect_stdout(io.StringIO()):generate(args)
            cfg=config(months=2,outside_option_mode='initial_average', preference_noise_std=.1,
                       suburbs_affinity_std=.2, immigration_rate=1.0, suburbs_rent_adjustment_speed=1.0)
            cfg=replace(cfg,run=replace(cfg.run,data_dir=str(folder),initialization='matching'),components=replace(cfg.components,utility='income_sensitive'))
            first=Simulation(cfg).run(output_dir=root/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=root/'second')
            for name in ('neighborhoods.csv','monthly.csv','tenants.csv','events.jsonl','initial_state.json','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            self.assertTrue((first/'plots/neighborhoods.png').read_bytes().startswith(b'\x89PNG'))
            self.assertTrue((first/'plots/neighborhoods.pdf').read_bytes().startswith(b'%PDF'))
            with (first/'neighborhoods.csv').open() as f:rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),27)
            self.assertEqual(sum(int(n['resident_count']) for n in rows if n['month']=='1'),27)


if __name__=='__main__':unittest.main()
