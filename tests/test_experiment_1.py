"""Check the preset and reports on constructed ledgers, without running a city."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from common import ROOT
from rental_abm.config import STANDARD_TEST_SHARES
from rental_abm.storage import write_json

sys.path.insert(0, str(ROOT / "scripts"))
import run_experiment_1 as study


class ExperimentOneTests(unittest.TestCase):
    def test_settings_follow_the_standard_comparison(self):
        self.assertEqual(study.RATES, (.04, .06, .08, .10, .12))
        with TemporaryDirectory() as temp, redirect_stdout(StringIO()) as log, \
                patch.object(study.standard, "Simulation", side_effect=AssertionError("started a city")):
            study.main(["--dry-run", "--workers", "10", "--save-dir", temp])
            self.assertIn("25 runs", log.getvalue())
            self.assertIn("2 comparisons at once × 5 simulation workers", log.getvalue())
            self.assertEqual(list(Path(temp).iterdir()), [])
        for rate in study.RATES:
            parser, args, preset = study.standard.parse_experiment_args(study.comparison_args(rate, 5))
            cfg, shared = study.standard.comparison_config(parser, args)
            self.assertTrue(preset and shared)
            self.assertEqual(args.policy_shares, STANDARD_TEST_SHARES)
            self.assertEqual((cfg.run.seed, cfg.run.months, cfg.economy.immigration_rate), (73129, 360, rate))
            self.assertEqual(set(cfg.run.reassign_information_roles), {"tenant", "landlord"})
            for role in cfg.run.reassign_information_roles:
                for bound in ("min", "max"):
                    self.assertEqual(getattr(cfg.economy, f"{role}_information_{bound}"), .5)

    def test_grouped_bars_use_the_ledgers_and_both_windows_in_rate_order(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            meta = dict(seed=73129, months=360, report_burn_in_months=120, information_score=.5,
                        immigration_rates=study.RATES, stabilized_shares=STANDARD_TEST_SHARES,
                        comparisons={str(r): f"comparison_{r}" for r in study.RATES})
            write_json(root / "experiment.json", meta)
            for rate in study.RATES:
                batch = root / meta["comparisons"][str(rate)]
                batch.mkdir()
                write_json(batch / "experiment.json", dict(status="completed", base_seed=73129,
                           months=360, immigration_rate=rate, report_burn_in_months=120,
                           stabilized_shares=STANDARD_TEST_SHARES))
                rows = []
                for policy in reversed(STANDARD_TEST_SHARES):
                    (batch / policy).mkdir()
                    rows.append(dict(run_directory=policy, scenario=policy, seed=73129))
                    month = np.arange(1, 361)
                    cs = np.where(month <= 120, 1e9, np.where(month <= 240, 1e6, 2e6))
                    ps = (rate + STANDARD_TEST_SHARES[policy]) * 1e6
                    pd.DataFrame(dict(month=month, consumer_surplus=cs, producer_surplus=ps,
                                      social_surplus=cs+ps)).to_csv(batch / policy / "monthly_surplus.csv", index=False)
                pd.DataFrame(rows).to_csv(batch / "summary.csv", index=False)
            with patch.object(study, "ProcessPoolExecutor", side_effect=AssertionError("started workers")):
                study.main(["--report-only", temp])
            self.assertEqual(len(pd.read_csv(root / "summary.csv")), 25)
            for suffix, first, cs in (("", 121, 360e6), ("_final_120", 241, 240e6)):
                stem = root / "plots" / f"surplus_by_immigration{suffix}"
                table = pd.read_csv(stem.with_suffix(".csv"))
                self.assertEqual(table.immigration_rate.tolist(), np.repeat(study.RATES, 5).tolist())
                self.assertEqual(table.scenario.tolist(), ["free_market", "stabilized", "stabilized_full",
                                                          "buyout_reset_half", "buyout_reset"] * 5)
                self.assertTrue(table.first_month.eq(first).all() and table.last_month.eq(360).all())
                self.assertTrue(table.consumer_surplus.eq(cs).all())
                expected = (table.immigration_rate + table.scenario.map(STANDARD_TEST_SHARES)) * 1e6 * (361-first)
                np.testing.assert_allclose(table.producer_surplus, expected)
                np.testing.assert_allclose(table.social_surplus, expected + cs)
                for kind in (".png", ".pdf"):
                    self.assertGreater(stem.with_suffix(kind).stat().st_size, 0)
            rows = pd.read_csv(batch / "summary.csv")
            rows.iloc[:-1].to_csv(batch / "summary.csv", index=False)
            with self.assertRaisesRegex(ValueError, "one run per rate"):
                study.report(root)
