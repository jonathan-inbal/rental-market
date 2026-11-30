from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import matplotlib.pyplot as plt
import pandas as pd
from rental_abm.plotting import plot_comparison


class ComparisonColorTests(unittest.TestCase):
    def test_rendered_scenario_unit_type_series_all_have_distinct_colors(self):
        captured=[]
        def finish(fig,axes,output,external_legend=False):
            captured.append([(line.get_label(),line.get_color(),line.get_linestyle()) for line in axes[1].lines])
            plt.close(fig)
            return Path(output).with_suffix('.png')
        with TemporaryDirectory() as temporary:
            root=Path(temporary);runs=[]
            for scenario in ('buyout_reset','stabilized','free_market'):
                run=root/scenario;run.mkdir();runs.append(run)
                pd.DataFrame(dict(month=[121,122],scenario=[scenario]*2,market_rent=[1000,1100],
                    avg_rent_stabilized=[None,None] if scenario=='free_market' else [800,850],
                    avg_rent_unregulated=[1200,1250],avg_rent_overall=[1000,1050])).to_csv(run/'monthly.csv',index=False)
            with patch('rental_abm.plotting.finish',side_effect=finish):
                plot_comparison(runs,root/'plots')
        lines=captured[0]
        self.assertEqual(len(lines),5)
        self.assertEqual(len({color for label,color,style in lines}),5)
        self.assertTrue(all(style=='--' for label,color,style in lines if label.endswith(': unregulated')))
