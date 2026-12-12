"""Archive-only checks for the decision-component report."""
from contextlib import redirect_stdout
from io import StringIO
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from common import ROOT
sys.path.insert(0, str(ROOT / "scripts"))
from audit_utility_scale import audit


class UtilityAuditTests(unittest.TestCase):
    def test_fixed_anchors_retired_commute_and_reporting_window(self):
        with TemporaryDirectory() as directory:
            run = Path(directory)
            economy = dict(outside_option_mode="initial_average", monthly_nonhousing_expenses=300.,
                           utility_quality_reference=1., utility_attribute_reference=0.,
                           income_preference_sensitivity=1., commute_utility_strength=1.5,
                           commute_income_sensitivity=1., commuting_enabled=True)
            cfg = dict(economy=economy, run=dict(report_burn_in_months=120),
                       components=dict(utility="income_sensitive", consumption="income_budget"))
            (run / "config_resolved.json").write_text(json.dumps(cfg))
            initial = dict(outside_benchmark=dict(quality=4., attributes={"desirability": 5.}),
                           commute_times={"N": {"N": 10.}, "suburbs": {"N": 90.}})
            (run / "initial_state.json").write_text(json.dumps(initial))
            months = [120, 121]
            pd.DataFrame(dict(month=months, city_mean_income=3000., utility_income_reference=3000.,
                              suburbs_rent=1000.)).to_csv(run / "monthly.csv", index=False)
            pd.DataFrame(dict(month=months, apartment_id="U", neighborhood_id="N", quality=4.,
                              state="on_market", tenant_id="T", reserved=False, available_from=0,
                              asking_rent=None)).to_csv(run / "apartments.csv", index=False)
            pd.DataFrame(dict(month=months, neighborhood_id="N", desirability=5.)).to_csv(
                run / "neighborhoods.csv", index=False)
            utility = .5 * math.log(1800.) + .5 * math.log(4.) + .2 * 5.
            pd.DataFrame(dict(month=months, tenant_id="T", status="resident", theta="{'desirability': 0.2}",
                              apartment_id="U", alpha=.5, income=3000., consumption=1800., rent=900.,
                              utility=[-100., utility], annuity_income=0., commute_utility_penalty=0.,
                              suburbs_affinity=0., work_neighborhood_id="N", retirement_month=80)).to_csv(
                run / "tenants.csv", index=False)
            output = run / "audit"
            with redirect_stdout(StringIO()):
                audit(run, output, sample_size=1)
            result = json.loads((output / "summary.json").read_text())
            self.assertEqual(result["resident_months_verified"], 1)
            self.assertLess(result["max_reconstruction_error"], 1e-12)
            self.assertEqual(result["snapshot_months"], [121])
            commute = next(r for r in result["choice_sensitivity"] if r["term"] == "commute")
            self.assertEqual(commute["median_option_range"], 0.)
