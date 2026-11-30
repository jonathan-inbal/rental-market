from dataclasses import replace
from math import isclose, isfinite, log
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import json

import pandas as pd

from common import Simulation, config
from rental_abm.decisions.valuation import annuity_factor
from rental_abm.entities import BuyoutIncomeStream
from rental_abm.welfare import save_welfare, willingness_to_pay


class OpeningIncomeReferenceTests(unittest.TestCase):
    def test_income_reference_tracks_inflation_and_not_resident_income(self):
        cfg = config(income_reference_mode="initial", inflation_rate=.04, income_inflation_enabled=False,
                     neighborhood_income_effect=2., commuting_enabled=True)
        cfg = replace(cfg, components=replace(cfg.components, utility="income_sensitive"))
        simulation = Simulation(cfg)
        city = simulation.city
        opening = city.current_mean_income
        self.assertEqual(city.initial_mean_income, opening)
        self.assertEqual(simulation.rules.utility.income_reference, opening)
        city.month = 12
        for resident in city.tenants.values():
            resident.income *= 1.2
        simulation._refresh_neighborhoods(emit=False)
        self.assertAlmostEqual(city.current_mean_income, opening * 1.2)
        self.assertAlmostEqual(city.utility_income_reference, opening * 1.04)
        self.assertEqual(simulation.rules.utility.income_reference, city.utility_income_reference)
        self.assertEqual(city.initial_mean_income, opening)
        for neighborhood in city.neighborhoods.values():
            if neighborhood.mean_income and neighborhood.base_desirability is not None:
                self.assertAlmostEqual(neighborhood.income_adjustment,
                                       2 * log(neighborhood.mean_income / city.utility_income_reference))


class SuburbsWelfareTests(unittest.TestCase):
    def test_reservation_utility_matches_one_month_of_the_suburban_option(self):
        cfg = config(outside_option_mode="initial_average", income_reference_mode="initial",
                     monthly_nonhousing_expenses=300., commuting_enabled=True, horizon=1,
                     coethnic_preference_strength=.3, attachment_max_bonus=.5)
        cfg = replace(cfg, components=replace(cfg.components, utility="income_sensitive"))
        simulation = Simulation(cfg)
        tenant = simulation.city.tenants["T1"]
        tenant.suburbs_affinity = -.3
        tenant.demographic_group = "A"
        actual, spending = simulation._monthly_suburbs_utility(tenant)
        self.assertEqual(spending, tenant.income - simulation.outside_rent - 300)
        expected = simulation.value(tenant, None, simulation.outside_rent)
        self.assertAlmostEqual(actual * annuity_factor(1, cfg.economy.monthly_discount_rate), expected)

    def test_cheaper_suburbs_use_actual_income_and_buyout_payments(self):
        cfg = config(outside_option_mode="initial_average", monthly_nonhousing_expenses=300,
                     horizon=1, annual_discount_rate=0, buyout_payout_years=20)
        simulation = Simulation(cfg)
        simulation.city.suburbs_rent = 4600
        tenant = simulation.city.tenants["T1"]
        tenant.income = 9000
        self.assertGreater(simulation.budget_consumption(tenant, 6000), 0)
        utility, spending = simulation._monthly_suburbs_utility(tenant)
        self.assertEqual(spending, 4100)
        self.assertTrue(isfinite(utility))

        tenant.income = 4500
        self.assertEqual(simulation._monthly_suburbs_utility(tenant), (float("-inf"), -400))
        with_offer = simulation.value(tenant, None, simulation.outside_rent, transfer=240000)
        tenant.buyout_income_streams = [BuyoutIncomeStream(1000, 0, 240)]
        utility, spending = simulation._monthly_suburbs_utility(tenant)
        self.assertEqual(spending, 600)
        self.assertAlmostEqual(utility, with_offer)
        simulation.city.month = 240
        self.assertEqual(simulation._monthly_suburbs_utility(tenant), (float("-inf"), -400))

    def test_inverse_can_give_negative_surplus_or_the_affordability_ceiling(self):
        rent, spending, utility, alpha, multiplier = 1200., 2500., 10., .35, 2.
        for reservation in (9., 10., 11.):
            wtp = willingness_to_pay(rent, spending, utility, reservation, alpha, multiplier)
            new_spending = spending + rent - wtp
            self.assertAlmostEqual(utility + multiplier*(1-alpha)*log(new_spending/spending), reservation)
        self.assertEqual(willingness_to_pay(rent, spending, utility, float("-inf"), alpha, multiplier), 3700.)

    def test_welfare_separates_infeasible_suburbs_and_actual_landlord_cash(self):
        cfg = config(months=1, spending_utility_multiplier=2., surplus_utility_reference="suburbs")
        with TemporaryDirectory() as scratch:
            path = Path(scratch)
            pd.DataFrame([
                (1, "resident", "T1", 200., 100., log(2), .5, 0., 150.),
                (1, "resident", "T2", 150., 50., log(3), .5, None, -100.),
            ], columns=["month", "status", "tenant_id", "rent", "utility_consumption", "utility", "alpha",
                        "suburbs_utility", "suburbs_spending"]).to_csv(path/"tenants.csv", index=False)
            pd.DataFrame([
                (1, "L1", 350., 100., 50., 20., 30.),
            ], columns=["month", "landlord_id", "gross_rental_income", "operating_costs", "renovation_costs",
                        "turnover_costs", "buyout_payments"]).to_csv(path/"landlords.csv", index=False)
            report = path/"recalculated"
            (path/"events.jsonl").write_text(json.dumps(dict(event="buyout_completed", tenant_id="T2", month=1, payment=30.)) + "\n")
            totals = save_welfare(path, cfg, output_dir=report)
            self.assertEqual(totals["consumer_surplus"], 130.)
            self.assertEqual(totals["housing_consumer_surplus"], 100.)
            self.assertEqual(totals["consumer_surplus_with_affordable_suburbs"], 50.)
            self.assertEqual(totals["unaffordable_suburbs_months"], 1)
            self.assertEqual(totals["producer_surplus"], 270.)
            self.assertEqual(totals["landlord_cash_profit"], 150.)
            self.assertEqual(totals["social_surplus"], 400.)
            self.assertFalse((path/"monthly_surplus.csv").exists())
            self.assertEqual(pd.read_csv(report/"landlord_profit.csv").loc[0, "producer_surplus"], 270.)
            self.assertEqual(pd.read_csv(report/"monthly_surplus.csv").loc[0, "producer_surplus"], 270.)
