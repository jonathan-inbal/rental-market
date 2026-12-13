from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import tempfile
import unittest

from common import ROOT, Simulation
from rental_abm.config import load_config, load_saved_config
from rental_abm.initialization import load_initial_state
from rental_abm.opening_rent import opening_quote, opening_hold_months, discount_schedule, rent_receipts_pv
from test_posted_rent_pricing import settings


def configuration(*, scenario="free_market", wait=2.4, horizon=12, beta=3., **pricing):
    cfg = settings(scenario)
    p = dict(opening_rent_rule="discounted_net_income", opening_horizon_months=horizon,
             opening_hazard_weights=(math.log(wait), beta, 0., 0., 0., 0., 0., 0.))
    p.update(pricing)
    return replace(cfg, pricing=replace(cfg.pricing, **p))


class OpeningRentTests(unittest.TestCase):
    def test_candidate_rents_compete_against_month_by_month_cash_flows(self):
        # At zero discount with 12 months, rents 100 and 200 imply waits 1 and 4.
        # Their receipts are 1100 and 1600. At a six-month horizon they are 500 and 400.
        for months, expected_rent, receipts in [(12, 200., 1600.), (6, 100., 500.)]:
            cfg = configuration(wait=1, horizon=months, beta=2, grid_points=2,
                                grid_min_multiplier=1., grid_max_multiplier=2.)
            e = replace(cfg.economy, annual_discount_rate=0.)
            result = opening_quote(cfg.pricing, e, 100., 5., (0, 0., 0, 100.), 30., 30., math.inf)
            self.assertEqual(result.rent, expected_rent)
            self.assertAlmostEqual(result.receipts_pv, receipts)
            self.assertAlmostEqual(result.net_pv, receipts - months*30.)

    def test_fractional_vacancy_including_no_collections_and_positive_discount(self):
        d = .015
        tail = discount_schedule(6, d)
        for w in (0., .4, 2., 2.4, 5.999, 6., 100.):
            expected = sum(80*min(1., max(0., month-w))/(1+d)**month for month in range(1, 7))
            self.assertAlmostEqual(rent_receipts_pv(80., w, tail), expected)
        cfg = configuration(wait=10, horizon=6, grid_min_multiplier=1., grid_max_multiplier=2.)
        result = opening_quote(cfg.pricing, cfg.economy, 100., 5., (0,0.,0,100.), 40., 0., math.inf)
        self.assertEqual(result.rent, 100.)
        self.assertEqual(result.receipts_pv, 0.)
        self.assertAlmostEqual(result.net_pv, -sum(40/(1+cfg.economy.monthly_discount_rate)**m for m in range(1,7)))

    def test_opening_frozen_until_fractional_wait_elapses_then_monthly_cuts(self):
        cfg = configuration(grid_min_multiplier=1., grid_max_multiplier=1.)
        sim = Simulation(cfg)
        u = sim.city.apartments["A6"]
        u.last_listing_month = u.listing_start_month = None
        u.last_rent, u.operating_cost = 1000., 100.
        records = []
        for month in range(10, 15):
            sim.city.month = month
            sim._price_vacancies({})
            records.append(next(e for e in reversed(sim.events)
                                if e["event"] == "listing_priced" and e["apartment_id"] == u.id))
            u.last_rent = 9000.  # Must not restart the clock or change the opening.
        first = records[0]
        self.assertTrue(first["optimized_opening"])
        self.assertEqual(first["valuation_months"], 12)
        self.assertAlmostEqual(first["opening_expected_wait"], 2.4)
        self.assertEqual([r["first_markdown_month"] for r in records], [13]*5)
        self.assertEqual([r["asking_rent"] for r in records], [1000., 1000., 1000., 980., 960.4])
        self.assertFalse(any("opening_net_income_pv" in r for r in records[1:]))
        sim.transactions.move("T1", u.id, u.asking_rent)
        self.assertIsNone(u.opening_expected_wait)
        sim.transactions.move("T1", None, 0.)
        sim.city.month += 1
        sim._price_vacancies({})
        self.assertEqual(u.listing_start_month, 15)
        self.assertIsNotNone(u.opening_expected_wait)

    def test_opening_error_is_included_in_the_discounted_wait_and_receipts(self):
        cfg = configuration(grid_min_multiplier=1., grid_max_multiplier=1., opening_listing_error_rate=.05)
        sim = Simulation(cfg)
        sim.city.month = 10
        u = sim.city.apartments["A6"]
        u.last_listing_month = u.listing_start_month = None
        u.last_rent, u.operating_cost = 1000., 100.
        sim._price_vacancies({})
        event = next(e for e in sim.events if e["event"] == "listing_priced" and e["apartment_id"] == u.id)
        self.assertEqual(event["opening_quote_before_error"], 1000.)
        self.assertEqual(event["opening_quote"], u.asking_rent)
        wait = 2.4 * (u.asking_rent / 1000.)**3
        self.assertAlmostEqual(u.opening_expected_wait, wait)
        tail = discount_schedule(cfg.pricing.opening_horizon_months, cfg.economy.monthly_discount_rate)
        self.assertAlmostEqual(event["opening_rent_receipts_pv"], rent_receipts_pv(u.asking_rent, wait, tail))

    def test_caps_zero_references_and_cost_floor_are_valued_at_executable_price(self):
        cfg = configuration(grid_min_multiplier=1., grid_max_multiplier=1.)
        for base, cost, floor, cap, expected in [(1000., 100., 120., 500., 500.),
                                                (100., 200., 240., math.inf, 240.),
                                                (100., 200., 0., 0., 0.),
                                                (0., 50., 60., math.inf, 60.),
                                                (0., 0., 0., math.inf, 0.)]:
            result = opening_quote(cfg.pricing, cfg.economy, base, 5., (0,0.,0,base), cost, floor, cap)
            self.assertEqual(result.rent, expected)
            self.assertTrue(math.isfinite(result.net_pv))
            if base:
                self.assertAlmostEqual(result.wait, 2.4*(expected/base)**3)
        sim = Simulation(configuration(scenario="stabilized"))
        sim.city.month = 8
        unit = next(iter(sim.city.available()))
        unit.stabilized, unit.last_rent, unit.operating_cost = True, 350., 2000.
        unit.last_listing_month = unit.listing_start_month = None
        sim._price_vacancies({})
        cap = sim.policy.maximum_legal_rent(unit, 8, new_lease=True)
        event = next(e for e in sim.events if e["event"]=="apartment_withdrawn" and e["apartment_id"]==unit.id)
        self.assertEqual(event["proposed_rent"], cap)
        self.assertLess(event["expected_operating_profit_pv"],0.)
        self.assertTrue(unit.withdrawn)
        self.assertLess(sim._vacant_operation(unit, {}, release_in=1).net, 0.)

    def test_initial_matching_quotes_and_timers_survive_replay(self):
        cfg = configuration()
        cfg = replace(cfg, run=replace(cfg.run, initialization="matching", initial_rent_maintenance_multiplier=5.))
        sim = Simulation(cfg)
        legacy = Simulation(replace(cfg, pricing=replace(cfg.pricing, opening_rent_rule="comparable")))
        self.assertEqual(sim.city.leases, legacy.city.leases)
        self.assertEqual(sim.city.posted_rents[0], legacy.city.posted_rents[0])
        self.assertTrue(sim.city.available())
        self.assertTrue(all(u.opening_expected_wait is not None for u in sim.city.available()))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps(asdict(sim.city)))
            replay = Simulation(cfg, city=load_initial_state(path))
            for _ in range(8):
                self.assertEqual(sim.step(), replay.step())
                self.assertEqual(sim.events, replay.events)

    def test_entire_search_round_and_binding_floor_withdrawal(self):
        self.assertEqual([opening_hold_months(w) for w in (0, .1, 2.4, math.exp(math.log(3)), 3.000001)],
                         [1, 1, 3, 3, 4])
        cfg = configuration(wait=30, horizon=12, grid_min_multiplier=1., grid_max_multiplier=1.)
        sim = Simulation(cfg)
        unit = sim.city.apartments["A6"]
        unit.last_listing_month = unit.listing_start_month = None
        unit.last_rent, unit.operating_cost = 100., 200.
        for month in range(10, 17):
            sim.city.month = month
            sim._price_vacancies({})
            if month < 16:
                self.assertFalse(unit.withdrawn)
                self.assertEqual(unit.asking_rent, 240.)
                self.assertGreater(unit.opening_expected_wait, cfg.pricing.opening_horizon_months)
        self.assertTrue(unit.withdrawn)
        self.assertIsNone(unit.opening_expected_wait)

    def test_standard_presets_archived_configs_and_explicit_experimental_settings(self):
        for path in (ROOT / "configs").glob("city_*.toml"):
            cfg = load_config(path)
            self.assertEqual(cfg.pricing.opening_rent_rule, "shared_profit")
            self.assertEqual((cfg.pricing.opening_horizon_months,cfg.pricing.rental_horizon_rule),
                             (36,"fixed"))
        cfg = configuration()
        with tempfile.TemporaryDirectory() as tmp:
            raw = cfg.as_dict()
            for key in ("opening_rent_rule", "opening_hazard_weights"):
                del raw["pricing"][key]
            (Path(tmp) / "config_resolved.json").write_text(json.dumps(raw))
            self.assertEqual(load_saved_config(tmp).pricing.opening_rent_rule, "comparable")
        with self.assertRaises(ValueError):
            replace(cfg, pricing=replace(cfg.pricing, vacancy_markdown_after_months=4)).validate()

    def test_horizon_is_independent_of_buyouts_and_archives_retain_their_own_horizon(self):
        cfg = configuration(horizon=30)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config_resolved.json"
            raw = cfg.as_dict()
            for years, legacy_months in [(20., 240), (None, cfg.economy.horizon)]:
                raw["economy"]["buyout_landlord_years"] = years
                raw["pricing"]["opening_horizon_months"] = 30
                path.write_text(json.dumps(raw))
                self.assertEqual(load_saved_config(tmp).pricing.opening_horizon_months, 30)
                del raw["pricing"]["opening_horizon_months"]
                path.write_text(json.dumps(raw))
                self.assertEqual(load_saved_config(tmp).pricing.opening_horizon_months, legacy_months)
        for invalid in (0, -1, True, 2.5):
            with self.assertRaisesRegex(ValueError, "opening_horizon_months"):
                replace(cfg, pricing=replace(cfg.pricing, opening_horizon_months=invalid)).validate()
