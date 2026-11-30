from collections import Counter
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
import unittest

from common import config, Simulation
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config, load_saved_config
from rental_abm.initialization import load_city, load_initial_state
from rental_abm.renovations import (initialize_renovation_timing,
                                    initialize_degradation_timing, wear_clock_origin,
                                    renovation_eligible_month, renovation_options)
from rental_abm.storage import write_json
from rental_abm.transactions import TransactionError


class RenovationTimingTests(unittest.TestCase):
    def test_wear_phase_is_uniform_and_separate_from_renovation_eligibility(self):
        cfg = config(randomize_initial_degradation_timing=True, randomize_initial_renovation_timing=True)
        city = load_city(cfg)
        template = city.apartments["A6"]
        city.apartments = {str(index): replace(template, id=str(index)) for index in range(3600)}
        initialize_renovation_timing(city, cfg.economy, 123)
        initialize_degradation_timing(city, cfg.economy, 123)
        ages = {unit.id: unit.initial_wear_age_months for unit in city.apartments.values()}
        self.assertEqual(set(ages.values()), set(range(120)))
        self.assertAlmostEqual(mean(ages.values()), 59.5, delta=2)
        self.assertLess(sum(unit.initial_renovation_eligible_month == 120-unit.initial_wear_age_months
                            for unit in city.apartments.values()), 60)
        self.assertTrue(all(unit.last_degradation_month == 0 for unit in city.apartments.values()))
        initialize_degradation_timing(city, cfg.economy, 456)
        self.assertEqual(ages, {unit.id: unit.initial_wear_age_months for unit in city.apartments.values()})

    def test_initial_age_sets_first_wear_date_and_renovation_does_not_reset_it(self):
        cfg = config(degradation_enabled=True, degradation_interval_months=4,
                     randomize_initial_degradation_timing=True, renovation_enabled=True)
        city = load_city(cfg)
        early, late = city.apartments["A6"], city.apartments["A5"]
        early.initial_wear_age_months, late.initial_wear_age_months = 3, 0
        early.quality = late.quality = 6
        sim = Simulation(cfg, city=city)
        self.assertEqual(wear_clock_origin(early), -3)
        sim.city.month = 1
        sim._degrade_quality()
        self.assertEqual((early.quality, late.quality), (5, 6))
        sim.transactions.start_renovation(early.id, 1, 100, 2, 120)
        sim.city.month = 3
        sim._complete_renovations()
        self.assertEqual((early.quality, early.last_degradation_month), (6, 1))
        sim.city.month = 4
        sim._degrade_quality()
        self.assertEqual((early.quality, late.quality), (6, 5))
        sim.city.month = 5
        sim._degrade_quality()
        self.assertEqual((early.quality, early.last_degradation_month), (5, 5))

    def test_default_and_configurable_uniform_initial_wait(self):
        self.assertTrue(load_config(DEFAULT_CONFIG_PATH).economy.randomize_initial_renovation_timing)
        cfg = config(randomize_initial_renovation_timing=True)
        city = load_city(cfg)
        template = city.apartments['A6']
        city.apartments = {str(i): replace(template, id=str(i)) for i in range(12000)}
        initialize_renovation_timing(city, cfg.economy, 123)
        months = [a.initial_renovation_eligible_month for a in city.apartments.values()]
        counts = Counter(months)
        self.assertEqual(set(months), set(range(1, 121)))
        self.assertAlmostEqual(mean(months), 60.5, delta=1)
        self.assertTrue(all(50 < count < 150 for count in counts.values()))
        self.assertTrue(all(a.last_renovation_month is None for a in city.apartments.values()))
        # The draw follows the configured cooldown rather than hard-coding ten years.
        for a in city.apartments.values():
            a.initial_renovation_eligible_month = None
        initialize_renovation_timing(city, replace(cfg.economy, renovation_cooldown_months=12), 123)
        self.assertEqual({a.initial_renovation_eligible_month for a in city.apartments.values()},
                         set(range(1, 13)))

    def test_seed_identity_order_and_preserved_saved_dates(self):
        cfg = config(randomize_initial_renovation_timing=True)
        original = load_city(cfg)
        reversed_city = deepcopy(original)
        reversed_city.apartments = dict(reversed(list(reversed_city.apartments.items())))
        other_seed = deepcopy(original)
        initialize_renovation_timing(original, cfg.economy, 123)
        initialize_renovation_timing(reversed_city, cfg.economy, 123)
        initialize_renovation_timing(other_seed, cfg.economy, 456)
        dates = lambda city: {a.id: a.initial_renovation_eligible_month for a in city.apartments.values()}
        self.assertEqual(dates(original), dates(reversed_city))
        self.assertNotEqual(dates(original), dates(other_seed))
        with TemporaryDirectory() as temporary:
            path = Path(temporary)/'initial_state.json'
            write_json(path, asdict(original))
            restored = load_initial_state(path)
            initialize_renovation_timing(restored, cfg.economy, 999)
            self.assertEqual(dates(original), dates(restored))

    def test_first_eligibility_is_enforced_and_later_cooldown_starts_at_real_work(self):
        s = Simulation(config('free_market', renovation_enabled=True,
                              randomize_initial_renovation_timing=True))
        a = s.city.apartments['A6']
        first = a.initial_renovation_eligible_month
        owner = s.city.landlords[a.owner_id]
        owner.cash = 100000
        references = {a.neighborhood_id: 1000}
        s.city.month = first-1
        self.assertEqual(renovation_options(s.city, a, s.config.economy, s.policy, references), [])
        before = asdict(s.city)
        with self.assertRaisesRegex(TransactionError, 'eligibility'):
            s.transactions.start_renovation(a.id, 1, 100, 2, 120)
        self.assertEqual(asdict(s.city), before)
        # Being eligible never supplies cash or allows borrowing against future rent.
        s.city.month = first
        owner.cash = 0
        self.assertEqual(renovation_options(s.city, a, s.config.economy, s.policy, references), [])
        with self.assertRaisesRegex(TransactionError, 'cash'):
            s.transactions.start_renovation(a.id, 1, 100, 2, 120)
        owner.cash = 100000
        options = renovation_options(s.city, a, s.config.economy, s.policy, references)
        self.assertTrue(options)
        option = options[0]
        s.transactions.start_renovation(a.id, option.gain, option.cost, option.duration, 120)
        self.assertEqual(a.last_renovation_month, first)
        self.assertEqual(a.initial_renovation_eligible_month, first)
        self.assertEqual(renovation_eligible_month(a, 120), first+120)
        s.city.month = first+119
        s._complete_renovations()
        with self.assertRaisesRegex(TransactionError, 'eligibility'):
            s.transactions.start_renovation(a.id, 1, 100, 2, 120)
        s.city.month += 1
        s.transactions.start_renovation(a.id, 1, 100, 2, 120)
        self.assertEqual(renovation_eligible_month(a, 120), first+240)

    def test_opt_out_existing_history_and_legacy_replay(self):
        cfg = config(randomize_initial_renovation_timing=False)
        city = load_city(cfg)
        initialize_renovation_timing(city, cfg.economy, 123)
        self.assertTrue(all(a.initial_renovation_eligible_month == 0 for a in city.apartments.values()))
        city = load_city(cfg)
        city.apartments['A6'].last_renovation_month = -10
        initialize_renovation_timing(city, replace(cfg.economy, randomize_initial_renovation_timing=True), 123)
        self.assertEqual(renovation_eligible_month(city.apartments['A6'], 120), 110)
        with TemporaryDirectory() as temporary:
            path = Path(temporary)
            raw = asdict(cfg)
            raw['economy'].pop('randomize_initial_renovation_timing')
            raw['economy'].pop('randomize_initial_degradation_timing')
            (path/'config_resolved.json').write_text(json.dumps(raw))
            self.assertFalse(load_saved_config(path).economy.randomize_initial_renovation_timing)
            self.assertFalse(load_saved_config(path).economy.randomize_initial_degradation_timing)
