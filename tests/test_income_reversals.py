"""Nonmonotone income responses. These fixtures never advance the market."""
from dataclasses import replace
import math
import unittest
from unittest.mock import patch

import numpy as np
from scipy.optimize import brentq

from common import config, Simulation
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.decisions import make_rules
from rental_abm.decisions.bargaining import negotiate, split_surplus
from rental_abm.decisions.utility import QualityCurve
from rental_abm.decisions.valuation import annuity_factor, minimum_ask
from rental_abm.entities import BuyoutIncomeStream, Tenant
from rental_abm import income_inversion as inversion


class IncomeReversals(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(DEFAULT_CONFIG_PATH)
        self.e = self.cfg.economy
        self.rules = make_rules(self.cfg)
        self.rules.utility.set_reference(6000., 1., {})
        self.tenant = Tenant("T", 3000., .8, {})
        self.forecast = self.rules.valuation.prepare(self.tenant, None, 1)
        self.a = annuity_factor(self.e.buyout_payout_months, self.e.monthly_discount_rate)
        self.bid = 5000 * self.a

    def value(self, payment):
        return self.forecast(2500., 1., {}, None, payment)

    def test_quality_setting_has_its_full_effect_and_archives_remain_readable(self):
        self.assertEqual(self.e.quality_weight_rule, "preference")
        settings = vars(self.e).copy()
        initial = {"commute_times": {"suburbs": {"core": 90.}}}
        for strength in (3., 4.):
            settings["quality_utility_strength"] = strength
            curve = QualityCurve.from_archive(settings, initial)
            self.assertAlmostEqual(curve.amplitude(.35), strength * .35)
            gain = curve.contribution(7., .35, 0., 1.) - curve.contribution(3., .35, 0., 1.)
            self.assertAlmostEqual(gain, .4 * strength * .35)
        settings.pop("quality_weight_rule")
        old = QualityCurve.from_archive(settings, initial)
        self.assertLess(old.amplitude(.35), .35 * 3.)
        self.assertEqual(QualityCurve.from_settings(settings).amplitude(.35), .35 * 4.)

    def test_full_offer_fails_but_narrow_window_around_analytical_peak_is_valid(self):
        # For this branch dU/dY = k/(Y-2800) - m/Y. The root is a maximum.
        m = .8 * 1.5 / math.log(2.)
        peak = (2800 * m/(m-.4) - 3000) * self.a
        cuts = self.forecast.payment_breakpoints(2500., 1., {}, None, self.bid)
        self.assertAlmostEqual(cuts[0], peak, places=6)
        stay = self.value(peak) - 2.e-6
        self.assertLess(max(self.value(0.), self.value(self.bid)), stay)
        ask, payment, interval = negotiate(self.value, stay, self.bid, cuts, split_surplus, self.e, None)
        expected = brentq(lambda p: self.value(p)-stay, 0., peak)
        self.assertAlmostEqual(ask, expected, places=5)
        self.assertLess(ask, payment)
        self.assertLess(payment, self.bid)
        self.assertGreater(self.value(payment), stay+self.e.utility_tolerance)
        self.assertAlmostEqual(payment, sum(interval)/2)
        self.assertIsNone(minimum_ask(self.value, self.value(peak)+1.e-6, self.bid, breakpoints=cuts))

    def test_disconnected_acceptance_and_infeasible_low_offers(self):
        def value(p):
            return -math.inf if p <= 10 else (p-20)*(p-40)*(p-90)
        cuts = (30., 70.)
        ask, payment, interval = negotiate(value, 0., 100., cuts, split_surplus, self.e, None)
        self.assertAlmostEqual(ask, 20., places=6)
        self.assertLess(value(60.), 0.)
        self.assertAlmostEqual(payment, 30., places=6)
        self.assertGreater(value(payment), 0.)
        self.assertLess(interval[1], 41.)
        # Where the usual split is acceptable it still uses the full ceiling.
        _, payment, interval = negotiate(value, 0., 200., cuts, split_surplus, self.e, None)
        self.assertAlmostEqual(payment, 110., places=6)
        self.assertIsNone(interval)

    def test_preexisting_stream_ending_mid_lease(self):
        self.tenant.buyout_income_streams = [BuyoutIncomeStream(160., 0, 7)]
        cuts = self.forecast.payment_breakpoints(2500., 1., {}, None, self.bid)
        stay = self.value(560*self.a) - .05
        expected = brentq(lambda p: self.value(p)-stay, 0., 560*self.a)
        self.assertAlmostEqual(minimum_ask(self.value, stay, self.bid, breakpoints=cuts), expected, places=5)

    def test_search_finds_a_smaller_offering_and_reserves_the_destination(self):
        cfg = config(quality_utility_rule="centered", spending_utility_multiplier=2.,
                     monthly_nonhousing_expenses=300., horizon=12, buyout_no_deal="ordinary_choice",
                     buyout_payout_years=20., tenant_moving_cost_income_share=0.,
                     neighborhood_attachment_max_bonus=0.)
        sim = Simulation(replace(cfg, components=replace(cfg.components, utility="income_sensitive")))
        sim.city.month = 1
        t = sim.city.tenants["T1"]
        t.income, t.alpha, t.theta, t.quality_center_offset = 3000., .8, {}, 0.
        t.suburbs_affinity = -100.
        sim.rules.utility.quality_curve = self.rules.utility.quality_curve
        sim.rules.utility.set_reference(6000., 1., {})
        sim.city.apartments["A1"].quality = 1.
        sim.city.landlords[sim.city.apartments["A1"].owner_id].cash = 1.e6
        target = sim.city.apartments["A4"]
        target.quality, target.asking_rent = 1., 2500.
        sim._visible_units = lambda *args, **kwargs: [target]
        sim._ordinary_choices(set(), {"T1": (self.bid, 2350.)})
        deal, = sim.city.pending
        self.assertEqual(deal.destination_id, "A4")
        self.assertEqual(deal.bid, self.bid)
        self.assertLess(deal.payment, deal.bid)
        event = next(ev for ev in sim.events if ev["event"] == "buyout_evaluated")
        self.assertLess(event["offered_move_value"], event["stay_value"])
        self.assertGreater(self.value(deal.payment), event["stay_value"])
        self.assertIn("bargaining_interval", event)

    def test_welfare_uses_first_crossing_from_actual_income_in_both_directions(self):
        fields = (.4, 0., 0., 0., 6000., 1., 1., 300., 2500.,
                  1., 2.5, 1.5/math.log(2.), 1/math.log(1.5), math.log(2.), 2.4, 2.)
        terms = tuple(np.full(4, x) for x in fields)
        actual = np.array([200., 840., 840., 520.])
        target = inversion._utility(terms, np.full(4, 500.))
        target[2] = inversion._utility(terms, actual)[2]
        target[3] = inversion._utility(terms, np.full(4, 700.))[3]
        with patch.object(inversion, "spending_hint", return_value=np.full(4, 1.e6)):
            result = inversion.spending_for_utility(terms, target, actual)
        np.testing.assert_allclose(result, [500., 500., 840., 700.], atol=1e-8)
        np.testing.assert_allclose(inversion._utility(terms, result), target, atol=1e-12)

    def test_welfare_preserves_log_spending_near_affordability_boundary(self):
        fields = (.05, 0., 0., 0., 6000., 1., 1., 300., 2500.,
                  1., 2.5, 1.5/math.log(2.), 1/math.log(1.5), math.log(2.), 2.9, 2.)
        terms = tuple(np.array([x]) for x in fields)
        goal = inversion._utility(terms, np.array([1.e-35]))
        result = inversion.spending_for_utility(terms, goal, np.array([500.]))
        np.testing.assert_allclose(inversion._utility(terms, result), goal, atol=1e-12, rtol=0)
