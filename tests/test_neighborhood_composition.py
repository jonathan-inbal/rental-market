from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common import config, Simulation
from rental_abm.plotting import (COMPOSITION_COLORS, neighborhood_composition,
                                 plot_neighborhood_composition)
import matplotlib.pyplot as plt
from matplotlib.colors import to_rgba
from matplotlib.patches import Circle, Wedge
import pandas as pd


class NeighborhoodCompositionTests(unittest.TestCase):
    def states(self):
        initial = dict(month=0,
            neighborhoods={f'N{k+1}': dict(grid_x=k%3, grid_y=k//3, group_counts={'A': 9999})
                           for k in range(9)},
            apartments={f'A{k+1}': dict(neighborhood_id=nid)
                        for k, nid in enumerate(('N1', 'N1', 'N1', 'N5', 'N5', 'N9', 'N9', 'N2'))},
            tenants={f'T{k+1}': dict(demographic_group=group, status='resident')
                     for k, group in enumerate(('A', 'A', 'B', 'C', 'D', None))},
            leases={f'A{k}': dict(tenant_id=f'T{k}') for k in range(1, 7)},
            archived_tenants={'old': dict(tenant=dict(demographic_group='D', status='migrated_out'))})
        initial['tenants']['prospect'] = dict(demographic_group='B', status='prospect')
        final = deepcopy(initial)
        final['month'] = 12
        final['leases'].pop('A3')
        final['tenants']['T3']['status'] = 'migrated_out'
        final['leases']['A7'] = final['leases'].pop('A4')  # C moves from N5 to N9.
        final['tenants']['entrant'] = dict(demographic_group='A', status='resident')
        final['leases']['A8'] = dict(tenant_id='entrant')
        return initial, final

    def saved_states(self, root, states):
        run = root/'run'
        run.mkdir()
        for name, state in zip(('initial_state', 'final_state'), states):
            (run/f'{name}.json').write_text(json.dumps(state))
        (run/'config_resolved.json').write_text(json.dumps(dict(run=dict(scenario='stabilized', report_burn_in_months=0))))
        (run/'manifest.json').write_text(json.dumps(dict(package_version='test')))
        return run

    def test_counts_and_shares_use_real_occupancy_and_exclude_nonresidents(self):
        initial, final = self.states()
        first = {row['neighborhood_id']: row for row in neighborhood_composition(initial)}
        last = {row['neighborhood_id']: row for row in neighborhood_composition(final)}
        self.assertEqual(sum(row['resident_count'] for row in first.values()), 6)
        self.assertEqual(first['N1']['resident_count'], 3)
        self.assertAlmostEqual(first['N1']['group_A_share'], 2/3)
        self.assertAlmostEqual(first['N1']['group_B_share'], 1/3)
        self.assertEqual(first['N9']['group_Unspecified_share'], 1)
        self.assertIsNone(first['N2']['group_A_share'])
        self.assertEqual(last['N1']['group_A_share'], 1)
        self.assertEqual(last['N1']['group_B_count'], 0)
        self.assertEqual(last['N2']['group_A_count'], 1)
        self.assertEqual(last['N5']['group_C_count'], 0)
        self.assertEqual(last['N9']['group_C_share'], .5)
        self.assertEqual(last['N9']['group_Unspecified_share'], .5)

    def test_grid_pies_match_counts_colors_and_empty_neighborhoods(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = self.saved_states(root, self.states())
            original = {p.name: p.read_bytes() for p in run.iterdir()}
            with patch('rental_abm.plotting.plt.close') as close:
                output = plot_neighborhood_composition(run, root/'preview')
            fig = close.call_args.args[0]
            try:
                self.assertEqual(len(fig.axes), 2)
                ax = fig.axes[0]
                self.assertEqual(ax.get_xlim(), (0, 3))
                self.assertEqual(ax.get_ylim(), (3, 0))
                wedges = [p for p in ax.patches if isinstance(p, Wedge) and p.center == (.5, .5)]
                self.assertEqual(len(wedges), 2)
                self.assertAlmostEqual(wedges[0].theta2-wedges[0].theta1, 240, places=4)
                self.assertAlmostEqual(wedges[1].theta2-wedges[1].theta1, 120, places=4)
                self.assertEqual(wedges[0].get_facecolor(), to_rgba(COMPOSITION_COLORS['A']))
                self.assertEqual(wedges[1].get_facecolor(), to_rgba(COMPOSITION_COLORS['B']))
                self.assertEqual(sum(isinstance(p, Circle) for p in ax.patches), 6)
                legend = [text.get_text() for text in fig.legends[0].get_texts()]
                self.assertEqual(legend, ['Group A', 'Group B', 'Group C', 'Group D', 'Unspecified'])
            finally:
                plt.close(fig)
            self.assertTrue(output.read_bytes().startswith(b'\x89PNG'))
            self.assertTrue(output.with_suffix('.pdf').read_bytes().startswith(b'%PDF'))
            data = pd.read_csv(output.with_suffix('.csv'))
            self.assertEqual(len(data), 18)
            self.assertEqual(set(data.loc[data.phase.eq('starting'), 'month']), {0})
            self.assertEqual(set(data.loc[data.phase.eq('final'), 'month']), {12})
            self.assertEqual(data.groupby('phase').resident_count.sum().to_dict(), {'final': 6, 'starting': 6})
            self.assertEqual({p.name: p.read_bytes() for p in run.iterdir()}, original)

    def test_empty_legacy_city_uses_a_display_grid_without_inventing_composition(self):
        states = self.states()
        for state in states:
            state['leases'].clear()
            for n in state['neighborhoods'].values():
                n.pop('grid_x')
                n.pop('grid_y')
        with TemporaryDirectory() as temporary:
            run = self.saved_states(Path(temporary), states)
            output = plot_neighborhood_composition(run)
            data = pd.read_csv(output.with_suffix('.csv'))
            self.assertTrue(data.resident_count.eq(0).all())
            self.assertTrue(data.group_A_share.isna().all())
            self.assertEqual(len(data[['grid_x', 'grid_y']].drop_duplicates()), 9)
            self.assertTrue(output.is_file())

    def test_age_pies_use_age_at_the_snapshot_and_exclude_nonresidents(self):
        initial, final = self.states()
        for state in (initial, final):
            state["tenants"]["T1"]["head_age"] = 24.5
            state["tenants"]["T2"]["head_age"] = 40
            state["tenants"]["prospect"]["head_age"] = 75
        final["tenants"]["entrant"].update(head_age=34.75, age_reference_month=12)
        with TemporaryDirectory() as temporary:
            run = self.saved_states(Path(temporary), (initial, final))
            output = plot_neighborhood_composition(run, dimension="age")
            counts = pd.read_csv(output.with_suffix(".csv")).set_index(["phase", "neighborhood_id"])
            self.assertEqual(counts.loc[("starting", "N1"), "age_18-24_count"], 1)
            self.assertEqual(counts.loc[("final", "N1"), "age_25-34_count"], 1)
            self.assertEqual(counts.loc[("final", "N2"), "age_25-34_count"], 1)
            self.assertFalse(counts["age_75-84_count"].any())

    def test_standard_output_counts_agree_with_saved_neighborhood_metrics(self):
        with TemporaryDirectory() as temporary:
            simulation = Simulation(config(months=2))
            for k, tenant in enumerate(simulation.city.tenants.values()):
                tenant.demographic_group = ('A', 'B', 'C', 'D')[k%4]
            run = simulation.run(output_dir=Path(temporary))
            composition = pd.read_csv(run/'plots/neighborhood_composition.csv')
            metrics = pd.read_csv(run/'neighborhoods.csv')
            last = metrics.loc[metrics.month.eq(2)].set_index('neighborhood_id')
            for row in composition.loc[composition.phase.eq('final')].to_dict('records'):
                saved = last.loc[row['neighborhood_id']]
                self.assertEqual(row['resident_count'], saved.resident_count)
                for group in ('A', 'B', 'C', 'D'):
                    self.assertEqual(row[f'group_{group}_count'], saved[f'group_{group}_count'])
            initial = json.loads((run/'initial_state.json').read_text())
            self.assertEqual(composition.loc[composition.phase.eq('starting'), 'resident_count'].sum(),
                             len(initial['leases']))
