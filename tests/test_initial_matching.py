import contextlib
import csv
import io
import json
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common import config, Simulation
from scripts.generate_data import generate, make_parser
from rental_abm.config import load_saved_config
from rental_abm.decisions import make_rules
from rental_abm.initialization import load_city


class InitialMatchingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def setup_config(self, apartments=120, tenants=120, *extra):
        folder = self.root / f'city_{apartments}_{tenants}'
        args = make_parser().parse_args([
            '--output-dir', str(folder), '--apartments', str(apartments), '--tenants', str(tenants),
            '--neighborhoods', '1', '--min-quality', '1', '--max-quality', '1',
            '--min-reference-rent', '100', '--max-reference-rent', '100',
            '--operating-cost', '10', '--demographic-mode', 'legacy_uniform', '--maintenance-model', 'linear', *extra])
        with contextlib.redirect_stdout(io.StringIO()):
            generate(args)
        cfg = config('free_market', months=4)
        return replace(cfg, run=replace(cfg.run, data_dir=str(folder), initialization='matching'))

    def test_inputs_start_vacant_and_initial_matching_is_feasible_and_free(self):
        cfg = self.setup_config()
        raw = load_city(cfg)
        self.assertEqual(raw.leases, {})
        self.assertTrue(all(t.apartment_id is None and t.status == 'prospect' for t in raw.tenants.values()))
        before = sum(l.cash for l in raw.landlords.values())
        s = Simulation(cfg)
        self.assertEqual(s.city.month, 0)
        self.assertEqual(len(s.city.leases), 120)
        self.assertEqual(sum(l.cash for l in s.city.landlords.values()), before)
        self.assertEqual(s.city.rental_history, [])  # Initial leases do not seed new-lease estimates.
        self.assertTrue(s.city.initialization_complete)
        self.assertEqual(s.city.pending_moves,[])
        self.assertEqual(s.city.pending,[])
        self.assertTrue(all(s.rules.consumption(t.income_at(0), s.current_rent(t)) > 0
                            for t in s.city.tenants.values()))
        s.city.assert_invariants()

    def test_initial_lease_terms_cover_1_through_12_and_are_reproducible(self):
        cfg = self.setup_config()
        a, b = Simulation(cfg), Simulation(cfg)
        self.assertEqual(asdict(a.city), asdict(b.city))
        counts = Counter(lease.next_review_month for lease in a.city.leases.values())
        self.assertEqual(set(counts), set(range(1, 13)))
        for aid, lease in a.city.leases.items():
            self.assertEqual(lease.start_month, 0)
            self.assertEqual(lease.next_review_month, a.city.apartments[aid].next_review_month)
        events = a.city.initialization_events
        initial = [e for e in events if e['event'] == 'initial_lease_started']
        self.assertEqual(len(initial), 120)
        self.assertTrue(all(1 <= e['initial_term_months'] <= 12 and e['month'] == 0 for e in initial))
        order = next(e['tenant_ids'] for e in events if e['event'] == 'search_pool')
        different = Simulation(replace(cfg, run=replace(cfg.run, seed=124)))
        other_order = next(e['tenant_ids'] for e in different.city.initialization_events if e['event'] == 'search_pool')
        self.assertNotEqual(order, other_order)

    def test_subsequent_leases_and_renewals_are_12_months_for_all_policies(self):
        cfg = self.setup_config(10, 5)
        for scenario in ('free_market', 'stabilized', 'buyout_reset'):
            with self.subTest(scenario=scenario):
                s = Simulation(replace(cfg, run=replace(cfg.run, scenario=scenario)))
                lease = min(s.city.leases.values(), key=lambda lease: lease.next_review_month)
                old_review = lease.next_review_month
                s.city.month = old_review
                s._reviews()
                self.assertEqual(lease.next_review_month, old_review + 12)
                tenant = s.city.tenants[lease.tenant_id]
                vacancy = s.city.available()[0]
                s.transactions.move(tenant.id, vacancy.id, vacancy.asking_rent)
                self.assertEqual(s.city.leases[vacancy.id].next_review_month, s.city.month + 12)

    def test_initial_clearing_lowers_quotes_to_house_all_without_changing_income(self):
        cfg = self.setup_config(10, 5, '--min-income', '800', '--max-income', '800')
        rules = make_rules(cfg)
        rules.pricing = lambda market, cost, ceiling, **kwargs: min(2000, ceiling)
        s = Simulation(cfg, rules=rules)
        self.assertEqual(len(s.city.leases), 5)
        self.assertTrue(all(t.status == 'resident' and t.income == 800 for t in s.city.tenants.values()))
        self.assertTrue(all(lease.rent < 800 for lease in s.city.leases.values()))
        self.assertEqual(s.city.archived_tenants,{})

    def test_future_entrants_wait_and_get_12_month_leases(self):
        cfg = self.setup_config(20, 5, '--months', '3', '--entries-per-month', '1')
        s = Simulation(cfg)
        self.assertEqual(len(s.city.leases), 5)
        self.assertEqual(sum(t.status == 'prospect' for t in s.city.tenants.values()), 3)
        s.step()
        entrants = [lease for lease in s.city.leases.values() if lease.start_month == 1]
        self.assertEqual(len(entrants), 1)
        self.assertEqual(entrants[0].next_review_month, 13)

    def test_initial_matching_events_and_state_replay_without_rematching(self):
        cfg = self.setup_config(20, 10)
        first = Simulation(cfg).run(output_dir=self.root / 'first')
        restored = Simulation(load_saved_config(first))
        snapshot = json.loads((first / 'initial_state.json').read_text())
        self.assertEqual(len(restored.city.leases), len(snapshot['leases']))
        second = restored.run(output_dir=self.root / 'second')
        for name in ('events.jsonl', 'monthly.csv', 'new_leases.csv', 'tenants.csv',
                     'apartments.csv', 'landlords.csv', 'initial_state.json', 'final_state.json'):
            self.assertEqual((first / name).read_bytes(), (second / name).read_bytes(), name)
        with (first / 'monthly.csv').open() as f:
            months = [int(r['month']) for r in csv.DictReader(f)]
        self.assertEqual(months, [1, 2, 3, 4])
        with (first / 'new_leases.csv').open() as f:
            self.assertTrue(all(int(r['month']) > 0 for r in csv.DictReader(f)))
        events = [json.loads(line) for line in (first / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(sum(e['event'] == 'initial_matching_started' for e in events), 1)
        self.assertEqual(events[0]['occupied_count'], 0)

    def test_wide_quality_city_no_longer_requires_random_initial_assignments(self):
        folder = self.root / 'wide'
        args = make_parser().parse_args(['--output-dir', str(folder), '--apartments', '120', '--tenants', '120'])
        with contextlib.redirect_stdout(io.StringIO()):
            generate(args)
        cfg = config(months=1)
        cfg = replace(cfg, run=replace(cfg.run, data_dir=str(folder), initialization='matching'))
        s = Simulation(cfg)
        self.assertEqual(len(s.city.tenants), 120)
        self.assertTrue(all(t.apartment_id is None or t.income > s.current_rent(t)
                            for t in s.city.tenants.values()))
        s.step()
        s.city.assert_invariants()


if __name__ == '__main__':
    unittest.main()
