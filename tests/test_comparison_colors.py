from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import json
import matplotlib.pyplot as plt
import pandas as pd
from rental_abm.plotting import plot_comparison, plot_displacement_comparison, plot_quality_comparison, plot_surplus_comparison, quality_history, vacancy_history, plot_unit_comparison


class ComparisonColorTests(unittest.TestCase):
    def test_displacements_accumulate_per_run_before_averaging(self):
        runs = [
            pd.DataFrame(dict(month=[2, 1, 3], renovation_displacements=[0, 4, 1],
                              priced_out_exits=[1, 0, 2], suburbs_exits=[2, 1, 0])),
            pd.DataFrame(dict(month=[1, 2], renovation_displacements=[0, 2],
                              priced_out_exits=[2, 1], suburbs_exits=[0, 1])),
        ]
        runs = [run.assign(scenario="free_market", policy_label="Free market") for run in runs]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch("rental_abm.plotting.finish") as finish:
                plot_displacement_comparison(runs, root)
                fig, axes, _ = finish.call_args.args
                self.addCleanup(plt.close, fig)
                self.assertEqual([ax.lines[0].get_ydata().tolist() for ax in axes],
                                 [[2., 3., 5.], [1., 2., 3.], [.5, 2., 3.]])
            table = pd.read_csv(root / "displacement_comparison.csv")
            self.assertEqual(table.month.tolist(), [1, 2, 3])
            self.assertEqual(table.renovation_displacements.tolist(), [2., 1., 1.])
            self.assertEqual(table.cumulative_renovation_displacements.tolist(), [2., 3., 5.])

    def test_vacancy_rates_use_active_stock_within_type_and_omit_absent_types(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            pd.DataFrame(dict(month=[121]*6 + [122], state=["on_market"]*3 + ["withdrawn", "renovating", "reserve", "on_market"],
                              occupied=[True, False, False, False, False, False, False],
                              regulated=[True, True, False, True, False, False, False])).to_csv(root/"apartments.csv", index=False)
            frame = pd.DataFrame(dict(month=[121,122],scenario=["stabilized"]*2))
            series = vacancy_history(frame, root)
            self.assertAlmostEqual(series.market_vacancy_rate.iat[0], 2/3)
            self.assertEqual(series.market_vacancy_rate_stabilized.iat[0], .5)
            self.assertTrue(pd.isna(series.market_vacancy_rate_stabilized.iat[1]))
            self.assertEqual(series.market_vacancy_rate_unregulated.tolist(), [1., 1.])
            plot_unit_comparison([series], root, vacancy=True)
            for suffix in ("csv", "png", "pdf"):
                self.assertTrue((root / f"vacancy_comparison.{suffix}").is_file())

    def test_surplus_stacks_use_common_months_and_equal_weight_per_run(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = []
            for name, scenario, burn, last, consumer, producer in (
                ("free1", "free_market", 0, 5, 10, 5),
                ("free2", "free_market", 1, 4, 30, 15),
                ("regulated", "stabilized", 2, 5, -20, 30),
            ):
                path = root / name
                path.mkdir()
                paths.append(path)
                (path / "config_resolved.json").write_text(json.dumps({"run": {"report_burn_in_months": burn}}))
                months = list(range(1, last + 1))
                pd.DataFrame(dict(month=months, scenario=scenario)).to_csv(path / "monthly.csv", index=False)
                ledger = pd.DataFrame(dict(month=months, consumer_surplus=consumer, producer_surplus=producer))
                ledger.loc[~ledger.month.between(3, 4), "consumer_surplus"] = 1e7
                ledger.assign(social_surplus=ledger.consumer_surplus + ledger.producer_surplus).to_csv(
                    path / "monthly_surplus.csv", index=False)
            with patch("rental_abm.plotting.save_figure") as save:
                plot_surplus_comparison(paths, root / "plots")
                fig = save.call_args.args[0]
                self.addCleanup(plt.close, fig)
                consumer_bars, producer_bars = fig.axes[0].containers
                self.assertEqual([bar.get_height() for bar in consumer_bars], [40, -40])
                self.assertEqual([bar.get_y() for bar in producer_bars], [40, 0])
                self.assertEqual([bar.get_height() for bar in producer_bars], [20, 60])
                self.assertEqual(fig.axes[0].collections[0].get_offsets()[:, 1].tolist(), [60, 20])
            saved = pd.read_csv(root / "plots" / "surplus_comparison.csv")
            self.assertEqual(saved.runs_with_surplus.tolist(), [2, 1])
            self.assertTrue(saved.first_month.eq(3).all() and saved.last_month.eq(4).all())
            self.assertEqual(saved.social_surplus.tolist(), [60, 20])

    def test_quality_panels_distinguish_policy_coverage_and_actual_unit_types(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            histories = []
            for i, (policy, regulated, overall, stabilized, market) in enumerate([
                ("free_market", 0, 4., None, 4.),
                ("stabilized", 2, 3.5, 2., 4.),
                ("buyout_reset", 4, 2.8, 2.8, None),
                ("buyout_reset", 2, 3., 2.5, 3.5),
            ]):
                run = root / str(i)
                run.mkdir()
                (run / "initialization_diagnostics.json").write_text(json.dumps(
                    dict(initial_rental_stock=4, initial_regulated_unit_count=regulated)))
                frame = pd.DataFrame(dict(month=[121, 122], scenario=policy, average_quality=overall,
                    average_quality_stabilized=stabilized, average_quality_unregulated=market))
                histories.append(quality_history(frame, run))
            with patch("rental_abm.plotting.finish") as finish:
                plot_quality_comparison(histories, root)
                fig, axes, _ = finish.call_args.args
                self.addCleanup(plt.close, fig)
                self.assertEqual(len(axes), 4)
                mixed = axes[1]
                self.assertIn("50% initially stabilized", mixed.get_title(loc="left"))
                self.assertIn("no buyouts", mixed.get_title(loc="left"))
                self.assertIn("vacancy resets", axes[2].get_title(loc="left"))
                self.assertEqual([line.get_label() for line in axes[0].lines], ["Unregulated apartments (all units)"])
                self.assertEqual([line.get_label() for line in axes[2].lines], ["Stabilized apartments (all units)"])
                self.assertEqual({line.get_label(): line.get_ydata()[0] for line in mixed.lines},
                    {"Stabilized apartments": 2., "Unregulated apartments": 4., "All apartments": 3.5})
                self.assertTrue(all(ax.get_shared_y_axes().joined(axes[0], ax) for ax in axes[1:]))
            saved = pd.read_csv(root / "quality_comparison.csv")
            self.assertEqual(saved[saved.scenario.eq("buyout_reset")].policy_label.nunique(), 2)

    def test_archive_quality_reconstruction_excludes_dormant_reserves(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            pd.DataFrame(dict(month=[120,121,121,121,121], quality=[8,2,3,5,10],
                              state=["on_market","on_market","withdrawn","renovating","reserve"],
                              regulated=[True,True,True,False,True])).to_csv(root/"apartments.csv",index=False)
            frame = pd.DataFrame(dict(month=[121], scenario=["stabilized"]))
            series = quality_history(frame, root)
            self.assertEqual(series.month.tolist(), [121])
            self.assertAlmostEqual(series.average_quality.item(), 10/3)
            self.assertEqual(series.average_quality_stabilized.item(), 2.5)
            self.assertEqual(series.average_quality_unregulated.item(), 5.)

    def test_rendered_scenario_unit_type_series_all_have_distinct_colors(self):
        captured=[]
        def finish(fig,axes,output,external_legend=False):
            captured.append([(line.get_label(),line.get_color(),line.get_linestyle()) for line in axes[1].lines])
            plt.close(fig)
            return Path(output).with_suffix('.png')
        with TemporaryDirectory() as temporary:
            root=Path(temporary);runs=[]
            for scenario in ('buyout_reset','stabilized','free_market','buyout_reset_half','stabilized_full'):
                run=root/scenario;run.mkdir();runs.append(run)
                share = {'buyout_reset': 1., 'stabilized_full': 1., 'free_market': 0.}.get(scenario, .5)
                (run / 'config_resolved.json').write_text(json.dumps({'run': {'initial_stabilized_share': share}}))
                pd.DataFrame(dict(month=[1,122],scenario=[scenario]*2,market_rent=[1000,1100],
                    avg_rent_stabilized=[None,None] if scenario=='free_market' else [800,850],
                    avg_rent_unregulated=[None,None] if share == 1. else [1200,1250],
                    avg_rent_overall=[1000,1050])).to_csv(run/'monthly.csv',index=False)
            with patch('rental_abm.plotting.finish',side_effect=finish):
                plot_comparison(runs,root/'plots')
            history = pd.read_csv(root / 'plots/rent_comparison.csv')
            self.assertTrue(all(months.tolist() == [1, 122] for _, months in history.groupby('scenario').month))
            self.assertTrue((root / 'plots/surplus_comparison.png').read_bytes().startswith(b'\x89PNG'))
            self.assertTrue((root / 'plots/surplus_comparison.pdf').read_bytes().startswith(b'%PDF'))
            archived = pd.read_csv(root / 'plots/surplus_comparison.csv')
            self.assertEqual(len(archived), len(runs))
            self.assertTrue(archived.social_surplus.isna().all())
        lines=captured[0]
        self.assertEqual(len(lines),7)
        self.assertEqual(len({color for label,color,style in lines}),7)
        self.assertIn('50% stabilized, buyouts + resets: stabilized', [label for label,_,_ in lines])
        self.assertIn('100% stabilized, buyouts + resets: stabilized', [label for label,_,_ in lines])
        self.assertIn('100% stabilized, no buyouts: stabilized', [label for label,_,_ in lines])
        self.assertTrue(all(style=='--' for label,color,style in lines if label.endswith(': unregulated')))
