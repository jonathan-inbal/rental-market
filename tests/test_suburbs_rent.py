import math
import unittest
from common import config, Simulation, ROOT
from rental_abm.config import load_config


class SuburbsRentTests(unittest.TestCase):
    def simulation(self, **kwargs):
        return Simulation(config(outside_option_mode='initial_average',
                                 suburbs_occupancy_base='on_market',
                                 suburbs_rent_adjustment_speed=1.0, **kwargs))

    def test_direction_target_and_monthly_compounding(self):
        for target in (.4, .5, .85):
            s = self.simulation(suburbs_target_occupancy=target)
            initial = s.outside_rent
            for month in range(1, 13):
                s.city.month = month
                s._update_suburbs_rent()
            self.assertAlmostEqual(s.outside_rent, initial*math.exp(.5-target))
            self.assertEqual(s.city.suburbs_pricing_occupancy, .5)
            self.assertEqual(s.outside_rent > initial, target < .5)
            # The initial benchmark stays available as an immutable reference.
            self.assertEqual(s.city.outside_benchmark.rent, initial)

    def test_equal_opposite_occupancy_gaps_reverse_the_price_change(self):
        s=self.simulation(suburbs_target_occupancy=.625)
        initial=s.outside_rent
        # 3 occupied / 4 active = .75: gap +.125.
        for aid in ('A5','A6'):s.city.apartments[aid].withdrawn=True
        s.city.month=1;s._update_suburbs_rent()
        self.assertGreater(s.outside_rent,initial)
        # Restore 6 active: occupancy .5 and gap -.125.
        for aid in ('A5','A6'):s.city.apartments[aid].withdrawn=False
        s.city.month=2;s._update_suburbs_rent()
        self.assertLess(s.outside_rent,s.events[-2]['rent'])
        self.assertAlmostEqual(s.outside_rent,initial)
        s.city.assert_invariants()

    def test_withdrawn_units_excluded_and_duplicate_updates_ignored(self):
        s = self.simulation()
        s.city.apartments['A6'].withdrawn = True
        initial = s.outside_rent
        s.city.month = 1
        s._update_suburbs_rent()
        self.assertEqual(s.city.suburbs_pricing_occupancy, .6)
        self.assertAlmostEqual(s.outside_rent, initial*math.exp((.6-.85)/12))
        rent = s.outside_rent
        s._update_suburbs_rent()
        self.assertEqual(s.outside_rent, rent)

    def test_updated_rent_changes_suburbs_valuation_without_changing_city_bundle(self):
        s = self.simulation()
        t = s.city.tenants['T1']
        before = s.value(t, None, s.outside_rent)
        city_value = s.current_value(t)
        s.city.month = 1
        s._update_suburbs_rent()
        self.assertGreater(s.value(t, None, s.outside_rent), before)
        self.assertEqual(s.current_value(t), city_value)

    def test_no_active_units_holds_rent_and_disabled_rule_holds_rent(self):
        s = self.simulation()
        s.city.leases.clear()
        for a in s.city.apartments.values(): a.withdrawn = True
        initial = s.outside_rent
        s.city.month = 1
        s._update_suburbs_rent()
        self.assertEqual(s.outside_rent, initial)
        self.assertIsNone(s.city.suburbs_pricing_occupancy)
        s = Simulation(config())
        initial = s.outside_rent
        s.city.month = 1
        s._update_suburbs_rent()
        self.assertEqual(s.outside_rent, initial)

    def test_parameter_validation(self):
        fresh = load_config(ROOT / "configs/example.toml")
        self.assertEqual(fresh.economy.suburbs_rent_adjustment_speed, 1.0)
        self.assertEqual(fresh.economy.suburbs_target_occupancy, .85)
        for field, values in [('suburbs_target_occupancy', (0, 1, -.1, float('nan'))),
                              ('suburbs_rent_adjustment_speed', (-1, float('inf'), float('nan')))]:
            for bad in values:
                with self.assertRaises(ValueError):config(**{field:bad}).validate()
