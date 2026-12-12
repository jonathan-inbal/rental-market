import math
import unittest
from dataclasses import replace

import numpy as np
from common import config, Simulation
from rental_abm.decisions import make_rules
from rental_abm.decisions.utility import IncomeSensitiveUtility
from rental_abm.decisions.valuation import FrozenForecast, minimum_ask
from rental_abm.entities import BuyoutIncomeStream


class MonthByMonthForecast(FrozenForecast):
    def can_prepare(self, tenant):
        return False


class PreparedForecastTests(unittest.TestCase):
    def test_opening_menu_uses_retirement_income_and_destination_tenure(self):
        cfg = config("free_market", commuting_enabled=True, monthly_nonhousing_expenses=300,
                     attachment_max_bonus=.5, neighborhood_attachment_max_bonus=.125)
        sim = Simulation(cfg)
        t = sim.city.tenants["T1"]
        t.retirement_month, t.retirement_ratio = 0, .5
        t.neighborhood_start_month = -80
        sim.city.leases[t.apartment_id].start_month = -40
        sim.city.apartments["A4"].neighborhood_id = sim.city.apartments[t.apartment_id].neighborhood_id
        options = [(t.apartment_id, 450.), ("A4", 450.), ("A6", 450.), ("A6", t.income * .6)]
        for utility in ("log_housing", "income_sensitive"):
            sim.rules = make_rules(replace(cfg, components=replace(cfg.components, utility=utility)))
            sim._refresh_neighborhoods(emit=False)
            ordinary = sim.rules.valuation
            direct = MonthByMonthForecast(ordinary.economy, ordinary.utility, ordinary.consumption)
            expected = [sim.value(t, uid, rent, _valuation=direct) for uid, rent in options]
            self.assertEqual(expected[-1], -math.inf)
            np.testing.assert_allclose(sim._initial_city_scores(t, options), expected, rtol=1e-13)

    def test_custom_utility_applies_in_opening_forecasts_and_settlement(self):
        class CustomPreference(IncomeSensitiveUtility):
            def with_income(self, tenant, consumption, quality, attributes, income):
                return quality * 3 if consumption > 0 else -math.inf

        cfg = config(horizon=1, annual_discount_rate=0)
        utility = CustomPreference(0.)
        sim = Simulation(cfg, rules=make_rules(cfg, utility=utility))
        tenant = sim.city.tenants["T1"]
        home = tenant.apartment_id
        expected = 3 * sim.city.apartments[home].quality
        self.assertEqual(list(sim._initial_city_scores(tenant, [(home, 400.)])), [expected])
        self.assertEqual(sim.value(tenant, home, 400.), expected)
        self.assertEqual(sim._settle()[tenant.id]["utility"], expected)

    def test_injected_budget_validates_assigned_leases_and_search_receives_full_menu(self):
        cfg = config(outside_option_mode="initial_average", tenant_information_rule="legacy")
        with self.assertRaisesRegex(ValueError, "Initial current-month consumption"):
            Simulation(cfg, rules=make_rules(cfg, consumption=lambda income, rent: -1.))
        sim = Simulation(cfg)
        sim.rules.search = lambda units, limit, rng, *, context: units[:1] if limit == "all" else []
        units = list(sim.city.apartments.values())
        self.assertEqual(sim._visible_units(sim.city.tenants["T1"], units, sim.search_rng,
                                            complete_legacy_search=True), units[:1])

    def test_bargaining_values_each_trial_payment_once(self):
        evaluated = []
        def value(payment):
            evaluated.append(payment)
            return math.log(payment - 20) if payment > 20 else -math.inf
        self.assertAlmostEqual(minimum_ask(value, math.log(30), 100), 50., places=6)
        self.assertEqual(len(evaluated), len(set(evaluated)))

    def simulation(self, utility):
        settings = config(outside_option_mode="initial_average", commuting_enabled=True,
                          coethnic_preference_strength=.3, attachment_max_bonus=.2,
                          horizon=12, buyout_payout_years=.25)
        settings = replace(settings, components=replace(settings.components, utility=utility))
        simulation = Simulation(settings)
        tenant = simulation.city.tenants["T1"]
        tenant.demographic_group = "A"
        tenant.buyout_income_streams = [
            BuyoutIncomeStream(400, 9, 13),
            BuyoutIncomeStream(600, 12, 17),
        ]
        tenant.head_age = 45
        simulation.city.month = 10
        simulation._refresh_neighborhoods(emit=False)
        return simulation, tenant

    def test_options_agree_with_month_by_month_across_payment_boundaries(self):
        for utility in ("income_sensitive", "log_housing"):
            simulation, tenant = self.simulation(utility)
            fast = simulation.rules.valuation
            scalar = MonthByMonthForecast(fast.economy, fast.utility, fast.consumption)
            prepared = {}
            for apartment_id in (tenant.apartment_id, "A6", None):
                for transfer in (0, 1000, 10000):
                    for rent in (950, tenant.income + 1):
                        with self.subTest(utility=utility, apartment=apartment_id, rent=rent, transfer=transfer):
                            simulation.rules.valuation = scalar
                            expected = simulation.value(tenant, apartment_id, rent, start_month=11, transfer=transfer)
                            simulation.rules.valuation = fast
                            actual = simulation.value(tenant, apartment_id, rent, start_month=11,
                                                      transfer=transfer, _prepared=prepared)
                            self.assertEqual(actual, expected)

    def test_later_payment_expiration_can_make_a_move_infeasible(self):
        simulation, tenant = self.simulation("income_sensitive")
        rent = tenant.income + 10
        self.assertGreater(tenant.income_at(11), rent)
        self.assertFalse(math.isfinite(simulation.value(tenant, "A6", rent, start_month=11)))

    def test_batched_vacant_values_match_scalar_at_each_payment_boundary(self):
        for utility in ("income_sensitive", "log_housing"):
            simulation, tenant = self.simulation(utility)
            forecast = simulation.rules.valuation.prepare(tenant, simulation.city, 11)
            options = [("A4", 950), ("A5", tenant.income + 1), ("A6", 1500)]
            for transfer in (0, 1000, 10000):
                expected = [forecast(rent, *simulation.bundle(apartment), apartment, transfer)
                            for apartment, rent in options]
                self.assertEqual(forecast.vacant_unit_values(options, transfer).tolist(), expected)

    def test_buyout_minimum_payment_matches_original_arithmetic(self):
        simulation, tenant = self.simulation("income_sensitive")
        fast = simulation.rules.valuation
        scalar = MonthByMonthForecast(fast.economy, fast.utility, fast.consumption)
        prepared = {}
        rent = tenant.income - 200

        def value(payment):
            return simulation.value(tenant, "A6", rent, start_month=11,
                                    transfer=payment, _prepared=prepared)

        stay = (value(0) + value(50000)) / 2
        actual = minimum_ask(value, stay, 50000)
        self.assertGreater(actual, 0)
        simulation.rules.valuation = scalar
        self.assertEqual(actual, minimum_ask(value, stay, 50000))

    def test_menu_crosses_matrix_blocks_and_preserves_discount_order(self):
        simulation, tenant = self.simulation("income_sensitive")
        rule = simulation.rules.valuation
        rule = replace(rule, economy=replace(rule.economy, horizon=240))
        prepared = rule.prepare(tenant, simulation.city, 11)
        sample = [("A4", 950.), ("A5", tenant.income + 1), ("A6", 1500.)]
        expected = [prepared(rent, *simulation.bundle(uid), uid, 1000.) for uid, rent in sample]
        np.testing.assert_array_equal(prepared.vacant_unit_values(sample * 200, 1000.), expected * 200)
