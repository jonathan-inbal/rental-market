import unittest
from dataclasses import replace
from unittest.mock import patch

from common import ROOT, Simulation, config
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.entities import RentalRecord
from rental_abm.forecast_diagnostics import profit_offer
from rental_abm.transactions import TransactionError


class RenewalNoticeTests(unittest.TestCase):
    def model(self, policy="free_market", **overrides):
        return Simulation(config(policy, renewal_timing="notice_and_expiry", buyouts_enabled=False,
                                 **overrides))

    def events(self, sim, name):
        return [e for e in sim.events if e["event"] == name]

    def test_quote_is_held_and_uncommitted_tenant_searches_twice(self):
        sim = self.model()
        home = sim.city.leases["A1"]
        with patch.object(sim, "_renewal_quote", return_value=900.) as quote, \
             patch.object(sim, "_visible_units", return_value=[]), \
             patch.object(sim, "value", side_effect=lambda t, a, r, **kw: 1 if a else 0):
            sim.step()
            self.assertEqual((home.rent, home.offered_renewal_rent, home.next_review_month), (600., 900., 2))
            self.assertEqual(self.events(sim, "renewal_offered")[0]["effective_month"], 2)
            self.assertEqual([e["tenant_id"] for e in self.events(sim, "tenant_choice")], ["T1"])
            self.assertNotIn("A1", [a.id for a in sim.city.available()])
            sim.step()
            quote.assert_called_once()
            self.assertEqual(self.events(sim, "search_pool")[0]["tenant_ids"], ["T1"])
            self.assertEqual((home.rent, home.next_review_month, home.renewal_notice_month), (900., 14, None))

    def test_early_reservation_is_exclusive_and_pays_old_rent_until_expiry(self):
        sim = self.model()
        city = sim.city
        destination = city.apartments["A6"]
        with patch.object(sim, "_visible_units", return_value=[destination]), \
             patch.object(sim, "value", side_effect=lambda t, a, r, **kw: 3 if a == "A6" else 1):
            sim.step()
            move, = city.pending_moves
            self.assertEqual((move.source_id, move.destination_id, move.execute_month), ("A1", "A6", 2))
            self.assertEqual(city.leases["A1"].rent, 600.)
            self.assertEqual(city.tenants["T1"].apartment_id, "A1")
            self.assertNotIn(destination, city.available())
            sim.step()
            self.assertEqual(city.tenants["T1"].apartment_id, "A6")
            self.assertEqual(city.leases["A6"].rent, move.destination_rent)
            self.assertNotIn("T1", self.events(sim, "search_pool")[0]["tenant_ids"])

    def test_second_search_can_find_new_home_after_unsuccessful_first_search(self):
        sim = self.model()
        tenant = sim.city.tenants["T1"]
        def visible(t, available, rng, **kwargs):
            return [] if sim.city.month == 1 else [sim.city.apartments["A6"]]
        # Even with suburbs preferred to staying, an early unsuccessful city
        # search leaves the final decision open.
        def value(t, a, r, **kwargs):
            return {"A1": 0, None: 1, "A6": 2}.get(a, 0)
        with patch.object(sim, "_visible_units", side_effect=visible), patch.object(sim, "value", side_effect=value):
            sim.step()
            self.assertFalse(sim.city.pending_moves)
            self.assertEqual(tenant.apartment_id, "A1")
            sim.step()
            self.assertEqual(tenant.apartment_id, "A6")

    def test_one_month_initial_lease_gets_notice_and_regulated_offer_uses_due_date(self):
        sim = self.model("stabilized", annual_cap=.02)
        home = sim.city.leases["A1"]
        home.next_review_month = sim.city.apartments["A1"].next_review_month = 1
        with patch.object(sim, "_visible_units", return_value=[]), \
             patch.object(sim, "value", side_effect=lambda t, a, r, **kw: 1 if a else 0), \
             patch.object(sim, "emit", wraps=sim.emit) as emit:
            sim.step()
        notices = [c for c in emit.call_args_list if c.args[0] == "renewal_offered"]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].kwargs["effective_month"], 1)
        self.assertEqual(notices[0].kwargs["rent"], 612.)
        self.assertEqual(home.rent, 612.)
        self.assertEqual(sum(c.args[0] == "tenant_choice" and c.kwargs["tenant_id"] == "T1"
                             for c in emit.call_args_list), 2)

    def test_cancelled_destination_rejoins_expiry_search_at_promised_rent(self):
        sim = self.model()
        city = sim.city
        t = city.tenants["T1"]
        home = city.leases["A1"]
        def value(person, aid, rent, **kwargs):
            if aid == "A6":
                return 3 if city.month == 1 else float("-inf")
            return 2 if aid == "A1" else 0
        with patch.object(sim, "_visible_units", return_value=[city.apartments["A6"]]), \
             patch.object(sim, "value", side_effect=value):
            sim.step()
            original = home.offered_renewal_rent
            self.assertEqual(len(city.pending_moves), 1)
            sim.step()
        self.assertTrue(self.events(sim, "move_cancelled"))
        self.assertEqual(self.events(sim, "search_pool")[0]["expiry_tenant_ids"], ["T1"])
        self.assertEqual((t.apartment_id, home.rent, home.next_review_month), ("A1", original, 14))

    def test_buyout_is_considered_at_expiry_only(self):
        sim = Simulation(config("buyout_reset", renewal_timing="notice_and_expiry"))
        with patch.object(sim, "_visible_units", return_value=[]), \
             patch.object(sim, "value", side_effect=lambda t, a, r, **kw: 1 if a else 0):
            sim.step()
            self.assertEqual(self.events(sim, "search_pool")[0]["notice_tenant_ids"], ["T1"])
            self.assertFalse(any(e["event"].startswith("buyout_") for e in sim.events))
            sim.step()
            self.assertTrue(any(e["event"] in ("buyout_offered", "buyout_declined")
                                and e["tenant_id"] == "T1" for e in sim.events))

    def test_standard_presets_and_historical_modes_validate(self):
        cfg = load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(cfg.economy.renewal_timing, "notice_and_expiry")
        for p in (ROOT / "configs").glob("*.toml"):
            load_config(p)
        replace(cfg, economy=replace(cfg.economy, renewal_timing="expiry")).validate()

    def renovation_model(self, **settings):
        sim = self.model(renovation_enabled=True, **settings)
        for unit in sim.city.apartments.values():
            unit.initial_renovation_eligible_month = 999
        sim.city.apartments["A1"].initial_renovation_eligible_month = 2
        sim.city.landlords["L1"].cash = 2400.
        sim.city.rental_history = [RentalRecord(0, "reference", "A2", "N1", 1500., 1., False)]
        return sim

    def test_renovation_announced_and_funded_at_notice_then_paid_at_expiry(self):
        sim = self.renovation_model()
        city = sim.city
        with patch.object(sim, "_visible_units", return_value=[]):
            first = sim.step()
            plan = city.renovation_notices["A1"]
            self.assertEqual((plan.start_month, plan.cost, plan.duration), (2, 2400., 2))
            self.assertEqual(self.events(sim, "renovation_announced")[0]["cash_after"], 0.)
            self.assertFalse(self.events(sim, "renewal_offered"))
            self.assertEqual((first["escrow_balance"], first["renovation_costs"]), (2400., 0.))
            self.assertEqual(city.leases["A1"].rent, 600.)
            self.assertEqual(self.events(sim, "search_pool")[0]["notice_tenant_ids"], ["T1"])
            # Spending the remaining unreserved balance cannot break this commitment.
            city.landlords["L1"].cash = 0.
            second = sim.step()
        self.assertFalse(city.renovation_notices)
        self.assertEqual((second["escrow_balance"], second["renovation_costs"]), (0., 2400.))
        started, = self.events(sim, "renovation_started")
        self.assertEqual((started["occupied"], started["cash_after"], started["paid_from_escrow"]), (True, 0., 2400.))
        self.assertEqual(city.apartments["A1"].renovation_end_month, 4)
        self.assertNotIn("A1", city.leases)
        self.assertEqual(self.events(sim, "search_pool")[0]["expiry_tenant_ids"], ["T1"])

    def test_announced_project_starts_after_resident_takes_reserved_home(self):
        sim = self.renovation_model()
        with patch.object(sim, "_visible_units", return_value=[sim.city.apartments["A6"]]), \
             patch.object(sim, "value", side_effect=lambda t, a, r, **kw: 3 if a == "A6" else 1):
            sim.step()
            self.assertEqual(sim.city.pending_moves[0].destination_id, "A6")
            sim.step()
        self.assertEqual(sim.city.tenants["T1"].apartment_id, "A6")
        self.assertFalse(self.events(sim, "renovation_started")[0]["occupied"])
        self.assertNotIn("T1", self.events(sim, "search_pool")[0]["tenant_ids"])
        self.assertEqual(sim.city.apartments["A1"].state, "renovating")

    def test_renewal_notice_protects_incumbent_even_if_funds_arrive_at_expiry(self):
        sim = self.renovation_model()
        sim.city.landlords["L1"].cash = 0.
        with patch.object(sim, "_visible_units", return_value=[]), \
             patch.object(sim, "value", side_effect=lambda t, a, r, **kw: 1 if a else 0):
            sim.step()
            offer = sim.city.leases["A1"].offered_renewal_rent
            sim.city.landlords["L1"].cash = 50000.
            sim.step()
        self.assertFalse(self.events(sim, "renovation_started"))
        self.assertEqual(sim.city.leases["A1"].rent, offer)
        sim.city.month = sim.city.leases["A1"].next_review_month
        with self.assertRaisesRegex(TransactionError, "funded notice"):
            sim.transactions.start_renovation("A1", 1, 2400., 2, 120)

    def test_vacant_only_protection_preserves_renewal_offer(self):
        sim = self.renovation_model(renovation_tenancy="vacant_only")
        with patch.object(sim, "_visible_units", return_value=[]):
            sim.step()
        self.assertFalse(sim.city.renovation_notices)
        self.assertEqual(self.events(sim, "renewal_offered")[0]["tenant_id"], "T1")

    def test_profit_forecast_scores_the_new_contract_start(self):
        event = dict(event="renewal_offered", month=12, apartment_id="A1", expected_profit_pv=100.)
        self.assertEqual(profit_offer(event)[1], 12)
        self.assertEqual(profit_offer(dict(event, effective_month=13))[1], 13)
