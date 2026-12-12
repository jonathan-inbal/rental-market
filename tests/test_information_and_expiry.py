import csv
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from common import config, Simulation
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config, load_saved_config
from rental_abm.decisions.valuation import annuity_factor, annuity_payment
from rental_abm.entities import RentalRecord
from rental_abm.market import market_snapshot


class InformationAndExpiryTests(unittest.TestCase):
    def settings(self, scenario="buyout_reset", months=3, **overrides):
        economy = dict(tenant_information_rule="uniform", landlord_information_rule="uniform",
                       buyout_landlord_years=20, buyout_payout_years=20,
                       buyout_tenant_forecast="payout", renewal_timing="expiry", annual_cap=0)
        economy.update(overrides)
        settings = config(scenario, months=months, **economy)
        return replace(settings, pricing=replace(settings.pricing, comparable_evidence="signed_contracts", comparable_markup=.05),
                       components=replace(settings.components, pricing="neighborhood_comparables",
                                                    landlord_valuation="funded_annuity"))

    def test_active_defaults_and_scores_for_initial_and_potential_tenants(self):
        standard = load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(standard.economy.buyout_landlord_months, 240)
        self.assertEqual(standard.economy.buyout_payout_months, 240)
        settings = self.settings(immigration_rate=12)
        first, second = Simulation(settings), Simulation(settings)
        for population in ("tenants", "landlords"):
            scores = {key: person.information_score for key, person in getattr(first.city, population).items()}
            self.assertTrue(all(.25 <= score <= .75 for score in scores.values()))
            self.assertEqual(scores, {key: person.information_score for key, person in getattr(second.city, population).items()})
            self.assertGreater(len(set(scores.values())), 1)
        first.city.month = second.city.month = 1
        first._immigration()
        second._immigration()
        immigrant_id = "IM000000001"
        self.assertEqual(first.city.tenants[immigrant_id].information_score,
                         second.city.tenants[immigrant_id].information_score)
        self.assertTrue(.25 <= first.city.tenants[immigrant_id].information_score <= .75)
        self.assertIsNotNone(first.city.tenants["T4"].information_score)

    def test_visibility_is_a_fraction_without_replacement_or_hard_cap(self):
        simulation = Simulation(self.settings(search_limit=1))
        tenant = simulation.city.tenants["T1"]
        units = [replace(simulation.city.apartments["A6"], id=f"test{i:03}") for i in range(100)]
        tenant.information_score = .5
        observed = simulation._visible_units(tenant, units[:30], simulation.search_rng)
        self.assertEqual(len({unit.id for unit in observed}), 15)
        self.assertEqual(len(simulation._visible_units(tenant, units, simulation.search_rng)), 50)
        tenant.information_score = 0
        self.assertEqual(simulation._visible_units(tenant, units, simulation.search_rng), [])
        tenant.information_score = 1
        self.assertEqual(simulation._visible_units(tenant, units, simulation.search_rng), units)

    def test_opening_limit_is_independent_of_information_and_ends_after_matching(self):
        cfg = self.settings()
        cfg = replace(cfg, run=replace(cfg.run, initial_listing_limit=40))
        sim = Simulation(cfg)
        tenant = sim.city.tenants["T1"]
        units = [replace(sim.city.apartments["A6"], id=f"A{i:03}") for i in range(200)]
        tenant.information_score = 0
        opening = sim._visible_units(tenant, units, sim.search_rng, opening_match=True)
        self.assertEqual(len({unit.id for unit in opening}), 40)
        self.assertNotEqual(opening, units[:40])
        self.assertEqual(sim._visible_units(tenant, units[:12], sim.search_rng, opening_match=True), units[:12])
        self.assertEqual(sim._visible_units(tenant, units, sim.search_rng), [])
        tenant.information_score = .75
        self.assertEqual(len(sim._visible_units(tenant, units, sim.search_rng)), 150)

    def pricing_case(self, score):
        simulation = Simulation(self.settings(landlord_information_min=score, landlord_information_max=score))
        city = simulation.city
        city.month = 20
        city.initial_market_rents.clear()
        city.rental_history = [
            RentalRecord(7, "old", "old", "N2", 99000, 5, False),
            RentalRecord(8, "renter", "recent", "N2", 1800, 5, False),
            RentalRecord(14, "renter", "renewed", "N2", 300, 5, True),
            RentalRecord(16, "renter", "other", "N2", 1000, 5, False),
            RentalRecord(17, "renter", "different-neighborhood", "N1", 99000, 5, False),
            RentalRecord(20, "renter", "current-month", "N2", 99000, 5, False),
        ]
        city.renewal_history = [RentalRecord(18, "renter", "renewed", "N2", 1400, 5, True)]
        unit = city.apartments["A6"]
        unit.quality = 5.5
        return simulation, unit

    def test_signed_market_sample_and_no_information_fallback(self):
        full, target = self.pricing_case(1)
        market = full.rules.pricing.estimate(full.city, target)
        self.assertEqual(market, 1400)
        self.assertEqual(full.rules.pricing(market, target.operating_cost), 1470)
        target.quality = 6.5
        self.assertAlmostEqual(full.rules.pricing.estimate(full.city, target), 1610)
        partial, target = self.pricing_case(.5)
        estimate = partial.rules.pricing.estimate(partial.city, target)
        self.assertIn(estimate, {1200, 1400, 1600})
        self.assertEqual(len(partial.rules.pricing.samples[(target.owner_id, target.neighborhood_id)]), 2)
        self.assertEqual(partial.rules.pricing.estimate(partial.city, target), estimate)
        absent, target = self.pricing_case(0)
        market = absent.rules.pricing.estimate(absent.city, target)
        self.assertEqual(market, target.last_rent)
        self.assertEqual(absent.rules.pricing(market, target.operating_cost), 1.05 * target.last_rent)

    def test_signed_renewal_is_at_expiry_and_vacant_quotes_do_not_rewrite_caps(self):
        simulation = Simulation(self.settings("stabilized", tenant_information_min=0, tenant_information_max=0))
        simulation.step()
        self.assertEqual(simulation.city.leases["A1"].next_review_month, 2)
        self.assertFalse(any(event["event"] == "renewal_offered" for event in simulation.events))
        vacant = simulation.city.apartments["A4"]
        vacant.next_review_month = 2
        previous = vacant.last_rent
        simulation.step()
        renewal = next(event for event in simulation.events if event["event"] == "renewal_offered")
        signed = next(event for event in simulation.events if event["event"] == "rent_review")
        self.assertEqual((signed["month"], signed["rent"]), (2, renewal["rent"]))
        self.assertEqual(simulation.city.leases["A1"].rent, renewal["rent"])
        self.assertEqual(simulation.city.renewal_history[-1].rent, renewal["rent"])
        self.assertEqual(vacant.last_rent, previous)

    def test_cash_limited_differential_bid_and_payout_at_expiry(self):
        settings = self.settings(tenant_information_min=1, tenant_information_max=1)
        simulation = Simulation(settings)
        city = simulation.city
        city.month = 2
        city.landlords["L1"].information_score = 1
        city.landlords["L1"].cash = 10000
        snapshot = market_snapshot(city, settings.pricing)
        renewals = simulation._expiry_offers(snapshot, set())
        offers = simulation._buyouts(snapshot, set(), renewals)
        self.assertEqual(renewals["T1"], 600)
        self.assertEqual(offers["T1"][0], 9500)
        event = next(event for event in simulation.events if event["event"] == "buyout_offered")
        self.assertEqual(event["valuation_months"], 240)
        self.assertEqual(event["market_rent_estimate"], 1300)
        city.landlords["L1"].cash = 1e6
        offers = simulation._buyouts(snapshot, set(), renewals)
        rate = settings.economy.monthly_discount_rate
        self.assertAlmostEqual(offers["T1"][0], 700 * annuity_factor(240, rate) - 500)
        for unit in city.available():
            unit.asking_rent = 1050
        tenant = city.tenants["T1"]
        ordinary_stay = simulation.value(tenant, "A1", renewals["T1"])
        simulation._ordinary_choices(set(), offers, snapshot, renewals)
        evaluation = next(event for event in simulation.events if event["event"] == "buyout_evaluated")
        self.assertAlmostEqual(evaluation["stay_value"], ordinary_stay * annuity_factor(240, rate)
                               / annuity_factor(settings.economy.horizon, rate))
        completed = next(event for event in simulation.events if event["event"] == "buyout_completed")
        self.assertEqual((completed["month"], completed["execute_month"]), (2, 2))
        self.assertEqual((completed["income_stream_start_month"], completed["income_stream_end_month"]), (2, 242))
        self.assertAlmostEqual(completed["payment"], (completed["ask"] + completed["bid"]) / 2)
        self.assertAlmostEqual(completed["monthly_income_added"], annuity_payment(completed["payment"], 240, rate))
        self.assertAlmostEqual(city.landlords["L1"].cash, 1e6 - completed["payment"] - 500)
        self.assertEqual(city.pending, [])
        city.assert_invariants()

    def test_replay_preserves_information_and_signed_renewals(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            output = Simulation(self.settings(months=5)).run(output_dir=folder / "first")
            replay = Simulation(load_saved_config(output)).run(output_dir=folder / "second")
            for name in ("events.jsonl", "monthly.csv", "tenants.csv", "landlords.csv", "final_state.json"):
                self.assertEqual((output/name).read_bytes(), (replay/name).read_bytes(), name)
            with (output/"tenants.csv").open() as handle:
                self.assertTrue(all(.25 <= float(row["information_score"]) <= .75 for row in csv.DictReader(handle)))
