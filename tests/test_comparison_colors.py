from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import json
import matplotlib.pyplot as plt
import pandas as pd
from rental_abm.plotting import plot_comparison, plot_quality_comparison, quality_history


class ComparisonColorTests(unittest.TestCase):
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
                pd.DataFrame(dict(month=[121,122],scenario=[scenario]*2,market_rent=[1000,1100],
                    avg_rent_stabilized=[None,None] if scenario=='free_market' else [800,850],
                    avg_rent_unregulated=[None,None] if share == 1. else [1200,1250],
                    avg_rent_overall=[1000,1050])).to_csv(run/'monthly.csv',index=False)
            with patch('rental_abm.plotting.finish',side_effect=finish):
                plot_comparison(runs,root/'plots')
        lines=captured[0]
        self.assertEqual(len(lines),7)
        self.assertEqual(len({color for label,color,style in lines}),7)
        self.assertIn('50% stabilized, buyouts + resets: stabilized', [label for label,_,_ in lines])
        self.assertIn('100% stabilized, buyouts + resets: stabilized', [label for label,_,_ in lines])
        self.assertIn('100% stabilized, no buyouts: stabilized', [label for label,_,_ in lines])
        self.assertTrue(all(style=='--' for label,color,style in lines if label.endswith(': unregulated')))
