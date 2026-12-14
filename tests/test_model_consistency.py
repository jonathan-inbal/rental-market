"""Cross-component checks at fixed decision dates. No market clocks are advanced."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import pandas as pd

from common import config, ROOT
from rental_abm.calibration import save_calibration
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.decisions import make_rules
from rental_abm.entities import BuyoutIncomeStream, PostedRent, Tenant
from rental_abm.information import initialize_score
from rental_abm.landlord_calendar import RelettingTerms, RenewalEvidence, record_expiries
from rental_abm.lifecycle import initialize_lifecycle
from rental_abm.suburbs_pricing import listing_reference
from rental_abm import successor_spells
from rental_abm.transactions import Transactions
from rental_abm.welfare import period_welfare_totals


class ModelConsistency(TestCase):
    def test_standard_presets_share_live_economic_rules(self):
        for path in (ROOT/"configs").glob("city*.toml"):
            cfg = load_config(path)
            with self.subTest(path=path.name):
                self.assertEqual((cfg.pricing.quote_reference_rule, cfg.pricing.opening_decision_rule,
                                  cfg.pricing.condition_upside_weight), ("condition_buckets", "condition_profit", 0.))
                self.assertEqual(cfg.economy.suburbs_rent_index, "vacancy_listings")
                self.assertEqual(cfg.economy.housing_forecast_rule, "lease_term")
                self.assertEqual((cfg.economy.reserve_appraisal_interval_months, cfg.economy.investment_priority),
                                 (12, "net_present_value"))
                self.assertFalse(cfg.economy.lifecycle_enabled)
                self.assertFalse(cfg.economy.tenant_aging_enabled)
                self.assertTrue(cfg.economy.conversion_only_reserves)
                self.assertIsNone(cfg.economy.reserve_profit_share)

    def test_suburban_index_counts_each_spell_once_including_capped_asks(self):
        city = SimpleNamespace(month=12, posted_rents={}, suburbs_median_source=None)
        def post(month, unit, rent, start):
            city.posted_rents.setdefault(month,{})[unit] = PostedRent(month, unit, "N", rent, 4.,
                                                                      listing_start_month=start, cap_bound=True)
        post(0, "expired", 5000, 0)
        post(1, "A", 1000, 0)
        post(6, "A", 900, 0)
        post(12, "B", 1100, 12)
        self.assertEqual(listing_reference(city,12,1200), (1000, "trailing_vacancy_listings", 2, 12))
        post(12, "A", 1300, 12)  # A different vacancy following an intervening tenancy.
        self.assertEqual(listing_reference(city,12,1200)[0], 1100)
        city.month, city.suburbs_median_source = 25, "trailing_vacancy_listings"
        city.suburbs_pricing_median, city.suburbs_last_listing_month = 1100, 12
        self.assertEqual(listing_reference(city,12,1200), (1100, "last_listing_reference", 0, 12))

    def test_fixed_age_and_full_lease_affordability_include_known_cash_streams(self):
        cfg = load_config(DEFAULT_CONFIG_PATH)
        tenant = Tenant("T", 1900., .5, {}, head_age=64., retirement_month=12, demographic_exit_month=15)
        initialize_lifecycle(tenant, cfg.economy, 1)
        self.assertEqual((tenant.age_at(360), tenant.base_income_at(360), tenant.retirement_month,
                          tenant.demographic_exit_month), (64., 1900., None, None))
        tenant.buyout_income_streams.append(BuyoutIncomeStream(monthly_amount=1000., start_month=0, end_month=18))
        rules = make_rules(cfg)
        term = rules.valuation.economy.horizon
        self.assertEqual(term, cfg.economy.review_interval)
        tx = Transactions(None, SimpleNamespace(review_interval=term), None, 0., 240,
                          consumption=rules.consumption, check_lease_term=True)
        self.assertTrue(tx.affordable(tenant, 2000., 0))
        self.assertFalse(tx.affordable(tenant, 2000., 12))
        self.assertTrue(tx.affordable(tenant, 2000., 12, term=6))
        initialize_lifecycle(tenant, replace(cfg.economy, tenant_aging_enabled=True), 1)
        self.assertEqual((tenant.age_at(360), tenant.base_income_at(360), tenant.retirement_month,
                          tenant.demographic_exit_month), (94., 1900., None, None))
        initialize_lifecycle(tenant, replace(cfg.economy, lifecycle_enabled=True), 1)
        self.assertEqual((tenant.age_at(12), tenant.retirement_month, tenant.retirement_ratio), (65., 12, .7))

    def test_retention_records_actual_departure_and_its_observed_counterfactual(self):
        p = load_config(DEFAULT_CONFIG_PATH).pricing
        unit = SimpleNamespace(neighborhood_id="N", owner_id="L")
        city = SimpleNamespace(month=5, apartments={key:unit for key in "ABC"}, leases={}, expiry_history=[])
        events = [dict(event="buyout_completed", source_id="A", tenant_id="a", would_renew_without_buyout=True),
                  dict(event="buyout_completed", source_id="C", tenant_id="c")]
        record_expiries(city, {"A":"a", "B":"b", "C":"c"}, SimpleNamespace(regulated=lambda u: True), 24, events)
        self.assertFalse(any(e.renewed for e in city.expiry_history))
        owner = SimpleNamespace(id="L", information_score=1.)
        learned = RenewalEvidence(city, 6, p, 1).retention(owner, "N", True)
        self.assertAlmostEqual(learned, (p.renewal_retention_prior_weight*p.renewal_retention_prior+1)/
                               (p.renewal_retention_prior_weight+2))

    def test_reletting_clocks_and_withdrawal_cash_on_subsequent_spells(self):
        cfg=load_config(DEFAULT_CONFIG_PATH)
        p=replace(cfg.pricing, vacancy_deadline_months=1, vacancy_markdown_after_months=1,
                  vacancy_second_markdown_after_months=2, vacancy_discount_rate=.5, vacancy_second_discount_rate=0.)
        def cash(probability, permanent=False):
            offer=RelettingTerms(0,100.,10.,200.,probability,0.)
            return successor_spells.signed_spell_cash(np.ones((1,2)), np.array([[100.,60.]]), 5, 1, 0.,
                1., 0., permanent, [offer], p, np.tile([1.,1.,10.,8.], (5,1)), {})
        for permanent, expected in ((False, [150.,110.]), (True, [150.,180.])):
            probability = lambda r: (r<=70).astype(float)
            result=cash(probability, permanent)
            np.testing.assert_allclose(result[0], expected)
            with patch.object(successor_spells, "fill_spell_period", None):
                np.testing.assert_allclose(cash(probability, permanent), result)
        result=cash(np.zeros_like)
        np.testing.assert_allclose(result[:,0], [100.,2.,2.,20.,16.])

    def test_discounted_bills_and_early_vacancy_states(self):
        # Verify all five outputs at each date, including a change in condition
        # and a review before the final price cut. No simulation step is needed.
        rng = np.random.default_rng(186)
        for n, term in ((12, 12), (15, 12), (36, 12), (40, 3), (120, 12), (240, 12)):
            bills = rng.random((n, 4))
            caps = np.array([75., 95., 110., 120.])
            stages = np.array([1., 1., .9, .9, .855])
            offers = [RelettingTerms(0, 120., 70., 150., lambda r: np.where(r > 95., .04, .34), .25),
                      RelettingTerms(n//2, 105., 71., 112., lambda r: np.full_like(r, .12), .30)]
            for review in (1, 4):
                args = (n, term, .71, .994, offers, caps, stages, review, 6., True, bills)
                actual = successor_spells.successor_calendar(*args)
                with patch.object(successor_spells, "fill_spell_period", None), patch.object(
                        successor_spells, "discount_bills", None):
                    expected = successor_spells.successor_calendar(*args)
                np.testing.assert_array_equal(actual, expected)
        if successor_spells.discount_bills is not None:
            with self.assertRaises(ValueError):
                successor_spells.discount_bills(bills, np.zeros((n, 4)), .995)

    def test_information_override_and_welfare_decomposition(self):
        e=replace(config().economy, landlord_information_rule="uniform", landlord_information_min=1., landlord_information_max=1.)
        owner=SimpleNamespace(id="L",information_score=.31)
        initialize_score(owner,"landlord",e,123)
        self.assertEqual(owner.information_score,.31)
        initialize_score(owner,"landlord",e,123,reassign=True)
        self.assertEqual(owner.information_score,1.)
        legacy=pd.DataFrame(dict(consumer_surplus=[110.],housing_consumer_surplus=[100.],
                                 consumer_surplus_with_affordable_suburbs=[60.],buyout_lump_sums_received=[10.]))
        self.assertEqual(period_welfare_totals(legacy)["housing_surplus_at_affordability_ceiling"],40.)

    def test_renovation_scoring_separates_agreement_move_in_and_incomplete_follow_up(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "config_resolved.json").write_text(json.dumps({"run": {"report_burn_in_months": 0}}))
            pd.DataFrame(dict(month=range(1, 7), listed_available_vacancy_rate=.1)).to_csv(folder/"monthly.csv", index=False)
            pd.DataFrame(dict(month=range(1, 7), tenant_id="T", status="resident", income=3500.,
                              rent=1400., apartment_id="home", age_band="35-44", tenure_months=range(6))
                         ).to_csv(folder/"tenants.csv", index=False)
            pd.DataFrame(columns=["month", "regulated", "rent", "listing_wait"]).to_csv(folder/"new_leases.csv", index=False)
            events = [dict(event="renovation_valued", apartment_id=key, month=start, duration=1,
                           expected_rent=1200., expected_relet_months=1., expected_move_in_months=2.,
                           relet_forecast_rounds=4) for key, start in (("A", 1), ("B", 1), ("C", 5))]
            events += [dict(event="move_scheduled", destination_id="A", destination_rent=1250., month=3),
                       dict(event="lease_started", apartment_id="A", agreement_month=3, month=4, rent=1250.)]
            (folder/"events.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events))
            save_calibration(folder)
            scored = pd.read_csv(folder/"renovation_forecast_errors.csv").set_index("apartment_id")
            self.assertEqual(scored.relet_status.to_dict(), dict(A="observed", B="unlet_through_forecast_window",
                                                                 C="right_censored"))
            self.assertEqual(tuple(scored.loc["A", ["actual_agreement_wait", "actual_move_in_wait", "wait_error",
                                                   "move_in_wait_error", "rent_error"]]), (1., 2., 0., 0., 50.))
