from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common import ROOT, config, Simulation
from rental_abm.config import load_config, load_saved_config
from rental_abm.initialization import load_city


class InitialReconsiderationTests(unittest.TestCase):
    def test_reconsideration_finishes_city_choices_at_base_scores_without_more_discounts(self):
        # This opt-in clearing experiment uses the earlier 540-household input.
        cfg=load_config(ROOT/"configs/city_900_units_540_households_360_months.toml")
        self.assertTrue(cfg.run.initial_matching_reconsideration)
        self.assertTrue(cfg.run.comparison_shared_initialization)
        cfg=replace(cfg,run=replace(cfg.run,initial_population_mode="fixed"))
        cfg=replace(cfg,economy=replace(cfg.economy,tenant_information_min=1,tenant_information_max=1,
                                       neighborhood_income_feedback_start_month=1))
        before=Simulation(replace(cfg,run=replace(cfg.run,initial_matching_reconsideration=False)))
        after=Simulation(cfg)
        self.assertGreater(before.initialization_diagnostics()['better_vacant_city_option_count'],0)
        self.assertEqual(after.initialization_diagnostics()['better_vacant_city_option_count'],0)
        self.assertEqual(len(after.city.leases),540)
        self.assertEqual(after.city.month,0)
        self.assertEqual(sum(l.cash for l in after.city.landlords.values()),0)
        terms_before={l.tenant_id:l.next_review_month for l in before.city.leases.values()}
        self.assertEqual({l.tenant_id:l.next_review_month for l in after.city.leases.values()},terms_before)
        self.assertEqual({t.id:t.income for t in before.city.tenants.values()},
                         {t.id:t.income for t in after.city.tenants.values()})
        self.assertEqual({t.id:t.suburbs_affinity for t in before.city.tenants.values()},
                         {t.id:t.suburbs_affinity for t in after.city.tenants.values()})
        self.assertFalse(any(e['event']=='initial_competitive_discount' for e in after.city.initialization_events))
        self.assertTrue(all(a.asking_rent>a.operating_cost for a in after.city.available()))
        rounds=[e for e in after.city.initialization_events if e['event']=='initial_reconsideration_round']
        self.assertGreater(rounds[0]['moves'],0)
        self.assertEqual(rounds[-1]['moves'],0)
        # Reconsideration can change the occupant while preserving each unit's
        # own opening rent, including the configured condition premium.
        def unit_prices(city):
            return {uid: city.leases[uid].rent if uid in city.leases else u.asking_rent
                    for uid, u in city.apartments.items()}
        self.assertEqual(unit_prices(before.city), unit_prices(after.city))
        self.assertEqual(len(after.city.initial_market_rents),540)
        # This repair must not silently alter tastes to eliminate migration.
        self.assertGreater(after.initialization_diagnostics()['suburbs_preferred_count'],0)

    def test_diagnostics_and_reconsidered_state_replay_exactly(self):
        cfg=config('free_market',months=2)
        cfg=replace(cfg,run=replace(cfg.run,initial_matching_reconsideration=True))
        city=load_city(cfg)
        city.initialization_complete=False
        s=Simulation(cfg,city=city)
        # Reconsideration acts only during requested matching; custom cities
        # retain their actual supplied placements.
        with TemporaryDirectory() as temporary:
            first=s.run(output_dir=Path(temporary)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(temporary)/'second')
            for name in ('initial_state.json','initialization_diagnostics.json','monthly.csv','events.jsonl','final_state.json'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            raw=json.loads((first/'initialization_diagnostics.json').read_text())
            self.assertEqual(raw['resident_count'],3)

    def test_legacy_saved_configuration_keeps_its_initialization_assumptions(self):
        with TemporaryDirectory() as temporary:
            saved=Simulation(config(months=1)).run(output_dir=temporary)
            path=saved/'config_resolved.json';raw=json.loads(path.read_text())
            raw['run'].pop('initial_matching_reconsideration')
            raw['run'].pop('comparison_shared_initialization')
            raw['run'].pop('initial_population_mode')
            path.write_text(json.dumps(raw))
            restored=load_saved_config(saved)
            self.assertFalse(restored.run.initial_matching_reconsideration)
            self.assertFalse(restored.run.comparison_shared_initialization)
            self.assertEqual(restored.run.initial_population_mode,'fixed')
