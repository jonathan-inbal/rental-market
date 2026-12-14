"""Fixed-date contract, investment and pricing checks. Never run a city."""
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from common import config
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.entities import PendingMove
from rental_abm.initialization import load_city, load_initial_state
from rental_abm.investment import portfolio_investments
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_calendar import ConditionPeriod
from rental_abm.landlord_profit import _changing_deadlines, annuity
from rental_abm.metrics import monthly_metrics
from rental_abm.policies import make_policy
from rental_abm.transactions import Transactions, TransactionError
from rental_abm.vacancy_beliefs import VacancyDemand
from test_capital_allocation import market_at_expiry, project
from test_shared_landlord_profit import fixture


class ContractTests(TestCase):
    def test_market_first_lease_then_perpetual_cap_for_both_sources_of_housing(self):
        for scenario in ("stabilized", "stabilized_full"):
            for reserve in (False, True):
                with self.subTest(scenario=scenario, reserve=reserve):
                    s, u = market_at_expiry(100000., ("A",))
                    policy = make_policy(scenario, 0.)
                    city = s.city
                    home = replace(u, id="new", last_rent=500., reserve_stock=reserve,
                                   original_awaiting_first_lease=not reserve,
                                   reserve_first_entry_month=12 if reserve else None)
                    city.apartments[home.id] = home
                    city.landlords["L"].apartment_ids.append(home.id)
                    self.assertTrue(policy.regulated(home))
                    self.assertTrue(math.isinf(policy.maximum_legal_rent(home, 25, new_lease=True)))
                    tr = Transactions(city, policy, s.emit, .005, 240)
                    tr.move("tenant_A", "new", 1600.)
                    self.assertTrue(city.leases["new"].market_priced)
                    self.assertFalse(home.awaiting_first_lease)
                    for turnover in (False, True):
                        self.assertEqual(policy.maximum_legal_rent(home, 37, new_lease=turnover), 1600.)
                    tr.move("tenant_A", None, 700.)
                    home.available_from = city.month
                    with self.assertRaisesRegex(TransactionError, "illegal"):
                        tr.move("tenant_A", "new", 1601.)
                    self.assertTrue(math.isinf(make_policy("buyout_reset", 0.).maximum_legal_rent(
                        home, 37, new_lease=True)))

    def test_abandoned_month_zero_matches_cannot_create_permanent_ceiling(self):
        cfg = config("stabilized")
        city = load_city(replace(cfg, run=replace(cfg.run, initialization="matching")))
        self.assertTrue(all(a.awaiting_first_lease for a in city.apartments.values()))
        tr = Transactions(city, make_policy("stabilized", 0.), lambda *_a, **_k: None, .005, 240)
        tr.start_initial_lease("T1", "A1", 700., 8)
        tr.reassign_initial_lease("T1", "A2", 800.)
        self.assertTrue(city.apartments["A1"].awaiting_first_lease)
        self.assertFalse(city.apartments["A2"].awaiting_first_lease)
        tr.decline_initial_lease("T1")
        self.assertTrue(city.apartments["A2"].awaiting_first_lease)
        tr.start_initial_lease("T2", "A1", 900., 5)
        with TemporaryDirectory() as tmp:
            state = Path(tmp)/"initial_state.json"
            state.write_text(json.dumps(asdict(city)))
            restored = load_initial_state(state)
        self.assertFalse(restored.apartments["A1"].awaiting_first_lease)
        self.assertTrue(restored.apartments["A2"].awaiting_first_lease)
        self.assertEqual(tr.policy.maximum_legal_rent(restored.apartments["A1"], 9, new_lease=True), 900.)

    def test_displacement_follows_notice_even_if_tenant_has_already_moved(self):
        for advance in (False, True):
            s, u = market_at_expiry(100000., ("A",))
            city = s.city
            city.leases["A"].renewal_notice_month = city.leases["A"].offered_renewal_rent = None
            city.leases["A"].next_review_month = u.next_review_month = city.month+1
            s.transactions.announce_renovation("A", 1., 15000., 1, 120)
            if advance:
                city.apartments["B"] = replace(u, id="B")
                move = PendingMove("tenant_A", "A", "B", 1050., city.month+1, "nonrenewal_move")
                s.transactions.schedule_move(move)
            city.month += 1
            s.events.clear()
            if advance:
                s.transactions.execute_move(move)
            s._start_due_renovations()
            start, = (e for e in s.events if e["event"] == "renovation_started")
            self.assertEqual(start["occupied"], not advance)
            self.assertEqual(start["advance_move_tenant_id"], "tenant_A" if advance else None)
            metrics = monthly_metrics(city, s.policy, "buyout_reset", s.events, {})
            self.assertEqual(metrics["renovation_displacements"], 1)

    def test_renovation_competes_before_first_withdrawal_and_cooldown(self):
        for cash, expected in [(15000., "renovating"), (14999., "withdrawn")]:
            s, unit = market_at_expiry(cash, ())
            unit.last_listing_month, unit.listing_start_month = 24, 13
            unit.asking_rent = 1100.
            with patch.object(s.appraisal, "withdrawal_wait", return_value=(1000., 7.)):
                pending = []
                s._price_vacancies({}, pending_withdrawals=pending)
                self.assertFalse(s.city.available())
                self.assertFalse(unit.withdrawn)
                self.assertIsNone(unit.earliest_reentry_month)
                s._fund_capital(([(project(1, 15000., 8000.), "A")], None, None), {}, {})
                s._resolve_vacancy_review(*pending[0])
            self.assertEqual(unit.state, expected)
            self.assertEqual(s.transactions.in_withdrawal_cooldown(unit), expected=="withdrawn")
            self.assertEqual(s.city.landlords["L"].cash, 0 if expected=="renovating" else cash)
            self.assertEqual(sum(e["event"]=="apartment_withdrawn" for e in s.events), int(expected=="withdrawn"))
            self.assertEqual(monthly_metrics(s.city,s.policy,"buyout_reset",s.events,{})["renovation_displacements"], 0)


class ScreeningTests(TestCase):
    def test_portfolio_and_individual_menu_equal_exhaustive_under_flat_cap(self):
        s, unit = fixture("stabilized_full")
        cfg = load_config(DEFAULT_CONFIG_PATH)
        self.assertTrue(cfg.economy.renovation_npv_screening)
        s.city.opening_stock_basis = (5.,450.)
        unit.quality, unit.operating_cost, unit.last_rent = 3.,495.,800.
        unit.reservation_profit_share = .25
        s.city.landlords["L"].cash = 1e6
        def menu(on, batched, notice=0):
            app = LandlordAppraisal(replace(cfg,economy=replace(cfg.economy,renovation_npv_screening=on)),
                                    s.city,s.policy)
            audit = {}
            options = (portfolio_investments(app, [(unit,notice)], audit) if batched else
                       [(o,unit.id) for o in app.projects(unit, notice=notice, audit=audit)])
            return options, audit
        full, exact = menu(False,True)
        for batch in (True,False):
            choices, records = menu(True,batch)
            self.assertEqual(choices,full)
            self.assertEqual(records.keys(),exact.keys())
            rejected = [k for k,r in records.items() if r["result"]=="dominated_by_npv_bound"]
            self.assertTrue(rejected)
            for key in rejected:
                r = records[key]
                self.assertNotIn("incremental_pv",r)
                self.assertLessEqual(exact[key]["project_pv"],r["project_pv_upper_bound"]+1e-6)
                self.assertLess(r["project_pv_upper_bound"],r["comparison_pv"])
        for scenario, cap, first in [("free_market",0.,False),("buyout_reset",0.,False),
                                      ("stabilized",.02,False),("stabilized",0.,True)]:
            s.policy = make_policy(scenario,cap)
            unit.original_awaiting_first_lease = first
            self.assertEqual(menu(False,True),menu(True,True))

    def test_unsupported_cost_rules_and_disabled_screen_are_exhaustive(self):
        cfg = load_config(DEFAULT_CONFIG_PATH)
        with self.assertRaises(ValueError):
            replace(cfg,economy=replace(cfg.economy,renovation_npv_screening="false")).validate()
        s,u = fixture("stabilized")
        s.city.opening_stock_basis = (5.,450.)
        u.reservation_profit_share = .3
        for change in (dict(tax_rate=.05),dict(inflation_rate=.01),dict(maintenance_cost_model="affine")):
            app=LandlordAppraisal(replace(cfg,economy=replace(cfg.economy,**change)),s.city,s.policy)
            records={}
            app.projects(u,audit=records)
            self.assertTrue(any("project_pv" in row for row in records.values()))
            self.assertFalse(any("project_pv_upper_bound" in row for row in records.values()))


class ForecastTests(TestCase):
    def forecast(self, policy="free_market"):
        s,u = fixture(policy,month=119)
        u.quality,u.operating_cost,u.last_rent = 2.,621.25,800.
        u.initial_wear_age_months=0
        s.city.opening_stock_basis=(5.,450.)
        f=LandlordAppraisal(load_config(DEFAULT_CONFIG_PATH),s.city,s.policy).forecast(u)
        f.vacancy_demand=VacancyDemand(750.,0.,(0.,0.,0.))
        return f

    def test_wear_updates_ask_and_hazard_only_until_agreement(self):
        f=self.forecast()
        self.assertAlmostEqual(f.floor,745.5)
        demand=VacancyDemand(1200.,0.,(math.log(3),0.,0.))
        periods=(ConditionPeriod(0,2.,621.25,0.,800.,2000.,f.vacancy_demand),
                 ConditionPeriod(1,1.,1000.,0.,700.,1500.,demand))
        with patch.object(f,"condition_periods",return_value=periods):
            path,_,_=f.path(np.array([750.]),3,0,None)
            np.testing.assert_allclose(path.prices[:,0],[750.,1200.,1200.])
            np.testing.assert_allclose(path.mass[:,0],[.5,.375,.09375])
            self.assertAlmostEqual(f.evaluate(750.,3,occupied=True).receipts,750.*annuity(3,f.v))
            forecast=f.evaluate(750.,3)
            expected=750.*.5*annuity(3,f.v)+1200.*(.375*f.v*annuity(2,f.v)+.09375*f.v**3)
            self.assertAlmostEqual(forecast.receipts,expected)
            # The minimum becomes infeasible. The next review still occurs at age 12.
            with patch.object(f,"condition_periods",return_value=(periods[0],replace(periods[1],quote_cap=1100.))):
                path,deadline,_=f.path(np.array([750.]),20,10,None)
                self.assertEqual(deadline,2)
                np.testing.assert_allclose(path.mass[:,0],[.5,0.])

    def test_cap_exception_and_markdown_clock_survive_wear(self):
        f=self.forecast("stabilized")
        path,_,_=f.path(np.array([750.]),3,5,None)
        self.assertAlmostEqual(path.prices[1,0],800.)
        f=self.forecast()
        path,_,_=f.path(np.array([1500.]),3,5,None)
        self.assertAlmostEqual(path.prices[1,0],1350.)
        # A wear event during the release delay changes even the first quote.
        path,_,_=f.path(np.array([750.]),3,0,None,delay=1)
        self.assertAlmostEqual(path.prices[0,0],1200.)

    def test_closed_form_wait_handles_zero_and_threshold(self):
        f=self.forecast()
        f.outlook=None
        for probability in (0.,.01,1./7.,.5,1.):
            f.vacancy_demand = type("Fixed",(),dict(reserved_share=.25,probability=lambda _,r:np.full_like(r,probability)))()
            value=f.additional_unpaid_wait(np.array([750.]),12,1)[0]
            if probability:
                self.assertAlmostEqual(value,(1-probability)/probability+.25)
            else:
                self.assertTrue(math.isinf(value))

    def test_review_vector_matches_independent_month_by_month_wait(self):
        rng=np.random.default_rng(32)
        for ticks in ([10,20,23,36],[100,210],[3,4,5,8,12,13]):
            h=np.zeros((240,4))
            for t in [0]+ticks:
                h[t:]=rng.choice([0.,.04,.11,.22,.7,1.],size=4)
            for window in (1,7,36):
                expected=[]
                for column in h.T:
                    for t in range(12,len(column)):
                        segment=column[t:t+window]
                        wait=(1.-segment[-1])/segment[-1] if segment[-1] else math.inf
                        for rate in reversed(segment[:-1]):
                            wait=(1.-rate)*(1.+wait) if rate<1 else 0.
                        if wait+.25 > 6:
                            break
                    else:
                        t=len(column)
                    expected.append(t)
                actual=_changing_deadlines(h,12,window,6.,.25)
                np.testing.assert_array_equal(np.broadcast_to(actual,(4,)),expected)
