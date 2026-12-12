import contextlib
import csv
import io
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common import config, Simulation, ROOT
from scripts.generate_data import make_parser,generate
from rental_abm.config import load_config,load_saved_config,DEFAULT_CONFIG_PATH


class InitialCityChoiceTests(unittest.TestCase):
    def city_config(self,root,apartments=6,tenants=3,**economy):
        folder=Path(root)/f'city_{apartments}_{tenants}'
        args=make_parser().parse_args(['--output-dir',str(folder),'--apartments',str(apartments),'--tenants',str(tenants),
            '--neighborhoods','1','--min-quality','1','--max-quality','1','--operating-cost','100','--demographic-mode','legacy_uniform',
            '--min-income','1000','--max-income','1000'])
        with contextlib.redirect_stdout(io.StringIO()):generate(args)
        economy.setdefault('suburbs_affinity_std',1)
        cfg=config('free_market',months=3,outside_option_mode='initial_average',immigration_sampling_mode='census',
                   maintenance_cost_model='affine',**economy)
        return replace(cfg,run=replace(cfg.run,data_dir=str(folder),initialization='matching',
            initial_rent_maintenance_multiplier=10,initial_population_mode='city_choice',initial_matching_reconsideration=True))

    def test_willing_residents_replace_unwilling_candidates_at_opening_quotes(self):
        with TemporaryDirectory() as root:
            s=Simulation(self.city_config(root))
            self.assertEqual(len(s.city.leases),3)
            self.assertEqual(len(s.city.tenants),3)
            self.assertEqual(len(s.city.immigration_templates),3)
            self.assertTrue(all(t.income==1000 for t in s.city.immigration_templates))
            self.assertTrue(all(t.id.startswith('INIT') for t in s.city.tenants.values()))
            self.assertTrue(all(t.status=='resident' and t.income>1250 for t in s.city.tenants.values()))
            self.assertEqual(s.initialization_diagnostics()['source_population_mean_income'],4875)
            self.assertTrue(all(v['tenant']['status']=='entry_rejected' and v['tenant']['departure_month']==0 for v in s.city.archived_tenants.values()))
            self.assertEqual(s.initialization_diagnostics()['suburbs_preferred_count'],0)
            self.assertEqual(s.initialization_diagnostics()['better_vacant_city_option_count'],0)
            self.assertTrue(all(l.rent==1250 for l in s.city.leases.values()))
            self.assertTrue(all(a.asking_rent==1250 for a in s.city.available()))
            self.assertEqual(s.city.month,0)
            self.assertEqual(sum(l.cash for l in s.city.landlords.values()),0)
            self.assertTrue(all(1<=l.next_review_month<=12 for l in s.city.leases.values()))
            self.assertEqual(s.city.immigration_serial,0)

    def test_empty_and_fully_occupied_city_choice_initializations(self):
        with TemporaryDirectory() as root:
            for apartments,tenants in ((0,0),(1,0),(1,1),(6,6)):
                s=Simulation(self.city_config(root,apartments,tenants))
                self.assertEqual(len(s.city.leases),tenants)
                self.assertEqual(len(s.city.tenants),tenants)
                s.city.assert_invariants()
                self.assertEqual(s.initialization_diagnostics()['suburbs_preferred_count'],0)

    def test_impossible_selection_fails_explicitly_instead_of_forcing_city_entry(self):
        with TemporaryDirectory() as root:
            cfg=self.city_config(root,suburbs_affinity_mean=1e6)
            cfg=replace(cfg,run=replace(cfg.run,initial_selection_max_rounds=2))
            with self.assertRaisesRegex(ValueError,'willing city households'):
                Simulation(cfg)

    def test_selected_initial_residents_and_future_arrivals_replay_exactly(self):
        with TemporaryDirectory() as root:
            cfg=self.city_config(root,immigration_rate=4)
            first=Simulation(cfg).run(output_dir=Path(root)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(root)/'second')
            for name in ('initial_state.json','initial_tenants.csv','initialization_diagnostics.json','monthly.csv',
                         'tenants.csv','events.jsonl','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            with (first/'initial_tenants.csv').open() as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),3)
            self.assertTrue(all(float(r['city_continuation_value'])>=float(r['suburbs_continuation_value']) for r in rows))
            final=json.loads((first/'final_state.json').read_text())
            self.assertEqual(final['immigration_serial'],3)
            self.assertEqual(len(final['immigration_templates']),3)
            self.assertTrue((first.parent/'latest_run.json').is_file())

    def test_standard_config_persists_city_selection(self):
        cfg=load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(cfg.run.initial_population_mode,'city_choice')
        self.assertTrue(cfg.run.comparison_shared_initialization)
        self.assertEqual(cfg.run.initial_rent_maintenance_multiplier,2)
        self.assertEqual(cfg.run.initial_listing_limit, 40)
        self.assertFalse(cfg.run.initial_matching_reconsideration)
        with (Path(cfg.run.data_dir) / "tenants.csv").open() as f:
            self.assertEqual(sum(row["arrival_month"] == "0" for row in csv.DictReader(f)), 720)
