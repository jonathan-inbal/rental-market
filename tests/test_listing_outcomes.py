"""Decision-date accounting for the switchable landlord pricing rules."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.listing_outcomes import local_match_rates, quick_comparable_count, settle_listing_round
from rental_abm.vacancy_beliefs import VacancyDemand
from test_shared_landlord_profit import fixture


class ListingOutcomeTests(unittest.TestCase):
    def test_quick_evidence_counts_different_units_at_the_actual_higher_rent(self):
        rows = [("a", 4., 1400., 3), ("a", 4., 1550., 1), ("b", 6., 1400., 2),
                ("c", 5., 1390., 1), ("d", 5., 1500., 4), ("e", 3., 1500., 1)]
        self.assertEqual(quick_comparable_count(rows, 5., 1400., 3), 2)

    def test_slow_then_fast_prices_get_separate_exposures_and_monotone_predictions(self):
        prior = VacancyDemand(1000., 0., (0.,4.,0.))
        asks = np.array([1100.]*6+[990.])
        y = np.array([0.]*6+[1.])
        demand = local_match_rates(prior,[990.,1100.],100.,(),asks,np.full(len(y),5.),y,5.,
                                   price_width=.01,quality_width=1.,prior_rounds=1.)
        self.assertGreater(demand.probability(990.), .74)
        self.assertLess(demand.probability(1100.), .1)
        self.assertLess(demand.probability(1500.), demand.probability(1100.))
        self.assertTrue(np.all(np.diff(demand.probability(np.linspace(900.,1200.,100))) <= 0.))

    def test_both_rules_use_only_visible_completed_rounds_and_respect_caps(self):
        for rule in ("copy_signed_comparable","three_quote_outcomes"):
            sim, unit = fixture(month=25)
            cfg = replace(sim.config, pricing=replace(sim.config.pricing,opening_decision_rule=rule))
            cfg.validate()
            sim.config = cfg
            sim.appraisal = LandlordAppraisal(cfg,sim.city,sim.policy)
            peer = replace(unit,id="peer",listing_start_month=18)
            sim.city.apartments[peer.id] = peer
            for month in range(18,25):
                sim.city.month = month
                sim.city.post_listing(peer, 1300. if month == 24 else 1500.)
                if month == 24:
                    sim.city.pending_moves = [SimpleNamespace(destination_id=peer.id,destination_rent=1300.)]
                settle_listing_round(sim.city)
            sim.city.pending_moves.clear()
            # A fresh same-month post has no observed outcome yet.
            sim.city.month = 25
            sim.city.post_listing(peer, 900.)
            f = sim.appraisal.forecast(unit)
            self.assertEqual(f.observed_rounds, 7)
            self.assertEqual(f.signed_comps, 1)
            if rule == "copy_signed_comparable":
                self.assertEqual(f.opening(f.floor).rent, 1300.)
            else:
                self.assertLessEqual(len(f.opening_candidates), 3)
                self.assertIn(sim.appraisal.opening(unit).rent, f.opening_candidates)
                self.assertTrue(all(f.floor <= p <= f.quote_ceiling for p in f.opening_candidates))
            sim.city.posted_rents[24][peer.id].cap_bound = True
            sim.appraisal.begin_month()
            self.assertEqual(sim.appraisal.forecast(unit).signed_comps, 0)
