import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from common import ROOT, Simulation, config
from rental_abm.config import load_config, load_saved_config
from rental_abm.entities import RentalRecord
from rental_abm.initialization import load_initial_state
from rental_abm.renovations import renovation_options


def settings(scenario="free_market", score=1., **economy):
    cfg = config(scenario, renewal_timing="expiry", landlord_information_rule="uniform",
                 landlord_information_min=score, landlord_information_max=score, **economy)
    return replace(cfg, pricing=replace(cfg.pricing, comparable_evidence="posted_listings",
                                        lookback_months=6, withdrawal_rule="vacancy_clock"),
                   components=replace(cfg.components, pricing="neighborhood_comparables"))


class PostedRentPricingTests(unittest.TestCase):
    def test_all_city_presets_and_older_saved_settings(self):
        for path in (ROOT / "configs").glob("city_*.toml"):
            pricing = load_config(path).pricing
            self.assertEqual((pricing.comparable_evidence, pricing.lookback_months,
                              pricing.comparable_markup, pricing.renewal_discount),
                             ("transactions_and_inventory", 24, 0., .05), path.name)
        with tempfile.TemporaryDirectory() as tmp:
            raw = settings().as_dict()
            raw["pricing"].pop("comparable_evidence")
            raw["pricing"].pop("comparable_markup")
            raw["pricing"]["lookback_months"] = 12
            (Path(tmp) / "config_resolved.json").write_text(json.dumps(raw))
            pricing = load_saved_config(tmp).pricing
            self.assertEqual((pricing.comparable_evidence, pricing.lookback_months,
                              pricing.comparable_markup), ("signed_contracts", 12, .05))

    def test_latest_ask_once_with_quality_at_post_and_six_completed_months(self):
        sim = Simulation(settings())
        city, pricing = sim.city, sim.rules.pricing
        unit = city.apartments["A6"]
        city.month = 1
        city.post_listing(replace(unit, id="expired"), 100000.)
        city.month = 2
        city.post_listing(replace(unit, id="oldest", quality=5.), 1200.)
        city.month = 3
        repeated = replace(unit, id="repeated", quality=3.)
        city.post_listing(repeated, 9000.)
        city.month = 7
        repeated.quality = 5.
        city.post_listing(repeated, 2000.)
        city.post_listing(repeated, 1800.)
        repeated.quality = 1.
        city.post_listing(replace(unit, id="other", neighborhood_id="N1"), 100000.)
        city.rental_history.append(RentalRecord(7, "T", "private", "N2", 40000., 5., True))
        city.renewal_history.append(RentalRecord(7, "T", "oldest", "N2", 30000., 5., True))
        city.month = 8
        city.post_listing(repeated, 100.)
        unit.quality = 6.
        self.assertEqual(pricing.estimate(city, unit), 1500.)
        unit.quality = 6.5
        self.assertAlmostEqual(pricing.estimate(city, unit), 1725.)
        self.assertEqual({r.apartment_id for r in pricing.observations(city, unit)}, {"oldest", "repeated"})
        city.month = 9
        self.assertEqual([r.rent for r in pricing.observations(city, unit)], [100.])

    def test_owner_sample_is_drawn_from_distinct_posted_units_before_quality_matching(self):
        sim = Simulation(settings(score=.5))
        unit = sim.city.apartments["A6"]
        for i in range(10):
            sim.city.post_listing(replace(unit, id=str(i)), 1000. + i)
        sim.city.month = 1
        sample = sim.rules.pricing.observations(sim.city, unit)
        self.assertEqual(len({r.apartment_id for r in sample}), 5)
        self.assertEqual(sample, sim.rules.pricing.observations(sim.city, replace(unit, quality=8.)))

    def test_new_vacancy_at_market_and_incumbent_discount_floor_and_caps(self):
        for scenario, cap, expected in (("free_market", 0., 1960.),
                                        ("buyout_reset", 0., 1800.),
                                        ("stabilized", .02, 1836.)):
            with self.subTest(scenario=scenario):
                sim = Simulation(settings(scenario, annual_cap=cap))
                city = sim.city
                unit = city.apartments["A1"]
                lease = city.leases[unit.id]
                lease.rent = unit.last_rent = 1800.
                city.month = 1
                city.post_listing(replace(unit, id="comp"), 2000.)
                vacancy = city.apartments["A6"]
                city.post_listing(replace(vacancy, id="vacancy-comp"), 1700.)
                city.month = 2
                sim._price_vacancies({})
                self.assertEqual(vacancy.asking_rent, 1700.)
                self.assertAlmostEqual(sim._expiry_offers({}, set())[lease.tenant_id], expected)
                city.month = 3
                sim._price_vacancies({})
                self.assertAlmostEqual(vacancy.asking_rent, 1666.)
                city.post_listing(replace(unit, id="comp"), 1500.)
                city.month = 4
                self.assertEqual(sim._renewal_quote(unit, {}, at_expiry=True), lease.rent)
        sim = Simulation(settings(score=0.))
        unit = sim.city.apartments["A1"]
        sim.city.post_listing(replace(unit, id="comp"), 9000.)
        sim.city.month = 2
        self.assertEqual(sim._renewal_quote(unit, {}, at_expiry=True), 600.)
        unit.operating_cost = 800.
        self.assertEqual(sim._renewal_quote(unit, {}, at_expiry=True), 800.)

    def test_renovation_rent_uses_asks_and_leasing_delay_uses_completed_spells(self):
        sim = Simulation(settings("buyout_reset", renovation_enabled=True, renovation_evidence="owner_comparables"))
        city = sim.city
        unit = city.apartments["A1"]
        city.landlords[unit.owner_id].cash = 100000.
        city.month = 1
        city.post_listing(replace(unit, id="unsold", quality=3.), 2200.)
        city.rental_history.append(RentalRecord(1, "T", "sold", "N1", 900., 3., False, listing_wait=2))
        city.month = 2
        options = renovation_options(city, unit, sim.config.economy, sim.policy,
                                     sim.project_pricing, renewal_quote=600.)
        project = next(p for p in options if p.gain == 2)
        self.assertEqual((project.expected_rent, project.expected_relet_months), (2200., 2))

    def test_opening_posts_survive_immediate_lease_and_snapshot_replay(self):
        cfg = settings()
        cfg = replace(cfg, run=replace(cfg.run, initialization="matching", initial_rent_maintenance_multiplier=5.))
        sim = Simulation(cfg)
        opening = sim.city.posted_rents[0]
        self.assertEqual(set(opening), set(sim.city.apartments))
        self.assertTrue(sim.city.leases and sim.city.available())
        for aid, lease in sim.city.leases.items():
            self.assertEqual(opening[aid].rent, lease.rent)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "initial_state.json"
            raw = asdict(sim.city)
            path.write_text(json.dumps(raw))
            restored = Simulation(cfg, city=load_initial_state(path))
            raw.pop("posted_rents")
            path.write_text(json.dumps(raw))
            self.assertEqual(load_initial_state(path).posted_rents[0], opening)
            for _ in range(8):
                self.assertEqual(sim.step(), restored.step())
                self.assertEqual(sim.events, restored.events)
            self.assertEqual(set(sim.city.posted_rents), set(range(2, 9)))
