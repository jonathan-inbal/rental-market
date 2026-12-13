import json
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from common import Simulation, config
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config, load_saved_config
from rental_abm.entities import Apartment, City, Lease, RentalRecord
from rental_abm.initialization import load_city
from rental_abm.maintenance import cost_at_quality, review_rent_surcharges


class PortfolioTests(unittest.TestCase):
    def test_portfolios_are_seeded_and_cover_all_units_with_one_partial_owner(self):
        cfg = config()
        self.assertEqual([owner.apartment_ids for owner in load_city(cfg).landlords.values()],
                         [["A1", "A2", "A4"], ["A3", "A5", "A6"]])
        cfg = replace(cfg, run=replace(cfg.run, units_per_landlord=4))
        first = load_city(cfg)
        self.assertEqual(sorted(len(owner.apartment_ids) for owner in first.landlords.values()), [2, 4])
        self.assertEqual({unit: owner.id for owner in first.landlords.values() for unit in owner.apartment_ids},
                         {unit: apartment.owner_id for unit, apartment in first.apartments.items()})
        self.assertEqual(first, load_city(cfg))
        another_seed = load_city(replace(cfg, run=replace(cfg.run, seed=cfg.run.seed+1)))
        self.assertNotEqual({a.id: a.owner_id for a in first.apartments.values()},
                            {a.id: a.owner_id for a in another_seed.apartments.values()})
        baseline = load_city(load_config(DEFAULT_CONFIG_PATH))
        self.assertEqual(Counter(len(owner.apartment_ids) for owner in baseline.landlords.values()), {10: 90})
        self.assertEqual(Counter(a.neighborhood_id for a in baseline.apartments.values()),
                         {f"N{number}": 100 for number in range(1, 10)})
        for invalid in (0, -10, 2.5, True):
            with self.assertRaisesRegex(ValueError, "units_per_landlord"):
                replace(cfg, run=replace(cfg.run, units_per_landlord=invalid)).validate()


class RentMaintenanceTests(unittest.TestCase):
    def test_standard_tax_is_zero_and_archives_keep_their_recorded_rate(self):
        current = load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(current.economy.tax_rate, 0.)
        settings = current.as_dict()
        self.assertNotIn("maintenance_rent_share", settings["economy"])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config_resolved.json"
            del settings["economy"]["tax_rate"]
            settings["economy"]["maintenance_rent_share"] = .15
            path.write_text(json.dumps(settings))
            self.assertEqual(load_saved_config(tmp).economy.tax_rate, .15)
            settings["economy"]["tax_rate"] = 0.
            path.write_text(json.dumps(settings))
            self.assertEqual(load_saved_config(tmp).economy.tax_rate, 0.)

    def test_zero_rate_clears_existing_tax_before_forecasting_or_settlement(self):
        positive = config(tax_rate=.15)
        city = Simulation(positive).city
        unit = city.apartments["A1"]
        self.assertGreater(unit.maintenance_rent_surcharge, 0.)
        fixed = unit.operating_cost - unit.maintenance_rent_surcharge
        zero = replace(positive, economy=replace(positive.economy, tax_rate=0.))
        Simulation(zero, city=city)
        self.assertAlmostEqual(unit.operating_cost, fixed)
        self.assertTrue(all(a.maintenance_rent_surcharge == 0. for a in city.physical_units()))
        self.assertIsNone(review_rent_surcharges(city, zero.economy))
        self.assertAlmostEqual(unit.operating_cost, fixed)

    def test_reviews_use_all_active_local_leases_in_an_inclusive_quality_band(self):
        economy = config(tax_rate=.15, maintenance_rent_review_years=2).economy
        units = {}
        leases = {}
        for name, neighborhood, quality, rent in (
            ("target", "N1", 4, None), ("lower", "N1", 3, 1000), ("upper", "N1", 5, 2000),
            ("higher", "N1", 5.001, 10000), ("elsewhere", "N2", 4, 15000), ("unmatched", "N1", 10, None),
        ):
            units[name] = Apartment(name, "L1", neighborhood, quality, 600, name == "lower", rent or 0, 36)
            if rent is not None:
                leases[name] = Lease(name, name, rent, -60, 36)
        city = City(tenants={}, landlords={}, apartments=units, neighborhoods={}, leases=leases)
        city.rental_history.append(RentalRecord(0, "former", "target", "N1", 50_000, 4, False))
        target = units["target"]
        first = review_rent_surcharges(city, economy)
        self.assertEqual(first["units_without_comparables"], 1)
        self.assertEqual(target.maintenance_rent_surcharge, 225)
        self.assertEqual(target.operating_cost, 825)
        leases["lower"].rent = 3000
        city.month = 23
        self.assertIsNone(review_rent_surcharges(city, economy))
        self.assertEqual(target.operating_cost, 825)
        city.month = 24
        review_rent_surcharges(city, economy)
        self.assertEqual(target.maintenance_rent_surcharge, 375)
        self.assertEqual(target.operating_cost, 975)
        del leases["lower"], leases["upper"]
        city.month = 48
        review_rent_surcharges(city, economy)
        self.assertEqual(target.maintenance_rent_surcharge, 375)
        self.assertEqual(units["unmatched"].maintenance_rent_surcharge, 0)

    def test_surcharge_is_flat_during_inflation_and_quality_changes(self):
        cfg = config(tax_rate=.15, maintenance_rent_review_years=1.5,
                     maintenance_cost_model="affine", inflation_rate=.03)
        simulation = Simulation(cfg)
        city = simulation.city
        unit = city.apartments["A1"]
        surcharge = unit.maintenance_rent_surcharge
        self.assertGreater(surcharge, 0)
        base = unit.operating_cost - surcharge
        self.assertEqual(city.last_maintenance_rent_review_month, 0)
        self.assertEqual(cfg.economy.maintenance_rent_review_months, 18)
        city.month = 1
        simulation._inflate_maintenance()
        simulation._review_rent_maintenance()
        self.assertEqual(unit.maintenance_rent_surcharge, surcharge)
        self.assertAlmostEqual(unit.operating_cost, base*(1+cfg.economy.monthly_inflation_rate)+surcharge)
        new_quality = unit.quality + 1
        ratio = (.75+.5*new_quality)/(.75+.5*unit.quality)
        expected = base*(1+cfg.economy.monthly_inflation_rate)*ratio+surcharge
        self.assertAlmostEqual(cost_at_quality(unit, new_quality, cfg.economy), expected)
