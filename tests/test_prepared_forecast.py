import math
import unittest
from dataclasses import replace

from common import config, Simulation
from rental_abm.decisions.valuation import FrozenForecast, minimum_ask
from rental_abm.entities import BuyoutIncomeStream


class MonthByMonthForecast(FrozenForecast):
    def can_prepare(self, tenant):
        return False


class PreparedForecastTests(unittest.TestCase):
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
