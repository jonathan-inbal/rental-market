"""Decision-date regressions. No market is advanced in these checks."""
import csv
import gzip
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from rental_abm.config import load_saved_config
from rental_abm.entities import PostedRent
from rental_abm.investment import (Alternative, DiscountedInvestment, Entry, INVESTMENT_DECISIONS,
                                   INVESTMENT_VALUATIONS, InvestmentDecision, UnvaluedProject,
                                   feasible_alternatives, reservation_hurdle)
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_profit import annuity
from rental_abm.listing_outcomes import VACANCY_FORECASTS, settle_listing_round
from rental_abm.maintenance import cost_at_quality
from rental_abm.renovations import Project
from rental_abm.storage import RunStore
from rental_abm.vacancy_beliefs import VacancyDemand
from test_shared_landlord_profit import fixture


class InvestmentChoiceTests(unittest.TestCase):
    def test_renovation_compares_fresh_quotes_and_posts_winner_after_construction(self):
        sim, u = fixture(month=25)
        u.quality, u.operating_cost = 2., 650.
        sim.city.posted_rents[24] = {"P": PostedRent(24, "P", "N", 700., 3., 20)}
        sim.city.landlords[u.owner_id].vacancy_belief_weights = (2., 0., 0.)
        project = Project(1., 15000., 1, 120, None)
        improved = DiscountedInvestment(sim.appraisal, u, 0).renovated(project)
        f = improved.forecast
        self.assertEqual(f.pre_renovation_ask, 780.)
        self.assertEqual(f.opening_candidates, (700., 780.))
        for horizon in (36, 120):
            winner = f.opening(f.floor, horizon+1, delay=1)
            self.assertEqual(winner.rent, 780.)
        self.assertEqual(improved.rent, f.opening(f.floor, 120, rent=780., delay=1))
        sim.transactions.start_renovation(u.id, 1., 15000., 1, 120, fixed_project=True,
                                          pre_renovation_ask=f.pre_renovation_ask)
        sim.city.month = u.renovation_end_month
        sim._complete_renovations()
        sim._price_with_appraisal([u])
        self.assertIsNone(u.pre_renovation_ask)
        event = next(ev for ev in sim.events if ev["event"] == "listing_priced")
        self.assertEqual(event["opening_quote_rule"], "compare_as_is")
        self.assertEqual(event["opening_quote_before_error"], 780.)
        self.assertTrue(.95 * 780. <= u.asking_rent <= 1.05 * 780.)
        self.assertEqual(event["asking_rent"], sim.city.posted_rents[sim.city.month][u.id].rent)

    def test_renovation_alternative_respects_bounds_and_archived_rule(self):
        sim, u = fixture()
        sim.city.posted_rents[24] = {"P": PostedRent(24, "P", "N", 700., 3., 20)}
        u.quality, u.operating_cost = 2., 900.  # Current floor exceeds its ceiling.
        app = sim.appraisal
        self.assertIsNone(app.forecast(u).fresh_asking_rent)
        target = app.forecast(u, 4., delay=3, after_renovation=True)
        self.assertIsNone(target.pre_renovation_ask)
        target.compare_pre_renovation_ask(10000.)
        self.assertEqual(max(target.opening_candidates), target.quote_ceiling)
        u.operating_cost = 650.
        cfg = replace(sim.config, pricing=replace(sim.config.pricing, renovation_quote_rule="target_only"))
        previous = LandlordAppraisal(cfg, sim.city, sim.policy).forecast(u, 4., 3, after_renovation=True)
        self.assertIsNone(previous.pre_renovation_ask)
        self.assertEqual(list(previous.grid(previous.floor, previous.quote_ceiling)), [700.])

    def test_post_renovation_price_uses_the_pricing_horizon_even_if_long_run_ranking_reverses(self):
        sim, unit = fixture(month=25)
        unit.quality, unit.operating_cost = 2., 650.
        sim.city.posted_rents[24] = {"P": PostedRent(24, "P", "N", 700., 3., 20)}
        sim.city.landlords[unit.owner_id].vacancy_belief_weights = (1., 25., 0.)
        f = sim.appraisal.forecast(unit, 3., delay=1, after_renovation=True)
        def net_at(rent, horizon):
            return f.opening(f.floor, horizon, rent=rent, delay=1).net
        self.assertGreater(net_at(700., 37), net_at(780., 37))
        self.assertLess(net_at(700., 120), net_at(780., 120))
        chosen = f.opening(f.floor, 120, delay=1)
        self.assertEqual(chosen.rent, 700.)
        self.assertAlmostEqual(chosen.net, net_at(700., 120))

    def test_former_floor_vacancies_no_absolute_veto_while_listed(self):
        # Recorded opening-state ten-year operating PVs, including the $15k invoice.
        path = Path(__file__).with_name("fixtures")/"renovation_floor_openings.csv"
        project = Project(1., 15000., 1, 120, None)
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 9)
        for row in rows:
            with self.subTest(unit=row["unit"]):
                as_is = Alternative("continue_listing", float(row["baseline_pv"]))
                values = SimpleNamespace(as_is=lambda h:as_is, dormant=False, occupied=False,
                    can_withdraw_now=False, app=SimpleNamespace(pricing=SimpleNamespace(withdrawal_rule="vacancy_wait_review")),
                    unit=SimpleNamespace(reservation_profit_share=.5))
                improved = SimpleNamespace(forecast=SimpleNamespace(floor=1000.,quote_ceiling=1500.),
                    operating=float(row["renovation_net_pv"]), outside_use=0., legacy_hurdle=float(row["required_pv"]))
                improved.rent=SimpleNamespace(net=improved.operating+project.cost)
                improved.construction,improved.invoice_pv=0.,project.cost
                values.renovated=lambda p:improved
                self.assertEqual(reservation_hurdle(values, project).reason, "below_reservation_profit")
                choice = feasible_alternatives(values, project)
                self.assertIsNone(choice.reason)
                self.assertGreater(choice.gain, 7800.)
                self.assertIsNone(choice.outside)
                self.assertGreater(float(row["saved_owner_cash"]),project.cost)

    def test_withdrawal_can_beat_a_loss_reducing_project_only_when_available(self):
        project = Project(1., 15000., 1, 120, None)
        as_is = Alternative("continue_listing", -23000.)
        values = SimpleNamespace(as_is=lambda h:as_is, dormant=False, can_withdraw_now=True,
                                 outside=lambda h:Alternative("withdraw_now",0.,1800.))
        improved = SimpleNamespace(operating=-9700.,outside_use=0.,forecast=SimpleNamespace(floor=1000.,quote_ceiling=1500.))
        values.renovated=lambda p:improved
        choice = feasible_alternatives(values,project)
        self.assertEqual(choice.reason,"does_not_beat_withdraw_now")
        self.assertEqual(choice.gain,-11500.)
        values.can_withdraw_now=False
        self.assertIsNone(feasible_alternatives(values,project).reason)

    def test_dormant_alternatives_use_same_project_horizon_and_choose_best(self):
        sim, u = fixture()
        u.reservation_profit_share=.5
        u.withdrawn=True
        values=DiscountedInvestment(sim.appraisal,u,0)
        direct=sim.appraisal.entry(u)
        self.assertAlmostEqual(direct.alternative_pv,(200.-100.)*annuity(36,values.current.v))
        project=Project(1.,15000.,1,120,None)
        improved=SimpleNamespace(forecast=values.current,operating=12000.,outside_use=170.)
        as_is=Alternative("list_as_is",15000.,1100.)
        with patch.object(values,"as_is",return_value=as_is) as rental, patch.object(values,"renovated",return_value=improved):
            values.direct_entry=Entry(direct.rental,0.,True)
            decision=feasible_alternatives(values,project)
            rental.assert_called_once_with(120)
            # At offset 95 the unit wears from Q5 to Q4. Price both periods at their own upkeep.
            v = values.current.v
            after_wear = .5 * cost_at_quality(u, 4., sim.config.economy) - 100.
            expected = 100. * annuity(95, v) + v**95 * after_wear * annuity(25, v)
            self.assertAlmostEqual(decision.outside.total, expected)
            self.assertEqual(decision.benchmark, max([as_is,decision.outside],key=lambda a:a.total))
            self.assertLess(decision.gain,0.)
            improved.operating=30000.
            self.assertIsNone(feasible_alternatives(values,project).reason)

    def test_outside_use_starts_on_still_vacant_paths_only_after_eligible_review(self):
        sim, u=fixture()
        f=sim.appraisal.forecast(u)
        f.vacancy_demand=VacancyDemand(1000.,0.,(np.log(.1/.9),0.,0.))
        for delay, age in [(0,0),(3,0),(0,6),(0,12)]:
            horizon=120
            deadline=12-age
            val=f.opening(f.floor,horizon,rent=1000.,delay=delay,age=age)
            expected=(.9**deadline)*sum(f.v**(t+1) for t in range(delay+deadline,horizon))
            self.assertAlmostEqual(val.withdrawn_months_pv,expected)
            within=f.opening(f.floor,max(1,delay+deadline),rent=1000.,delay=delay,age=age)
            if deadline:
                self.assertEqual(within.withdrawn_months_pv,0.)
        f.vacancy_demand=VacancyDemand(1000.,0.,(1.,0.,0.))
        self.assertEqual(f.opening(f.floor,120,rent=1000.).withdrawn_months_pv,0.)
        f.quote_ceiling=f.floor-1.
        impossible=f.opening(f.floor,120,delay=3)
        self.assertAlmostEqual(impossible.withdrawn_months_pv,sum(f.v**(t+1) for t in range(15,120)))

    def test_own_failures_count_at_actual_ask_and_quality_independent_of_quote_rule(self):
        sim,u=fixture(month=50)
        sim.city.landlords[u.owner_id].information_score=0.
        f=sim.appraisal.forecast(u)
        floor=f.floor
        for t in (18,47,48,49):
            sim.city.month=t
            sim.city.post_listing(u,floor)
            sim.city.posted_rents[t][u.id].at_cost_floor=True
            settle_listing_round(sim.city)
        sim.city.month=50
        sim.city.post_listing(u,floor)
        curves=[]
        for rule in ("reference","three_quote_outcomes","copy_signed_comparable"):
            cfg=replace(sim.config,pricing=replace(sim.config.pricing,opening_decision_rule=rule))
            app=LandlordAppraisal(cfg,sim.city,sim.policy)
            f=app.forecast(u)
            self.assertEqual((f.own_rounds,f.own_floor_failures),(4,4))
            # The raw estimate is subsequently pooled with higher prices to
            # enforce decreasing demand. Each additional failure still matters.
            self.assertLess(f.vacancy_demand.probability(floor),
                            f.vacancy_prior.probability(floor))
            curves.append(f.vacancy_demand.probability(np.array([floor,1.1*floor,2*floor])))
            improved=app.forecast(u,u.quality+1,delay=1)
            self.assertEqual(improved.own_rounds,0)
            self.assertEqual(improved.vacancy_demand,improved.vacancy_prior)
            # A one-point project can offset a scheduled wear loss during construction.
            # Its target may equal today's quality, but it is a fresh renovated listing.
            repaired=app.forecast(u,u.quality,delay=1,after_renovation=True)
            self.assertEqual(repaired.own_rounds,0)
            self.assertIs(repaired.vacancy_demand,repaired.vacancy_prior)
        np.testing.assert_allclose(curves, np.broadcast_to(curves[0],(3,3)))
        sim.city.posted_rents[18][u.id].matched=None
        sim.appraisal.begin_month()
        less_history=sim.appraisal.forecast(u)
        self.assertEqual(less_history.own_floor_failures,3)
        self.assertGreater(less_history.vacancy_demand.probability(floor),curves[0][0])
        # Merely advertising at this price in the current decision month supplies no outcome.
        self.assertIsNone(sim.city.posted_rents[50][u.id].matched)
        sim.city.month=51
        settle_listing_round(sim.city)  # No new quote: no additional trial.

    def test_fractional_horizon_and_no_lease_after_withdrawal(self):
        sim,u=fixture()
        cfg=replace(sim.config,pricing=replace(sim.config.pricing,rental_horizon_rule="term_plus_vacancy"))
        f=LandlordAppraisal(cfg,sim.city,sim.policy).forecast(u)
        f.vacancy_demand=VacancyDemand(1000.,0.,(np.log(.1/.9),0.,0.))
        val=f.opening(f.floor,rent=1000.)
        whole=int(val.valuation_months)
        stub=val.valuation_months-whole
        count=cfg.pricing.vacancy_deadline_months
        outside=.9**count*(sum(f.v**t for t in range(count+1,whole+1))+stub*f.v**(whole+1))
        self.assertAlmostEqual(val.withdrawn_months_pv,outside)

    def test_policy_can_decline_without_requesting_valuations_and_replace_vacancy_estimator(self):
        sim,u=fixture()
        def forecast(prior, peers, own, quality, asks, floor, pricing):
            return replace(prior,weights=(0.,0.,0.))
        skip=InvestmentDecision(lambda values,project:UnvaluedProject("not_considered"),
                                INVESTMENT_DECISIONS["feasible_alternatives"].entry)
        with patch.dict(VACANCY_FORECASTS,example=forecast), patch.dict(INVESTMENT_DECISIONS,skip=skip):
            cfg=replace(sim.config,pricing=replace(sim.config.pricing,vacancy_forecast_rule="example"),
                        economy=replace(sim.config.economy,renovation_decision_rule="skip"))
            cfg.validate()
            app=LandlordAppraisal(cfg,sim.city,sim.policy)
            self.assertAlmostEqual(app.forecast(u).vacancy_demand.probability(1200.),.5)
            with patch.object(DiscountedInvestment,"renovated",side_effect=AssertionError("unrequested valuation")):
                audit={}
                self.assertFalse(app.projects(u,audit=audit))
                self.assertIn("not_considered",[row["result"] for row in audit.values()])

    def test_target_quality_peers_and_information_score(self):
        sim,u=fixture(month=30)
        from rental_abm.entities import Landlord
        city=sim.city
        peer=replace(u,id="other-unit",owner_id="peer",quality=u.quality+2)
        city.apartments[peer.id]=peer
        city.landlords["peer"]=Landlord("peer",10000.,[peer.id],information_score=1.)
        for t in range(20,30):
            city.month=t
            city.post_listing(peer,1350.)
            settle_listing_round(city)
        city.month=30
        for score, expected in ((0.,0),(1.,10)):
            city.landlords[u.owner_id].information_score=score
            sim.appraisal.begin_month()
            f=sim.appraisal.forecast(u,peer.quality,delay=3)
            self.assertEqual(f.observed_rounds,expected)
            if expected:
                self.assertLess(f.vacancy_demand.probability(1350.),f.vacancy_prior.probability(1350.))
            else:
                self.assertIs(f.vacancy_demand,f.vacancy_prior)

    def test_different_forecast_and_decision_can_be_selected_without_changing_runner(self):
        sim,u=fixture()
        valued=[]
        class OtherValuation(DiscountedInvestment):
            def renovated(self, project):
                valued.append(project)
                return super().renovated(project)
        def reject(values,project):
            return replace(feasible_alternatives(values,project),reason="test_rule")
        other=InvestmentDecision(reject, INVESTMENT_DECISIONS["feasible_alternatives"].entry)
        with patch.dict(INVESTMENT_VALUATIONS,example=OtherValuation), patch.dict(INVESTMENT_DECISIONS,example=other):
            cfg=replace(sim.config,economy=replace(sim.config.economy,renovation_valuation_rule="example",
                                                   renovation_decision_rule="example"))
            cfg.validate()
            app=LandlordAppraisal(cfg,sim.city,sim.policy)
            audit={}
            self.assertFalse(app.projects(u,audit=audit))
            self.assertTrue(valued)
            self.assertIn("test_rule",[r["result"] for r in audit.values()])

    def test_renovation_ledger_tracks_cash_screen_and_final_portfolio_selection(self):
        sim,u=fixture()
        u.last_rent=500.
        # Fund the two ordinary projects independently but not both on two units.
        sim.city.landlords[u.owner_id].cash=20000.
        other=replace(u,id="B")
        sim.city.apartments[other.id]=other
        sim.city.landlords[u.owner_id].apartment_ids.append(other.id)
        with TemporaryDirectory() as d:
            store=RunStore(sim.config,output_dir=d)
            sim.store=store
            try:
                sim._start_renovations()
            finally:
                store.finish(sim.city)
            with gzip.open(store.path/"renovation_decisions.csv.gz","rt") as file:
                rows=list(csv.DictReader(file))
            results={row["result"] for row in rows}
            self.assertEqual(results,{"selected","cash_committed_elsewhere","insufficient_cash"})
            funded=next(row for row in rows if row["result"]=="selected")
            self.assertAlmostEqual(float(funded["incremental_pv"]),float(funded["project_pv"])-float(funded["comparison_pv"]))
            self.assertEqual(float(funded["cash_at_allocation"]),20000.)
            self.assertTrue(all(row["project_pv"]=="" for row in rows if row["result"]=="insufficient_cash"))
            cfg=load_saved_config(store.path)
            self.assertEqual((cfg.economy.renovation_decision_rule,cfg.pricing.vacancy_forecast_rule),
                             ("feasible_alternatives","unit_history"))
            raw=json.loads((store.path/"config_resolved.json").read_text())
            raw["economy"].pop("renovation_decision_rule")
            raw["pricing"].pop("vacancy_forecast_rule")
            raw["pricing"].pop("renovation_quote_rule")
            (store.path/"config_resolved.json").write_text(json.dumps(raw))
            old=load_saved_config(store.path)
            self.assertEqual((cfg.pricing.renovation_quote_rule, old.pricing.renovation_quote_rule),
                             ("compare_as_is", "target_only"))
            self.assertEqual((old.economy.renovation_decision_rule,old.pricing.vacancy_forecast_rule),
                             ("reservation_hurdle","market_prior"))
