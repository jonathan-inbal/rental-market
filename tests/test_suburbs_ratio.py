import csv
import math
import unittest
from dataclasses import replace
from tempfile import TemporaryDirectory
from pathlib import Path
from common import config, Simulation, ROOT
from rental_abm.suburbs_pricing import rent_ratio
from rental_abm.config import load_saved_config


class SuburbsRatioTests(unittest.TestCase):
    def simulation(self, **kw):
        return Simulation(config(suburbs_pricing_mode='median_ratio',**kw))

    def test_anchors_bounds_monotonicity_and_endpoints(self):
        e=config().economy
        for occupancy,expected in ((0,5),(.7,1),(.95,.7),(1,.5)):
            self.assertAlmostEqual(rent_ratio(occupancy,e),expected)
        values=[rent_ratio(k/1000,e) for k in range(1001)]
        self.assertTrue(all(a>b for a,b in zip(values,values[1:])))
        self.assertTrue(all(.5<=v<=5 for v in values))
        for bad in (-.1,1.1,float('nan')):
            with self.assertRaises(ValueError):rent_ratio(bad,e)

    def test_uses_median_of_occupied_unregulated_contracts_and_no_drift(self):
        s=self.simulation()
        # Only A3 is an unregulated occupied unit. A1/A2 are regulated;
        # vacant A6's rent and all listing quotes are excluded.
        self.assertEqual(s.city.suburbs_pricing_median,1800)
        self.assertAlmostEqual(s.outside_rent,1800*rent_ratio(.5,s.config.economy))
        starting=s.outside_rent
        for month in range(1,13):s.city.month=month;s._update_suburbs_rent()
        self.assertAlmostEqual(s.outside_rent,starting)
        s.city.apartments['A6'].last_rent=999999
        s.city.month=13;s._update_suburbs_rent()
        self.assertAlmostEqual(s.outside_rent,starting)

    def test_standard_occupancy_counts_withdrawn_and_renovating_units(self):
        from rental_abm.config import load_config

        for path in (ROOT/'configs').glob('*.toml'):
            with self.subTest(config=path.name):
                economy = load_config(path).economy
                self.assertEqual(economy.suburbs_occupancy_base, "all_units")
                self.assertEqual(economy.suburbs_rent_index, "active_market_rents")
                self.assertEqual(economy.suburbs_pricing_mode, "median_ratio")
                self.assertFalse(economy.suburbs_maintenance_floor_enabled)
        s = self.simulation(suburbs_occupancy_base="all_units")
        s.city.apartments["A5"].withdrawn = True
        s.city.apartments["A6"].renovation_end_month = 3
        s.city.apartments["A6"].renovation_quality_gain = 1.
        s.city.month = 1
        s._update_suburbs_rent()
        self.assertEqual(s.city.suburbs_pricing_occupancy, 3/6)
        self.assertEqual(s.events[-1]["pricing_stock_count"], 6)
        self.assertAlmostEqual(s.outside_rent, 1800*rent_ratio(3/6, s.config.economy))
        s.city.assert_invariants()

    def test_changing_median_reprices_immediately_and_floor_can_override(self):
        s=self.simulation(suburbs_maintenance_floor_enabled=True,suburbs_initial_maintenance_cost=3000)
        self.assertEqual(s.outside_rent,3000)
        s.city.apartments['A3'].last_rent=4000;s.city.leases['A3'].rent=4000
        s.city.month=1;s._update_suburbs_rent()
        self.assertAlmostEqual(s.outside_rent,4000*rent_ratio(.5,s.config.economy))
        self.assertFalse(s.events[-1]['floor_binding'])

    def test_last_median_is_used_if_no_unregulated_contracts_remain(self):
        s=self.simulation();t=s.city.tenants['T3']
        del s.city.leases['A3'];t.apartment_id=None;t.status='prospect'
        s.city.month=1;s._update_suburbs_rent()
        self.assertEqual(s.city.suburbs_pricing_median,1800)
        self.assertEqual(s.city.suburbs_median_source,'last_active_market_median')
        self.assertAlmostEqual(s.outside_rent,1800*rent_ratio(2/6,s.config.economy))

    def test_fully_stabilized_city_has_an_occupancy_adjusted_quote(self):
        cfg=config('stabilized',suburbs_pricing_mode='median_ratio',suburbs_rent_index='occupied_contracts')
        from rental_abm.initialization import load_city
        city=load_city(cfg)
        for a in city.apartments.values():a.stabilized=True
        s=Simulation(cfg,city=city)
        initial_quote=s.outside_rent
        self.assertEqual(s.city.suburbs_pricing_median,1500)
        self.assertEqual(s.city.suburbs_median_source,'occupied_city_leases')
        self.assertAlmostEqual(initial_quote,1500*rent_ratio(.5,cfg.economy))
        s.city.month=1;s._update_suburbs_rent()
        self.assertEqual(s.outside_rent,initial_quote)
        for tenant in list(city.tenants.values()):
            if tenant.apartment_id is not None:
                s.transactions.move(tenant.id,None,s.outside_rent)
        s.city.month=2;s._update_suburbs_rent()
        self.assertEqual(s.outside_rent,1500*5)
        self.assertEqual(s.city.suburbs_median_source,'last_city_rent_reference')

    def test_active_rents_count_each_current_market_contract_once_until_capped_renewal(self):
        s = self.simulation()
        city = s.city
        city.month = 1
        s.transactions.move("T1", "A4", 1050.)  # A freely priced vacancy reset in a regulated unit.
        self.assertTrue(city.leases["A4"].market_priced)
        city.month = 30
        city.apartments["A4"].quality = 2.
        city.post_listing(city.apartments["A6"], 9000.)
        s._update_suburbs_rent()
        self.assertEqual(city.suburbs_pricing_median, (1050. + 1800.) / 2)
        s.transactions.renew("A4", 1050.)  # Same dollars, now set by a capped renewal.
        s.transactions.renew("A3", 1700.)
        self.assertFalse(city.leases["A4"].market_priced)
        self.assertTrue(city.leases["A3"].market_priced)
        city.month += 1
        s._update_suburbs_rent()
        self.assertEqual(city.suburbs_pricing_median, 1700.)

    def test_empty_active_market_and_restored_vacancy_reset(self):
        from rental_abm.entities import RentalRecord
        from rental_abm.initialization import load_city

        cfg = config("stabilized_full", suburbs_pricing_mode="median_ratio")
        city = load_city(cfg)
        s = Simulation(cfg, city=city)
        self.assertEqual((city.suburbs_pricing_median, city.suburbs_median_source),
                         (cfg.economy.outside_rent, "opening_reference_rent"))
        # Older snapshots can identify an active market signing even after regulation starts.
        city.leases["A1"].market_priced = None
        city.initial_market_rents = [RentalRecord(0, "T1", "A1", "N1", 600., 1., True, market_priced=True)]
        s = Simulation(cfg, city=city)
        self.assertEqual((city.suburbs_pricing_median, city.suburbs_median_source), (600., "active_market_rents"))
        city.month = 2
        s.transactions.renew("A1", 600.)
        s._update_suburbs_rent()
        self.assertEqual((city.suburbs_pricing_median, city.suburbs_median_source), (600., "last_active_market_median"))

    def test_first_reserve_contract_qualifies_under_perpetual_stabilization(self):
        s = Simulation(config("stabilized_full", suburbs_pricing_mode="median_ratio"))
        city = s.city
        unit = city.apartments["A4"]
        unit.reserve_stock = True
        unit.reserve_first_entry_month = city.month = 1
        s.transactions.move("T1", unit.id, 1600.)
        s._update_suburbs_rent()
        self.assertEqual(city.suburbs_pricing_median, 1600.)
        s.transactions.move("T1", None, s.outside_rent)
        city.month += 1
        s.transactions.move("T2", unit.id, 1500.)
        s._update_suburbs_rent()
        self.assertFalse(city.leases[unit.id].market_priced)
        self.assertEqual((city.suburbs_pricing_median, city.suburbs_median_source), (1600., "last_active_market_median"))

    def test_invalid_parameter_order_is_rejected(self):
        for kw in ({'suburbs_ratio_max':1},{'suburbs_ratio_min':.7},
                   {'suburbs_ratio_occupancy_low':.95},{'suburbs_ratio_at_low':.6},
                   {'suburbs_ratio_at_high':float('nan')},{'suburbs_occupancy_base':'bad'}):
            with self.assertRaises(ValueError):config(**kw).validate()

    def test_ratio_and_reference_logs_replay(self):
        with TemporaryDirectory() as tmp:
            cfg=config(months=2,suburbs_pricing_mode='median_ratio',suburbs_maintenance_floor_enabled=True)
            first=Simulation(cfg).run(output_dir=Path(tmp)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(tmp)/'second')
            for name in ('monthly.csv','events.jsonl','initial_state.json','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            self.assertTrue((first/'plots/suburbs.pdf').is_file())
            with (first/'monthly.csv').open() as f: rows=list(csv.DictReader(f))
            for row in rows:
                proposed=float(row['suburbs_city_median_rent_reference'])*float(row['suburbs_target_rent_ratio'])
                self.assertAlmostEqual(float(row['suburbs_rent']),max(proposed,float(row['suburbs_maintenance_cost'])))
