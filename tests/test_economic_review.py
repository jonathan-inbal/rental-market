import math
import json
import unittest
from copy import deepcopy
from dataclasses import replace
from tempfile import TemporaryDirectory
from pathlib import Path

import numpy as np
import pandas as pd
from common import Simulation, config
from rental_abm.commuting import commute_minutes
from rental_abm.entities import BuyoutIncomeStream, RentalRecord, Tenant
from rental_abm.lifecycle import initialize_lifecycle
from rental_abm.policy_comparison import common_suburban_price, paired_income_gain, save_matched_accounts
from rental_abm.renovations import renovation_options
from rental_abm.transactions import TransactionError


class EconomicReviewTests(unittest.TestCase):
    def test_matched_welfare_checks_utility_of_every_policy(self):
        with TemporaryDirectory() as root:
            paths = []
            for name, utility in (("free_market", "income_sensitive"), ("stabilized", "log_housing")):
                path = Path(root) / name
                path.mkdir()
                cfg = config(name, utility_quality_reference=1., spending_utility_multiplier=2.).as_dict()
                cfg["components"]["utility"] = utility
                (path / "config_resolved.json").write_text(json.dumps(cfg))
                paths.append(path)
            with self.assertRaisesRegex(ValueError, "stabilized"):
                save_matched_accounts(paths, root)

    def test_six_completed_vacant_months_then_observed_recovery(self):
        cfg = config("free_market")
        sim = Simulation(replace(cfg, pricing=replace(cfg.pricing, withdrawal_rule="vacancy_clock")))
        unit = sim.city.apartments["A6"]
        unit.operating_cost = 100.
        sim.rules.pricing = lambda *args, **kwargs: 80.
        market = {"N2": 60., "N1": 60.}
        for month in range(1, 7):
            sim.city.month = month
            sim._price_vacancies(market)
            self.assertEqual(unit.asking_rent, 120.)
            self.assertFalse(unit.withdrawn)
        sim.city.month = 7
        sim._price_vacancies(market)
        self.assertTrue(unit.withdrawn)
        sim._reactivate_withdrawn(market)
        self.assertTrue(unit.withdrawn)
        eligible = unit.earliest_reentry_month
        low, high = cfg.pricing.withdrawal_cooldown_months
        self.assertTrue(low <= eligible - sim.city.month <= high)
        recovery = {"N2": 200., "N1": 200.}
        sim.city.month = eligible - 1
        sim._reactivate_withdrawn(recovery)
        self.assertTrue(unit.withdrawn)
        sim.city.month = eligible
        sim._reactivate_withdrawn(market)
        self.assertTrue(unit.withdrawn)
        sim._reactivate_withdrawn(recovery)
        self.assertFalse(unit.withdrawn)
        self.assertIsNone(unit.floor_since_month)

    def test_index_uses_reset_signings_and_excludes_capped_and_future_contracts(self):
        sim = Simulation(config(suburbs_pricing_mode="median_ratio", suburbs_rent_index="market_signings",
                                suburbs_index_months=2, suburbs_index_quality=5., suburbs_quality_elasticity=.5))
        sim.city.month = 10
        def record(month, rent, quality, market):
            return RentalRecord(month, "T", "A", "N1", rent, quality, True, market_priced=market)
        sim.city.rental_history = [record(8, 500., 1.25, True), record(7, 9000., 5., True),
                                   record(10, 9000., 5., True)]
        sim.city.renewal_history = [record(9, 20., 5., False)]
        sim._update_suburbs_rent()
        self.assertEqual(sim.city.suburbs_pricing_median, 1000.)
        sim.city.month = 14
        sim._update_suburbs_rent()
        self.assertEqual(sim.city.suburbs_pricing_median, 1000.)
        self.assertEqual(sim.city.suburbs_median_source, "last_signing_index")

    def test_retirement_changes_base_income_and_commute_once_and_identical_survival(self):
        sim = Simulation(config(lifecycle_enabled=True))
        tenant = Tenant("RET", 5000., .3, {}, head_age=64.75,
                        buyout_income_streams=[BuyoutIncomeStream(250., 2, 8)])
        twin = deepcopy(tenant)
        for person in (tenant, twin):
            initialize_lifecycle(person, sim.config.economy, 12)
        self.assertEqual(tenant.demographic_exit_month, twin.demographic_exit_month)
        self.assertEqual(tenant.retirement_month, 3)
        self.assertEqual(tenant.income_at(2), 5250.)
        self.assertEqual(tenant.income_at(3), 3750.)
        self.assertEqual(tenant.income_at(8), 3500.)
        self.assertEqual(commute_minutes(sim.city, tenant, None, 3), 0.)
        older = Tenant("OLDER", 3000., .3, {}, head_age=79.)
        initialize_lifecycle(older, sim.config.economy, 12)
        self.assertEqual(older.income_at(1), 3000.)

    def test_owner_appraisal_matches_independent_discounted_cashflows(self):
        cfg = config("buyout_reset", renovation_enabled=True, renovation_evidence="owner_comparables",
                     renovation_valuation_mode="incremental", maintenance_rent_share=.15)
        sim = Simulation(cfg)
        sim.city.month = 2
        unit = sim.city.apartments["A1"]
        unit.operating_cost = 100.
        unit.maintenance_rent_surcharge = 0.
        sim.city.landlords[unit.owner_id].cash = 100000.
        sim.city.landlords[unit.owner_id].information_score = 1.
        sim.city.initial_market_rents.clear()
        sim.city.rental_history = [RentalRecord(1,"other","comp","N1",2000.,3.,False,listing_wait=2)]
        choices = renovation_options(sim.city,unit,cfg.economy,sim.policy,sim.project_pricing,renewal_quote=600.)
        opt = next(x for x in choices if x.gain == 2)
        r = cfg.economy.monthly_discount_rate
        new_fixed = 300.
        old_fixed = 100.
        old_tax = .15*(600+1500+1800)/3
        self.assertEqual(opt.expected_relet_months, 2)
        self.assertAlmostEqual(opt.expected_maintenance, new_fixed)
        def flow(month):
            baseline = 600.-old_fixed-(old_tax if month >= cfg.economy.maintenance_rent_review_months-2 else 0.)
            project = 0. if month < opt.duration else -new_fixed
            if month >= opt.duration+2:
                project += 2000.
            return project-baseline
        expected = sum(flow(t)/(1+r)**(t+1) for t in range(opt.duration+240)) - opt.cost
        self.assertAlmostEqual(opt.net_present_value, expected, places=6)
        # At zero interest, sum exactly the months in the window, even if a
        # scheduled reassessment or first rent receipt would occur after it.
        for months in (1, 2, 5, 40, 240):
            with self.subTest(post_construction_months=months):
                e = replace(cfg.economy, annual_discount_rate=0., renovation_horizon_months=months)
                options = renovation_options(sim.city, unit, e, sim.policy, sim.project_pricing, renewal_quote=600.)
                same_project = next((choice for choice in options if choice.gain == 2), None)
                expected = sum(flow(t) for t in range(opt.duration + months)) - opt.cost
                if expected > 0:
                    self.assertAlmostEqual(same_project.net_present_value, expected)
                else:
                    self.assertIsNone(same_project)
        sim.city.month += 1
        sim.city.landlords[unit.owner_id].information_score = 0.
        self.assertFalse(renovation_options(sim.city,unit,cfg.economy,sim.policy,sim.project_pricing,renewal_quote=600.))

    def test_vacant_only_protection_at_the_transaction_boundary(self):
        sim = Simulation(config(renovation_tenancy="vacant_only"))
        sim.city.month = 2
        cash = sim.city.landlords["L1"].cash
        with self.assertRaisesRegex(TransactionError, "protected"):
            sim.transactions.start_renovation("A1", 1, 100., 2, 120)
        self.assertEqual(sim.city.landlords["L1"].cash, cash)
        self.assertIn("A1", sim.city.leases)

    def test_income_inversion_and_hardship_are_in_different_units(self):
        rows = pd.DataFrame(dict(month=[1,1,2],tenant_id=["A","B","A"],y=[2000.,500.,500.],
                                 r=[500.]*3,expense=[300.]*3,k=[1.5]*3,b=[0.]*3,d=[0.]*3,time=[0.]*3,
                                 ref=[4000.]*3,exponent=[1.]*3,sensitivity=[1.]*3,
                                 u=[1.5*math.log(1200), np.nan,np.nan],hardship=[False,True,True]))
        ref = rows.copy()
        ref.loc[0,"u"] = 1.5*math.log(1000.)
        ref.loc[1,["u","hardship"]] = [0.,False]
        result = paired_income_gain(rows,ref)
        self.assertAlmostEqual(result.loc[1,"realized_bundle_income_gain"],200.)
        self.assertEqual(result.loc[1,"valued_households"],1)
        self.assertEqual(result.loc[1,"unvalued_households"],1)
        self.assertEqual(result.loc[2,"unvalued_households"],1)
        self.assertTrue(np.isnan(result.loc[2,"realized_bundle_income_gain"]))
        pd.testing.assert_frame_equal(paired_income_gain(rows,ref,after_month=1), result.loc[[2]])
        with self.assertRaisesRegex(ValueError, "identical opening households"):
            paired_income_gain(rows.iloc[1:],ref,after_month=1)

    def test_landlord_does_not_pay_for_a_voluntary_move(self):
        sim = Simulation(config(renewal_timing="expiry", buyout_no_deal="ordinary_choice"))
        sim.city.month = 2
        tenant = sim.city.tenants["T1"]
        for unit in sim.city.available():
            unit.asking_rent = 350.
        sim._visible_units = lambda tenant, available, rng, **kwargs: list(available)
        sim._ordinary_choices(set(sim.city.tenants)-{"T1"}, {"T1": (5000., 600.)}, renewal_quotes={"T1": 600.})
        decisions = [e for e in sim.events if e["event"] == "buyout_no_deal_choice"]
        self.assertTrue(decisions[0]["would_move"])
        self.assertNotEqual(tenant.apartment_id, "A1")
        self.assertFalse(tenant.buyout_income_streams)
        self.assertFalse(any(e["event"] == "buyout_completed" for e in sim.events))

    def test_common_price_restores_suburban_feasibility(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            pd.DataFrame([dict(month=1,status="resident",income=2100.,alpha=.5,utility_consumption=1000.,
                               utility=math.log(1000.),suburbs_nonspending_utility=0.)]).to_csv(path/"tenants.csv",index=False)
            e = dict(spending_utility_multiplier=2.,monthly_nonhousing_expenses=300.)
            self.assertAlmostEqual(common_suburban_price(path,pd.Series({1:2000.}),e).iloc[0],1000.)
            self.assertAlmostEqual(common_suburban_price(path,pd.Series({1:1300.}),e).iloc[0],500.)

