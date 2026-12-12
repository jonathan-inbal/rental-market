import unittest
from dataclasses import replace
from common import ROOT, config, Simulation
from rental_abm.config import load_config
from rental_abm.decisions.valuation import annuity_factor


class SuburbsPreferenceTests(unittest.TestCase):
    def test_default_affinity_in_all_presets(self):
        for path in (ROOT / "configs").glob("*.toml"):
            with self.subTest(preset=path.name):
                economy = load_config(path).economy
                self.assertEqual((economy.suburbs_affinity_mean, economy.suburbs_affinity_std), (0., .35))

    def test_strong_tastes_can_outweigh_large_rent_premiums_in_either_direction(self):
        s = Simulation(config(outside_option_mode='initial_average'))
        t = s.city.tenants['T1']
        t.income = 6000
        t.alpha = .4
        apartment = s.city.apartments[t.apartment_id]
        neighborhood = s.city.neighborhoods[apartment.neighborhood_id]
        s.city.outside_benchmark = replace(s.city.outside_benchmark,
            rent=1500, quality=apartment.quality,
            attributes=dict(neighborhood.attributes))
        t.suburbs_affinity = 0
        self.assertLess(s.value(t, apartment.id, 5000), s.value(t, None, 1500))
        t.suburbs_affinity = -1
        self.assertGreater(s.value(t, apartment.id, 5000), s.value(t, None, 1500))
        s.city.outside_benchmark.rent = 5000
        t.suburbs_affinity = 0
        self.assertGreater(s.value(t, apartment.id, 1500), s.value(t, None, 5000))
        t.suburbs_affinity = 1
        self.assertLess(s.value(t, apartment.id, 1500), s.value(t, None, 5000))
        # Even an extreme city preference does not make an unaffordable rent feasible.
        t.suburbs_affinity = -100
        self.assertEqual(s.value(t, apartment.id, 6000), float('-inf'))

    def test_draws_are_bounded_reproducible_and_fixed(self):
        cfg = config(preference_noise_std=.3, suburbs_affinity_std=.4)
        a, b = Simulation(cfg), Simulation(cfg)
        for tid, t in a.city.tenants.items():
            other = b.city.tenants[tid]
            self.assertEqual((t.alpha, t.theta, t.suburbs_affinity),
                             (other.alpha, other.theta, other.suburbs_affinity))
            self.assertTrue(0 < t.alpha < 1)
            self.assertTrue(all(w >= 0 for w in t.theta.values()))
            before = (t.alpha, dict(t.theta), t.suburbs_affinity)
            a._initialize_preferences(t)
            self.assertEqual(before, (t.alpha, t.theta, t.suburbs_affinity))
        self.assertGreater(len({t.suburbs_affinity for t in a.city.tenants.values()}), 1)
        changed = Simulation(replace(cfg, run=replace(cfg.run, seed=cfg.run.seed+1)))
        self.assertNotEqual(a.city.tenants['T1'].suburbs_affinity,
                            changed.city.tenants['T1'].suburbs_affinity)

    def test_affinity_changes_only_suburbs_value_and_can_reverse_choice(self):
        s = Simulation(config(outside_option_mode='initial_average'))
        t = s.city.tenants['T1']
        city_value = s.current_value(t)
        neutral = s.value(t, None, s.outside_rent)
        factor = annuity_factor(s.config.economy.horizon, s.config.economy.monthly_discount_rate)
        # Positive affinity can make leaving optimal; negative affinity favors staying/entry.
        threshold = (city_value-neutral)/factor
        for affinity, prefer_suburbs in ((threshold+1, True), (threshold-1, False)):
            t.suburbs_affinity = affinity
            self.assertAlmostEqual(s.value(t, None, s.outside_rent), neutral+affinity*factor)
            self.assertEqual(s.value(t, None, s.outside_rent) > city_value, prefer_suburbs)
            self.assertEqual(s.current_value(t), city_value)

    def test_immigrants_draw_fresh_tastes_from_unperturbed_templates(self):
        s = Simulation(config(preference_noise_std=.3, suburbs_affinity_std=.4, immigration_rate=12))
        templates = {t.id: (t.alpha, dict(t.theta)) for t in s.city.immigration_templates}
        s.city.month = 1
        s._immigration()
        arrivals = [t for t in s.city.tenants.values() if t.immigration_source_id]
        self.assertEqual(len(arrivals), len(templates))
        for t in arrivals:
            self.assertTrue(t.preferences_initialized)
            self.assertNotEqual((t.alpha, t.theta), templates[t.immigration_source_id])
            self.assertNotEqual(t.suburbs_affinity, s.city.tenants[t.immigration_source_id].suburbs_affinity)
        self.assertEqual(templates, {t.id: (t.alpha, t.theta) for t in s.city.immigration_templates})

    def test_zero_spreads_disable_variation_and_validation(self):
        s = Simulation(config(suburbs_affinity_mean=.5))
        for t in s.city.tenants.values():
            self.assertEqual(t.suburbs_affinity, .5)
        for field in ('preference_noise_std', 'suburbs_affinity_std'):
            for bad in (-1, float('nan'), float('inf')):
                with self.assertRaises(ValueError):config(**{field: bad}).validate()
        with self.assertRaises(ValueError):config(suburbs_affinity_mean=float('nan')).validate()
