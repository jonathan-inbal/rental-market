"""Single-date decisions and cash ledgers. These checks do not advance a simulation."""
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from common import ROOT
from rental_abm.capital_allocation import CapitalProject, ConditionalSearch, fund_portfolios
from rental_abm.config import load_config, load_saved_config
from rental_abm.entities import Lease, PendingBuyout, Tenant
from rental_abm.investment import BuyoutUse, DiscountedInvestment, buyout_uses
from rental_abm.listing_outcomes import settle_listing_round
from rental_abm.renovations import Project, RenovationOption
from rental_abm.suburbs_pricing import listing_reference
from rental_abm.transactions import TransactionError
from test_shared_landlord_profit import fixture


def project(gain, cost, npv, *, full=None):
    return RenovationOption(gain, 8 if full else 1, cost, 1500., 400., 0., 0., npv + cost, 0., npv,
                            full_target=full, valuation_months=240 if full else 120)


def market_at_expiry(cash, resident_ids):
    sim, unit = fixture("buyout_reset")
    city = sim.city
    sim._reuse_construction_forecasts = True
    sim.search_rng, sim.order_rng = np.random.default_rng(12), np.random.default_rng(15)
    city.opening_stock_basis = (unit.quality, unit.operating_cost)
    city.suburbs_rent, city.suburbs_last_update_month = 1000., city.month
    city.landlords["L"].cash = cash
    for uid in resident_ids:
        if uid != unit.id:
            city.apartments[uid] = replace(unit, id=uid)
            city.landlords["L"].apartment_ids.append(uid)
        tid = "tenant_" + uid
        city.leases[uid] = Lease(tid, uid, unit.last_rent, 1, city.month, city.month - 1, unit.last_rent)
        city.tenants[tid] = Tenant(tid, 10000., .5, {}, uid, status="resident", information_score=1.)
    return sim, unit


class CapitalAllocationTests(unittest.TestCase):
    def test_standard_presets_and_archived_funding_rule(self):
        for preset in (ROOT / "configs").glob("city_*.toml"):
            cfg = load_config(preset)
            self.assertEqual(cfg.economy.capital_allocation_rule, "negotiated_npv")
        with TemporaryDirectory() as directory:
            data = cfg.as_dict()
            path = Path(directory, "config_resolved.json")
            path.write_text(json.dumps(data))
            self.assertEqual(load_saved_config(directory).economy.capital_allocation_rule, "negotiated_npv")
            del data["economy"]["capital_allocation_rule"]
            path.write_text(json.dumps(data))
            self.assertEqual(load_saved_config(directory).economy.capital_allocation_rule, "projects_first")

    def test_cheaper_target_remains_eligible_and_owner_budgets_are_separate(self):
        menu = [CapitalProject(owner, uid, gain, cost, renovation=project(1, cost, gain))
                for owner, uid, gain, cost in [("L", "A", 210, 120), ("L", "B", 200, 60),
                    ("L", "A", 190, 35), ("L", "C", 80, 5), ("L", "C", 70, 2),
                    ("M", "D", 175, 80), ("M", "E", 0, 1)]]
        funded = [(p.unit, cash, p.outlay) for p, cash, result in fund_portfolios(menu, {"L": 100, "M": 80})
                  if result == "funded"]
        self.assertEqual(funded, [("B", 100, 60), ("A", 40, 35), ("D", 80, 80), ("C", 5, 5)])

    def test_owner_of_destination_can_fund_work_and_rejected_buyout_frees_its_budget(self):
        deal = PendingBuyout("T", "occupied", "dest", 1000., 50., 20., 80., 12, 5., 55.)
        buyout = CapitalProject("seller", "occupied", 200., 55., deal=deal, use=BuyoutUse(255.))
        works = [CapitalProject(owner, uid, gain, cost, renovation=project(1, cost, gain))
                 for owner, uid, gain, cost in [("host", "dest", 10., 40.), ("seller", "other", 90., 60.)]]
        results = {p.unit: result for p, _, result in fund_portfolios([buyout, *works], {"host": 40., "seller": 60.})}
        self.assertEqual(results, {"occupied": "destination_taken_for_work", "other": "funded", "dest": "funded"})

    def test_standard_clearing_uses_negotiated_prices_and_funds_multiple_kinds(self):
        sim, unit = market_at_expiry(144000., ("A", "B"))
        city = sim.city
        city.reserve_apartments["reserve"] = replace(unit, id="reserve", reserve_stock=True, quality=0.,
                                                      minimum_rental_quality=1.)
        city.apartments["vacant"] = replace(unit, id="vacant", last_renovation_month=-200)
        city.landlords["L"].apartment_ids.append("vacant")
        capital = [(project(4, 100000., 20000., full=4), "reserve"), (project(1, 15000., 500.), "vacant")]
        gains = {"A": 80000., "B": 50000.}
        thresholds = {"A": 78000., "B": 1500.}
        def utility(t, uid, rent, *, transfer=0., **kwargs):
            if uid == t.apartment_id:
                return 0.
            return transfer - thresholds[t.apartment_id] if uid is None else -1e6
        def alternatives(appraisal, apartment, rent):
            gain = gains[apartment.id]
            return [BuyoutUse(gain)], gain, 0.
        with patch.object(sim, "value", side_effect=utility), patch.object(sim, "_renovation_menu", return_value=(capital, None, None)), \
                patch("rental_abm.simulation.buyout_uses", side_effect=alternatives):
            sim._clear_capital_and_housing(set(), notice_mode=True)
        selected = [e for e in sim.events if e["event"] == "capital_project_funded"]
        self.assertEqual([e["project"] for e in selected], ["buyout_and_relet", "reserve_conversion", "renovation"])
        self.assertEqual([e["apartment_id"] for e in selected], ["B", "reserve", "vacant"])
        self.assertAlmostEqual(selected[0]["incremental_npv"], 24000.)
        self.assertAlmostEqual(city.landlords["L"].cash, 3000.)
        self.assertEqual(city.leases["A"].next_review_month, city.month + 12)
        self.assertEqual(city.apartments["reserve"].renovation_target, 4)
        self.assertEqual(len(city.tenants["tenant_B"].buyout_income_streams), 1)
        self.assertEqual(city.tenants["tenant_A"].buyout_income_streams, [])
        self.assertEqual(len([e for e in sim.events if e["event"] == "buyout_completed"]), 1)
        city.assert_invariants()

    def test_bundle_reserves_invoice_in_bid_and_pays_each_cost_once(self):
        sim, unit = market_at_expiry(50000., ("A",))
        city = sim.city
        unit.last_renovation_month = -200
        repair = Project(1, 15000., 1, 120, None)
        uses = [BuyoutUse(2000.), BuyoutUse(50000., repair, 1500.)]
        sim.value = lambda t, uid, rent, *, transfer=0., **kw: 0. if uid == "A" else transfer - 1000.
        with patch.object(sim, "_renovation_menu", return_value=((), None, None)), \
                patch("rental_abm.simulation.buyout_uses", return_value=(uses, 2000., 0.)):
            sim._clear_capital_and_housing(set(), notice_mode=True)
        deal, = [e for e in sim.events if e["event"] == "buyout_completed"]
        self.assertAlmostEqual(deal["bid"], 34500.)
        self.assertAlmostEqual(deal["payment"], 17750.)
        self.assertEqual(unit.renovation_end_month, city.month + 1)
        self.assertEqual(unit.pre_renovation_ask, 1500.)
        self.assertAlmostEqual(city.landlords["L"].cash, 16750.)
        self.assertEqual(len(city.tenants["tenant_A"].buyout_income_streams), 1)
        self.assertEqual(len([e for e in sim.events if e["event"] == "renovation_started"]), 1)
        self.assertEqual([e["project"] for e in sim.events if e["event"] == "capital_project_funded"], ["buyout_and_renovate"])
        city.assert_invariants()

    def test_two_negotiated_buyouts_can_both_close_and_follow_npv_order(self):
        sim, _ = market_at_expiry(100000., ("A", "B"))
        values = {"A": 45000., "B": 60000.}
        sim.value = lambda t, uid, rent, *, transfer=0., **kw: 0. if uid == t.apartment_id else transfer - 1500.
        with patch.object(sim, "_renovation_menu", return_value=((), None, None)), \
                patch("rental_abm.simulation.buyout_uses", side_effect=lambda app, u, r: ([BuyoutUse(values[u.id])], values[u.id], 0.)):
            sim._clear_capital_and_housing(set(), notice_mode=True)
        events = [e for e in sim.events if e["event"] == "buyout_completed"]
        self.assertEqual([e["source_id"] for e in events], ["B", "A"])
        self.assertAlmostEqual(sim.city.landlords["L"].cash, 100000. - sum(e["payment"] + e["turnover_cost"] for e in events))
        sim.city.assert_invariants()

    def test_ordinary_applicant_keeps_priority_for_only_destination(self):
        sim, unit = market_at_expiry(100000., ("A", "B"))
        city = sim.city
        city.apartments["vacant"] = replace(unit, id="vacant")
        city.landlords["L"].apartment_ids.append("vacant")
        # B would move voluntarily. A would take the same home only with a buyout.
        def utility(t, uid, rent, *, transfer=0., **kw):
            if uid == t.apartment_id:
                return 0.
            if uid == "vacant":
                return 10. if t.id == "tenant_B" else transfer - 500.
            return -1e7
        def proposals(app, u, rent):
            return ([BuyoutUse(10000.)], 10000., 0.) if u.id == "A" else ([], 0., 0.)
        with patch.object(sim, "_renovation_menu", return_value=((), None, None)), \
                patch("rental_abm.simulation.buyout_uses", side_effect=proposals), patch.object(sim, "value", side_effect=utility), \
                patch.object(sim, "order_rng") as lottery:
            lottery.permutation.return_value = ["tenant_B", "tenant_A"]
            sim._clear_capital_and_housing(set(), notice_mode=True)
            lottery.permutation.assert_called_once()
        self.assertEqual(city.leases["vacant"].tenant_id, "tenant_B")
        self.assertEqual(city.leases["A"].tenant_id, "tenant_A")
        self.assertEqual(city.landlords["L"].cash, 100000.)
        city.assert_invariants()

    def test_failed_bundle_preserves_lease_cash_and_payment_stream(self):
        sim, unit = market_at_expiry(15000., ("A",))
        city = sim.city
        deal = PendingBuyout("tenant_A", "A", None, 1000., 1000., 500., 1500., city.month, 500., 1500.)
        repair = Project(1, 15000., 1, 120, None)
        for cash, last_work in ((15000., -200), (17000., city.month)):
            city.landlords["L"].cash = cash
            unit.last_renovation_month = last_work
            before = asdict(city)
            with self.assertRaises(TransactionError):
                sim.transactions.complete_expiry_buyout(deal, project=repair, cooldown=120, fixed_project=True)
            self.assertEqual(asdict(city), before)
            self.assertEqual(sim.events, [])

    def test_actual_appraisal_uses_same_horizon_on_each_side_of_the_repair_increment(self):
        sim, unit = market_at_expiry(250000., ("A",))
        unit.last_renovation_month = -200
        sim.appraisal.begin_month()
        horizons = set()
        for price_rule in ("listing_price_buckets", "condition_buckets"):
            with self.subTest(rule=price_rule):
                sim.config = replace(sim.config, pricing=replace(sim.config.pricing, quote_reference_rule=price_rule))
                sim.appraisal = type(sim.appraisal)(sim.config, sim.city, sim.policy)
                uses, release, stay = buyout_uses(sim.appraisal, unit, 1200.)
                values = DiscountedInvestment(sim.appraisal, unit, 0)
                self.assertAlmostEqual(uses[0].gain, release - stay)
                # Check every returned grade against independently composed cash flows.
                for use in uses[1:]:
                    horizons.add(use.project.horizon)
                    improved = values.renovated(use.project)
                    same_grade = values.current.after_departure(values.current.floor, use.project.horizon)
                    expected = release - stay + improved.operating + improved.outside_use - same_grade.net - values.exit_use(same_grade)
                    self.assertAlmostEqual(use.gain, expected)
        self.assertEqual(horizons, {120, 240})

    def test_same_posting_and_funding_calendar_when_buyouts_are_disabled(self):
        sim, unit = market_at_expiry(25000., ("A",))
        sim.config = replace(sim.config, economy=replace(sim.config.economy, buyouts_enabled=False))
        sim.city.apartments["vacant"] = replace(unit, id="vacant", last_renovation_month=-200)
        sim.city.landlords["L"].apartment_ids.append("vacant")
        sim.value = lambda t, uid, rent, **kw: float(uid == t.apartment_id)
        with patch.object(sim, "_renovation_menu", return_value=([(project(1, 15000., 1000.), "vacant")], None, None)):
            sim._clear_capital_and_housing(set(), notice_mode=True)
        events = [e["event"] for e in sim.events]
        self.assertLess(events.index("listing_priced"), events.index("capital_project_funded"))
        # Search cannot use the home under construction. The ask was public
        # and remains observable, with the match outcome censored.
        settle_listing_round(sim.city)
        posted = sim.city.posted_rents[sim.city.month]["vacant"]
        self.assertIsNone(posted.matched)
        self.assertEqual(listing_reference(sim.city, 12, 0.)[0], posted.rent)
        self.assertNotIn(sim.city.apartments["vacant"], sim.city.available())
        self.assertNotIn("buyout_offered", events)
        self.assertEqual(sim.city.landlords["L"].cash, 10000.)
        self.assertEqual(sim.city.leases["A"].next_review_month, sim.city.month + 12)
        sim.city.assert_invariants()

    def test_conditional_listing_sample_is_stable_and_can_recover_a_released_unit(self):
        sim, unit = market_at_expiry(10000., ("A",))
        units = [replace(unit, id=str(i)) for i in range(10)]
        market = ConditionalSearch(stock=tuple(u.id for u in units))
        rng = np.random.default_rng(3)
        seen = market.sample("T", units, 5, rng)
        again = market.sample("T", units, 5, rng)
        self.assertEqual(again, seen)
        reduced = market.sample("T", [u for u in units if u != seen[0]], 5, rng)
        self.assertTrue(set(u.id for u in seen[1:]) <= set(u.id for u in reduced))
        self.assertEqual(market.sample("T", units, 5, rng), seen)
