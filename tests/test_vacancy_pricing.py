import unittest
from dataclasses import replace
from common import config, Simulation
from rental_abm.market import market_snapshot


class VacancyPricingTests(unittest.TestCase):
    def price(self, s, month):
        s.city.month = month
        s._price_vacancies(market_snapshot(s.city, s.config.pricing))

    def test_discount_compounds_from_listing_and_does_not_reset_with_market(self):
        s = Simulation(config('free_market'))
        s.rules.pricing = lambda *args, **kwargs: 1000
        self.price(s, 1)
        self.assertEqual(s.city.apartments['A4'].asking_rent, 1000)
        self.price(s, 1)  # repeating the stage in one month does not discount twice
        self.assertEqual(s.city.apartments['A4'].asking_rent, 1000)
        s.rules.pricing = lambda *args, **kwargs: 5000
        self.price(s, 2)
        self.assertAlmostEqual(s.city.apartments['A4'].asking_rent, 980)
        self.price(s, 3)
        self.assertAlmostEqual(s.city.apartments['A4'].asking_rent, 960.4)

    def test_comparable_pricing_applies_the_error_at_posting(self):
        cfg = config("free_market")
        s = Simulation(replace(cfg, pricing=replace(cfg.pricing, opening_listing_error_rate=.05)))
        s.rules.pricing = lambda *args, **kwargs: 1000.
        self.price(s, 1)
        unit = s.city.apartments["A4"]
        opening = unit.asking_rent
        self.assertTrue(950. < opening < 1050.)
        self.assertNotEqual(opening, 1000.)
        self.assertEqual(opening, s.city.posted_rents[1][unit.id].rent)
        self.price(s, 2)
        self.assertAlmostEqual(unit.asking_rent, .98 * opening)

    def test_new_vacancy_starts_a_new_listing(self):
        s = Simulation(config('free_market'))
        s.rules.pricing = lambda *args, **kwargs: 1000
        self.price(s, 1)
        s.transactions.move('T1', 'A4', 1000)
        s.city.month = 2
        s.transactions.move('T1', None, 700)
        self.assertIsNone(s.city.apartments['A4'].last_listing_month)
        s.rules.pricing = lambda *args, **kwargs: 2000
        self.price(s, 3)
        self.assertEqual(s.city.apartments['A4'].asking_rent, 2000)

    def test_discount_respects_cap_and_maintenance_floor(self):
        s = Simulation(config('stabilized'))
        s.rules.pricing = lambda market, cost, ceiling, **kwargs: min(10000, ceiling)
        self.price(s, 1)
        a = s.city.apartments['A4']
        initial = a.asking_rent
        self.price(s, 2)
        self.assertAlmostEqual(a.asking_rent, initial * .98)
        s.config = replace(s.config, pricing=replace(s.config.pricing, vacancy_discount_rate=1))
        self.price(s, 3)
        self.assertEqual(a.asking_rent, a.operating_cost)
        self.price(s, 4)
        self.assertEqual(a.asking_rent, a.operating_cost)

    def test_discount_validation(self):
        for rate in (-.01, 1.01, float('nan'), float('inf')):
            cfg = config()
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                replace(cfg, pricing=replace(cfg.pricing, vacancy_discount_rate=rate)).validate()


if __name__ == '__main__':
    unittest.main()
