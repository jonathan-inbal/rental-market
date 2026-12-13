"""Decision-date information, legal feasibility and price discovery by physical condition."""
from dataclasses import replace
import math
import unittest
from unittest.mock import patch

import numpy as np

from common import ROOT
from rental_abm import condition_curves
from rental_abm.condition_pricing import GradeCurve, condition_menu
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.entities import Apartment, City, Landlord, Neighborhood, PendingMove, PostedRent, RentalRecord, Tenant
from rental_abm.investment import portfolio_investments
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_market import MarketMonth
from rental_abm.landlord_profit import annuity
from rental_abm.listing_outcomes import local_match_rates, settle_listing_round
from rental_abm.policies import make_policy
from rental_abm.reserve_appraisal import reserve_schedule
from rental_abm.transactions import Transactions
from rental_abm.vacancy_beliefs import VacancyDemand


class ConditionPricingTests(unittest.TestCase):
    def setUp(self):
        base = load_config(DEFAULT_CONFIG_PATH)
        self.cfg = replace(base, run=replace(base.run, scenario="stabilized"),
            pricing=replace(base.pricing, quote_reference_rule="condition_buckets", opening_decision_rule="condition_profit"))
        self.cfg.validate()
        self.policy = make_policy("stabilized", 0.)
        self.city = City({}, {i:Landlord(i, 1e6, information_score=1.) for i in ("L","R")},
                         {}, {"N": Neighborhood("N", 1000., {})}, opening_stock_basis=(5.,750.))
        self.subject = self.unit("subject", 5., "L")

    def unit(self, uid, quality, owner="R", protected=False):
        unit = Apartment(uid, owner, "N", quality, 750., protected, 1800., 13)
        self.city.apartments[uid] = unit
        self.city.landlords[owner].apartment_ids.append(uid)
        return unit

    def post(self, u, month, price, start, matched=None, capped=False):
        self.city.month = month
        u.listing_start_month = start
        self.city.post_listing(u,price)
        post = self.city.posted_rents[month][u.id]
        post.matched, post.cap_bound = matched, capped
        post.agreed_rent = price if matched else None
        return post

    def market(self, month):
        self.city.month = month
        return MarketMonth.from_city(self.city, self.cfg, regulated=self.policy.regulated).condition

    def appraisal(self, month):
        self.city.month = month
        app = LandlordAppraisal(self.cfg,self.city,self.policy)
        app.begin_month()
        return app

    def test_grade_pooling_interpolation_extrapolation_and_fractional_grades(self):
        fit = GradeCurve.fit([(4.,1600)]*2 + [(4.5,1400)]*8 + [(7,1800)])
        self.assertEqual(fit.grades, (4,5,7))
        self.assertEqual(fit.at(4,50), (1440.,"pooled"))
        self.assertEqual(fit.at(5.5,50), (1530.,"interpolated"))
        self.assertEqual(fit.at(6,50), (1620.,"interpolated"))
        self.assertEqual(fit.at(8,50), (1850.,"extrapolated"))
        same = GradeCurve.fit([(5,p) for p in (200.,1500.,2400.,3000.)])
        self.assertEqual(same.at(5,0.), (1950., "observed"))
        self.assertEqual(same.at(10,0.), (1950., "extrapolated"))

    def test_exact_sample_stays_common_across_qualities_and_ignores_other_protection(self):
        self.post(self.subject,1,6000.,1,False)
        self.post(self.unit("portfolio",7.,"L"),1,1300.,1,False)
        for i in range(7):
            self.post(self.unit(f"r{i}",5.,protected=(i==0)),1,700+i,1,False)
        m = self.market(2)
        seen,_ = m.sample("L","N",.5)
        self.assertEqual(sum(s.owner=="R" for s in seen),4)
        self.assertEqual(sum(s.owner=="L" for s in seen),2)
        self.assertEqual(m.sample("L","N",.5),m.sample("L","N",.5))
        own_only = m.peers("L","N",0.,"subject")
        self.assertEqual(own_only.asks.medians,(1300.,))
        self.assertEqual(sum(m.peers("L","N",1.,"subject").asks.counts),7)
        self.assertNotIn(6000., m.peers("L","N",1.,"subject").asks.medians)
        self.assertEqual(m.vacancy("L","N",0.,"subject")[0], (1+7*.1)/8)

    def test_spells_censoring_and_lowest_nonbinding_quote_with_observed_quality(self):
        u = self.unit("peer",5.)
        self.post(u,1,1700.,1,False)
        u.quality = 6.
        self.post(u,2,1400.,1,False)
        u.quality = 7.
        self.post(u,2,1000.,1,False,True)
        self.post(u,3,850.,1,None,True)
        self.post(u,4,1400.,1,True)
        m = self.market(5)
        peers = m.peers("L","N",1.,"subject")
        self.assertEqual(peers.asks.grades,(7,))
        self.assertEqual(peers.asks.medians,(1400.,))
        self.assertEqual(len(peers.rounds),3)
        self.assertFalse(peers.deals.grades)
        # Month 4 was a reservation. At month 5 the execution is not yet
        # observable to the frozen landlord. Repricing in month 5 is private too.
        self.city.rental_history.append(RentalRecord(5,"T","peer","N",1390.,8.,False,
            agreement_month=4,agreement_quality=7.,listing_spell_start=1,uncapped_agreement=True,exposed_rounds=3))
        self.post(u,5,5000.,5,False)
        self.assertFalse(self.market(5).peers("L","N",1.,"subject").deals.grades)
        self.assertEqual(self.market(6).peers("L","N",1.,"subject").deals.medians,(1390.,))
        self.assertEqual(self.market(6).peers("L","N",1.,"subject").deals.grades,(7,))

    def test_vacancy_reset_pools_visible_price_evidence_both_ways(self):
        protected_subject = self.unit("protected_subject", 5., "L", protected=True)
        for uid, protected, rent in (("open", False, 1000.), ("reset", True, 2000.)):
            peer = self.unit(uid, 5., protected=protected)
            peer.last_rent = 2300.  # The observed asks are feasible under either vacancy law.
            self.post(peer, 1, rent + 100, 1, False)
            self.post(peer, 2, rent, 1, True)
            self.city.rental_history.append(RentalRecord(
                2, "T", uid, "N", rent, 5., protected, listing_spell_start=1, uncapped_agreement=True))

        for scenario in ("buyout_reset_half", "buyout_reset", "vacancy_reset", "stabilized", "stabilized_full"):
            self.cfg = replace(self.cfg, run=replace(self.cfg.run, scenario=scenario))
            self.policy = make_policy(scenario, 0.)
            appraisal = self.appraisal(3)
            for subject, same_rent in ((self.subject, 1000.), (protected_subject, 2000.)):
                with self.subTest(scenario=scenario, subject=subject.id):
                    expected = same_rent if self.policy.cap_survives_turnover else 1500.
                    forecast = appraisal.forecast(subject)
                    self.assertEqual(forecast.condition_audit["condition_ask"], expected)
                    self.assertEqual(forecast.condition_audit["condition_deal"], expected)
                    self.assertEqual(forecast.cap_reference[0], expected)
                    market = appraisal.market.condition
                    peers = market.peers("L", "N", 1., subject.id)
                    self.assertEqual(len(peers.agreements), 1 if self.policy.cap_survives_turnover else 2)
                    self.assertEqual({r.apartment_id for r in peers.rounds},
                                     {"reset"} if subject.stabilized else {"open"})
                    self.assertFalse(market.peers("L", "N", 0., subject.id).agreements)
            self.assertEqual(self.policy.maximum_legal_rent(protected_subject, 3, new_lease=False),
                             protected_subject.last_rent)

    def test_caps_cold_start_and_private_subject_fallback(self):
        u = self.unit("protected",5.,protected=True)
        self.post(u,1,1000.,1,True,True)
        self.city.rental_history += [
            RentalRecord(1,"T",u.id,"N",1000.,5.,True, market_priced=False,uncapped_agreement=False),
            RentalRecord(1,"X","subject","N",1400.,5.,False, market_priced=True)]
        self.city.renewal_history.append(RentalRecord(18,"X","subject","N",9999.,5.,False,market_priced=True))
        m = self.market(19)
        self.assertEqual(m.references("L","N",0.,"subject",7), (1500.,"unobserved",1500.,"own_agreement"))
        self.assertEqual(m.references("R","N",0.,"subject",7), (1600.,"unobserved",1600.,"opening_stock"))
        f = self.appraisal(19).forecast(self.subject)
        self.assertTrue(math.isinf(f.quote_ceiling))
        self.assertEqual(f.opening_candidates,(1400.,))

    def test_guard_needs_distinct_quick_executions_and_filters_extra_quote(self):
        p=replace(self.cfg.pricing, condition_upside_weight=2.)
        deals=(("a",5.,1550.,2),("a",5.,1550.,1),("b",6.,1550.,3),("c",5.,2000.,None),("d",7.,2000.,1))
        self.assertIn(1537.5,condition_menu(1575.,1500.,5.,900.,2000.,deals,p))
        self.assertEqual(condition_menu(1575.,1500.,5.,900.,2000.,(),p,1950.),(1500.,1425.))
        raw=condition_menu(1575.,1500.,5.,900.,2000.,(),replace(p,condition_upside_weight=0.),1950.)
        self.assertEqual(raw,(1500.,1425.,1575.,1950.))

    def test_reference_decision_can_be_swapped_independently_of_local_demand(self):
        self.post(self.unit("peer",5.),1,1650.,1,True)
        self.city.rental_history.append(RentalRecord(1,"T","peer","N",1500.,5.,False,
            listing_spell_start=1, uncapped_agreement=True, exposed_rounds=1))
        for rule, target in (("reference",1650.),("copy_signed_comparable",1500.)):
            with self.subTest(rule=rule):
                self.cfg=replace(self.cfg,pricing=replace(self.cfg.pricing,opening_decision_rule=rule))
                self.cfg.validate()
                f=self.appraisal(2).forecast(self.subject)
                self.assertEqual(f.fresh_asking_rent,target)
                self.assertIsNot(f.vacancy_demand, f.vacancy_prior)
        self.cfg=replace(self.cfg,pricing=replace(self.cfg.pricing,
            opening_decision_rule="condition_profit",vacancy_forecast_rule="market_prior"))
        self.cfg.validate()
        f=self.appraisal(2).forecast(self.subject)
        self.assertIs(f.vacancy_demand, f.vacancy_prior)
        self.assertGreater(f.condition_audit["condition_max_effective_rounds"],0)

    def test_own_failures_only_at_current_condition_and_binding_caps_mask_high_asks(self):
        self.post(self.subject,10,1500.,10,False)
        low = self.post(self.subject,11,1500.,10,False)
        low.at_cost_floor = True
        self.post(self.unit("peer",7.),11,1600.,11,True)
        app = self.appraisal(12)
        f = app.forecast(self.subject)
        upgraded = app.forecast(self.subject,7.,delay=3,after_renovation=True)
        self.assertEqual((f.own_rounds,f.own_floor_failures),(2,1))
        self.assertEqual(upgraded.own_rounds,0)
        self.assertEqual(upgraded.evidence.listing_reference.rent,1600.)
        prior = VacancyDemand(1500.,0.,(0.,4.,4.))
        asks = [1400.,1700.]
        model,support = local_match_rates(prior,asks,1000.,(),np.array([1500.]),np.array([5.]),
            np.array([True]),5.,price_width=.08,quality_width=1.,prior_rounds=8,
            caps=np.array([1500.]),with_support=True)
        self.assertGreater(support[0],0)
        self.assertEqual(support[1],0.)
        self.assertTrue(np.all(np.diff(model.probability(np.arange(1000,2100,10))) <= 1e-12))

    def test_cap_bound_vs_slack_and_no_rent_during_reservation(self):
        u=self.unit("target",5.,protected=True)
        self.subject.stabilized=True
        u.available_from=0
        self.city.tenants["T"]=Tenant("T",10000.,.5,{})
        self.post(u,2,1400.,2)
        self.city.pending_moves=[PendingMove("T","origin",u.id,1400.,3)]
        settle_listing_round(self.city)
        self.assertTrue(self.city.posted_rents[2][u.id].matched)
        self.assertFalse(self.city.rental_history)
        self.city.month=3
        tx=Transactions(self.city,self.policy,lambda *a, **k: None,.01,240)
        move=self.city.pending_moves.pop()
        tx.move(move.tenant_id,u.id,1400.)
        r=self.city.rental_history[0]
        self.assertEqual((r.month,r.agreement_month,r.listing_spell_start,r.exposed_rounds),(3,2,2,1))
        self.assertTrue(r.uncapped_agreement)
        self.assertFalse(r.market_priced)  # Finite legal ceiling, but this rent was below it.
        self.assertEqual(self.market(4).peers("L","N",1.,"subject").deals.medians,(1400.,))

    def test_discount_arithmetic_and_infeasible_vacancy(self):
        v=1.07**(-1/12)
        differences=[1575.*(annuity(36,v)-annuity(d,v))-1500.*annuity(36,v) for d in (1,2)]
        self.assertEqual([round(x,2) for x in differences],[870.59,-686.75])
        self.post(self.unit("peer",5.),1,400.,1,False)
        f=self.appraisal(2).forecast(self.subject)
        self.assertLess(f.quote_ceiling,f.floor)
        self.assertIsNone(f.fresh_asking_rent)
        reserve = self.unit("reserve",0.)
        self.assertIsNone(self.appraisal(2).forecast(reserve).fresh_asking_rent)

    def test_batched_probabilities_match_the_original_estimator(self):
        p = self.cfg.pricing
        factors = np.cumprod([1.] + [1-cut for _, cut in p.markdown_milestones])
        rng = np.random.default_rng(2562)
        expected, requests = {}, []
        for i in range(18):
            size = (5, 17, 17)[i % 3]
            prices = rng.choice([1000., 1450., 1600.], size)
            grades = rng.uniform(1., 10., size)
            matched, capped = rng.random(size) < .35, rng.random(size) < .55
            rows = [PostedRent(7, str(j), "N", price, grade, matched=hit, cap_bound=cap)
                    for j, (price, grade, hit, cap) in enumerate(zip(prices, grades, matched, capped))]
            prior = VacancyDemand(1000.+i, i/50., (-1.+i/8, 3.5, 1.2), i/20.)
            asks, quality, lo, hi = (1350., 1700.), 2.+i/3., 1100., 1850.
            model, support = local_match_rates(prior, asks, lo, p.markdown_milestones,
                prices, grades, matched, quality, price_width=p.outcome_price_width,
                quality_width=p.outcome_quality_width, prior_rounds=p.outcome_prior_rounds,
                caps=np.where(capped, prices, np.inf), extra_knots=np.r_[lo,prices[(lo<prices)&(prices<hi)]],
                with_support=True)
            expected[i] = model, max(support)
            requests.append(condition_curves.CurveRequest(prior, condition_curves.Trials(rows),
                                                         quality, asks, lo, hi, factors))
        for kernel in (None, condition_curves.pool_rows):
            with self.subTest(native=bool(kernel)), patch.object(condition_curves, "pool_rows", kernel):
                fits, delivered = {}, []
                batch = condition_curves.CurveBatch(p)
                for i, job in enumerate(requests):
                    self.assertEqual(job.fit(p), expected[i])
                    batch.queue(fits, i, lambda job=job: job, lambda *fit: delivered.append(fit))
                batch.queue(fits, 0, lambda: self.fail("duplicate fit"), lambda *fit: delivered.append(fit))
                batch.finish()
                self.assertEqual(fits, expected)
                self.assertEqual(delivered, [*expected.values(), expected[0]])

    @unittest.skipIf(condition_curves.pool_rows is None, "optional native pricing kernel unavailable")
    def test_pooling_checks_buffer_shapes_and_formats(self):
        matrix = np.ones((2, 8))
        for bad in (matrix[0], matrix[:, ::2], matrix.astype(np.float32)):
            with self.assertRaises((ValueError, BufferError)):
                condition_curves.pool_rows(bad, matrix)
        with self.assertRaises(ValueError):
            condition_curves.pool_rows(matrix, np.ones((2, 7)))
        matrix.flags.writeable = False
        with self.assertRaises((ValueError, BufferError)):
            condition_curves.pool_rows(matrix, matrix)

    def test_portfolio_fits_preserve_profitable_choices_and_private_evidence(self):
        self.city.landlords["L"].information_score = .5
        eligible = []
        for i, owner in enumerate(("L","L","R","R")):
            u = self.unit(f"reserve{i}", 0., owner)
            u.reserve_stock = True
            u.initial_wear_age_months = 0 if i % 2 else 85
            u.reservation_profit_share = .10
            self.city.reserve_apartments[u.id] = self.city.apartments.pop(u.id)
            eligible.append((u,0))
        for i, (q, price) in enumerate(((4.,3500.), (5.,5200.), (8.,7000.), (10.,9000.))):
            u = self.unit(f"comp{i}", q, "R" if i % 2 else "L")
            self.post(u, 10, price, 10, False)
            self.post(u, 11, price, 10, True, capped=i==3)
            self.city.rental_history.append(RentalRecord(11,"T",u.id,"N",price,q,False,
                listing_spell_start=10, uncapped_agreement=i!=3, exposed_rounds=2))
        solo, bulk = self.appraisal(13), self.appraisal(13)
        solo_audit, bulk_audit = {}, {}
        expected = []
        for u, notice in eligible:
            solo.market.condition.successor_quotes.clear()
            expected.extend((opt, u.id) for opt in solo.projects(u, notice=notice, audit=solo_audit))
        self.assertTrue(expected)
        self.assertEqual(portfolio_investments(bulk, eligible, bulk_audit), expected)
        self.assertEqual(bulk_audit, solo_audit)
        self.assertNotEqual(solo_audit["reserve0",5.,5]["target_peer_rounds"],
                            solo_audit["reserve2",5.,5]["target_peer_rounds"])
        # Both reserves have the same location, condition and wear. Their owners
        # see different comparable outcomes. The annual batch must equal each
        # private scalar valuation, even when neither owner can pay the invoice.
        for owner in self.city.landlords.values():
            owner.cash = 0.
        annual = self.appraisal(13)
        audit = {}
        schedule = reserve_schedule(annual, audit)
        self.assertNotEqual(audit["reserve0", 5., 5]["incremental_pv"],
                            audit["reserve2", 5., 5]["incremental_pv"])
        for key, individual in solo_audit.items():
            cached = audit[key]
            self.assertEqual(cached.get("incremental_pv"), individual.get("incremental_pv"))
            self.assertEqual(cached["valuation_result"], individual["result"])
            self.assertEqual((cached["appraisal_month"], cached["available_cash"]), (13, 0.))
        self.assertEqual(len(schedule.targets), len(eligible))
        self.assertEqual(schedule.information_scores, {"L": .5, "R": 1.})
        self.assertEqual({row.target for row in schedule.targets["reserve0"]}, set(range(4, 11)))


if __name__ == "__main__":
    unittest.main()
