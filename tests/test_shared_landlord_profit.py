"""Focused pricing, cash-flow, and transaction checks with no simulated time steps."""
from dataclasses import asdict, replace
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from common import ROOT
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config, load_saved_config
from rental_abm.decisions import make_rules
from rental_abm.decisions.interfaces import DecisionContext
from rental_abm.decisions.valuation import funded_profit_bid
from rental_abm.entities import Apartment, City, Landlord, Lease, Neighborhood, PendingMove, RentalRecord, Tenant
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_market import Evidence, MarketMonth, Observation, price_bucket_means
from rental_abm.landlord_profit import Costs, RentForecast, annuity
from rental_abm.profit_coefficients import ProfitModel
from rental_abm.tenancy_cash import SignedTenancy
from rental_abm.vacancy_beliefs import VacancyDemand
from rental_abm.policies import make_policy
from rental_abm.renovations import renovation_options
from rental_abm.simulation import Simulation
from rental_abm.transactions import Transactions, TransactionError


def fixture(policy="free_market", month=25, *, historical=False, previous_listing_rule=False, occupied_cap=False, live_comparables=False, tax_rate=None):
    cfg = load_config(DEFAULT_CONFIG_PATH)
    # These fixed decisions exercise the price-rank reference and its alternatives;
    # condition-based pricing has a separate fixture with an observed opening basis.
    cfg = replace(cfg, pricing=replace(cfg.pricing, quote_reference_rule="listing_price_buckets",
                                       opening_decision_rule="reference", successor_vacancy_rule="constant_quote"))
    if tax_rate is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, tax_rate=tax_rate))
    if live_comparables:
        cfg = replace(cfg, pricing=replace(cfg.pricing, quote_reference_rule="vacant_listings"))
    if historical or previous_listing_rule or occupied_cap:
        cfg = replace(cfg, pricing=replace(cfg.pricing, quote_reference_rule="occupied_contracts"))
    if historical or previous_listing_rule:
        cfg = replace(cfg, pricing=replace(cfg.pricing, withdrawal_rule="vacancy_duration", vacancy_deadline_months=24,
                                           vacancy_markdown_rule="expected_wait", vacancy_discount_rate=.02))
    if historical:
        cfg = replace(cfg, economy=replace(cfg.economy, withdrawn_monthly_cost=0.),
                      pricing=replace(cfg.pricing, cash_flow_rule="legacy", renewal_pricing_rule="acceptance_model", risk_discount=0., opening_listing_error_rate=0.,
                                           vacancy_belief_rule="fitted", rental_horizon_rule="term_plus_vacancy",
                                           opening_horizon_months=12))
    cfg = replace(cfg,run=replace(cfg.run,scenario=policy))
    u = Apartment("A","L","N",5.,400.,True,1200.,month,available_from=0)
    owner = Landlord("L",100000.,["A"],information_score=1.)
    city = City({},{"L":owner},{"A":u},{"N":Neighborhood("N",100.,{})},month=month)
    for q in range(3,10):
        aid = str(q)
        city.rental_history.append(RentalRecord(month-1,"T"+aid,aid,"N",500.*q,q,False))
    sim = Simulation.__new__(Simulation)
    sim.city,sim.config,sim.policy = city,cfg,make_policy(policy,0.)
    sim.appraisal = LandlordAppraisal(cfg,city,sim.policy)
    sim.rules = make_rules(cfg)
    sim.events,sim.store = [],None
    sim.transactions = Transactions(city,sim.policy,sim.emit,0.,240,withdrawal_rule=cfg.pricing.withdrawal_rule,
                                    vacancy_deadline_months=cfg.pricing.vacancy_deadline_months,
                                    withdrawal_cooldown_months=cfg.pricing.withdrawal_cooldown_months, seed=cfg.run.seed)
    return sim,u


def add_contract(sim, aid, area, quality, rent):
    sim.city.apartments[aid]=Apartment(aid,"L",area,quality,100.,False,rent,0)
    sim.city.leases[aid]=Lease("resident_"+aid,aid,rent,0,100)


class SharedLandlordTests(unittest.TestCase):
    def test_month_zero_public_postings_use_only_original_stock_and_fixed_upkeep(self):
        for shared_appraisal in (True, False):
            with self.subTest(shared_appraisal=shared_appraisal):
                sim, low = fixture(month=0)
                if not shared_appraisal:
                    sim.appraisal = None
                low.quality, low.operating_cost = 3., 495.
                middle = replace(low, id="mid", quality=4.5, operating_cost=450., maintenance_rent_surcharge=50.)
                high = replace(low, id="high", quality=7., operating_cost=425.)
                reserve = replace(low, id="reserve", quality=1., operating_cost=1000., reserve_stock=True, available_from=1)
                sim.city.apartments.update({u.id: u for u in (middle, high, reserve)})
                sim._price_vacancies({"N": 100.})
                targets = {e["apartment_id"]: e["opening_quote_before_error"] for e in sim.events if e["event"] == "listing_priced"}
                self.assertEqual(set(targets), {low.id, middle.id, high.id})
                self.assertAlmostEqual(sum(targets.values())/3, 880.)
                self.assertAlmostEqual(targets[high.id] - targets[low.id], 200.)
                self.assertAlmostEqual(targets[middle.id] - targets[low.id], 75.)
                for unit in (low, middle, high):
                    target = targets[unit.id]
                    self.assertLessEqual(abs(unit.asking_rent - target), .05 * target)
                    self.assertEqual(sim.city.posted_rents[0][unit.id].rent, unit.asking_rent)

    def test_opening_draw_is_per_spell_including_month_zero_and_respects_price_limits(self):
        sim, unit = fixture(month=0)
        peer = replace(unit, id="another")
        sim.city.apartments[peer.id] = peer
        sim._price_with_appraisal([unit, peer])
        target = 2 * unit.operating_cost
        opening = unit.asking_rent
        self.assertTrue(.95 * target < opening < 1.05 * target)
        self.assertNotEqual(opening, peer.asking_rent)
        self.assertEqual(sim.city.posted_rents[0][unit.id].rent, opening)
        repeated, same = fixture(month=0)
        other = replace(same, id=peer.id)
        repeated.city.apartments[other.id] = other
        repeated._price_with_appraisal([other, same])
        self.assertEqual((opening, peer.asking_rent), (same.asking_rent, other.asking_rent))

        # One uniform percentile within the feasible interval, even at a floor or cap.
        position = (opening - .95 * target) / (.10 * target)
        for low, high in ((target, 1.05 * target), (.95 * target, target), (target, target)):
            price = sim._posted_opening_rent(unit, target, low, high, {})
            self.assertAlmostEqual(price, low + position * (high - low))
        sim.city.month = 8
        self.assertEqual(sim._posted_opening_rent(unit, target, 0., math.inf, {}), opening)
        unit.listing_start_month = None  # A genuine relisting starts a new spell.
        self.assertNotEqual(sim._posted_opening_rent(unit, target, 0., math.inf, {}), opening)

    def test_standard_markdowns_use_the_randomized_public_price(self):
        sim, unit = fixture(month=25)
        sim._price_with_appraisal([unit])
        opening = unit.asking_rent
        self.assertNotEqual(opening, sim.events[-1]["opening_quote_before_error"])
        for month, factor in ((25, 1.), (26, 1.), (31, .90)):
            sim.city.month = month
            sim._price_with_appraisal([unit])
            self.assertAlmostEqual(unit.asking_rent, opening * factor)
            self.assertNotIn("opening_quote_before_error", sim.events[-1])

    def test_opening_error_configuration_and_archive_compatibility(self):
        cfg = load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(cfg.pricing.opening_listing_error_rate, .05)
        for invalid in (-.01, 1.01, math.inf, math.nan, True, "0.05"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "opening_listing_error_rate"):
                replace(cfg, pricing=replace(cfg.pricing, opening_listing_error_rate=invalid)).validate()
        with tempfile.TemporaryDirectory() as folder:
            settings = cfg.as_dict()
            path = Path(folder) / "config_resolved.json"
            for rate in (.05, .02, 0., None):
                if rate is None:
                    del settings["pricing"]["opening_listing_error_rate"]
                else:
                    settings["pricing"]["opening_listing_error_rate"] = rate
                path.write_text(json.dumps(settings))
                self.assertEqual(load_saved_config(folder).pricing.opening_listing_error_rate, rate or 0.)

    def test_investment_uses_the_only_ask_or_the_short_window_winner(self):
        for candidates in ((1400.,), (1200., 1400., 1900.)):
            sim, unit = fixture()
            forecast = sim.appraisal.forecast(unit)
            forecast.opening_candidates = candidates
            grid = forecast.grid(forecast.floor, forecast.quote_ceiling)
            chosen = forecast.evaluate(grid,36,pricing_window=True)
            expected = forecast.evaluate(chosen.rent,120)
            with patch.object(forecast,"evaluate",wraps=forecast.evaluate) as evaluate:
                self.assertEqual(forecast.opening(forecast.floor,120),expected)
                horizons = [call.args[1] for call in evaluate.call_args_list]
                self.assertEqual(horizons,[120] if len(candidates)==1 else [36,120])

    def test_shared_assessment_respects_subject_and_unit_specific_fallback(self):
        contracts = {"N": [Observation("a",4.,1000.), Observation("b",6.,2000.)]}
        market = MarketMonth(1,42,{},{},{},contracts=contracts)
        def assessment(unit, quality, share=.15, fallback=20., score=1.):
            return market.assessment("owner","N",score,unit,quality,share,fallback)
        self.assertEqual(assessment("reserve1",5.),225.)
        self.assertEqual(assessment("reserve2",5.,share=.2),300.)
        self.assertEqual(assessment("a",5.),300.)
        self.assertEqual(assessment("b",5.),150.)
        self.assertEqual(assessment("reserve1",1.,fallback=77.),77.)
        self.assertEqual(assessment("reserve2",1.,fallback=88.),88.)
        self.assertEqual(assessment("reserve2",5.,score=0.),20.)
        self.assertEqual(assessment("reserve2",1.,share=0.),0.)

    def test_fractional_bucket_boundaries_and_sparse_ties(self):
        rows = [Observation(str(i), 5., x) for i, x in enumerate([1000., 1300., 2500.])]
        np.testing.assert_allclose(price_bucket_means(rows, 2), [1100., 2100.])
        np.testing.assert_array_equal(price_bucket_means(rows[1:2], 10), [1300.]*10)

    def test_completed_listing_spells_are_sampled_once_at_their_lowest_in_window_ask(self):
        sim, unit = fixture(month=25)
        city, app = sim.city, sim.appraisal
        peer = replace(unit, id="repeat", listing_start_month=11)
        # Month 12 is outside the window. Two postings during month 13 have one observable minimum.
        for month, ask in ((12, 100.), (13, 900.), (13, 1100.), (14, 1000.)):
            city.month = month
            city.post_listing(peer, ask)
        peer.listing_start_month = 19
        for month, ask in ((19, 1600.), (20, 1500.)):
            city.month = month
            city.post_listing(peer, ask)
        city.post_listing(unit, 9000.)  # Exclude the subject's previous advertisements.
        city.post_listing(replace(peer, id="elsewhere", neighborhood_id="X"), 10000.)
        city.month = 25
        city.post_listing(replace(peer, id="future"), 1.)
        # These two completed spells are still evidence even though the peer is no longer available.
        add_contract(sim, peer.id, "N", 5., 1100.)
        f = app.forecast(unit, 10.)
        self.assertEqual(f.cap_reference, (1500., 2, "listing_price_bucket"))
        self.assertEqual(app.forecast(unit, 1.).evidence.quote_anchor, 900.)
        for score, expected in ((.5, 2), (0., 0)):
            city.landlords["L"].information_score = score
            app.begin_month()
            # The draw is over distinct spells before excluding the subject.
            rows = app.market.sample("history", "L", "N", score)
            self.assertEqual(len(rows), expected)
            ref = app.forecast(unit).evidence.listing_reference
            if score:
                self.assertIn(ref.count, (1, 2))
            else:
                self.assertIsNone(ref)

    def test_quality_selects_an_ordered_price_bucket_and_its_mean_sets_the_opening_target(self):
        sim, unit = fixture(month=25)
        unit.operating_cost = 100.  # Exercise the price ladder above the floor at every quality.
        city, app = sim.city, sim.appraisal
        city.month = 23
        for i in range(20):
            peer = replace(unit, id=f"peer{i}", listing_start_month=15)
            city.post_listing(peer, 1000.+100*i)
        city.month = 25
        for quality, price in ((1., 1050.), (5., 1850.), (5.5, 1950.), (10., 2850.)):
            f = app.forecast(unit, quality)
            self.assertAlmostEqual(f.opening(f.floor).rent, price)
            self.assertAlmostEqual(f.vacancy_demand.anchor, price)
            self.assertAlmostEqual(f.quote_ceiling, 1.20*price)
            self.assertEqual(f.comparable_audit()["listing_price_bucket"], quality)
        # Current listing age tilts the whole local ladder equally at every quality.
        city.month = 24
        city.post_listing(peer, 2900.)
        city.apartments[peer.id] = peer
        city.month = 25
        app.begin_month()
        f = app.forecast(unit)
        self.assertAlmostEqual(f.opening(f.floor).rent, .95*f.cap_reference[0])
        self.assertEqual(f.comparable_audit()["listing_mean_age"], 10.)
        sim._price_vacancies({})
        row = next(e for e in sim.events if e["event"] == "listing_priced" and e["apartment_id"] == unit.id)
        self.assertEqual(row["listing_price_bucket"], 5.)
        self.assertEqual(row["opening_quote_rule"], "listing_price_buckets")
        self.assertFalse(row["optimized_opening"])
        target = f.opening(f.floor).rent
        self.assertEqual(row["opening_quote_before_error"], target)
        self.assertTrue(.95 * target < row["asking_rent"] < 1.05 * target)
        self.assertEqual(row["opening_quote"], unit.asking_rent)
        posted = app.opening(unit, rent=unit.asking_rent)
        self.assertEqual(row["opening_expected_wait"], posted.wait)
        self.assertEqual(row["opening_net_income_pv"], posted.net)

    def test_forecast_and_posted_milestones_agree_after_skipped_months_and_at_floor(self):
        sim, unit = fixture(month=20)
        unit.listing_start_month = 10
        unit.last_listing_month = 15  # The previous price is from immediately before the first cut.
        unit.asking_rent = 1000.
        f = sim.appraisal.forecast(unit)
        rents = np.array([1000.])
        path, _, _ = f.path(rents, 20, 5, None)
        np.testing.assert_allclose(path.prices[:, 0], [1000.]+[900.]*6+[855.]*13)
        sim.city.month = 22
        price, age, hold = sim.appraisal.continuing_quote(unit)
        self.assertEqual((price, age), (855., 12))
        sim.city.post_listing(unit, price)
        self.assertEqual(sim.appraisal.continuing_quote(unit)[0], 855.)  # No double cut in this month.
        f = sim.appraisal.forecast(unit)
        f.floor = 880.
        path, _, _ = f.path(rents, 20, 5, hold)
        np.testing.assert_allclose(path.prices[:, 0], [1000.]+[900.]*6+[880.]*13)

    def test_vacant_quote_reference_uses_visible_live_peers_then_widens_the_band(self):
        sim, unit = fixture(live_comparables=True)
        city, app = sim.city, sim.appraisal
        add_contract(sim, "occupied", "N", 5., 9000.)
        city.post_listing(unit, 8000.)  # The subject cannot set its own cap.
        near = replace(unit, id="near", quality=6., asking_rent=1000., listing_start_month=city.month-3)
        far = replace(near, id="far", quality=7., asking_rent=1800.)
        other_area = replace(near, id="elsewhere", neighborhood_id="X", asking_rent=9000.)
        for peer in (near, far, other_area):
            city.apartments[peer.id] = peer
        first = app.forecast(unit)
        self.assertEqual(first.cap_reference, (1000., 1, "quality_matches"))
        self.assertEqual(first.quote_ceiling, 1200.)
        self.assertEqual(first.evidence.quote_anchor, first.vacancy_demand.anchor)
        city.pending_moves.append(PendingMove("resident", "occupied", near.id, 1000., city.month+1))
        app.refresh_occupied(after_projects=True)
        self.assertEqual(app.forecast(unit).cap_reference, (1800., 1, "expanded_quality_band"))
        far.quality = 8.
        app.refresh_occupied(after_projects=True)
        self.assertEqual(app.forecast(unit).cap_reference, (1260., 1, "quality_adjusted"))
        far.withdrawn = True
        app.refresh_occupied(after_projects=True)
        empty = app.forecast(unit)
        self.assertEqual(empty.cap_reference, (None, 0, "no_visible_listings"))
        self.assertTrue(math.isinf(empty.quote_ceiling))
        self.assertGreater(empty.evidence.quote_anchor, 0.)
        far.withdrawn = False
        city.landlords[unit.owner_id].information_score = 0.
        app.begin_month()
        self.assertIsNone(app.forecast(unit).evidence.listing_reference)

    def test_age_changes_price_anchor_and_optimized_quote_but_not_the_raw_cap(self):
        quotes = []
        for age, anchor in ((0, 1030.), (3, 1000.), (20, 950.)):
            sim, unit = fixture(live_comparables=True)
            peer = replace(unit, id="peer", asking_rent=1000., last_listing_month=sim.city.month-1,
                           listing_start_month=sim.city.month-age)
            sim.city.apartments[peer.id] = peer
            f = sim.appraisal.forecast(unit)
            self.assertEqual(f.quote_ceiling, 1200.)
            self.assertEqual(f.evidence.quote_anchor, anchor)
            self.assertEqual(f.vacancy_demand.anchor, anchor)
            quotes.append(f.opening(f.floor).rent)
        self.assertGreater(quotes[0], quotes[1])
        self.assertGreater(quotes[1], quotes[2])

    def test_risk_discount_limits_an_increase_to_the_executable_relisting_ask(self):
        sim, unit = fixture()
        f = sim.appraisal.forecast(unit)
        # A high parity value isolates the separate bound from the feasible replacement ask.
        alternative = replace(f.opening(f.floor), rent=1000., receipts=1e6)
        with patch.object(f, "after_departure", return_value=alternative):
            self.assertEqual(f.renewal(700., math.inf, f.floor, 36).rent, 980.)
            f.pricing = replace(f.pricing, risk_discount=.05)
            self.assertEqual(f.renewal(700., math.inf, f.floor, 36).rent, 950.)
            self.assertEqual(f.renewal(1100., math.inf, f.floor, 36).rent, 1100.)
            self.assertEqual(f.renewal(700., 750., f.floor, 36).rent, 750.)
            f.quote_ceiling = f.floor - 1
            self.assertEqual(f.renewal(700., math.inf, f.floor, 36).rent, 700.)

    def test_project_refresh_rechecks_rent_quality_and_displacement(self):
        sim, unit = fixture(occupied_cap=True)
        add_contract(sim, "peer", "N", unit.quality, 1800.)
        app = sim.appraisal
        first = app.forecast(unit)
        app.refresh_occupied(after_projects=True)
        self.assertIs(app.forecast(unit), first)
        sim.city.leases["peer"].rent = 900.
        app.refresh_occupied(after_projects=True)
        self.assertEqual(app.forecast(unit).quote_ceiling, 1080.)
        sim.city.apartments["peer"].quality += 3
        app.refresh_occupied(after_projects=True)
        self.assertEqual(app.forecast(unit).cap_reference[2], "quality_adjusted")
        del sim.city.leases["peer"]
        app.refresh_occupied(after_projects=True)
        self.assertIsNone(app.forecast(unit).cap_reference[0])

    def test_price_grid_review_reuses_only_the_same_vacancy_forecast(self):
        sim, unit = fixture()
        forecast = sim.appraisal.forecast(unit)
        review = sim.config.pricing.vacancy_deadline_months
        rents = np.array([500., 2000., 8000.])
        # Include a grid with different withdrawal decisions, then ask about
        # the same candidates over longer renovation horizons.
        forecast.vacancy_demand = VacancyDemand(1000., 0., (1., 8., 0.))
        original = forecast.additional_unpaid_wait
        with patch.object(forecast, "additional_unpaid_wait", wraps=original) as wait:
            deadlines = forecast.reviewed_deadlines(rents, 36, 0, 6)
            self.assertEqual(set(deadlines), {review, 36})
            for rent, end in zip(rents, deadlines):
                self.assertEqual(forecast.reviewed_deadlines(np.array([rent]), 240, 0, 6),
                                 review if end == review else 240)
            self.assertEqual(wait.call_count, 1)
            forecast.vacancy_demand = VacancyDemand(1000., 0., (20., 0., 0.))
            self.assertEqual(forecast.reviewed_deadlines(rents[-1:], 240, 0, 6), 240)
            self.assertEqual(wait.call_count, 2)

    def test_listing_calendar_and_remaining_wait_review_for_all_policies(self):
        for policy in ("free_market","buyout_reset","buyout_reset_half","stabilized","stabilized_full"):
            for reserve in (False,True):
                with self.subTest(policy=policy,reserve=reserve):
                    sim,u=fixture(policy,month=1)
                    if reserve:
                        u.reserve_stock=True
                        u.reserve_first_lease_month=u.reserve_first_entry_month=0
                    u.last_rent=1500.
                    # Force a very high profit hurdle and a short expected wait.
                    u.reservation_profit_share=100.
                    u.listing_start_month=0
                    sim.city.post_listing(u,1000.)
                    owner=sim.city.landlords[u.owner_id]
                    owner.vacancy_belief_weights=(0.,0.,0.)  # One more unpaid month on average.
                    for month in range(1,14):
                        sim.city.month=month
                        sim._withdraw_long_vacancies()
                        sim._price_vacancies({})
                        self.assertTrue(u.on_market)
                        self.assertAlmostEqual(u.asking_rent,1000. if month <= 6 else (900. if month <= 12 else 855.))
                        self.assertEqual(sim.events[-1]["first_markdown_month"],7)
                    reviews=[e for e in sim.events if e["event"]=="vacancy_reviewed"]
                    self.assertEqual(len(reviews),1)
                    self.assertEqual(reviews[0]["vacant_months"],12)
                    self.assertAlmostEqual(reviews[0]["expected_additional_unpaid_months"],1.)
                    # A later review uses updated demand. Ten percent per month gives 9 unpaid months.
                    owner.vacancy_belief_weights=(-math.log(9),0.,0.)
                    sim.city.month=14
                    sim._price_vacancies({})
                    self.assertTrue(u.withdrawn)
                    self.assertAlmostEqual(sim.events[-2]["expected_additional_unpaid_months"],9.)
                    self.assertEqual(sim.events[-1]["withdrawal_rule"],"vacancy_wait_review")
                    self.assertFalse(u.upkeep_due)

    def test_wait_threshold_reservations_and_admission_with_no_executable_offer(self):
        sim,u=fixture(month=12)
        f=sim.appraisal.forecast(u)
        f.vacancy_demand=VacancyDemand(1000.,0.,(-math.log(6.),0.,0.))
        self.assertAlmostEqual(f.additional_unpaid_wait(1000.,12,1)[0],6.)
        self.assertEqual(f.reviewed_deadlines(np.array([1000.]),36,0,6),36)
        f.vacancy_demand=replace(f.vacancy_demand,reserved_share=.5)
        self.assertAlmostEqual(f.additional_unpaid_wait(1000.,12,1)[0],6.5)
        self.assertEqual(f.reviewed_deadlines(np.array([1000.]),36,0,6),12)
        u.listing_start_month=1
        with self.assertRaisesRegex(TransactionError,"complete uninterrupted"):
            sim.transactions.withdraw_apartment(u.id,1000.,"early",expected_wait=9.)
        sim.city.month=13
        with self.assertRaisesRegex(TransactionError,"above the limit"):
            sim.transactions.withdraw_apartment(u.id,1000.,"at the boundary",expected_wait=6.)
        sim.city.pending_moves.append(PendingMove("resident","B",u.id,1000.,14))
        with self.assertRaisesRegex(TransactionError,"reserved"):
            sim.transactions.withdraw_apartment(u.id,1000.,"reserved",expected_wait=9.)
        sim.city.pending_moves.clear()
        u.operating_cost=5000.
        peer = replace(u, id="B", operating_cost=100., listing_start_month=13)
        sim.city.apartments[peer.id] = peer
        sim.city.month = 12
        peer.listing_start_month = 12
        sim.city.post_listing(peer, 500.)
        sim.city.month = 13
        sim._price_vacancies({})
        self.assertTrue(u.withdrawn)
        review = next(e for e in sim.events if e["event"] == "vacancy_reviewed" and e["apartment_id"] == u.id)
        self.assertTrue(review["unbounded_wait"])

    def test_quote_and_investment_cash_stop_only_on_a_failed_wait_review(self):
        sim,u=fixture()
        f=sim.appraisal.forecast(u)
        f.vacancy_demand=VacancyDemand(1000.,0.,(0.,8.,0.))
        rents=np.array([1000.,4000.])
        path,ends,_=f.path(rents,36,0,None)
        np.testing.assert_array_equal(ends,[36,12])
        self.assertEqual(path.mass[12:,1].sum(),0.)
        np.testing.assert_allclose(path.prices[:8,1],[4000.]*6+[3600.,3600.])
        # Batched candidates and single-price ledgers must stop receipts and
        # vacancy upkeep at exactly the same decision, even in a long project.
        for horizon,pricing in ((36,True),(120,False)):
            together=f.cash(rents,horizon,pricing_window=pricing)
            for i,r in enumerate(rents):
                alone=f.cash(np.array([r]),horizon,pricing_window=pricing)
                np.testing.assert_allclose([x[i] for x in together],[x[0] for x in alone])
        f.quote_ceiling=f.floor-1
        unavailable=f.opening(f.floor,rent=0.)
        self.assertEqual(unavailable.receipts,0.)
        self.assertAlmostEqual(unavailable.active,annuity(12,f.v))

    def test_forecast_credits_future_price_cuts_and_stops_at_the_cost_floor(self):
        sim,u=fixture(month=13)
        f=sim.appraisal.forecast(u)
        f.vacancy_demand=VacancyDemand(1000.,0.,(0.,5.,0.))
        frozen_hazard=f.vacancy_demand.probability(1500.)
        self.assertGreater((1-frozen_hazard)/frozen_hazard,6.)
        # From age five another search failure triggers the first cut. From age twelve all cuts have occurred.
        self.assertLess(f.additional_unpaid_wait(1500.,5,1)[0],6.)
        self.assertAlmostEqual(f.additional_unpaid_wait(1500.,12,1)[0],(1-frozen_hazard)/frozen_hazard)
        f.floor=1500.
        self.assertAlmostEqual(f.additional_unpaid_wait(1500.,5,1)[0],(1-frozen_hazard)/frozen_hazard)

    def test_archived_full_collection_parity_matches_independent_monthly_cash_ledger(self):
        sim,unit=fixture()
        for annual_rate in (0.,.07):
            for reserved in (0.,.4,1.):
                with self.subTest(rate=annual_rate, reserved=reserved):
                    f=sim.appraisal.forecast(unit)
                    f.v=(1+annual_rate)**(-1/12)
                    f.departures.clear()
                    f.pricing=replace(f.pricing,cash_flow_rule="legacy",withdrawal_rule="vacancy_duration",vacancy_deadline_months=5)
                    f.withdrawn_cost=0.
                    f.costs=Costs(100.,10.,40.,4,1.01)
                    f.vacancy_demand=VacancyDemand(2500.,.1,(0.,4.,4.),reserved)
                    costs=[(100.*1.01**t+(10. if t<4 else 40.))*f.v**(t+1) for t in range(36)]
                    candidates=[]
                    for ask in f.grid(f.floor,f.quote_ceiling):
                        hold=f.pricing.vacancy_markdown_after_months
                        survival=1.
                        revenue=0.
                        for age in range(5):
                            price=max(f.floor,ask*(1-f.pricing.vacancy_discount_rate)**max(0,age+1-hold))
                            chance=float(f.vacancy_demand.probability(price))
                            # First possible match is month 2, after one lost expiry month.
                            match_month=age+2
                            paid=sum(f.v**m for m in range(match_month,37))-reserved*f.v**match_month
                            revenue+=survival*chance*price*paid
                            survival*=1-chance
                        # All paths pay until the end of the fifth listing round.
                        net=revenue-sum(costs[:6])-(1-survival)*sum(costs[6:])
                        candidates.append((net,ask))
                    best,ask=max(candidates)
                    with patch.object(f,"probability",side_effect=AssertionError("incumbent acceptance used")), \
                         patch.object(SignedTenancy,"cash",side_effect=AssertionError("archived cohort used")):
                        decision=f.renewal(100.,math.inf,f.floor,36)
                    self.assertAlmostEqual(decision.replacement_profit,best,places=7)
                    self.assertAlmostEqual(decision.replacement_quote,ask)
                    ann=sum(f.v**m for m in range(1,37))
                    self.assertAlmostEqual(decision.parity_rent*ann-sum(costs),best,places=7)
                    self.assertAlmostEqual(decision.rent,(1 - f.pricing.risk_discount)*decision.parity_rent)
                    self.assertAlmostEqual(decision.net,decision.rent*ann-sum(costs),places=7)

    def test_notice_floor_cap_and_fresh_listing_after_decline(self):
        sim,unit=fixture()
        unit.last_rent=600.
        city=sim.city
        peer = replace(unit,id="neighbor",listing_start_month=city.month)
        city.apartments[peer.id] = peer
        city.post_listing(peer,2400.)
        city.tenants["T"]=Tenant("T",8000.,.4,{},unit.id,status="resident")
        city.leases[unit.id]=Lease("T",unit.id,unit.last_rent,1,city.month+1)
        notice=sim._renewal_notices({},set())["T"]
        e=sim.events[-1]
        self.assertNotIn("renewal_probability",e)
        self.assertEqual(e["valuation_months"],36)
        self.assertEqual(e["risk_discount"], .02)
        self.assertAlmostEqual(notice, .98*e["parity_rent"])
        quoted_alternative=e["replacement_quote"]
        city.month+=1
        city.post_listing(peer,1200.)
        self.assertEqual(sim._expiry_offers({},set())["T"],notice)
        sim.transactions.move("T",None,0.)
        self.assertEqual(unit.available_from,city.month+1)
        city.month+=1
        sim._price_vacancies({})
        opening_event = next(e for e in sim.events if e["event"] == "listing_priced" and e["apartment_id"] == unit.id)
        self.assertEqual(opening_event["opening_quote_before_error"], sim.appraisal.opening(unit).rent)
        self.assertNotIn(unit.asking_rent,(notice,quoted_alternative))
        self.assertLessEqual(unit.asking_rent,1.2*1200.)
        f=sim.appraisal.forecast(unit)
        self.assertEqual(f.renewal(3000.,3000.,f.floor,36).rent,3000.)
        self.assertEqual(f.renewal(600.,700.,f.floor,36).rent,700.)
        f.quote_ceiling=f.floor-1
        f.departures.clear()
        no_offer=f.renewal(1200.,math.inf,f.floor,36)
        self.assertIsNone(no_offer.replacement_quote)
        self.assertLessEqual(no_offer.replacement_profit,0.)
        self.assertEqual(no_offer.rent,1200.)

    def test_injected_policy_also_governs_forecast_contracts(self):
        sim, unit = fixture("buyout_reset")
        policy = make_policy("stabilized", .03, review_interval=6)
        forecast = LandlordAppraisal(sim.config, sim.city, policy).forecast(unit)
        self.assertTrue(forecast.perpetual)
        self.assertFalse(forecast.flat_cap)
        self.assertEqual(forecast.term, 6)

    def test_full_stabilization_carries_the_cap_through_turnover_and_project_appraisal(self):
        sim,unit=fixture("stabilized_full")
        self.assertEqual(sim.config.run.initial_stabilized_share,1.)
        self.assertFalse(sim.policy.buyout_allowed(unit))
        self.assertEqual(sim.policy.rent_after_turnover(unit,4000.,sim.city.month),unit.last_rent)
        self.assertTrue(sim.appraisal.forecast(unit,quality=unit.quality+1,delay=2).perpetual)
        unit.reserve_value=400.
        self.assertEqual(sim.policy.rent_after_turnover(unit,4000.,sim.city.month),4000.)
        unit.reserve_first_lease_month=1
        self.assertEqual(sim.policy.rent_after_turnover(unit,4000.,sim.city.month),unit.last_rent)

    def test_batched_cash_matches_each_fractional_ledger(self):
        rents=np.array([1100.,1250.,1400.,1800.,1900.])
        horizons=np.array([1.,3.75,12.,16.25,30.5])
        offset=3
        for policy in ("free_market","stabilized","buyout_reset"):
            sim,unit=fixture(policy)
            f=sim.appraisal.forecast(unit)
            for age in (0,21,24):
                path,_,_=f.path(rents,31,age,None)
                for discount,growth,review in ((1.,1.,0),(.995,1.003,14),(.995,1.,60)):
                    costs=Costs(420.,35.,90.,review,growth)
                    tenancy=f.signed[False]
                    actual=tenancy.cash_by_horizon(path.mass,path.prices,horizons,discount,costs,offset)
                    for column,horizon in enumerate(horizons):
                        def ledger(months):
                            mass=path.mass[:months,column:column+1]
                            prices=path.prices[:months,column:column+1]
                            return np.array(tenancy.cash(mass,prices,months,discount,costs,offset))[:,0]
                        lo=math.floor(horizon)
                        expected=ledger(lo)+(horizon-lo)*(ledger(lo+1)-ledger(lo))
                        np.testing.assert_allclose(np.array(actual)[:,column],expected,rtol=2e-13,atol=1e-10)

    def test_quote_cap_uses_current_contracts_in_the_neighborhood_and_quality_band(self):
        sim,u=fixture(occupied_cap=True)
        sim.city.landlords["L"].information_score=0.
        add_contract(sim,"B","N",4.,1000.)
        add_contract(sim,"C","N",6.,2000.)
        add_contract(sim,"D","N",6.01,5000.)
        add_contract(sim,"E","X",5.,5000.)
        f=sim.appraisal.forecast(u)
        self.assertEqual(f.cap_reference,(1500.,2,"quality_matches"))
        self.assertEqual(f.quote_ceiling,1800.)
        self.assertEqual(f.evidence.signed_count,0)
        self.assertLessEqual(sim.appraisal.opening(u).rent,1800.)
        u.last_listing_month=sim.city.month-1
        u.asking_rent=9999.
        sim._price_vacancies({})
        self.assertEqual(u.asking_rent,1800.)
        sim.city.leases["C"].rent=600.
        sim.appraisal.refresh_occupied()
        self.assertEqual(sim.appraisal.forecast(u).quote_ceiling,960.)
        fallback=sim.appraisal.forecast(u,2.)
        self.assertEqual(fallback.cap_reference[1:],(3,"quality_adjusted"))
        self.assertAlmostEqual(fallback.quote_ceiling,1.2*2200.*(1.+.1*(2.-(4.+6.+6.01)/3)))

    def test_grandfathered_renewal_and_no_offer_for_infeasible_vacancies(self):
        sim,u=fixture(month=1,occupied_cap=True)
        add_contract(sim,"B","N",5.,500.)
        sim.city.leases[u.id]=Lease("inc","A",2000.,0,1)
        self.assertEqual(sim.appraisal.forecast(u).quote_ceiling,1500.)
        self.assertEqual(sim.appraisal.renewal(u).rent,2000.)
        del sim.city.leases[u.id]
        u.operating_cost=1000.
        sim.appraisal.refresh_occupied()
        sim._price_vacancies({})
        self.assertEqual(sim.events[-1]["event"],"listing_withheld")
        self.assertNotIn(u,sim.city.available())
        self.assertNotIn("A",sim.city.posted_rents.get(1,{}))
        self.assertEqual(u.listing_start_month,1)
        f=sim.appraisal.forecast(u)
        self.assertEqual(sim.appraisal.opening(u).receipts,0.)
        self.assertGreater(f.opening(f.floor,120).expenses,0.)
        sim.city.month=5
        sim.city.leases["B"].rent=2000.
        sim._price_vacancies({})
        self.assertIn(u,sim.city.available())
        self.assertGreaterEqual(u.asking_rent,1200.)
        self.assertEqual(u.listing_start_month,1)
        sim.city.month=24
        sim.city.leases["B"].rent=500.
        sim._price_vacancies({})
        sim.city.month=25
        sim._withdraw_long_vacancies()
        self.assertTrue(u.withdrawn)

    def test_loss_can_withdraw_original_and_admitted_stabilized_stock_on_first_vacant_month(self):
        for policy in ("buyout_reset", "stabilized", "stabilized_full", "vacancy_reset"):
            for reserve in (False, True):
                with self.subTest(policy=policy, reserve=reserve):
                    sim,u=fixture(policy,month=2, previous_listing_rule=True)
                    if reserve:
                        u.reserve_value=1.
                        u.reserve_first_entry_month=u.reserve_first_lease_month=1
                    u.operating_cost=1000.
                    add_contract(sim,"B","N",5.,500.)
                    self.assertIsNone(u.listing_start_month)
                    sim._price_vacancies({})
                    self.assertTrue(u.withdrawn)
                    self.assertEqual(u.withdrawn_month,2)
                    event=next(ev for ev in sim.events if ev["event"]=="apartment_withdrawn")
                    self.assertEqual(event["expected_receipts_pv"],0.)
                    self.assertLess(event["expected_operating_profit_pv"],0.)
                    self.assertNotIn(u,sim.city.available())
                    sim._reactivate_withdrawn({})
                    self.assertTrue(u.withdrawn)
                    sim.city.month = event["earliest_reentry_month"] - 1
                    sim.city.leases["B"].rent=2500.
                    u.operating_cost=100.
                    sim._reactivate_withdrawn({})
                    self.assertTrue(u.withdrawn)
                    sim.city.month += 1
                    sim._reactivate_withdrawn({})
                    self.assertFalse(u.withdrawn)
                    self.assertTrue(u.stabilized)

    def test_vacancy_risk_can_trigger_loss_even_at_above_cost_comparable_rent(self):
        sim,u=fixture("buyout_reset", previous_listing_rule=True)
        cfg=replace(sim.config,pricing=replace(sim.config.pricing,vacancy_belief_rule="fixed_heuristic",
                                               belief_intercept=-14.))
        sim.config=cfg
        sim.appraisal=LandlordAppraisal(cfg,sim.city,sim.policy)
        sim._price_vacancies({})
        event=next(ev for ev in sim.events if ev["event"]=="apartment_withdrawn")
        self.assertGreater(event["market_estimate"],u.operating_cost)
        self.assertGreater(event["expected_receipts_pv"],0.)
        self.assertLess(event["expected_receipts_pv"],event["expected_expenses_pv"])

    def test_loss_test_uses_collectible_rent_under_the_vacancy_policy(self):
        for policy in ("stabilized", "buyout_reset"):
            sim,u=fixture(policy, previous_listing_rule=True)
            u.operating_cost,u.last_rent=700.,500.
            add_contract(sim,"B","N",5.,2200.)
            sim._price_vacancies({})
            self.assertEqual(u.withdrawn,policy=="stabilized")
            if policy=="buyout_reset":
                self.assertGreater(u.asking_rent,u.operating_cost)

    def test_signed_lease_and_binding_reservation_prevent_loss_withdrawal(self):
        sim,u=fixture("stabilized", previous_listing_rule=True)
        u.operating_cost=10000.
        sim.city.leases[u.id]=Lease("resident",u.id,1200.,1,25)
        sim.city.tenants["resident"]=Tenant("resident",6000.,.5,{},u.id,status="resident")
        self.assertEqual(sim._expiry_offers({},set())["resident"],1200.)
        with self.assertRaises(TransactionError):
            sim.transactions.withdraw_apartment(u.id,1200.,"occupied",expected_receipts_pv=1.,expected_expenses_pv=2.)
        opening=set(sim.city.leases)
        sim.transactions.move("resident",None,500.)
        self.assertEqual(u.available_from,26)
        sim._review_released_units(opening,{})
        self.assertEqual(u.withdrawn_month,25)
        self.assertTrue(u.withdrawn)
        self.assertNotIn(u,sim.city.available())
        cash=sim.city.landlords["L"].cash
        sim._settle()
        self.assertEqual(sim.city.landlords["L"].cash,cash-sim.config.economy.withdrawn_monthly_cost)
        sim,u=fixture("stabilized", previous_listing_rule=True)
        u.operating_cost=10000.
        sim.city.pending_moves.append(PendingMove("resident","B",u.id,1200.,26))
        sim._price_vacancies({})
        self.assertFalse(u.withdrawn)
        with self.assertRaisesRegex(TransactionError,"reserved"):
            sim.transactions.withdraw_apartment(u.id,1200.,"reserved",expected_receipts_pv=1.,expected_expenses_pv=2.)

    def test_stabilized_zero_profit_is_not_a_loss_and_legacy_exemption_is_replayable(self):
        sim,u=fixture("stabilized", previous_listing_rule=True)
        with self.assertRaisesRegex(TransactionError,"forecast operating loss"):
            sim.transactions.withdraw_apartment(u.id,1200.,"break even",expected_receipts_pv=100.,expected_expenses_pv=100.)
        with tempfile.TemporaryDirectory() as directory:
            raw=sim.config.as_dict()
            del raw["pricing"]["stabilized_withdrawal_rule"]
            del raw["pricing"]["withdrawal_cooldown_months"]
            (Path(directory)/"config_resolved.json").write_text(json.dumps(raw))
            archived=load_saved_config(directory)
        self.assertEqual(archived.pricing.stabilized_withdrawal_rule,"exempt")
        self.assertEqual(archived.pricing.withdrawal_cooldown_months, 0)
        sim.config=archived
        sim.appraisal=LandlordAppraisal(archived,sim.city,sim.policy)
        u.operating_cost=10000.
        sim._price_vacancies({})
        self.assertFalse(u.withdrawn)

    def test_pricing_window_counts_unsuccessful_months_and_prorates_last_cash_flow(self):
        sim,u=fixture(historical=True)
        f=sim.appraisal.forecast(u)
        winner=sim.appraisal.opening(u)
        best=-math.inf
        for quote in f.grid(f.floor,f.quote_ceiling):
            path,_,_=f.path(np.array([quote]),24,0,None)
            mass=path.mass[:,0]
            wait=mass@np.arange(24)+24*path.unlet[0]
            months=12.+wait
            lo=math.floor(months)
            low=f.evaluate(quote,lo)
            high=f.evaluate(quote,lo+1)
            best=max(best,low.net+(months-lo)*(high.net-low.net))
            if quote==winner.rent:
                self.assertAlmostEqual(winner.planning_wait,wait)
                self.assertAlmostEqual(winner.valuation_months,months)
        self.assertAlmostEqual(winner.net,best,places=7)
        old,cap=950.,2000.
        replacement=f.opening(f.floor,None,delay=1)
        decision=f.planned_renewal(old,cap,f.floor)
        self.assertAlmostEqual(decision.valuation_months,12.+(1.-decision.first)*(1.+replacement.planning_wait))
        for r in np.linspace(old,cap,101):
            p=f.probability(r,f.model.renewal,old)
            h=12.+(1.-p)*(1.+replacement.planning_wait)
            lo=math.floor(h)
            a=f.renewal(old,cap,f.floor,lo,offered=r)
            b=f.renewal(old,cap,f.floor,lo+1,offered=r)
            self.assertGreaterEqual(decision.net+1e-6,a.net+(h-lo)*(b.net-a.net))

    def test_city_presets_use_adaptive_parity_and_preserve_archived_configs(self):
        asset=ROOT/"src/rental_abm/tenancy_forecast.json"
        fitted=json.loads(asset.read_text())
        scores=json.loads((ROOT/"analysis/local_landlord_forecasts/tenancy_backtest.json").read_text())
        self.assertEqual(hashlib.sha256(asset.read_bytes()).hexdigest(),scores["model_sha256"])
        for path in (ROOT/"configs").glob("city*.toml"):
            c = load_config(path)
            self.assertEqual((c.pricing.quote_reference_rule, c.pricing.opening_decision_rule,
                              c.pricing.successor_vacancy_rule), ("condition_buckets", "condition_profit", "listing_calendar"))
            self.assertEqual((c.pricing.listing_history_months, c.pricing.listing_price_buckets), (12, 10))
            self.assertEqual(c.pricing.markdown_milestones, ((6, .10), (12, .05)))
            self.assertEqual(c.pricing.withdrawal_cooldown_months, (6, 18))
            self.assertEqual((c.pricing.opening_horizon_months,c.economy.renovation_horizon_months,
                              c.pricing.reserve_horizon_months,c.pricing.lookback_months,c.pricing.vacancy_deadline_months),
                             (36,120,240,24,12))
            self.assertEqual((c.pricing.rental_horizon_rule,c.pricing.vacancy_forecast_limit_months,
                              c.pricing.occupied_rent_cap_multiple),("fixed",36,1.2))
            self.assertIs(make_rules(c).landlord_valuation,funded_profit_bid)
            self.assertEqual((c.pricing.renewal_pricing_rule,c.pricing.risk_discount,c.pricing.vacancy_belief_rule),
                             ("vacancy_parity",.02,"adaptive_heuristic"))
            self.assertIsNotNone(c.pricing.profit_model.tenancy)
            self.assertEqual(json.loads(json.dumps(asdict(c.pricing.profit_model))),fitted)
            with tempfile.TemporaryDirectory() as d:
                Path(d,"config_resolved.json").write_text(json.dumps(c.as_dict()))
                self.assertEqual(asdict(load_saved_config(d).pricing),asdict(c.pricing))
                archived=c.as_dict()
                del archived["pricing"]["cash_flow_rule"]
                del archived["pricing"]["successor_vacancy_rule"]
                del archived["pricing"]["opening_decision_rule"]
                del archived["economy"]["withdrawn_monthly_cost"]
                archived["pricing"]["profit_model"]=asdict(ProfitModel())
                del archived["pricing"]["profit_model"]["tenancy"]
                del archived["pricing"]["profit_model"]["price_knots"]
                del archived["pricing"]["risk_discount"]
                archived["pricing"]["renewal_discount"]=0.
                archived["pricing"]["withdrawal_rule"]="vacancy_duration"
                for key in ("quote_reference_rule","vacancy_markdown_rule","withdrawal_max_wait_months","renewal_pricing_rule","vacancy_belief_rule","rental_horizon_rule","vacancy_forecast_limit_months","occupied_rent_cap_multiple"):
                    del archived["pricing"][key]
                archived["pricing"]["opening_horizon_months"]=36
                Path(d,"config_resolved.json").write_text(json.dumps(archived))
                prior=load_saved_config(d).pricing
                self.assertEqual(prior.risk_discount, 0.)
                self.assertEqual(prior.cash_flow_rule,"legacy")
                self.assertEqual(load_saved_config(d).economy.withdrawn_monthly_cost,0.)
                self.assertEqual(prior.quote_reference_rule,"occupied_contracts")
                self.assertEqual(prior.renewal_pricing_rule,"acceptance_model")
                self.assertEqual((prior.profit_model,prior.rental_horizon_rule,prior.occupied_rent_cap_multiple,
                                  prior.opening_horizon_months),(ProfitModel(),"fixed",None,36))

    def test_sampling_date_quality_scope_and_public_vacancies(self):
        sim,u=fixture(month=30)
        c=sim.city
        c.rental_history=[
            RentalRecord(t,"T",aid,area,rent,5.,False) for t,aid,area,rent in
            [(5,"old","N",44),(6,"valid","N",10),(12,"A","N",10000),(15,"other","X",5000),(30,"future","N",5000)]]
        c.renewal_history=[RentalRecord(29,"T","valid","N",20,5.,True)]
        rival=Apartment("B","L","N",7.,100.,False,850.,12,asking_rent=700.,last_listing_month=29,listing_start_month=25)
        c.apartments["B"]=rival
        m=MarketMonth.from_city(c,sim.config)
        ev=m.evidence("L","N",1.,"A",5.,123.)
        self.assertEqual((ev.base,ev.listed,ev.signed_count,ev.vacant_count,ev.mean_age),(20.,560.,1,1,5.))
        self.assertEqual(m.evidence("L","N",0.,"A",5.,123.).base,123.)
        self.assertIs(m.sample("vacant","L","N",.5),m.sample("vacant","L","N",.5))
        rival.asking_rent=10000
        self.assertEqual(m.evidence("L","N",1.,"A",5.,123.),ev)

    def test_discounted_pv_matches_explicit_cash_ledger_over_every_signing_date(self):
        sim,u=fixture(historical=True)
        for rate in (0.,.07):
            e=replace(sim.config.economy,annual_discount_rate=rate)
            p=replace(sim.config.pricing,vacancy_deadline_months=5,vacancy_discount_rate=.1)
            costs=Costs(100.,10.,40.,4,1.01)
            f=RentForecast(Evidence(1000.,900.,2,2,2,3.,0.),5.,False,p,e,math.inf,costs,950.)
            horizon,delay,rent=19,2,1200.
            val=f.opening(950.,horizon,rent=rent,delay=delay)
            receipts=expenses=0.
            remaining = 1.
            for d in range(6):
                failed=d==5
                price=max(950.,rent*.9**max(0,d-max(1,math.ceil(val.wait))+1))
                x = list(f.features)
                x[1] = math.log(price/f.evidence.base)
                if f.model.price_knots:
                    x[-len(f.model.price_knots):]=[max(0.,math.log(price/k)) for k in f.model.price_knots]
                weights = f.model.first if d==0 else f.model.later
                if d:
                    x.append(math.log1p(d))
                h = 1./(1+math.exp(-sum(a*b for a,b in zip(x,weights,strict=True))))
                mass = remaining if failed else remaining*h
                remaining *= (1-h)
                profile=f.model.tenancy.profile(f.evidence,False,False,False)
                for i in range(delay,horizon):
                    age=i-delay
                    factor=mass*e.monthly_discount_factor**(i+1)
                    active=float(not failed or age<5)
                    if not failed and age>=d:
                        band=np.searchsorted(f.model.tenancy.age_starts,age-d,side="right")-1
                        same,other,active,growth,relative=profile[band]
                        contract=price if age-d<12 else price*max(1.,growth)
                        receipts+=factor*(same*contract+other*relative*1000.)
                    expenses+=active*factor*(100*1.01**i+(10 if i<4 else 40))
            self.assertAlmostEqual(val.receipts,receipts,places=8)
            self.assertAlmostEqual(val.expenses,expenses,places=8)
            self.assertLessEqual(val.wait,5.)

    def test_same_signed_rent_and_successor_law_control_post_markdown_cash(self):
        from types import SimpleNamespace
        history=SimpleNamespace(age_starts=(0,1))
        profile=np.array([[1.,0.,1.,1.,1.],[.4,.2,.8,1.,1.]])
        mass=np.array([[0.,0.],[1.,1.]])
        prices=np.array([[1500.,3000.],[400.,400.]])
        costs=Costs(100.,0.,0.,4)
        for permanent,third_month in ((True,240.),(False,560.)):
            signed=SignedTenancy(history,profile,12,2000.,True,permanent,0.)
            gross,expense,active,_=signed.cash(mass,prices,3,1.,costs,0)
            np.testing.assert_allclose(gross,[400.+third_month]*2)
            np.testing.assert_allclose(active,[2.8]*2)
            np.testing.assert_allclose(expense,[280.]*2)

    def test_owner_observes_move_in_prices_and_waits_only_from_visible_signed_units(self):
        mask=MarketMonth(5,123,{"N":[Observation("same",5.,3000.),Observation("new",5.,1000.,new_lease=True,signed_wait=0),
                                    Observation("self",5.,5000.,new_lease=True,signed_wait=9)]},
                         {"N":[Observation("v",5.,800.)]},{"N":10},core="N")
        e=mask.evidence("L","N",1.,"self",5.,1800.)
        self.assertEqual((e.base,e.new_lease_rent,e.core),(2000.,1000.,True))
        self.assertAlmostEqual(e.fast_lease_odds,math.log(2.))
        self.assertAlmostEqual(e.low_ask_ratio,math.log(800./2000.))
        none=mask.evidence("L","N",0.,"self",5.,1800.)
        self.assertEqual((none.base,none.new_lease_rent,none.fast_lease_odds),(1800.,1800.,0.))

    def test_permanent_positive_cap_starts_from_signature_and_advances_only_at_reviews(self):
        from types import SimpleNamespace
        history=SimpleNamespace(age_starts=(0,1,12))
        profile=np.array([[1.,0.,1.,1.,1.],[.5,.5,1.,2.,2.],[.5,.5,1.,2.,2.]])
        signed=SignedTenancy(history,profile,12,1000.,True,True,.03)
        mass=np.ones((1,1))
        forecast=signed.cash(mass,np.array([[100.]]),13,1.,Costs(0.,0.,0.,0),0)
        self.assertAlmostEqual(forecast[0][0],12*100.+103.)
        self.assertAlmostEqual(signed.accepted_curve(13,1.)(100.)[0],forecast[0][0])

    def test_expensive_asks_have_lower_signing_probability_in_real_dollars(self):
        sim,u=fixture(historical=True)
        f=sim.appraisal.forecast(u)
        knots=f.model.price_knots
        for co in (f.model.first,f.model.later):
            prices=np.array([.8*knots[0],knots[0],knots[1],2*knots[1]])
            self.assertTrue((np.diff(f.probability(prices,co))<0).all())
        nominal=replace(f.evidence,base=2*f.evidence.base,listed=2*f.evidence.listed,
                        new_lease_rent=2*f.evidence.new_lease_rent,last_contract=2*f.evidence.last_contract,
                        price_index=2.)
        twice=RentForecast(nominal,u.quality,False,sim.config.pricing,sim.config.economy,math.inf,f.costs)
        self.assertAlmostEqual(f.probability(knots[1],f.model.first),twice.probability(2*knots[1],twice.model.first))

    def test_opening_and_expiry_use_the_same_forecast_and_only_renewal_law_binds(self):
        sim,u=fixture("buyout_reset", historical=True)
        f=sim.appraisal.forecast(u)
        val=sim.appraisal.opening(u)
        sim._price_vacancies({})
        self.assertEqual(u.asking_rent,val.rent)
        self.assertGreater(val.net,0.)
        self.assertLess(f.probability(1800.,f.model.first),f.probability(1200.,f.model.first))
        self.assertAlmostEqual(sim.events[-1]["valuation_months"],12+val.planning_wait)
        u.operating_cost=3000.
        sim.city.leases[u.id]=Lease("resident",u.id,u.last_rent,1,25)
        quote=sim._expiry_offers({},set())["resident"]
        self.assertEqual(quote,u.last_rent)
        self.assertLess(quote,u.operating_cost)
        self.assertEqual(sim.events[-1]["renewal_probability"],sim.appraisal.renewal(u).first)
        self.assertEqual(sim.appraisal.renewal(u,120).rent,quote)

    def test_unregulated_renewal_can_stay_below_cost_and_never_undercuts_current_rent(self):
        sim,u=fixture()
        u.operating_cost=20000.
        sim.city.leases[u.id]=Lease("resident",u.id,u.last_rent,1,25)
        val=sim.appraisal.renewal(u)
        self.assertGreaterEqual(val.rent,u.last_rent)
        self.assertLess(val.rent,u.operating_cost)
        sim.city.landlords["L"].cash=75.
        self.assertEqual(funded_profit_bid(60000.,100.,240,0.,500.,context=DecisionContext(sim.city,"resident","A")),0.)
        sim.city.landlords["L"].cash=600.
        self.assertEqual(funded_profit_bid(60000.,100.,240,0.,500.,context=DecisionContext(sim.city,"resident","A")),100.)
        self.assertEqual(funded_profit_bid(2010.,1500.,240,0.,500.,context=DecisionContext(sim.city,"resident","A")),10.)

    def test_withdrawal_deadline_does_not_require_the_floor_and_protects_leases(self):
        sim,u=fixture(month=24, previous_listing_rule=True)
        u.listing_start_month=0
        u.last_listing_month=23
        u.asking_rent=4000.
        sim._withdraw_long_vacancies()
        self.assertFalse(u.withdrawn)
        with self.assertRaises(TransactionError):
            sim.transactions.withdraw_apartment("A",4000.,"early")
        sim.city.month=25
        sim._withdraw_long_vacancies()
        self.assertTrue(u.withdrawn)
        self.assertIsNone(u.listing_start_month)
        sim._reactivate_withdrawn({})
        self.assertTrue(u.withdrawn)
        for pol,occupied in (("stabilized",False),("free_market",True)):
            sim,u=fixture(pol, previous_listing_rule=True)
            u.listing_start_month=1
            if occupied:
                sim.city.leases[u.id]=Lease("res","A",1200.,1,25)
            sim._withdraw_long_vacancies()
            self.assertFalse(u.withdrawn)
            with self.assertRaises(TransactionError):
                sim.transactions.withdraw_apartment("A",1200.,"protected")

    def test_historical_rentable_reserve_opportunity_governs_entry_and_reentry(self):
        sim,u=fixture()
        sim.config=replace(sim.config,economy=replace(sim.config.economy,reserve_initial_quality=None,
                                                      reservation_profit_rule="opening_margin"))
        sim.appraisal=LandlordAppraisal(sim.config,sim.city,sim.policy)
        u.reserve_value=1.
        sim.city.reserve_apartments[u.id]=sim.city.apartments.pop(u.id)
        sim.city.landlords["L"].apartment_ids.clear()
        d=sim.appraisal.entry(u)
        self.assertTrue(d.observed)
        self.assertAlmostEqual(d.alternative_pv,annuity(240, sim.config.economy.monthly_discount_factor))
        sim._activate_reserve({})
        self.assertEqual(u.reserve_first_entry_month,25)
        self.assertEqual(sim.events[-1]["valuation_months"],240)
        sim.city.month=26
        sim.appraisal.begin_month()
        before=sim.appraisal.opening(u)
        u.reserve_value=100000.
        self.assertEqual(sim.appraisal.opening(u),before)
        self.assertEqual(sim._vacancy_floor(u),1.2*u.operating_cost)
        u.withdrawn=True
        sim._reactivate_withdrawn({})
        self.assertTrue(u.withdrawn)
        u.reserve_value=1.
        sim.city.month=27
        sim._reactivate_withdrawn({})
        self.assertFalse(u.withdrawn)
        self.assertEqual(sim.events[-1]["event"],"apartment_reentered")

    def test_renovation_is_incremental_cash_funded_and_includes_lost_income_once(self):
        sim,u=fixture()
        u.last_rent=500.
        opts=renovation_options(sim.city,u,sim.config.economy,sim.policy,appraisal=sim.appraisal)
        self.assertTrue(opts)
        for option in opts:
            base=sim.appraisal.opening(u)
            f=sim.appraisal.forecast(u)
            self.assertAlmostEqual(option.baseline_operating_pv,f.opening(f.floor,120,rent=base.rent).net)
            self.assertAlmostEqual(option.foregone_rent_pv,f.opening(f.floor,option.duration,rent=base.rent).net)
            self.assertAlmostEqual(option.net_present_value,option.project_operating_pv-option.baseline_operating_pv-option.cost)
            self.assertEqual(option.valuation_months,120)
            self.assertAlmostEqual(option.expected_maintenance,
                                   sim.appraisal.forecast(u,u.quality+option.gain,option.duration).costs.fixed +
                                   sim.appraisal.forecast(u,u.quality+option.gain,option.duration).costs.reassessed)
        sim.city.landlords["L"].cash=100.
        self.assertFalse(renovation_options(sim.city,u,sim.config.economy,sim.policy,appraisal=sim.appraisal))

    def test_occupied_project_discounts_from_notice_and_uses_expiry_as_start(self):
        sim, unit = fixture()
        unit.last_rent = 500.
        unit.next_review_month = sim.city.month + 1
        sim.city.leases[unit.id] = Lease("incumbent", unit.id, 500., 0, unit.next_review_month)
        # Other current contracts supply the neighborhood cap for each target quality.
        for q in range(5, 9):
            add_contract(sim, f"contract_{q}", "N", q, 500.*q)
        options = renovation_options(sim.city, unit, sim.config.economy, sim.policy, appraisal=sim.appraisal)
        self.assertTrue(options)
        v = 1 / (1 + sim.config.economy.monthly_discount_rate)
        baseline = sim.appraisal.renewal(unit, 119, effective_month=unit.next_review_month)
        for project in options:
            self.assertEqual(project.valuation_months, 120)
            self.assertAlmostEqual(project.baseline_operating_pv, v*baseline.net)
            f = sim.appraisal.forecast(unit, unit.quality+project.gain, 1+project.duration)
            self.assertAlmostEqual(project.project_operating_pv + project.construction_upkeep_pv + project.construction_tax_pv,
                                   f.opening(f.floor, 120, delay=1+project.duration).net)
            self.assertAlmostEqual(project.net_present_value,
                                   project.project_operating_pv - project.baseline_operating_pv - v*project.cost)

    def test_fixed_contract_at_zero_cap_and_conditional_signed_rent(self):
        sim,u=fixture("stabilized")
        f=sim.appraisal.forecast(u)
        r=900.
        val=f.opening(f.floor,36,rent=r)
        never,price,lag=f.lease_outcomes(val)
        self.assertTrue(0<=never<=1 and 0<=lag<=val.wait and f.floor<=price<=r)
        self.assertLessEqual(val.receipts,r*annuity(36,f.v))

    def test_uncapped_renewal_optimizes_the_full_continuous_interval(self):
        sim,u=fixture(historical=True)
        f=sim.appraisal.forecast(u)
        old=1100.
        val=f.renewal(old,math.inf,f.floor,36)
        # Independent brute-force check including rents above the opening-price grid.
        grid=np.linspace(old,8*f.evidence.base,301)
        competitor=max(f.renewal(old,math.inf,f.floor,36,offered=r).net for r in grid)
        self.assertGreaterEqual(val.net+1e-6,competitor)
        capped=f.renewal(old,old,f.floor,36)
        self.assertEqual(capped.rent,old)

    def test_monthly_markdown_changes_signing_odds_at_the_price_actually_posted(self):
        sim,u=fixture(historical=True)
        f=sim.appraisal.forecast(u)
        path,_,_=f.path(np.array([2000.]),12,0,1)
        remaining=1.
        for d in range(12):
            price=max(f.floor,2000*(1-sim.config.pricing.vacancy_discount_rate)**d)
            self.assertAlmostEqual(path.prices[d,0],price)
            weights=f.model.later if d else f.model.first
            x=list(f.features)
            x[1]=math.log(price/f.evidence.base)
            if f.model.price_knots:
                x[-len(f.model.price_knots):]=[max(0.,math.log(price/k)) for k in f.model.price_knots]
            if d:
                x.append(math.log1p(d))
            h=1./(1+math.exp(-sum(a*b for a,b in zip(weights,x,strict=True))))
            self.assertAlmostEqual(path.mass[d,0],remaining*h)
            remaining*=1-h

    def test_standard_profit_report_uses_complete_unit_cash_flows(self):
        import pandas as pd
        from rental_abm.forecast_diagnostics import save_profit_scores
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            (path/"config_resolved.json").write_text('{"run":{"report_burn_in_months":0}}')
            df=pd.DataFrame([(m,aid,100*m if aid=="A" and m>1 else None,10.) for m in range(6) for aid in ("A","B")],
                            columns=["month","apartment_id","contract_rent","maintenance_paid"])
            df.to_csv(path/"apartments.csv",index=False)
            offers=[("opening",1,"A",500.),("opening",5,"B",700.),("renewal",2,"B",300.)]
            save_profit_scores(path,offers,3,0.,5)
            got=pd.read_csv(path/"landlord_profit_forecast_errors.csv").set_index("decision")
            self.assertEqual(got.loc["opening","offers"],2)
            self.assertEqual(got.loc["opening","complete_windows"],1)
            self.assertEqual(got.loc["opening","mean_realized_pv"],470.)
            self.assertEqual(got.loc["renewal","mean_error"],330.)
            from rental_abm.forecast_diagnostics import logged_profit_offers
            events=[dict(event="renewal_offered",month=1,effective_month=2,apartment_id=aid,
                         renewal_if_accepted_profit_pv=700.,valuation_months=3) for aid in ("A","B")]
            events.append(dict(event="rent_review",occupied=True,month=2,apartment_id="A"))
            (path/"events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
            save_profit_scores(path,logged_profit_offers(path),3,0.,5)
            got=pd.read_csv(path/"landlord_profit_forecast_errors.csv").set_index("decision")
            conditional=got.loc["renewal_if_accepted"]
            self.assertEqual((conditional.offers,conditional.complete_windows,conditional.mean_realized_pv),(2,1,870.))
            save_profit_scores(path,logged_profit_offers(path),3,0.,5,renewed_units=set())
            got=pd.read_csv(path/"landlord_profit_forecast_errors.csv").set_index("decision")
            self.assertEqual(got.loc["renewal_if_accepted","complete_windows"],0)
            save_profit_scores(path,[("opening",1,"A",0.,2.5)],12,0.,5)
            got=pd.read_csv(path/"landlord_profit_forecast_errors.csv").set_index("decision")
            self.assertEqual(got.loc["opening","mean_realized_pv"],-10.+190.+.5*290.)
            save_profit_scores(path,[],36,.07,5)
            self.assertEqual(pd.read_csv(path/"landlord_profit_forecast_errors.csv").complete_windows.sum(),0)
            df["withdrawn_cost_paid"] = np.where(df.apartment_id.eq("B"), 100., 0.)
            df.loc[df.apartment_id.eq("B"),"maintenance_paid"] = 0.
            df.to_csv(path/"apartments.csv",index=False)
            save_profit_scores(path,[("opening",1,"B",0.)],3,0.,5)
            got=pd.read_csv(path/"landlord_profit_forecast_errors.csv").set_index("decision")
            self.assertEqual(got.loc["opening","mean_realized_pv"],-300.)

    def test_completed_opening_leases_seed_the_first_clock_without_advancing_time(self):
        sim,u=fixture(month=0)
        sim.city.rental_history=[]
        sim.city.initial_market_rents=[RentalRecord(0,"new","peer","N",1900.,5.,False)]
        sim.appraisal.begin_month()
        self.assertEqual(sim.appraisal.forecast(u).evidence.base,1200.)
        sim.appraisal.begin_month(evidence_month=1)
        self.assertEqual(sim.appraisal.forecast(u).evidence.base,1900.)
        self.assertEqual(sim.city.month,0)

    def test_no_history_and_no_cost_has_a_zero_executable_opening(self):
        sim,u=fixture()
        sim.city.rental_history=[]
        u.last_rent=u.operating_cost=0.
        self.assertEqual(sim.appraisal.opening(u).rent,0.)
        self.assertEqual(sim.appraisal.opening(u).net,0.)

    def test_buyout_bid_conditions_on_a_tenant_who_would_stay_without_payment(self):
        sim,u=fixture("buyout_reset")
        sim.city.leases[u.id]=Lease("T","A",u.last_rent,1,25)
        quoted=sim.appraisal.renewal(u).rent
        replacement,no_deal=sim.appraisal.buyout_alternatives(u,quoted)
        h=sim.config.economy.buyout_landlord_months
        f=sim.appraisal.forecast(u)
        self.assertEqual(replacement,f.after_departure(f.floor,h))
        self.assertEqual(no_deal,f.evaluate(quoted,h,occupied=True))
        self.assertGreater(replacement.expenses,0.)
