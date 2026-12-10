import csv
import json
import math
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation, balance
from rental_abm.entities import RentalRecord
from rental_abm.renovations import renovation_options
from rental_abm.transactions import TransactionError
from rental_abm.config import load_saved_config


class RenovationTests(unittest.TestCase):
    def simulation(self, **overrides):
        cfg = config('free_market', months=8, renovation_enabled=True,
                     degradation_enabled=True, **overrides)
        s = Simulation(cfg)
        s.city.month = 1
        # One previous-month neighborhood comparable; current and future leases
        # must not enter this estimate.
        s.city.rental_history = [RentalRecord(0, 'reference', 'A4', 'N2', 1000, 1, False)]
        return s

    def test_240_post_construction_payments_and_most_lucrative_affordable_option(self):
        s = self.simulation()
        a = s.city.apartments['A6']
        owner = s.city.landlords[a.owner_id]
        owner.cash = 100000
        options = renovation_options(s.city, a, s.config.economy, s.policy)
        self.assertEqual([(option.gain, option.duration) for option in options], [(1, 1), (2, 3)])
        rate = s.config.economy.monthly_discount_rate
        for option in options:
            self.assertEqual(option.cost, a.last_rent*{1:4, 2:10}[option.gain])
            self.assertAlmostEqual(option.expected_rent, 1000*(a.quality+option.gain))
            maintenance = a.operating_cost*(a.quality+option.gain)/a.quality
            self.assertAlmostEqual(option.expected_maintenance, maintenance)
            baseline = 1000*a.quality-a.operating_cost
            gain = option.expected_rent-maintenance-baseline
            self.assertAlmostEqual(option.comparison_monthly_net_rent, baseline)
            self.assertAlmostEqual(option.monthly_gain, gain)
            expected_pv = sum(gain/(1+rate)**month for month in range(option.duration+1, option.duration+241))
            self.assertAlmostEqual(option.present_value, expected_pv)
            factor=sum((1+rate)**(-month) for month in range(1,option.duration+1))
            self.assertAlmostEqual(option.foregone_rent_pv,baseline*factor)
            self.assertAlmostEqual(option.net_present_value, option.present_value-option.cost-option.foregone_rent_pv)
        best = max(options, key=lambda o:o.net_present_value)
        # Only A6 eligible in this neighborhood: rule out the other vacant units.
        s.city.apartments['A4'].last_renovation_month = 1
        s.city.apartments['A5'].last_renovation_month = 1
        before = owner.cash
        s._start_renovations()
        self.assertEqual(a.renovation_quality_gain, best.gain)
        self.assertEqual(owner.cash, before-best.cost)
        self.assertEqual(a.state, 'renovating')
        self.assertNotIn(a, s.city.available())

    def test_initial_matching_transactions_are_early_comparables(self):
        s=self.simulation()
        s.city.rental_history.clear()
        s.city.initialization_events=[dict(event="initial_lease_started", month=0,
            neighborhood_id="N2", rent=2000, quality=2)]
        a=s.city.apartments['A6']
        options=renovation_options(s.city,a,s.config.economy,s.policy)
        self.assertTrue(options)
        self.assertAlmostEqual(options[0].expected_rent,1000*(a.quality+options[0].gain))
        s.city.month=4
        self.assertEqual(renovation_options(s.city,a,s.config.economy,s.policy),[])

    def test_foregone_rent_can_make_an_otherwise_profitable_project_unattractive(self):
        s=self.simulation(renovation_quality_gains=(1,),renovation_rent_multipliers=(4,),renovation_durations=(2,))
        a=s.city.apartments['A6']
        rate=s.config.economy.monthly_discount_rate
        cost=4*a.last_rent
        # Set the 240-payment annuity just above construction cost.
        desired_pv=cost+10
        incremental_margin=desired_pv/sum((1+rate)**(-month) for month in range(3,243))
        references={'N2':a.operating_cost/a.quality + incremental_margin}
        forgone=a.quality*incremental_margin*sum((1+rate)**(-month) for month in (1, 2))
        self.assertGreater(forgone, desired_pv-cost)
        self.assertEqual(renovation_options(s.city,a,s.config.economy,s.policy,references),[])

    def test_historical_run_without_horizon_replays_its_perpetuity(self):
        sim = self.simulation()
        raw = sim.config.as_dict()
        del raw["economy"]["renovation_horizon_months"]
        with TemporaryDirectory() as folder:
            (Path(folder)/"config_resolved.json").write_text(json.dumps(raw))
            historical = load_saved_config(folder).economy
        self.assertIsNone(historical.renovation_horizon_months)
        unit = sim.city.apartments["A6"]
        option = renovation_options(sim.city, unit, historical, sim.policy)[0]
        r = historical.monthly_discount_rate
        self.assertAlmostEqual(option.present_value, option.monthly_gain/r/(1+r)**option.duration)

    def test_historical_menu_survives_new_construction_times(self):
        raw = config().as_dict()
        e = raw["economy"]
        for field in ("renovation_rent_multipliers", "renovation_quality_gains",
                      "renovation_durations", "full_renovation_duration"):
            del e[field]
        with TemporaryDirectory() as folder:
            (Path(folder)/"config_resolved.json").write_text(json.dumps(raw))
            historical = load_saved_config(folder).economy
        self.assertEqual(list(historical.renovation_quality_gains), [1, 2, 3])
        self.assertEqual(list(historical.renovation_durations), [2, 4, 6])

    def test_small_upgrade_gain_is_rejected_despite_large_total_rent(self):
        from rental_abm.policies import make_policy

        s = self.simulation(maintenance_cost_model="affine", renovation_quality_gains=(1,),
                            renovation_rent_multipliers=(4000/1660,), renovation_durations=(2,))
        a = s.city.apartments["A6"]
        a.quality, a.operating_cost, a.last_rent, a.stabilized = 5, 650, 1660, True
        policy = make_policy("stabilized", 0)
        references = {"N2": 310}
        economy = s.config.economy
        old = renovation_options(s.city, a, replace(economy, renovation_valuation_mode="total"), policy, references)
        self.assertEqual(len(old), 1)
        self.assertAlmostEqual(old[0].expected_rent-old[0].expected_maintenance, 910)
        self.assertAlmostEqual(old[0].cost, 4000)
        self.assertEqual(renovation_options(s.city, a, economy, policy, references), [])

    def test_zero_cash_cannot_start_projects_or_spend_future_rent(self):
        s=self.simulation()
        for owner in s.city.landlords.values():owner.cash=0
        before=asdict(s.city)
        s._start_renovations()
        self.assertEqual(asdict(s.city),before)
        with self.assertRaises(TransactionError):s.transactions.start_renovation('A6',1,100,2,120)
        self.assertEqual(asdict(s.city),before)
        s.city.landlords['L2'].cash=100
        s.transactions.start_renovation('A6',1,100,2,120)
        event=next(e for e in s.events if e['event']=='renovation_started')
        self.assertEqual(event['cash_before'],100)
        self.assertEqual(event['cash_after'],0)

    def test_cash_constraint_and_no_positive_margin(self):
        s = self.simulation()
        a = s.city.apartments['A6']
        owner = s.city.landlords[a.owner_id]
        owner.cash = 4*a.last_rent-1
        self.assertEqual(renovation_options(s.city,a,s.config.economy,s.policy), [])
        owner.cash = 4*a.last_rent
        self.assertEqual([o.gain for o in renovation_options(s.city,a,s.config.economy,s.policy)], [1])
        owner.cash = 1e6
        a.operating_cost = 20000
        self.assertEqual(renovation_options(s.city,a,s.config.economy,s.policy), [])
        a.operating_cost = 250
        s.city.rental_history.clear()
        self.assertEqual(renovation_options(s.city,a,s.config.economy,s.policy), [])

    def test_exact_trailing_three_month_window_and_neighborhood(self):
        s = self.simulation()
        a=s.city.apartments['A6'];s.city.month=5
        s.city.rental_history=[RentalRecord(month,'x','A6',nid,rent,1,False)
            for month,nid,rent in [(1,'N2',99999),(2,'N2',1000),(4,'N2',1000),
                                   (5,'N2',99999),(6,'N2',99999),(3,'N1',99999)]]
        options=renovation_options(s.city,a,s.config.economy,s.policy)
        self.assertTrue(options)
        for option in options:self.assertAlmostEqual(option.expected_rent,1000*(a.quality+option.gain))

    def test_downtime_completion_quality_maintenance_and_cooldown(self):
        for gain,duration in ((1,1),(2,3)):
            s=self.simulation();a=s.city.apartments['A6']
            oldq,oldcost=a.quality,a.operating_cost
            s.transactions.start_renovation(a.id,gain,100,duration,120)
            for month in range(1,1+duration):
                s.city.month=month;s._complete_renovations()
                self.assertEqual(a.state,'renovating')
                self.assertEqual(a.quality,oldq)
                self.assertNotIn(a,s.city.available())
                with self.assertRaises(TransactionError):s.transactions._check_move('T4',a.id,1000)
                cash=balance(s.city);flows=s._settle()
                expected=sum(l.rent for l in s.city.leases.values())-sum(
                    unit.operating_cost for unit in s.city.apartments.values() if unit.on_market)
                self.assertAlmostEqual(balance(s.city)-cash,expected)
            s.city.month=1+duration;s._complete_renovations()
            self.assertEqual(a.state,'on_market')
            self.assertAlmostEqual(a.quality,oldq+gain)
            self.assertAlmostEqual(a.operating_cost,oldcost*(oldq+gain)/oldq)
            self.assertIn(a,s.city.available())
            with self.assertRaises(TransactionError):s.transactions.start_renovation(a.id,1,100,2,120)
            s.city.month=121
            s.transactions.start_renovation(a.id,1,100,2,120)
            self.assertEqual(a.last_renovation_month,121)

    def test_occupied_unit_only_at_expiry_and_same_month_displacement(self):
        s=self.simulation();a=s.city.apartments['A1']
        before=asdict(s.city)
        with self.assertRaises(TransactionError):s.transactions.start_renovation(a.id,1,100,2,120)
        self.assertEqual(asdict(s.city),before)
        s.city.month=a.next_review_month
        s.transactions.start_renovation(a.id,1,100,2,120)
        self.assertEqual(s.city.tenants['T1'].status,'displaced')
        s.city.assert_invariants()
        s._price_vacancies({'N1':1000,'N2':1000})
        s._ordinary_choices(set(),{}, {'N1':1000,'N2':1000})
        self.assertNotIn('T1',s.city.displaced_sources)
        self.assertTrue(any(e['event']=='relocation' and e['tenant_id']=='T1'
                            and e['reason'].startswith('renovation_') for e in s.events))
        s.city.assert_invariants()

    def test_degradation_schedule_all_states_floor_and_cost_scaling(self):
        s=self.simulation()
        for a in s.city.apartments.values():a.quality=2.5;a.operating_cost=875
        s.city.apartments['A4'].withdrawn=True
        s.transactions.start_renovation('A6',1,100,200,120)
        s.city.month=119;s._degrade_quality()
        self.assertTrue(all(a.quality==2.5 for a in s.city.apartments.values()))
        s.city.month=120;s._degrade_quality()
        for a in s.city.apartments.values():
            self.assertEqual(a.quality,1.5);self.assertEqual(a.operating_cost,525)
        s._degrade_quality()
        self.assertTrue(all(a.quality==1.5 for a in s.city.apartments.values()))
        s.city.month=240;s._degrade_quality()
        s.city.month=360;s._degrade_quality()
        self.assertTrue(all(a.quality==.5 and a.operating_cost==175 for a in s.city.apartments.values()))

    def test_withdrawn_units_can_renovate_and_reservations_are_protected(self):
        s=self.simulation();a=s.city.apartments['A6'];a.withdrawn=True
        s.city.month = s.transactions.withdrawal_reentry_month(a)
        s.transactions.start_renovation(a.id,1,100,2,120)
        self.assertFalse(a.withdrawn);self.assertEqual(a.state,'renovating')
        s.city.assert_invariants()
        from rental_abm.entities import PendingMove
        s.city.pending_moves.append(PendingMove('T1','A1','A4',1000,s.city.month+1))
        with self.assertRaises(TransactionError):s.transactions.start_renovation('A4',1,100,2,120)

    def test_stabilized_legal_cap_limits_expected_rent(self):
        s=self.simulation();a=s.city.apartments['A4']
        from rental_abm.policies import make_policy
        policy=make_policy('stabilized',.02)
        self.assertEqual(renovation_options(s.city,a,s.config.economy,policy), [])
        options=renovation_options(s.city,a,s.config.economy,policy,{"N2": 600})
        for o in options:self.assertLessEqual(o.expected_rent,a.last_rent*1.02)
        self.assertTrue(options)

    def test_configuration_validation(self):
        for overrides in ({'renovation_durations':[2]}, {'renovation_quality_gains':[]},
                          {'renovation_cooldown_months':0}, {'minimum_quality':0},
                          {'randomize_initial_renovation_timing':1},
                          {'renovation_valuation_mode':'bad'},
                          {'renovation_horizon_months':0}, {'renovation_horizon_months':2.5},
                          {'renovation_horizon_months':True},
                          {'degradation_interval_months':1.5}, {'renovation_rent_multipliers':[4,-10,20]}):
            with self.assertRaises(ValueError):config(**overrides).validate()

    def test_integrated_cash_accounting_saved_states_and_replay(self):
        with TemporaryDirectory() as temporary:
            cfg=config('free_market',months=8,renovation_enabled=True,degradation_enabled=True,
                       randomize_initial_renovation_timing=True, renovation_cooldown_months=4,
                       randomize_initial_degradation_timing=True,
                       degradation_interval_months=4)
            s=Simulation(cfg)
            s.city.rental_history=[RentalRecord(0,'reference','A4','N2',1000,1,False)]
            first=s.run(output_dir=Path(temporary)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(temporary)/'second')
            for name in ('initial_state.json','final_state.json','monthly.csv','apartments.csv',
                         'landlords.csv','tenants.csv','events.jsonl'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            with (first/'monthly.csv').open() as handle: rows=list(csv.DictReader(handle))
            self.assertGreater(sum(float(r['renovation_costs']) for r in rows),0)
            initial=json.loads((first/'initial_state.json').read_text())
            for unit in initial['apartments'].values():
                self.assertIn(unit['initial_renovation_eligible_month'], range(1, 5))
                self.assertIn(unit['initial_wear_age_months'], range(4))
                self.assertIsNone(unit['last_renovation_month'])
            events=[json.loads(line) for line in (first/'events.jsonl').read_text().splitlines()]
            starts=[event for event in events if event['event']=='renovation_started']
            for event in starts:
                self.assertGreaterEqual(event['month'], event['eligible_from_month'])
                self.assertGreaterEqual(event['cash_before'], event['cost'])
            cash=sum(l['cash'] for l in initial['landlords'].values())
            for row in rows:
                cash+=float(row['gross_rental_income'])-float(row['operating_costs'])-float(row['renovation_costs'])
                cash-=float(row['turnover_costs'])+float(row['buyout_payments'])
                self.assertAlmostEqual(float(row['landlord_cash'])+float(row['escrow_balance']),cash,places=6)
            with (first/'apartments.csv').open() as handle: apartments=list(csv.DictReader(handle))
            for row in apartments:
                self.assertEqual(int(row['initial_renovation_eligible_month']),
                                 initial['apartments'][row['apartment_id']]['initial_renovation_eligible_month'])
                if row['state']=='renovating':
                    self.assertFalse(row['tenant_id']);self.assertFalse(row['asking_rent'])
                    self.assertEqual(float(row['maintenance_paid']),0)
            self.assertTrue((first/'plots/rents.pdf').is_file())
            self.assertTrue((first/'plots/renovations.pdf').is_file())
