import json
import math
import pickle
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from common import ROOT, Simulation, config
from rental_abm.attachment import forecast_attachment, neighborhood_attachment_bonus
from rental_abm.config import load_config, load_saved_config
from rental_abm.decisions.valuation import FrozenForecast
from rental_abm.entities import PendingMove
from rental_abm.initialization import load_initial_state
from rental_abm.welfare import willingness_to_pay


class ScalarForecast(FrozenForecast):
    def can_prepare(self, tenant):
        return False


class TenantSearchTests(unittest.TestCase):
    def model(self, **overrides):
        sim = Simulation(config("free_market", renewal_timing="notice_and_expiry", **overrides))
        sim.city.month = 1
        for uid in ("A4", "A5", "A6"):
            unit = sim.city.apartments[uid]
            unit.listing_start_month = unit.available_from = 1
            sim.city.post_listing(unit, 1000.)
        return sim

    def test_shrinking_menu_reflects_live_signatures_and_reservations_in_order(self):
        sim = self.model()
        city = sim.city
        initial = city.available()
        sim.transactions.move("T1", "A4", 1000.)
        sim.transactions.schedule_move(PendingMove("T2", "A2", "A5", 1000., city.month+1))
        remaining = city.available(initial)
        self.assertEqual(remaining, city.available())
        self.assertEqual([a.id for a in remaining], ["A6"])
        self.assertEqual(city.committed_unit_ids(), {"A2", "A5"})
        self.assertEqual(city.apartments["A1"].available_from, city.month+1)

    def search(self, sim, ids, values, *, notice):
        t = sim.city.tenants["T1"]
        def draw(tenant, available, rng, **kwargs):
            return [u for u in available if u.id in ids]
        offers = {t.id: 600.}
        with patch.object(sim, "_visible_units", side_effect=draw), patch.object(sim, "value", side_effect=values):
            sim._ordinary_choices(set(sim.city.tenants)-{t.id}, snapshot={}, renewal_quotes={} if notice else offers,
                                  notices=offers if notice else {})
        return next(ev for ev in reversed(sim.events) if ev["event"] == "tenant_choice")

    def test_close_runner_up_waits_and_expiry_recalls_current_price(self):
        sim = self.model()
        t = sim.city.tenants["T1"]
        def score(t, uid, rent, **kwargs):
            return {"A1": 610., "A4": 1100., "A5": 1080., None: 700.}[uid]-rent
        self.search(sim, ["A4", "A5"], score, notice=True)
        self.assertFalse(sim.city.pending_moves)
        self.assertEqual(t.notice_listings, {"A4": 1, "A5": 1})
        sim.city.month = 2
        sim.city.post_listing(sim.city.apartments["A5"], 900.)
        event = self.search(sim, ["A4"], score, notice=False)
        self.assertEqual(event["visible_apartments"], ["A4", "A5"])
        self.assertEqual(event["added_from_recall"], ["A5"])
        self.assertEqual((t.apartment_id, sim.city.leases["A5"].rent), ("A5", 900.))
        self.assertIsNone(t.notice_listings)

    def test_rivals_include_renewal_and_suburbs_and_reservation_uses_actual_price(self):
        for renewal, outside, margin, book in [(90, 0, 50, False), (0, 70, 50, False),
                                              (49, 30, 50, True), (0, 0, 110, False)]:
            with self.subTest(renewal=renewal, outside=outside, margin=margin):
                sim = self.model(notice_rent_margin=margin)
                def score(t, uid, rent, **kw):
                    return renewal if uid == "A1" else outside if uid is None else 1100.-rent
                self.search(sim, ["A4"], score, notice=True)
                self.assertEqual(bool(sim.city.pending_moves), book)
                if book:
                    self.assertEqual(sim.city.pending_moves[0].destination_rent, 1000.)

    def test_only_feasible_option_can_be_reserved_at_actual_ask(self):
        sim = self.model()
        def score(t, uid, rent, **kwargs):
            return 3. if uid == "A4" and rent < 1050 else -math.inf
        self.search(sim, ["A4","A5"], score, notice=True)
        self.assertEqual(sim.city.pending_moves[0].destination_id, "A4")

    def test_lost_listing_and_new_spell_require_fresh_discovery(self):
        sim = self.model()
        score = lambda t, uid, rent, **kw: 1. if uid == "A1" else 0.
        self.search(sim, ["A4","A5","A6"], score, notice=True)
        sim.city.month = 2
        sim.city.apartments["A4"].withdrawn = True
        sim.city.apartments["A5"].listing_start_month = 2
        sim.city.apartments["A6"].available_from = 2
        event = self.search(sim, ["A5"], score, notice=False)
        self.assertEqual(event["visible_apartments"], ["A5"])
        self.assertIsNone(sim.city.tenants["T1"].notice_listings)

    def test_buyout_bargaining_includes_recalled_listing(self):
        sim = Simulation(config("buyout_reset", renewal_timing="notice_and_expiry"))
        sim.city.month = 1
        u = sim.city.apartments["A6"]
        u.asking_rent, u.available_from, u.listing_start_month = 1000., 1, 1
        def score(t, uid, rent, transfer=0., **kw):
            return 5. if uid == "A1" else 4. + transfer / 100. if uid == "A6" else -100.
        self.search(sim, ["A6"], score, notice=True)
        sim.city.month = 2
        with patch.object(sim, "_visible_units", return_value=[]), patch.object(sim, "value", side_effect=score):
            sim._ordinary_choices(set(sim.city.tenants)-{"T1"}, {"T1":(500.,600.)}, {}, {"T1":600.})
        deal, = [ev for ev in sim.events if ev["event"] == "buyout_completed"]
        self.assertEqual(deal["destination_id"], "A6")
        self.assertEqual(sim.city.tenants["T1"].apartment_id, "A6")

    def test_month_zero_memory_round_trip_and_new_versus_archived_settings(self):
        sim = self.model()
        sim.city.month = 0
        t = sim.city.tenants["T1"]
        t.notice_listings = {"A6": None}
        with TemporaryDirectory() as root:
            path = Path(root)
            snapshot = path/"initial_state.json"
            snapshot.write_text(json.dumps(asdict(sim.city)))
            restored = load_initial_state(snapshot)
            self.assertEqual(restored.tenants["T1"].notice_listings, {"A6": None})
            cfg = asdict(sim.config)
            del cfg["economy"]["neighborhood_attachment_max_bonus"], cfg["economy"]["notice_search_rule"]
            (path/"config_resolved.json").write_text(json.dumps(cfg))
            old = load_saved_config(path)
            self.assertEqual((old.economy.notice_search_rule, old.economy.neighborhood_attachment_max_bonus),
                             ("best_visible", 0.))
        for path in (ROOT/"configs").glob("city*.toml"):
            e = load_config(path).economy
            self.assertEqual((e.notice_search_rule,e.notice_rent_margin,e.attachment_max_bonus,e.neighborhood_attachment_max_bonus),
                             ("rent_margin_recall",50.,.5,.5))
            self.assertEqual(pickle.loads(pickle.dumps(e)), e)


class NeighborhoodAttachmentTests(unittest.TestCase):
    def test_local_move_renewal_and_return_preserve_the_correct_clocks(self):
        sim = Simulation(config("free_market", attachment_max_bonus=.5, neighborhood_attachment_max_bonus=None))
        city = sim.city
        tenant = city.tenants["T1"]
        city.apartments["A4"].neighborhood_id = "N1"
        city.month = 60
        e = sim.config.economy
        local = neighborhood_attachment_bonus(tenant, 60, 60, e)
        self.assertGreater(local, 0.)
        self.assertAlmostEqual(forecast_attachment(city, tenant, "A1", 60, 0, e), 2 * local)
        self.assertAlmostEqual(forecast_attachment(city, tenant, "A4", 60, 0, e), local)
        self.assertEqual(forecast_attachment(city, tenant, "A6", 60, 0, e), 0.)
        sim.transactions.move("T1", "A4", 1000.)
        flow = sim._settle()["T1"]
        self.assertEqual(flow["attachment_utility_bonus"], 0.)
        self.assertAlmostEqual(flow["neighborhood_attachment_utility_bonus"], local)
        self.assertEqual(sim._tenant_record(tenant, flow)["neighborhood_tenure_months"], 60)
        city.month = city.leases["A4"].next_review_month
        sim.transactions.renew("A4", 1000.)
        self.assertEqual(tenant.neighborhood_start_month, 0)
        sim.transactions.move("T1", "A6", 1000.)
        self.assertEqual(tenant.neighborhood_start_month, city.month)
        city.month += 1
        sim.transactions.move("T1", "A4", 1000.)
        self.assertEqual(tenant.neighborhood_start_month, city.month)
        self.assertEqual(sim._settle()["T1"]["neighborhood_attachment_utility_bonus"], 0.)

    def test_forecasts_local_displacement_and_buyout_transfers(self):
        sim = Simulation(config("free_market", attachment_max_bonus=.5, neighborhood_attachment_max_bonus=.125,
                                renovation_enabled=True, tenant_moving_cost_income_share=.2))
        city, tenant = sim.city, sim.city.tenants["T1"]
        city.month = 60
        city.apartments["A4"].neighborhood_id = "N1"
        sim.transactions.start_renovation("A1", 1., 100., 2, 120)
        self.assertIsNone(tenant.apartment_id)
        fast = sim.rules.valuation
        slow = ScalarForecast(fast.economy, fast.utility, fast.consumption)
        for transfer in (0., 3000.):
            prepared = fast.prepare(tenant, city, 60)
            opts = [("A4", 1000.), ("A6", 1000.)]
            batched = prepared.vacant_unit_values(opts, transfer)
            for (uid, rent), vector in zip(opts, batched):
                scalar = sim.value(tenant, uid, rent, _valuation=slow, transfer=transfer)
                self.assertEqual(scalar, vector)
                self.assertEqual(scalar, sim.value(tenant, uid, rent, transfer=transfer))
        sim.transactions.move("T1", "A4", 1000.)
        self.assertEqual(tenant.neighborhood_start_month, 0)
        self.assertGreater(sim._settle()["T1"]["neighborhood_attachment_utility_bonus"], 0.)

    def test_settlement_and_surplus_use_the_same_neighborhood_premium(self):
        sim = Simulation(config("free_market", outside_option_mode="initial_average", horizon=1,
                                attachment_max_bonus=.5, neighborhood_attachment_max_bonus=.125))
        sim.city.month = 60
        t = sim.city.tenants["T1"]
        rent = sim.current_rent(t)
        flow = sim._settle()[t.id]
        outside, _ = sim._monthly_suburbs_utility(t)
        e = sim.config.economy
        self.assertAlmostEqual(sim.value(t, t.apartment_id, rent) / e.monthly_discount_factor, flow["utility"])
        limit = willingness_to_pay(rent, flow["consumption"], flow["utility"], outside,
                                   t.alpha, e.spending_utility_multiplier)
        self.assertAlmostEqual(sim.value(t, t.apartment_id, limit) / e.monthly_discount_factor, outside)
        self.assertGreater(limit, willingness_to_pay(rent, flow["consumption"],
                           flow["utility"]-flow["neighborhood_attachment_utility_bonus"], outside,
                           t.alpha, e.spending_utility_multiplier))

    def test_settings_validation(self):
        for settings in (dict(neighborhood_attachment_max_bonus=-.1), dict(neighborhood_attachment_tenure_scale_months=0),
                         dict(notice_rent_margin=float("nan")), dict(notice_search_rule="unknown")):
            with self.assertRaises(ValueError):
                config(**settings).validate()
