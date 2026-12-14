from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from matplotlib import pyplot as plt

from rental_abm.config import SCENARIOS, STANDARD_TEST_SHARES
from rental_abm.plotting import save_figure
from rental_abm.sweep_reporting import SUMMARY_PLOTS, plot_sweep, save_cumulative_surplus_tables, save_sweep_reports, save_surplus_matrices, save_welfare_surface
from rental_abm.welfare import PRODUCER_SURPLUS_BASIS


class SweepReportingTests(unittest.TestCase):
    def test_single_buyout_surface_keeps_both_welfare_windows(self):
        rates, scores = [.03, .05, .07, .09, .11, .13], [.2, .4, .6, .8, 1.]
        meta = dict(months=360, report_burn_in_months=120, seed=73129, scenarios=["buyout_reset"],
                    stabilized_shares={"buyout_reset": 1.}, immigration_rates=rates, information_scores=scores)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            rows = []
            for rate in rates:
                for score in scores:
                    name = f"case_{len(rows)}"
                    (folder / name).mkdir()
                    rows.append(dict(run_directory=name, scenario="buyout_reset", seed=73129,
                                     immigration_rate=rate, information_score=score))
                    t = np.arange(1, 361)
                    cs = np.where(t <= 120, 1e9, np.where(t <= 240, 1., 2.))
                    ps = 100*rate + score
                    pd.DataFrame(dict(month=t, consumer_surplus=cs, producer_surplus=ps,
                                      social_surplus=cs+ps)).to_csv(folder / name / "monthly_surplus.csv", index=False)
            def verify_curves(fig, output, **kwargs):
                if output.name.startswith("welfare_curves"):
                    first, second = fig.axes
                    self.assertEqual(first.get_ylim(), second.get_ylim())
                    self.assertEqual(len(first.lines), len(rates))
                    self.assertEqual(len(second.lines), len(scores))
                    recent = output.name.endswith("_final_120")
                    cs, n = (240, 120) if recent else (360, 240)
                    for line, rate in zip(first.lines, rates, strict=True):
                        self.assertEqual(line.get_label(), f"{rate:.0%}")
                        np.testing.assert_array_equal(line.get_xdata(), scores)
                        expected = cs + n * (100*rate + np.array(scores))
                        np.testing.assert_allclose(line.get_ydata(), expected / 1e6)
                    for line, score in zip(second.lines, scores, strict=True):
                        self.assertEqual(line.get_label(), f"{score:.0%}")
                        np.testing.assert_array_equal(line.get_xdata(), rates)
                        expected = cs + n * (100*np.array(rates) + score)
                        np.testing.assert_allclose(line.get_ydata(), expected / 1e6)
                return save_figure(fig, output, **kwargs)

            with patch("rental_abm.sweep_reporting.save_figure", side_effect=verify_curves):
                save_welfare_surface(pd.DataFrame(rows[::-1]), folder, meta)
            for suffix, start, count, cs in [("", 121, 240, 360), ("_final_120", 241, 120, 240)]:
                data = pd.read_csv(folder / f"welfare_surface{suffix}.csv")
                self.assertEqual(len(data), 30)
                self.assertTrue(data.first_month.eq(start).all() and data.last_month.eq(360).all())
                expected = cs + count*(100*data.immigration_rate + data.information_score)
                np.testing.assert_allclose(data.social_surplus, expected)
                for fmt in ("pdf", "png"):
                    self.assertTrue((folder / f"welfare_surface{suffix}.{fmt}").is_file())
                    for chart in ("welfare_by_information", "welfare_by_immigration", "welfare_curves"):
                        self.assertTrue((folder / "plots" / f"{chart}{suffix}.{fmt}").is_file())

    def test_three_policy_surface_uses_verified_ledgers_and_a_common_welfare_scale(self):
        rates, scores = [.05, .06, .07, .08, .09], [.25, .5, .75, 1.]
        shares = dict(free_market=0., stabilized=.5, buyout_reset=1.)
        meta = dict(response_surface=True, seed=73129, months=360, report_burn_in_months=120,
                    scenarios=list(shares), stabilized_shares=shares, immigration_rates=rates, information_scores=scores)
        records, expected = [], {}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for n, policy in enumerate(shares):
                for i, rate in enumerate(rates):
                    for j, score in enumerate(scores):
                        folder = root / f"{policy}_{i}_{j}"
                        folder.mkdir()
                        amount = 10000*(n-1) + 500*i + 100*j
                        ledger = pd.DataFrame(dict(month=range(120, 361), consumer_surplus=amount-123,
                                                   producer_surplus=123, social_surplus=amount))
                        ledger.loc[0, ["consumer_surplus", "social_surplus"]] += 9e9
                        ledger.to_csv(folder/"monthly_surplus.csv", index=False)
                        records.append(dict(seed=73129, scenario=policy, immigration_rate=rate,
                                            information_score=score, run_directory=folder.name))
                        expected[policy, rate, score] = 240*amount
            summary = pd.DataFrame(records[::-1])

            def check_figure(fig, path, **kwargs):
                self.assertEqual([a.get_title() for a in fig.axes],
                                 ["Free market", "50% stabilized, no buyouts", "100% stabilized, buyouts + resets"])
                first = fig.axes[0]
                for ax in fig.axes:
                    np.testing.assert_array_equal(ax.get_xticks(), scores)
                    np.testing.assert_array_equal(ax.get_yticks(), np.array(rates)*100)
                    self.assertEqual(ax.get_zlim(), first.get_zlim())
                    self.assertIs(ax.collections[0].norm, first.collections[0].norm)
                return save_figure(fig, path, **kwargs)

            # Exercise the sweep's real report entry point. Other figures have their own tests.
            with (patch("rental_abm.sweep_reporting.plot_sweep"),
                  patch("rental_abm.sweep_reporting.save_surplus_matrices"),
                  patch("rental_abm.sweep_reporting.save_cumulative_surplus_tables"),
                  patch("rental_abm.sweep_reporting.save_figure", side_effect=check_figure)):
                save_sweep_reports(summary, root, meta, batch_plots=False)
            data = pd.read_csv(root/"welfare_surface.csv")
            self.assertTrue(data.first_month.eq(121).all() and data.last_month.eq(360).all())
            self.assertEqual(data.set_index(["scenario", "immigration_rate", "information_score"]).social_surplus.to_dict(), expected)
            self.assertTrue((root/"welfare_surface.png").read_bytes().startswith(b"\x89PNG"))
            self.assertTrue((root/"welfare_surface.pdf").read_bytes().startswith(b"%PDF"))
            for invalid in (summary.iloc[1:], pd.concat([summary, summary.iloc[[0]]])):
                with self.assertRaisesRegex(ValueError, "exactly one run"):
                    save_welfare_surface(invalid, root, meta)

    def test_standard_grid_labels_both_coverages_in_all_five_welfare_matrices(self):
        original = self.summary[self.summary.scenario.eq("free_market")]
        frame = pd.concat([original.assign(scenario=policy) for policy in STANDARD_TEST_SHARES])
        manifest = dict(immigration_rates=self.rates, information_scores=self.scores, months=600,
                        stabilized_shares=STANDARD_TEST_SHARES, surplus_utility_reference="suburbs")
        matrix_titles = []

        def capture(fig, path):
            if path.name == "social_surplus_matrix":
                matrix_titles.extend(ax.get_title() for ax in fig.axes if ax.images)
            plt.close(fig)

        with TemporaryDirectory() as temp, patch("rental_abm.sweep_reporting.save_figure", side_effect=capture):
            root = Path(temp)
            save_sweep_reports(frame, root, manifest)
            for policy in STANDARD_TEST_SHARES:
                matrix = pd.read_csv(root / "surplus" / f"social_surplus_{policy}.csv", index_col=0)
                self.assertEqual(matrix.shape, (len(self.scores), len(self.rates)))
        self.assertEqual(set(matrix_titles), {"Free market", "50% stabilized, no buyouts", "100% stabilized, no buyouts",
                                               "50% stabilized, buyouts + resets", "100% stabilized, buyouts + resets"})

    def test_full_stabilization_and_reset_control_are_in_tables_matrices_and_figures(self):
        original = self.summary[self.summary.scenario.eq("stabilized")]
        summary = pd.concat([original.assign(scenario=name) for name in ("stabilized_full", "vacancy_reset")])
        manifest = dict(immigration_rates=self.rates, information_scores=self.scores, months=600,
                        surplus_utility_reference="suburbs", stabilized_shares={"stabilized_full": 1., "vacancy_reset": 1.})
        lines = []
        def capture(fig, path):
            if path.name == "final_rent":
                lines.extend(line.get_label() for line in fig.axes[0].lines)
            plt.close(fig)
        with TemporaryDirectory() as scratch, patch("rental_abm.sweep_reporting.save_figure", side_effect=capture):
            root = Path(scratch)
            save_sweep_reports(summary, root, manifest)
            self.assertEqual(set(pd.read_csv(root/"cumulative_surplus.csv").scenario), set(summary.scenario))
            for scenario in summary.scenario.unique():
                self.assertTrue((root/"surplus"/f"social_surplus_{scenario}.csv").exists())
        self.assertEqual(set(lines), {"100% stabilized, no buyouts", "Vacancy resets without buyouts"})

    def test_welfare_surface_uses_information_x_immigration_y_and_window_total_z(self):
        rates, scores = [.05, .11], [.2, .8]
        meta = dict(report_burn_in_months=0, immigration_rates=rates, information_scores=scores, surplus_window=[2, 3],
                    seed=12, scenario="buyout_reset", stabilized_share=1.)
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            records = []
            for i, rate in enumerate(rates):
                for j, score in enumerate(scores):
                    folder = root / f"cell_{i}_{j}"
                    folder.mkdir()
                    amount = (1 + 10*i + j) * 1e6
                    pd.DataFrame(dict(month=[1, 2, 3], consumer_surplus=[9e9, -1, 1],
                                      producer_surplus=[0, amount, amount],
                                      social_surplus=[9e9, amount-1, amount+1])).to_csv(folder/"monthly_surplus.csv", index=False)
                    records.append(dict(run_directory=folder.name, seed=12, scenario="buyout_reset",
                                        immigration_rate=rate, information_score=score))
            runs = pd.DataFrame(records[::-1])
            with patch("mpl_toolkits.mplot3d.axes3d.Axes3D.plot_surface", autospec=True) as surface:
                save_welfare_surface(runs, root, meta)
                _, x, y, z = surface.call_args.args
                self.assertEqual(x.tolist(), [[.2, .8], [.2, .8]])
                self.assertEqual(y.tolist(), [[5, 5], [11, 11]])
                self.assertEqual(z.tolist(), [[2, 4], [22, 24]])
            with self.assertRaises(ValueError):
                save_welfare_surface(runs.iloc[1:], root, meta)

    def setUp(self):
        self.rates = [.01, .03, .07]
        self.scores = [.25, 1.]
        rows = []
        for policy_index, policy in enumerate(SCENARIOS):
            for score in self.scores:
                for rate in self.rates:
                    value = policy_index + score + 100*rate
                    rows.append(dict(scenario=policy, immigration_rate=rate, information_score=score, months=600,
                                     consumer_surplus=value*1_000_000, social_surplus=value*2_000_000,
                                     landlord_cash_profit=value*1_000_000,
                                     **{fields[0]: value for fields in SUMMARY_PLOTS.values()}))
        self.summary = pd.DataFrame(rows)

    def test_immigration_on_x_axis_and_information_in_panel_titles(self):
        def check_figure(fig, output):
            self.assertEqual(len(fig.axes), 2)
            for score, panel in zip(self.scores, fig.axes):
                self.assertEqual(panel.get_title(loc="left"), f"{100*score:g}% information")
                for policy_index, line in enumerate(panel.lines):
                    self.assertEqual(list(line.get_xdata()), self.rates)
                    self.assertEqual(list(line.get_ydata()), [policy_index + score + 100*r for r in self.rates])
            plt.close(fig)

        with patch("rental_abm.sweep_reporting.save_figure", side_effect=check_figure) as save:
            plot_sweep(self.summary, Path("plots"), self.rates, self.scores)
        self.assertEqual(save.call_count, len(SUMMARY_PLOTS))

    def test_social_surplus_matrix_values_and_orientation(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            save_surplus_matrices(self.summary, root, self.rates, self.scores)
            for scenario in SCENARIOS:
                csv = root / "surplus" / f"social_surplus_{scenario}.csv"
                actual = pd.read_csv(csv, index_col="Information score")
                self.assertEqual(list(actual.columns), ["1%", "3%", "7%"])
                self.assertEqual(list(actual.index), ["25%", "100%"])
                expected = self.summary[self.summary.scenario.eq(scenario)].pivot(
                    index="information_score", columns="immigration_rate", values="social_surplus")
                expected.index = actual.index
                expected.columns = actual.columns
                pd.testing.assert_frame_equal(actual, expected, check_dtype=False)
            self.assertTrue((root/"plots"/"social_surplus_matrix.png").read_bytes().startswith(b"\x89PNG"))
            self.assertTrue((root/"plots"/"social_surplus_matrix.pdf").read_bytes().startswith(b"%PDF"))

    def test_standard_reports_use_producer_surplus_in_cumulative_tables(self):
        manifest = dict(immigration_rates=self.rates, information_scores=self.scores, months=600,
                        surplus_utility_reference="suburbs", producer_surplus_basis=PRODUCER_SURPLUS_BASIS,
                        stabilized_shares=dict(free_market=0., stabilized=.5, buyout_reset=1.))
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            summary = self.summary.assign(
                producer_surplus=self.summary.landlord_cash_profit+500,
                social_surplus=self.summary.social_surplus+500)
            save_sweep_reports(summary, root, manifest)
            totals = pd.read_csv(root/"cumulative_surplus.csv")
            self.assertEqual(len(totals), len(self.summary))
            self.assertTrue(totals.months.eq(480).all())
            self.assertTrue((totals.consumer_surplus + totals.producer_surplus).eq(totals.total_social_surplus).all())
            self.assertEqual(sorted(totals.producer_surplus), sorted(summary.producer_surplus))
            for prefix in ("01", "03", "07"):
                self.assertTrue((root/"plots"/f"cumulative_surplus_{prefix}pct.png").is_file())
                self.assertTrue((root/"plots"/f"cumulative_surplus_{prefix}pct.pdf").is_file())

    def test_archived_reports_use_the_saved_accounting_basis(self):
        manifest = dict(information_scores=self.scores, months=600,
                        stabilized_shares=dict(free_market=0., stabilized=.5, buyout_reset=1.))
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            save_cumulative_surplus_tables(self.summary, root, manifest, "suburbs")
            totals = pd.read_csv(root/"cumulative_surplus.csv")
            self.assertEqual(sorted(totals.producer_surplus), sorted(self.summary.landlord_cash_profit))

    @patch("rental_abm.sweep_reporting.save_surplus_matrices")
    @patch("rental_abm.sweep_reporting.plot_sweep")
    @patch("rental_abm.sweep_reporting.save_figure", side_effect=lambda fig, path: plt.close(fig))
    def test_selected_window_includes_both_endpoints_and_checks_the_ledger(self, *_):
        summary = self.summary.head(1).assign(run_directory="arm", producer_surplus=300.)
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root/"arm").mkdir()
            source = root/"arm"/"monthly_surplus.csv"
            ledger = pd.DataFrame(dict(month=[1, 2, 3, 4], consumer_surplus=[100, -10, 20, 100],
                                       producer_surplus=[200, 30, 40, 200], social_surplus=[300, 20, 60, 300]))
            ledger.to_csv(source, index=False)
            manifest = dict(report_burn_in_months=0, immigration_rates=[.01], information_scores=[.25], months=4, surplus_window=[2, 3],
                            producer_surplus_basis=PRODUCER_SURPLUS_BASIS,
                            stabilized_shares=dict(stabilized=.5, buyout_reset=1.))
            save_sweep_reports(summary, root, manifest)
            row = pd.read_csv(root/"cumulative_surplus_months_2_3.csv").iloc[0]
            self.assertEqual((row.first_month, row.last_month, row.months), (2, 3, 2))
            self.assertEqual((row.consumer_surplus, row.producer_surplus, row.total_social_surplus), (10, 70, 80))
            ledger.loc[2, "month"] = 2
            ledger.to_csv(source, index=False)
            with self.assertRaisesRegex(ValueError, "Incomplete surplus ledger"):
                save_sweep_reports(summary, root, manifest)

    def test_cumulative_figures_label_the_accounting_basis(self):
        summary = self.summary.assign(producer_surplus=self.summary.landlord_cash_profit)
        manifest = dict(information_scores=self.scores, months=600,
                        stabilized_shares=dict(free_market=0., stabilized=.5, buyout_reset=1.))
        labels = []

        def record_label(fig, output):
            labels.append(next(text.get_text() for text in fig.texts if "Producer surplus" in text.get_text()))
            plt.close(fig)

        with TemporaryDirectory() as scratch, patch("rental_abm.sweep_reporting.save_figure", side_effect=record_label):
            for metadata, basis in ((manifest, "rent less maintenance and renovation costs"),
                                    (dict(manifest, producer_surplus_basis=PRODUCER_SURPLUS_BASIS), PRODUCER_SURPLUS_BASIS)):
                labels.clear()
                save_cumulative_surplus_tables(summary, Path(scratch), metadata, "suburbs")
                self.assertEqual(len(labels), len(self.rates))
                self.assertTrue(all(basis in label for label in labels))
