from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from common import ROOT, Simulation, config
from rental_abm.config import load_config, load_saved_config
from rental_abm.decisions.valuation import FrozenForecast
from rental_abm.transactions import TransactionError


class MonthlyExpensesTests(unittest.TestCase):
    def test_budget_checks_for_new_leases_and_renewals(self):
        simulation = Simulation(config("free_market", monthly_nonhousing_expenses=300))
        tenant = simulation.city.tenants["T1"]
        limit = tenant.income - 300
        self.assertEqual(simulation.budget_consumption(tenant, limit-1), 1)
        with self.assertRaisesRegex(TransactionError, "spending budget"):
            simulation.transactions.move(tenant.id, "A6", limit)
        self.assertEqual(tenant.apartment_id, "A1")
        simulation.city.month = simulation.city.leases["A1"].next_review_month
        with self.assertRaisesRegex(TransactionError, "affordable"):
            simulation.transactions.renew("A1", limit)
        simulation.transactions.renew("A1", limit-1)
        self.assertEqual(simulation._settle()[tenant.id]["utility_consumption"], 1)

    def test_month_zero_and_move_forecasts_leave_the_same_budget(self):
        class ScalarForecast(FrozenForecast):
            def can_prepare(self, tenant):
                return False

        cfg = config("free_market", monthly_nonhousing_expenses=300, annual_discount_rate=0, horizon=2,
                     buyout_payout_years=1/6)
        simulation = Simulation(cfg)
        tenant = simulation.city.tenants["T1"]
        limit = tenant.income - 300
        options = [("A6", limit), ("A6", limit-100)]
        fast = simulation._initial_city_scores(tenant, options)
        self.assertEqual(list(fast), [simulation.value(tenant, unit, rent) for unit, rent in options])
        forecast = simulation.rules.valuation
        prepared = forecast.prepare(tenant, simulation.city, 1)
        self.assertEqual(prepared.vacant_unit_values(options).tolist(), fast.tolist())
        scalar = ScalarForecast(forecast.economy, forecast.utility, forecast.consumption)
        rescued = simulation.value(tenant, "A6", limit, transfer=100, start_month=1)
        self.assertTrue(math.isfinite(rescued))
        self.assertEqual(rescued, simulation.value(tenant, "A6", limit, transfer=100, start_month=1,
                                                   _valuation=scalar))

    def test_suburbs_spending_uses_household_income_after_expenses(self):
        cfg = config(outside_option_mode="initial_average", monthly_nonhousing_expenses=300, horizon=1,
                     annual_discount_rate=0)
        simulation = Simulation(cfg)
        tenant = simulation.city.tenants["T1"]
        benchmark = simulation.city.outside_benchmark
        remaining = tenant.income - simulation.outside_rent - 300
        expected = simulation.rules.utility(tenant, remaining, benchmark.quality, benchmark.attributes)
        self.assertEqual(simulation.value(tenant, None, simulation.outside_rent), expected)
        simulation.city.suburbs_rent = tenant.income - 300
        self.assertEqual(simulation.value(tenant, None, simulation.outside_rent), -math.inf)

    def test_default_and_archived_settings(self):
        path = ROOT/"configs/city_900_units_540_households_360_months.toml"
        cfg = load_config(path)
        self.assertEqual(cfg.economy.monthly_nonhousing_expenses, 300)
        for bad in (-1, True, math.inf, math.nan):
            with self.assertRaisesRegex(ValueError, "monthly_nonhousing_expenses"):
                replace(cfg, economy=replace(cfg.economy, monthly_nonhousing_expenses=bad)).validate()
        with TemporaryDirectory() as temp:
            settings = cfg.as_dict()
            del settings["economy"]["monthly_nonhousing_expenses"]
            (Path(temp)/"config_resolved.json").write_text(json.dumps(settings))
            self.assertEqual(load_saved_config(temp).economy.monthly_nonhousing_expenses, 0)
