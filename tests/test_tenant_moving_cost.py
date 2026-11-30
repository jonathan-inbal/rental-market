import math
import unittest
from dataclasses import replace

from common import config, Simulation
from rental_abm.decisions.valuation import FrozenForecast, annuity_payment
from rental_abm.entities import BuyoutIncomeStream


class DirectForecast(FrozenForecast):
    def can_prepare(self, tenant):
        return False


class TenantMovingCostTests(unittest.TestCase):
    def make_simulation(self, **overrides):
        economy = dict(annual_discount_rate=0, horizon=36, tenant_moving_cost_income_share=.2,
                       attachment_max_bonus=0, outside_option_mode="initial_average")
        economy.update(overrides)
        simulation = Simulation(config("free_market", **economy))
        simulation.city.month = 1
        return simulation, simulation.city.tenants["T1"]

    def without_cost(self, simulation):
        forecast = simulation.rules.valuation
        return replace(forecast, economy=replace(forecast.economy, tenant_moving_cost_income_share=0))

    def test_surcharge_is_income_based_and_limited_to_first_24_months(self):
        simulation, tenant = self.make_simulation()
        baseline = self.without_cost(simulation)
        for income in (4000, 8000):
            tenant.income = income
            rent = 1500
            with_cost = simulation.value(tenant, "A6", rent)
            without_cost = simulation.value(tenant, "A6", rent, _valuation=baseline)
            consumption = income-rent
            expense = .2*income/24
            expected = 24*(1-tenant.alpha)*math.log((consumption-expense)/consumption)
            self.assertAlmostEqual(with_cost-without_cost, expected, places=10)

    def test_repeat_lease_and_new_entrant_are_not_charged(self):
        simulation, resident = self.make_simulation()
        baseline = self.without_cost(simulation)
        prospect = simulation.city.tenants["T4"]
        for tenant, destination in ((resident, resident.apartment_id), (prospect, "A6")):
            self.assertEqual(simulation.value(tenant, destination, 1200),
                             simulation.value(tenant, destination, 1200, _valuation=baseline))
        simulation.city.month = 0
        self.assertEqual(simulation.value(resident, "A6", 1200),
                         simulation.value(resident, "A6", 1200, _valuation=baseline))

    def test_suburban_move_uses_resident_base_income_and_not_hypothetical_buyout(self):
        simulation, tenant = self.make_simulation(horizon=240, buyout_payout_years=20)
        baseline = self.without_cost(simulation)
        offer = 24000
        consumption = tenant.income + annuity_payment(offer, 240, 0) - simulation.outside_rent
        expense = .2*tenant.income/24
        expected = 24*(1-tenant.alpha)*math.log((consumption-expense)/consumption)
        changed = simulation.value(tenant, None, simulation.outside_rent, transfer=offer)
        previous = simulation.value(tenant, None, simulation.outside_rent, transfer=offer, _valuation=baseline)
        self.assertAlmostEqual(changed-previous, expected, places=9)

    def test_batched_and_direct_values_agree_across_amortization_and_payment_expirations(self):
        simulation, tenant = self.make_simulation(horizon=48, buyout_payout_years=1)
        forecast = simulation.rules.valuation
        tenant.buyout_income_streams = [BuyoutIncomeStream(400, 1, 9), BuyoutIncomeStream(150, 5, 30)]
        direct = DirectForecast(forecast.economy, forecast.utility, forecast.consumption)
        options = [("A4", 2000), ("A5", tenant.income-1), ("A6", tenant.income)]
        expected = [simulation.value(tenant, unit_id, rent, transfer=6000, _valuation=direct)
                    for unit_id, rent in options]
        prepared = forecast.prepare(tenant, simulation.city, 1)
        self.assertEqual(prepared.vacant_unit_values(options, transfer=6000).tolist(), expected)
        self.assertTrue(math.isfinite(expected[1]))
        self.assertEqual(expected[2], -math.inf)
        simulation.transactions.move(tenant.id, "A5", tenant.income-1)
        self.assertEqual(simulation.city.leases["A5"].rent, tenant.income-1)
        self.assertEqual(simulation.budget_consumption(tenant, tenant.income-1), 401)

    def test_invalid_cost_parameters_are_rejected(self):
        for invalid in (dict(tenant_moving_cost_income_share=-.1),
                        dict(tenant_moving_cost_income_share=float("inf")),
                        dict(tenant_moving_cost_months=0), dict(tenant_moving_cost_months=24.5)):
            with self.assertRaisesRegex(ValueError, "tenant_moving_cost"):
                config(**invalid).validate()
