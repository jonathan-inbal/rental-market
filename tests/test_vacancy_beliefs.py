from dataclasses import replace
import unittest
from types import SimpleNamespace

import numpy as np

from common import ROOT
from rental_abm.entities import Landlord, Lease
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_market import comparable, Observation
from rental_abm.vacancy_beliefs import ComparableRents, VacancyDemand
from test_shared_landlord_profit import fixture


def prepared(rule):
    sim, unit = fixture()
    cfg = replace(sim.config, pricing=replace(sim.config.pricing, vacancy_belief_rule=rule))
    cfg.validate()
    sim.city.post_listing(unit, 2500.)
    appraisal = LandlordAppraisal(cfg, sim.city, sim.policy)
    appraisal.begin_month()
    return sim.city, unit, appraisal


class VacancyBeliefTests(unittest.TestCase):
    def test_access_and_comparable_reference(self):
        rows = [Observation(str(i), i, 500.*i) for i in range(1, 8)]
        index = ComparableRents(rows)
        for q in (1, 2.5, 7, 10):
            for u in ("1", "3", "7", "absent"):
                self.assertAlmostEqual(index.mean(u, q, 1, .1),
                                 comparable([r for r in rows if r.unit != u], q, 1, .1))

    def test_opening_paths_and_renewal_acceptance(self):
        _, unit, appraisal = prepared("adaptive_heuristic")
        f = appraisal.forecast(unit)
        d = f.vacancy_demand
        prices = np.array([d.anchor, 1.1*d.anchor])
        expected = d.probability(prices)
        self.assertGreater(expected[0], expected[1])
        self.assertGreater(expected[0], VacancyDemand(d.anchor, d.vacancy_gap+.1, d.weights).probability(prices[0]))
        path, _, wait = f.path(prices, 3, 0, 99)
        np.testing.assert_allclose(path.first, expected)
        np.testing.assert_allclose(path.later, expected)
        self.assertLess(wait[0], wait[1])
        _, other, fitted = prepared("fitted")
        self.assertIsNone(fitted.beliefs)
        np.testing.assert_allclose(f.probability(prices, f.model.renewal, 1500.),
                                   fitted.forecast(other).probability(prices, f.model.renewal, 1500.))

    def test_outcome_timing_fixed_control_and_replay_state(self):
        for rule,learn in (("adaptive_heuristic", True), ("fixed_heuristic", False)):
            city, unit, appraisal = prepared(rule)
            before = appraisal.forecast(unit).vacancy_demand
            obs = appraisal.beliefs.observe()
            result, = appraisal.beliefs.settle(obs)
            self.assertEqual((result["observed"], result["signed_or_reserved"]), (1, 0))
            self.assertEqual(before.weights, appraisal.forecast(unit).vacancy_demand.weights)
            weights = city.landlords["L"].vacancy_belief_weights
            if learn:
                self.assertLess(weights[0], before.weights[0])
            else:
                self.assertIsNone(weights)
            # Only a later decision snapshot sees the earlier round's update.
            city.month += 1
            appraisal.begin_month()
            self.assertEqual(appraisal.forecast(unit).vacancy_demand.weights, weights or before.weights)

    def test_price_and_vacancy_update_use_only_known_signals(self):
        city, _, appraisal = prepared("adaptive_heuristic")
        obs = {"L": (["A"], [(1., -0.2, -0.1)])}
        result, = appraisal.beliefs.settle(obs)
        # A failed high-ask, high-vacancy offer increases both penalties.
        self.assertGreater(result["price_weight_after"], 4.)
        self.assertGreater(result["vacancy_weight_after"], 4.)
        self.assertLess(result["intercept_after"], 0.)
        # A success with a large step cannot reverse either penalty's sign.
        city.leases["A"] = Lease("resident", "A", 2500., city.month, city.month+12)
        appraisal.beliefs.pricing = replace(appraisal.pricing, belief_learning_rate=1000.)
        result, = appraisal.beliefs.settle(obs)
        self.assertEqual(result["price_weight_after"], 0.)
        self.assertEqual(result["vacancy_weight_after"], 0.)

    def test_unlet_offers_reduce_next_renewal_equivalent(self):
        city, unit, appraisal = prepared("adaptive_heuristic")
        before = appraisal.forecast(unit)
        first = before.renewal(300., float("inf"), before.floor, 36)
        observations = appraisal.beliefs.observe()
        result, = appraisal.beliefs.settle(observations)
        self.assertEqual(result["observed_rate"], 0.)
        city.month += 1
        appraisal.begin_month()
        after = appraisal.forecast(unit)
        self.assertEqual(before.vacancy_demand.anchor, after.vacancy_demand.anchor)
        self.assertEqual(before.vacancy_demand.vacancy_gap, after.vacancy_demand.vacancy_gap)
        second = after.renewal(300., float("inf"), after.floor, 36)
        self.assertLess(second.replacement_profit, first.replacement_profit)
        self.assertLess(second.rent, first.rent)

    def test_known_outcomes_peer_access_and_withheld_quotes(self):
        city, a, appraisal = prepared("adaptive_heuristic")
        observer = Landlord("B", 0., ["b"], information_score=0.)
        city.landlords["B"] = observer
        b = replace(a, id="b", owner_id="B")
        city.apartments[b.id] = b
        appraisal.begin_month()
        obs = appraisal.beliefs.observe()
        self.assertEqual(obs["B"][0], ["b"])
        self.assertCountEqual(obs["L"][0], ["A", "b"])
        city.pending_moves = [SimpleNamespace(destination_id="A")]
        b.last_listing_month = None
        result = {r["landlord_id"]: r for r in appraisal.beliefs.settle(obs)}
        self.assertEqual(result["L"]["signed_or_reserved"], 1)
        self.assertEqual(result["L"]["censored"], 1)
        self.assertEqual(result["B"]["observed"], 0)
        self.assertEqual((city.landlords["L"].observed_listing_matches,city.landlords["L"].observed_reserved_matches),(1,1))
        self.assertEqual(appraisal.forecast(a).vacancy_demand.reserved_share,0.)
        city.month+=1
        appraisal.begin_month()
        self.assertEqual(appraisal.forecast(a).vacancy_demand.reserved_share,1.)
        city.pending_moves = []
        city.leases["A"] = Lease("resident", "A", 2500., city.month, city.month+12)
        self.assertEqual(next(appraisal.beliefs.settle(obs))["signed_or_reserved"], 1)
