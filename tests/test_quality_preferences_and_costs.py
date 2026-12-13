"""Check quality tradeoffs and cash flows without advancing the housing market."""
from dataclasses import asdict, replace
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
import json
import unittest

import numpy as np
import pandas as pd

from common import config, Simulation
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.decisions import make_rules
from rental_abm.entities import Tenant
from rental_abm.initialization import load_initial_state
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.maintenance import cost_at_quality, quality_factor
from rental_abm.policy_comparison import opening_outcomes, paired_income_gain
from rental_abm.welfare import willingness_to_pay


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(DEFAULT_CONFIG_PATH)
        self.e = self.cfg.economy
        self.rule = make_rules(self.cfg).utility
        self.rule.set_reference(6000., 1., {})
        self.tenant = Tenant("T", 6000., .35, {})

    def test_fixed_cost_bands_actual_and_forecast(self):
        q = [1., 2., 3., 3.0001, 4., 5.5, 7., 8.5, 10.]
        expected = [1000., 621.25, 495., 450., 450., 437.50, 425., 412.50, 400.]
        np.testing.assert_allclose([200.*quality_factor(x, self.e) for x in q], expected)
        unit = SimpleNamespace(quality=2., operating_cost=621.25+300., maintenance_rent_surcharge=300.)
        self.assertAlmostEqual(cost_at_quality(unit, 4., self.e), 750.)
        unit.quality, unit.operating_cost = 4., 750.
        self.assertAlmostEqual(cost_at_quality(unit, 2., self.e), 921.25)
        self.assertAlmostEqual(cost_at_quality(unit, 10., self.e), 700.)  # $400 fixed + $300 assessed.

    def test_condition_discount_is_configurable_and_archived_banded_curve_replays(self):
        changed = replace(self.e, maintenance_discount_start_quality=6., maintenance_discount_at_ten=.2)
        self.assertAlmostEqual(200.*quality_factor(5., changed), 450.)
        self.assertAlmostEqual(200.*quality_factor(8., changed), 405.)
        legacy = load_config(DEFAULT_CONFIG_PATH.with_name("city_900_units_720_households_360_months.toml")).economy
        self.assertAlmostEqual(200.*quality_factor(7., legacy), 450.)
        self.assertAlmostEqual(200.*quality_factor(10., legacy), 700.)
        for invalid in (dict(maintenance_discount_start_quality=10.), dict(maintenance_discount_at_ten=-.1),
                        dict(maintenance_discount_at_ten=.5, maintenance_quality_sensitivity=2.)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                replace(self.cfg, economy=replace(self.e, **invalid)).validate()

    def test_owner_appraisal_prices_cost_savings_for_repairs(self):
        cfg = config("free_market", maintenance_cost_model=self.e.maintenance_cost_model)
        sim = Simulation(cfg)
        unit = sim.city.apartments["A1"]
        unit.quality, unit.operating_cost, unit.maintenance_rent_surcharge = 1., 1100., 100.
        owner = LandlordAppraisal(cfg, sim.city, sim.policy)
        self.assertAlmostEqual(owner.forecast(unit).costs.fixed, 1000.)
        self.assertAlmostEqual(owner.forecast(unit, quality=4., delay=2).costs.fixed, 450.)
        self.assertAlmostEqual(owner.forecast(unit, quality=7., delay=8).costs.fixed, 425.)
        self.assertAlmostEqual(owner.forecast(unit, quality=10., delay=8).costs.fixed, 400.)

    def test_quality_is_concave_and_higher_center_changes_real_choices(self):
        q = np.arange(1., 11.)
        terms = self.rule.terms(self.tenant, 6000.)
        u = terms.score_options(np.ones(10), q, 0.)
        np.testing.assert_allclose(u, [self.rule.with_income(self.tenant, 1., x, {}, 6000.) for x in q])
        self.assertLess(u[0], 0.)
        self.assertEqual(terms.score(1., 2.5, 0.), 0.)
        self.assertTrue((np.diff(u) > 0).all())
        self.assertTrue((np.diff(u, 2) < 0).all())
        richer = self.rule.terms(self.tenant, 12000.)
        self.assertAlmostEqual(richer.quality_center, 4.)
        self.assertAlmostEqual(self.rule.terms(self.tenant, 18000.).quality_center, 5.)
        for shifted in (richer, self.rule.terms(replace(self.tenant, quality_center_offset=.7), 6000.)):
            self.assertGreater(shifted.score(1., 5., 0.)-shifted.score(1., 2., 0.), u[4]-u[1])
        suburbs = self.rule.with_income(self.tenant, 3000., 5., {}, 6000.)
        city = self.rule.with_income(self.tenant, 3500., 2., {}, 6000.)
        wtp = willingness_to_pay(2200., 3500., city, suburbs, .35, self.e.spending_utility_multiplier)
        self.assertAlmostEqual(self.rule.with_income(self.tenant, 5700.-wtp, 2., {}, 6000.), suburbs)

    def test_opening_percentiles_freeze_and_rehydrate_from_state(self):
        # An assigned fixture exercises initialization with no market matching or settlement.
        cfg = config("free_market", quality_utility_rule="centered", spending_utility_multiplier=2.,
                     income_reference_mode="initial", utility_quality_reference=1.)
        cfg = replace(cfg, components=replace(cfg.components, utility="income_sensitive"))
        sim = Simulation(cfg)
        incomes = [sim.city.tenants[lease.tenant_id].income_at(0) for lease in sim.city.leases.values()]
        knots = np.r_[np.mean(incomes), np.quantile(incomes, [.95, .99])]
        rule = sim.rules.utility
        for income, target in zip(knots, [2.5, 4., 5.]):
            self.assertAlmostEqual(rule.terms(self.tenant, income).quality_center, target)
        before = sim.city.quality_income_ratios
        sim.city.tenants[next(iter(sim.city.leases.values())).tenant_id].income *= 4
        sim._refresh_neighborhoods(emit=False)
        self.assertEqual(sim.city.quality_income_ratios, before)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "initial_state.json"
            path.write_text(json.dumps(asdict(sim.city)))
            restored = load_initial_state(path)
            self.assertEqual(restored.quality_income_ratios, before)
            self.assertEqual(restored.tenants["T1"].quality_center_offset, sim.city.tenants["T1"].quality_center_offset)

    def test_seeded_tastes_and_monotone_compensation(self):
        stub = SimpleNamespace(config=self.cfg)
        first = replace(self.tenant)
        for tenant in (self.tenant, first):
            Simulation._initialize_preferences(stub, tenant)
        self.assertEqual(first.quality_center_offset, self.tenant.quality_center_offset)
        Simulation._initialize_preferences(stub, first)
        self.assertEqual(first.quality_center_offset, self.tenant.quality_center_offset)
        other = replace(first, id="entrant", quality_center_offset=None)
        Simulation._initialize_preferences(stub, other)
        self.assertNotEqual(other.quality_center_offset, first.quality_center_offset)
        for alpha in (.1, .35, .8, .99):
            tenant = replace(first, alpha=alpha)
            for q in (1., 3., 10.):
                scores = [self.rule.with_income(tenant, y-1300., q, {}, y) -
                          (1-alpha)*np.log1p(y/6000.) for y in np.geomspace(1301., 1e6, 80)]
                self.assertTrue((np.diff(scores) > 0).all())

    def test_matched_welfare_revalues_center_for_city_and_suburbs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            h = dict(alpha=.35, theta={}, income=6000., retirement_month=None, retirement_ratio=1.,
                     demographic_exit_month=None, suburbs_affinity=0., coethnic_preference=0.,
                     quality_center_offset=.5, work_neighborhood_id=None, demographic_group="A",
                     buyout_income_streams=[])
            self.tenant.quality_center_offset = .5
            initial = dict(tenants={"T":h}, leases={"A":{"tenant_id":"T"}},
                           outside_benchmark={"quality":2., "attributes":{}}, commute_times={"suburbs":{"N":90.}})
            (root/"initial_state.json").write_text(json.dumps(initial))
            (root/"events.jsonl").write_text("")
            monthly = dict(month=[1, 2], income_price_index=1., suburbs_rent=1500., utility_income_reference=6000.)
            pd.DataFrame(monthly).to_csv(root/"monthly.csv", index=False)
            def value(y, rent, q):
                return self.rule.with_income(self.tenant, y-rent-300., q, {}, y)
            home = dict(month=[1], tenant_id="T", status="resident", rent=2500., income=6000.,
                        apartment_quality=3., utility=value(6000.,2500.,3.), commute_minutes=0.,
                        attachment_utility_bonus=0., coethnic_utility_bonus=0.)
            pd.DataFrame(home).to_csv(root/"tenants.csv", index=False)
            outcomes = opening_outcomes(root, self.cfg.as_dict())
            np.testing.assert_allclose(outcomes.u, [value(6000.,2500.,3.), value(6000.,1500.,2.)])
            reference = outcomes.copy()
            reference["u"] = [value(5600.,2500.,3.), value(5600.,1500.,2.)]
            result = paired_income_gain(outcomes, reference)
            np.testing.assert_allclose(result.realized_bundle_income_gain, [400.,400.], atol=1e-8)
