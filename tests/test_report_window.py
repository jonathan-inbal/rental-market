"""Reporting-only checks against saved histories spanning the default cutoff."""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from common import config
from rental_abm.report_window import burn_in_for_run, report_window
from rental_abm.reporting import comparison_row
from rental_abm.welfare import save_welfare


class ReportWindowTests(unittest.TestCase):
    def test_archive_starts_at_121_and_short_run_has_no_outcomes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            columns = ("resident_count apartment_count active_apartment_count occupied_count avg_rent_overall "
                       "avg_rent_stabilized avg_rent_unregulated market_rent suburbs_rent withdrawn_count "
                       "renovating_count average_quality new_lease_count buyouts_completed renovations_started "
                       "immigrant_entries exits mean_base_income").split()
            for horizon in (120, 122):
                months = list(range(1, horizon + 1))
                frame = pd.DataFrame({field: months for field in columns}).assign(month=months)
                frame.to_csv(path / "monthly.csv", index=False)
                pd.DataFrame(dict(month=months, producer_surplus=months, consumer_surplus=months,
                                  social_surplus=[2*m for m in months])).to_csv(path / "monthly_surplus.csv", index=False)
                for name, payload in dict(config_resolved=dict(run=dict(months=horizon, scenario="free_market", seed=1)),
                        initial_state=dict(leases={}, apartments={}), welfare_totals=dict(social_surplus=999999),
                        initialization_diagnostics=dict(initial_eligible_unit_count=0, initial_regulated_unit_count=0)).items():
                    (path / f"{name}.json").write_text(json.dumps(payload))
                self.assertEqual(burn_in_for_run(path), 120)
                row = comparison_row(path, 0.)
                if horizon == 120:
                    self.assertIsNone(row["social_surplus"])
                    self.assertIsNone(row["exits"])
                    self.assertTrue(pd.isna(row["final_mean_quality"]))
                    self.assertEqual(row["report_month_count"], 0)
                else:
                    self.assertEqual([row[k] for k in ("report_first_month","report_last_month","report_month_count")], [121,122,2])
                    self.assertEqual(row["exits"], 243)
                    self.assertEqual(row["final_mean_quality"], 122)
                    self.assertEqual(row["resident_base_income_change"], 1)
                    self.assertEqual(row["social_surplus"], 486)

    def test_buyout_transfers_and_individual_totals_respect_settlement_month(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            cfg = config(months=121)
            cfg = replace(cfg, run=replace(cfg.run, report_burn_in_months=120))
            pd.DataFrame(dict(month=[120,121], status=["resident"]*2, tenant_id=["old","new"],
                rent=[45,50], utility_consumption=[10,10], utility=[0.,0.], alpha=[.5,.5])).to_csv(path/"tenants.csv", index=False)
            pd.DataFrame(dict(month=[120,121], landlord_id=["L","L"], gross_rental_income=[45,50],
                operating_costs=[0,0], renovation_costs=[10,5], turnover_costs=[0,0],
                buyout_payments=[40,20])).to_csv(path/"landlords.csv", index=False)
            events = [dict(month=m, event="buyout_completed", tenant_id=t, payment=v)
                      for m,t,v in [(120,"old",40),(121,"new",20)]]
            (path/"events.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events))
            totals = save_welfare(path,cfg)
            self.assertEqual(totals["producer_surplus"],25)
            self.assertEqual(totals["consumer_surplus"],20)
            self.assertEqual(totals["social_surplus"],45)
            self.assertEqual(pd.read_csv(path/"tenant_surplus.csv").tenant_id.tolist(), ["new"])
            self.assertEqual(pd.read_csv(path/"landlord_profit.csv").buyout_payments.tolist(),[20])
            self.assertEqual(pd.read_csv(path/"monthly_surplus.csv").month.tolist(),list(range(1,122)))
            self.assertEqual(report_window(120,360)["report_month_count"],240)
