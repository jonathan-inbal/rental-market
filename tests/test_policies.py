import unittest
from common import config, Simulation
from rental_abm.policies import make_policy
from rental_abm.market import market_snapshot
from rental_abm.entities import RentalRecord


class PolicyTests(unittest.TestCase):
    def test_half_buyout_policy_shares_designated_units_and_uses_existing_rules(self):
        from dataclasses import replace
        from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
        from rental_abm.initialization import apply_stabilization_to_opening_city, load_city
        from rental_abm.reserve import initialize_reserve

        cfg = load_config(DEFAULT_CONFIG_PATH)
        run = replace(cfg.run, scenario="buyout_reset_half", initial_stabilized_share=1.)
        self.assertEqual(run.initial_stabilized_share, .5)
        cfg = replace(cfg, run=run)
        city = load_city(cfg)
        initialize_reserve(city, cfg)
        def designated(stock):
            return {key for key, unit in stock.items() if unit.stabilized}
        rentals, reserves = designated(city.apartments), designated(city.reserve_apartments)
        self.assertEqual((len(rentals), len(reserves)), (450, 450))
        apply_stabilization_to_opening_city(city, .5, run.seed)
        self.assertEqual((designated(city.apartments), designated(city.reserve_apartments)), (rentals, reserves))
        policy = make_policy(run.scenario, 0.)
        self.assertIs(type(policy), type(make_policy("buyout_reset", 0.)))
        covered = next(unit for unit in city.apartments.values() if unit.stabilized)
        market = next(unit for unit in city.apartments.values() if not unit.stabilized)
        self.assertTrue(policy.buyout_allowed(covered))
        self.assertFalse(policy.buyout_allowed(market))
        self.assertEqual(policy.maximum_legal_rent(covered, 1, new_lease=False), covered.last_rent)
        self.assertEqual(policy.maximum_legal_rent(covered, 1, new_lease=True), float("inf"))

    def test_cap_and_reset_rules(self):
        a = Simulation(config()).city.apartments["A1"]
        cap = make_policy("stabilized", .02)
        self.assertEqual(cap.maximum_legal_rent(a, 1, new_lease=True), 600)
        self.assertEqual(cap.maximum_legal_rent(a, 2, new_lease=True), 612)
        reset = make_policy("buyout_reset", .02)
        self.assertEqual(reset.maximum_legal_rent(a, 2, new_lease=False), 612)
        self.assertEqual(reset.maximum_legal_rent(a, 2, new_lease=True), float("inf"))
        self.assertFalse(make_policy("free_market", .02).regulated(a))

    def test_cap_does_not_compound_monthly(self):
        s = Simulation(config("stabilized", months=14))
        s.rules.pricing = lambda market, cost, ceiling, **kwargs: min(10000, ceiling)
        # Invoke the review stage independently so choices cannot change occupancy.
        for month in range(1, 14):
            s.city.month = month
            s._reviews()
        self.assertAlmostEqual(s.city.apartments["A1"].last_rent, 612)
        s.city.month = 14
        s._reviews()
        self.assertAlmostEqual(s.city.apartments["A1"].last_rent, 624.24)

    def test_stabilized_turnover_preserves_history(self):
        s = Simulation(config("stabilized"))
        s.city.month = 1
        s.transactions.move("T1", None, 700)
        s.city.month = 2
        s.transactions.move("T4", "A1", 600, "entry")
        self.assertEqual(s.city.apartments["A1"].last_rent, 600)
        # Arrival on review date honors the agreed rent and advances the date.
        self.assertEqual(s.city.leases["A1"].next_review_month, 14)

    def test_unregulated_units_ignore_caps(self):
        a = Simulation(config()).city.apartments["A3"]
        self.assertEqual(make_policy("stabilized", .02).maximum_legal_rent(a, 1, new_lease=True), float("inf"))

    def test_historical_estimate_uses_quality_and_lookback(self):
        s = Simulation(config())
        s.city.month = 20
        s.city.rental_history = [RentalRecord(m,"T",f"A{k}","N1",r,q,False)
                                for k,(m,r,q) in enumerate([(19,1000,1),(19,2400,2),(18,1400,1),(1,99999,1)])]
        self.assertEqual(market_snapshot(s.city,s.config.pricing)["N1"], 1200)
        self.assertEqual(market_snapshot(s.city,s.config.pricing)["N2"], 1000)


if __name__ == "__main__":
    unittest.main()
