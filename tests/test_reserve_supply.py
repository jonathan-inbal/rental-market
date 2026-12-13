from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from common import Simulation, config
from rental_abm.initialization import apply_stabilization_to_opening_city, load_initial_state
from rental_abm.renovations import renovation_options
from rental_abm.transactions import TransactionError


def reserve_config(scenario="free_market"):
    cfg = config(scenario, annual_cap=0., renewal_timing="expiry", reserve_initial_quality=None, landlord_information_rule="uniform",
                 landlord_information_min=1., landlord_information_max=1.)
    return replace(cfg, run=replace(cfg.run, reserve_units_per_initial_unit=1),
                   components=replace(cfg.components, pricing="neighborhood_comparables"),
                   pricing=replace(cfg.pricing, comparable_evidence="posted_listings", lookback_months=6,
                                   withdrawal_rule="vacancy_clock"))


class ReserveTests(unittest.TestCase):
    def test_opening_reserve_is_matched_separately_and_replays(self):
        cfg = reserve_config()
        sim = Simulation(cfg)
        city = sim.city
        self.assertEqual(len(city.reserve_apartments), 6)
        for field in ("owner_id", "neighborhood_id", "quality"):
            self.assertEqual(Counter(getattr(u, field) for u in city.apartments.values()),
                             Counter(getattr(u, field) for u in city.reserve_apartments.values()))
        for unit in city.reserve_apartments.values():
            self.assertGreater(unit.reserve_premium, 0.)
            self.assertEqual(unit.reserve_value, unit.reserve_opening_margin*(1+unit.reserve_premium))
            self.assertEqual(unit.state, "reserve")
        snapshot = deepcopy(city)
        for share in (0., .5, 1.):
            apply_stabilization_to_opening_city(snapshot, share, 123)
            self.assertEqual(sum(u.stabilized for u in snapshot.reserve_apartments.values()), 6*share)
            self.assertEqual(sum(u.stabilized for u in snapshot.apartments.values()), 6*share)
            self.assertEqual([u.reserve_value for u in city.reserve_apartments.values()],
                             [u.reserve_value for u in snapshot.reserve_apartments.values()])
        with TemporaryDirectory() as tmp:
            p = Path(tmp)/"initial.json"
            p.write_text(json.dumps(asdict(city)))
            replay = Simulation(cfg, city=load_initial_state(p))
            for _ in range(3):
                self.assertEqual(sim.step(), replay.step())
                self.assertEqual(sim.events, replay.events)

    def test_strict_entry_opportunity_cost_floor_withdrawal_and_reentry(self):
        sim = Simulation(reserve_config())
        city = sim.city
        unit = city.reserve_apartments["reserve-1-A6"]
        unit.operating_cost, unit.reserve_value = 200., 800.
        quoted = replace(unit, id="observed")
        city.month = 1
        sim._activate_reserve({})
        self.assertIn(unit.id, city.reserve_apartments)  # No observed rents.
        city.post_listing(quoted, 1000.)
        city.month = 2
        sim._activate_reserve({})
        self.assertNotIn(unit.id, city.apartments)
        city.post_listing(quoted, 1100.)
        city.month = 3
        sim._activate_reserve({})
        self.assertIn(unit, city.available())
        self.assertEqual(unit.reserve_first_entry_month, 3)
        self.assertIn(unit.id, city.landlords[unit.owner_id].apartment_ids)
        sim._price_vacancies({})
        self.assertEqual(unit.asking_rent, 1100.)
        sim._update_suburbs_rent(force=True)
        self.assertEqual(city.suburbs_pricing_occupancy, len(city.leases)/len(city.apartments))
        for t in range(4, 15):
            city.month = t
            sim._price_vacancies({})
            if unit.withdrawn:
                break
            self.assertGreaterEqual(unit.asking_rent, 1000.)
        self.assertTrue(unit.withdrawn)
        self.assertIn(unit.id, city.apartments)
        self.assertEqual(unit.reserve_first_entry_month, 3)
        self.assertFalse(renovation_options(city, unit, replace(sim.config.economy, renovation_enabled=True), sim.policy))
        city.month = unit.earliest_reentry_month - 1
        city.posted_rents = {}
        city.post_listing(quoted, 999.)
        city.month += 1
        sim._reactivate_withdrawn({})
        self.assertTrue(unit.withdrawn)
        city.post_listing(quoted, 1300.)
        city.month += 1
        sim._reactivate_withdrawn({})
        self.assertFalse(unit.withdrawn)
        self.assertEqual(unit.reserve_first_entry_month, 3)

    def test_first_signed_reserve_rent_sets_perpetual_cap(self):
        sim = Simulation(reserve_config("stabilized"))
        city = sim.city
        a = city.reserve_apartments["reserve-1-A1"]
        a.stabilized = True
        a.reserve_value = 1.
        city.post_listing(replace(a, id="observed"), 2100.)
        city.month = 1
        sim._activate_reserve({})
        sim._price_vacancies({})
        self.assertEqual(a.asking_rent, 2100.)
        sim.transactions.move("T1", a.id, a.asking_rent)
        self.assertEqual(a.reserve_first_lease_month, 1)
        self.assertEqual(sim.policy.maximum_legal_rent(a, 13, new_lease=True), 2100.)
        with self.assertRaisesRegex(TransactionError, "stabilized"):
            sim.transactions.withdraw_apartment(a.id, 2100., "test")
