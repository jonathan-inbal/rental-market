from dataclasses import replace
import json
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from common import config
from rental_abm.welfare import save_welfare, zero_utility_willingness_to_pay


class WelfareTests(unittest.TestCase):
    def test_inverse_recovers_the_zero_utility_rent(self):
        rent, income, alpha, spending = 1200., 4000., .35, 2.
        fixed_expenses = 300.
        consumption = income-rent-fixed_expenses
        for housing_term in (-15., -2., 1.):
            with self.subTest(housing_term=housing_term):
                coefficient = spending*(1-alpha)
                current_utility = coefficient*log(consumption)+housing_term
                maximum_rent = zero_utility_willingness_to_pay(rent, consumption, current_utility, alpha, spending)
                self.assertAlmostEqual(coefficient*log(income-maximum_rent-fixed_expenses)+housing_term, 0., places=10)
                self.assertEqual(maximum_rent > rent, current_utility > 0)

    def test_accounting_excludes_opening_allocations_and_departed_households(self):
        cfg = config(months=2)
        cfg = replace(cfg, economy=replace(cfg.economy, spending_utility_multiplier=2.))
        with TemporaryDirectory() as directory:
            path = Path(directory)
            pd.DataFrame([
                (0, "resident", "T1", 100., None, None, .5, 0, 0.),
                (1, "resident", "T1", 100., 20., log(2), .5, 0, 1.),
                (2, "migrated_out", "T1", None, None, None, .5, 0, 1.),
                (2, "resident", "T2", 50., 10., log(.5), .5, 1, 0.),
                (1, "migrated_out", "T3", None, None, None, .5, 0, 1.),
            ], columns=["month", "status", "tenant_id", "rent", "utility_consumption", "utility", "alpha", "arrival_month", "annuity_income"]).to_csv(
                path/"tenants.csv", index=False)
            pd.DataFrame([
                (1, "L1", 100., 10., 30., 2., 21.),
                (2, "L1", 50., 5., 0., 3., 0.),
            ], columns=["month", "landlord_id", "gross_rental_income", "operating_costs", "renovation_costs",
                        "turnover_costs", "buyout_payments"]).to_csv(path/"landlords.csv", index=False)
            events = [dict(event="buyout_completed", tenant_id="T1", month=1, payment=11.),
                      dict(event="buyout_completed", tenant_id="T3", month=1, payment=10.),
                      dict(event="buyout_offered", tenant_id="T2", month=2, payment=999.)]
            log_path = path/"events.jsonl"
            log_path.write_text("".join(json.dumps(ev) + "\n" for ev in events))
            totals = save_welfare(path, cfg)
            self.assertEqual(totals, dict(report_burn_in_months=0, report_first_month=1, report_last_month=2,
                                          report_month_count=2, resident_months=2, consumer_surplus=21., housing_consumer_surplus=0.,
                                          buyout_lump_sums_received=21., producer_surplus=99., landlord_profit=100.,
                                          landlord_cash_profit=79., social_surplus=120.))
            report = pd.read_csv(path/"tenant_surplus.csv").set_index("tenant_id")
            self.assertEqual(report.resident_months.to_dict(), {"T1": 1, "T2": 1, "T3": 0})
            self.assertEqual(report.consumer_surplus.to_dict(), {"T1": 21., "T2": -10., "T3": 10.})
            monthly = pd.read_csv(path/"monthly_surplus.csv").set_index("month")
            self.assertEqual(monthly.buyout_lump_sums_received.to_dict(), {1: 21., 2: 0.})
            self.assertEqual(monthly.resident_buyout_installments.to_dict(), {1: 1., 2: 0.})
            self.assertEqual(monthly.opening_residents_consumer_surplus.to_dict(), {1: 31., 2: 0.})
            self.assertEqual(monthly.entrants_consumer_surplus.to_dict(), {1: 0., 2: -10.})
            self.assertTrue(monthly.resident_months.eq(1).all())
            old = replace(cfg, economy=replace(cfg.economy, buyout_surplus_accounting="housing_only"))
            self.assertEqual(save_welfare(path, old)["social_surplus"], 99.)
            log_path.write_text(json.dumps(events[0]) + "\n")
            with self.assertRaisesRegex(ValueError, "reconcile"):
                save_welfare(path, cfg)
