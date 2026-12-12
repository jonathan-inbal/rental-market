import csv
import json
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from common import config, Simulation, ROOT
from rental_abm.config import load_config, load_saved_config
from rental_abm.demographics import census_spec, draw_tenants, AGE_BANDS, CENSUS_ADULT_PROBABILITIES
from rental_abm.entities import Tenant, BuyoutIncomeStream
from rental_abm.initialization import load_city
from rental_abm.maintenance import cost_at_quality
from rental_abm.social_preferences import coethnic_share, coethnic_bonus
from rental_abm.renovations import renovation_options


class CensusInflationSocialTests(unittest.TestCase):
    def test_census_age_shares_equal_group_probabilities_and_income_profiles(self):
        spec = census_spec()
        sample = draw_tenants(40000, spec, 833)
        for band, expected in zip(AGE_BANDS, CENSUS_ADULT_PROBABILITIES):
            self.assertAlmostEqual(sum(t['age_band'] == band for t in sample)/len(sample), expected, delta=.008)
        for g, mean in zip('ABCD', spec.income_means):
            group = [t for t in sample if t['demographic_group'] == g]
            self.assertAlmostEqual(len(group)/len(sample), .25, delta=.008)
            self.assertAlmostEqual(np.mean([t['income'] for t in group]), mean, places=8)
            young = [t['income'] for t in group if t['head_age'] < 25]
            middle = [t['income'] for t in group if 45 <= t['head_age'] < 65]
            self.assertGreater(np.mean(middle), 1.5*np.mean(young))
        # Independent outside draws retain variation even when drawn one at a time.
        candidates = draw_tenants(40000, spec, 834, match_means=False)
        for g, mean in zip('ABCD', spec.income_means):
            incomes = [t['income'] for t in candidates if t['demographic_group'] == g]
            self.assertAlmostEqual(np.mean(incomes)/mean, 1., delta=.04)
            self.assertGreater(np.std(incomes)/mean, .3)

    def test_inflation_indexes_active_base_income_and_newcomers(self):
        s = Simulation(config(income_inflation_enabled=True, inflation_rate=.03, immigration_rate=4,
                              outside_option_mode='initial_average'))
        before = {t.id: t.income for t in s.city.tenants.values()}
        t = s.city.tenants['T1']
        t.buyout_income_streams = [BuyoutIncomeStream(123,0,100)]
        terminal = deepcopy(s._tenant_record(t))
        s.city.archived_tenants['frozen'] = {'last_record': terminal}
        for month in range(1,13):
            s.city.month = month
            s._inflate_incomes()
            s._inflate_maintenance()
        self.assertAlmostEqual(s.city.income_price_index, 1.03, places=12)
        for tid, income in before.items():
            self.assertAlmostEqual(s.city.tenants[tid].income, income*1.03, places=8)
        self.assertEqual(t.annuity_income_at(12),123)
        self.assertEqual(s.city.archived_tenants['frozen']['last_record'],terminal)
        s._immigration()
        newcomer = next(t for t in s.city.tenants.values() if t.immigration_source_id)
        template = next(t for t in s.city.immigration_templates if t.id == newcomer.immigration_source_id)
        self.assertAlmostEqual(newcomer.income,template.income*1.03)
        from rental_abm.decisions.interfaces import DecisionContext
        q,attrs=s.bundle(None)
        expected=s.rules.valuation(t,s.outside_rent,q,attrs,context=DecisionContext(s.city,tenant_id=t.id,apartment_id=None))
        self.assertAlmostEqual(s.value(t,None,s.outside_rent),expected)

    def test_candidate_groups_draw_equally_independently_of_initial_population(self):
        cfg=config(immigration_rate=12000,immigration_sampling_mode='census')
        city=load_city(cfg)
        for t in city.tenants.values():t.demographic_group='A'
        s=Simulation(cfg,city=city)
        s.city.month=240;s.city.income_price_index=2
        s._immigration()
        candidates=[t for t in s.city.tenants.values() if t.immigration_source_id]
        self.assertEqual(len(candidates),3000)
        for g,mean in zip('ABCD',census_spec().income_means):
            subset=[t for t in candidates if t.demographic_group==g]
            self.assertAlmostEqual(len(subset)/3000,.25,delta=.035)
            self.assertAlmostEqual(np.mean([t.income for t in subset])/(2*mean),1,delta=.10)
        self.assertTrue(all(t.head_age >= 18 and t.age_reference_month==240 for t in candidates))

    def test_affine_quality_changes_and_renovation_forecasts_share_inflation_and_sensitivity(self):
        s=Simulation(config('free_market',maintenance_cost_model='affine',maintenance_quality_sensitivity=1,
                            inflation_rate=.03,renovation_enabled=True,degradation_enabled=True,minimum_quality=1))
        a=s.city.apartments['A6'];a.quality=5;a.operating_cost=175*(.75+.5*5)
        self.assertEqual(cost_at_quality(a,1,s.config.economy),218.75)
        self.assertEqual(cost_at_quality(a,7,s.config.economy),743.75)
        for _ in range(12):s._inflate_maintenance()
        s.city.month=120;s._degrade_quality()
        self.assertAlmostEqual(a.operating_cost,175*1.03*(.75+.5*4))
        s.city.landlords[a.owner_id].cash=1e9
        options=renovation_options(s.city,a,s.config.economy,s.policy,{a.neighborhood_id:2000})
        self.assertEqual([option.gain for option in options],[1,2])
        for option in options:
            expected=175*1.03*(.75+.5*(4+option.gain))*(1+s.config.economy.monthly_inflation_rate)**option.duration
            self.assertAlmostEqual(option.expected_maintenance,expected)
        a.renovation_end_month=120;a.renovation_quality_gain=2
        s._complete_renovations()
        self.assertAlmostEqual(a.operating_cost,175*1.03*(.75+.5*6))
        flat=replace(s.config.economy,maintenance_quality_sensitivity=0)
        self.assertEqual(cost_at_quality(a,10,flat),a.operating_cost)

    def test_social_bonus_peaks_at_two_thirds_and_tracks_the_configured_target(self):
        s = Simulation(config('free_market', coethnic_preference_strength=.3))
        t = s.city.tenants['T1']
        t.demographic_group = 'A'
        t.coethnic_preference = .3
        area = s.city.neighborhoods[s.city.apartments[t.apartment_id].neighborhood_id]
        s.city.coethnic_reference_locations.clear()
        area.resident_count = 12
        for count, bonus in [(0, 0.), (3, .075), (4, .1), (7, .175), (8, .2), (9, .175), (12, .1)]:
            area.group_counts = {'A': count, 'B': 12 - count}
            self.assertAlmostEqual(coethnic_bonus(s.city, t, t.apartment_id, s.config.economy), bonus)
        options = [(a.id, 500.) for a in s.city.apartments.values()]
        np.testing.assert_allclose(s._initial_city_scores(t, options),
                                   [s.value(t, unit, rent) for unit, rent in options])
        old = replace(s.config.economy, coethnic_target_share=1.)
        self.assertEqual(coethnic_bonus(s.city, t, t.apartment_id, old), .3)
        self.assertAlmostEqual(coethnic_bonus(s.city, t, None, s.config.economy), .075)
        for target in (-.1, 1.1, float('nan')):
            with self.assertRaisesRegex(ValueError, 'coethnic_target_share'):
                replace(s.config, economy=replace(old, coethnic_target_share=target)).validate()

    def test_social_preference_excludes_self_changes_rankings_without_affecting_budget(self):
        s=Simulation(config('free_market',coethnic_preference_strength=.3))
        for t in s.city.tenants.values():t.demographic_group='A'
        # N1 contains T1/T2; N2 contains T3. Set T3 to B.
        s.city.tenants['T3'].demographic_group='B'
        s.city.apartments['A3'].neighborhood_id='N2'
        s._refresh_neighborhoods()
        t=s.city.tenants['T1']
        n1=s.city.apartments[t.apartment_id].neighborhood_id
        other=next(a for a in s.city.apartments.values() if a.neighborhood_id != n1)
        self.assertEqual(coethnic_share(s.city,t,t.apartment_id,s.config.economy),1.)
        self.assertEqual(coethnic_share(s.city,t,other.id,s.config.economy),0.)
        self.assertEqual(coethnic_share(s.city,t,None,s.config.economy),.25)
        before=s.value(t,t.apartment_id,s.current_rent(t))
        budget=s.budget_consumption(t,s.current_rent(t))
        t.coethnic_preference=0
        after=s.value(t,t.apartment_id,s.current_rent(t))
        self.assertGreater(before,after)
        self.assertEqual(s.budget_consumption(t,s.current_rent(t)),budget)
        # A lone resident receives the neutral prior rather than a self bonus.
        lone=s.city.tenants['T3']
        self.assertEqual(coethnic_share(s.city,lone,lone.apartment_id,s.config.economy),.25)

    def test_new_standard_inputs_and_full_mechanism_replay(self):
        cfg=load_config(ROOT/'configs/city_1000_units_600_households_360_months.toml')
        city=load_city(cfg)
        self.assertEqual(len(city.tenants),600)
        self.assertEqual(set(t.demographic_group for t in city.tenants.values()),set('ABCD'))
        for a in city.apartments.values():self.assertAlmostEqual(a.operating_cost,495. if a.quality == 3. else 450.)
        doubled=replace(cfg,economy=replace(cfg.economy,maintenance_quality_sensitivity=2))
        for a in load_city(doubled).apartments.values():self.assertAlmostEqual(a.operating_cost,540. if a.quality == 3. else 450.)
        with TemporaryDirectory() as temporary:
            small=config(months=4,income_inflation_enabled=True,inflation_rate=.03,immigration_sampling_mode='census',
                         immigration_rate=4,coethnic_preference_strength=.3,initialize_missing_tenant_ages=True,
                         maintenance_cost_model='affine',outside_option_mode='initial_average')
            first=Simulation(small).run(output_dir=temporary)
            second=Simulation(load_saved_config(first)).run(output_dir=temporary)
            for filename in ('monthly.csv','tenants.csv','apartments.csv','neighborhoods.csv','events.jsonl','initial_state.json','final_state.json'):
                self.assertEqual((first/filename).read_bytes(),(second/filename).read_bytes(),filename)
            with (first/'neighborhoods.csv').open() as f:
                for row in csv.DictReader(f):
                    self.assertEqual(sum(int(row[f'group_{g}_count']) for g in 'ABCD'),int(row['resident_count']))
