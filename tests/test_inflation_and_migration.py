import json
import math
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation
from rental_abm.config import load_saved_config
from rental_abm.entities import Tenant, City, BuyoutIncomeStream
from rental_abm.initialization import load_city
from rental_abm.decisions.valuation import annuity_factor


class PopulationDynamicsTests(unittest.TestCase):
    def test_new_arrivals_search_immediately_and_candidate_counts_differ_from_entry(self):
        s=Simulation(config(immigration_rate=4,outside_option_mode='initial_average'))
        row=s.step()
        self.assertEqual(row['immigration_candidates'],1)
        self.assertEqual(row['immigrant_entries']+row['immigrant_rejections'],1)
        arrival=next(e for e in s.events if e['event']=='immigrant_spawned')
        tid=arrival['tenant_id']
        pool=next(e for e in s.events if e['event']=='search_pool')
        self.assertIn(tid,pool['tenant_ids'])
        if row['immigrant_entries']:
            self.assertEqual(s.city.tenants[tid].status,'resident')
        else:
            self.assertEqual(s.city.archived_tenants[tid]['tenant']['status'],'entry_rejected')

    def test_unaffordable_city_and_suburbs_force_a_priced_out_exit(self):
        s=Simulation(config(outside_option_mode='initial_average'))
        s.city.tenants['T1'].income=100
        row=s.step()
        self.assertGreaterEqual(row['exits'],1)
        self.assertNotIn('T1',s.city.tenants)
        self.assertEqual(s.city.archived_tenants['T1']['tenant']['status'],'priced_out')
        self.assertIsNone(s.city.archived_tenants['T1']['last_record']['consumption'])
        self.assertEqual(row['priced_out_exits'],1)
        self.assertEqual(row['priced_out_count'],1)
        self.assertEqual(row['exits'],row['suburbs_exits']+row['priced_out_exits'])

    def test_maintenance_compounds_to_exact_annual_rate_including_withdrawn_units(self):
        s = Simulation(config(inflation_rate=.03))
        s.city.apartments['A6'].withdrawn = True
        initial = {a.id: a.operating_cost for a in s.city.apartments.values()}
        for _ in range(12):
            s.step()
        for a in s.city.apartments.values():
            self.assertAlmostEqual(a.operating_cost, initial[a.id]*1.03, places=9)
        self.assertAlmostEqual((1+s.config.economy.monthly_inflation_rate)**12, 1.03, places=13)
        self.assertTrue(any(e['event']=='maintenance_inflated' for e in s.events))

    def test_fractional_arrivals_are_135_in_30_years_for_900_initial_households(self):
        cfg = config(immigration_rate=.005)
        city = City(tenants={str(i): Tenant(str(i),5000,.4,{}) for i in range(900)},
                    landlords={}, apartments={}, neighborhoods={})
        s = Simulation(cfg, city=city)
        for month in range(1,361):
            s.city.month=month
            s._immigration()
            self.assertEqual(s.city.immigration_serial, math.floor(month*.375 + 1e-12))
        self.assertEqual(s.city.immigration_serial, 135)
        self.assertAlmostEqual(s.city.immigration_carry, 0)
        self.assertEqual(len(s.city.tenants), 1035)

    def test_immigrants_copy_initial_distribution_not_later_income_or_buyouts(self):
        cfg = config(immigration_rate=4)
        city = load_city(cfg)
        for k,t in enumerate(city.tenants.values()):
            t.head_age=18+k
            t.demographic_group='A'
        s = Simulation(cfg, city=city)
        initial = {t.id: asdict(t) for t in s.city.immigration_templates}
        for t in s.city.tenants.values():
            t.income*=2
            t.buyout_income_streams.append(BuyoutIncomeStream(1000,0,1000))
        search_state = s.search_rng.bit_generator.state
        order_state = s.order_rng.bit_generator.state
        s.city.month=100
        s._immigration()
        immigrants = [t for t in s.city.tenants.values() if t.immigration_source_id]
        self.assertEqual(len(immigrants), 1)
        t = immigrants[0]
        template = initial[t.immigration_source_id]
        self.assertEqual(t.income, template['income'])
        self.assertEqual(t.theta, template['theta'])
        self.assertEqual(t.buyout_income_streams, [])
        self.assertEqual(t.arrival_month, 100)
        self.assertEqual(t.age_at(100), template['head_age'])
        self.assertEqual(t.age_at(112), template['head_age']+1)
        self.assertEqual(s.search_rng.bit_generator.state, search_state)
        self.assertEqual(s.order_rng.bit_generator.state, order_state)

    def test_suburban_option_uses_starting_housing_averages_and_household_income(self):
        s = Simulation(config(outside_option_mode='initial_average'))
        b = s.city.outside_benchmark
        self.assertAlmostEqual(b.rent, (600+1500+1800+1150+1000+1300)/6)
        self.assertAlmostEqual(b.quality, (1+1.1+.9+1.2+1+1.3)/6)
        t=s.city.tenants['T1']
        u=s.rules.utility(t,t.income-b.rent,b.quality,b.attributes)
        expected=u*annuity_factor(s.config.economy.horizon,s.config.economy.monthly_discount_rate)
        baseline=s.value(t,None,s.outside_rent)
        self.assertAlmostEqual(baseline,expected)
        t.income=100
        self.assertEqual(s.value(t,None,s.outside_rent),-math.inf)
        self.assertTrue(math.isfinite(s.value(t,None,s.outside_rent,transfer=100000)))
        s.city.month=1
        s.rules.search=lambda *args,**kwargs: []
        s._ordinary_choices(set())
        self.assertEqual(t.status,'priced_out')
        self.assertNotIn(t.id,s._settle())
        self.assertEqual(s.city.outside_benchmark,b)

    def test_new_mechanisms_replay_with_identical_dynamic_households_and_data(self):
        with TemporaryDirectory() as temporary:
            cfg=config(months=8,inflation_rate=.03,immigration_rate=4,outside_option_mode='initial_average')
            first=Simulation(cfg).run(output_dir=Path(temporary)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(temporary)/'second')
            for filename in ('monthly.csv','events.jsonl','tenants.csv','apartments.csv','landlords.csv',
                             'initial_state.json','final_state.json'):
                self.assertEqual((first/filename).read_bytes(),(second/filename).read_bytes(),filename)
            final=json.loads((first/'final_state.json').read_text())
            self.assertEqual(final['immigration_serial'],8)
            self.assertEqual(len(final['immigration_templates']),3)
            self.assertIsNotNone(final['outside_benchmark'])

    def test_legacy_snapshot_income_fields_are_ignored_by_current_source(self):
        with TemporaryDirectory() as temporary:
            first=Simulation(config(months=1,outside_option_mode='initial_average')).run(output_dir=Path(temporary))
            snapshot=first/'initial_state.json'
            state=json.loads(snapshot.read_text())
            state['outside_benchmark']['income']=100
            for record in [*state['tenants'].values(), *state['immigration_templates']]:
                record['preference_base_income']=100
            snapshot.write_text(json.dumps(state))
            s=Simulation(load_saved_config(first))
            t=s.city.tenants['T1']
            self.assertEqual(s._monthly_suburbs_utility(t)[1],t.income-s.outside_rent)
            self.assertTrue(math.isfinite(s.value(t,None,s.outside_rent)))

    def test_zero_and_invalid_rates_and_legacy_archive_defaults(self):
        for key in ('inflation_rate','immigration_rate'):
            for invalid in (-.01,float('nan'),float('inf')):
                with self.subTest(key=key,value=invalid),self.assertRaises(ValueError):
                    config(**{key:invalid}).validate()
        with TemporaryDirectory() as temporary:
            s=Simulation(config(months=1))
            first=s.run(output_dir=Path(temporary))
            p=first/'config_resolved.json'
            raw=json.loads(p.read_text())
            for name in ('inflation_rate','immigration_rate','outside_option_mode'):
                raw['economy'].pop(name)
            p.write_text(json.dumps(raw))
            e=load_saved_config(first).economy
            self.assertEqual(e.inflation_rate,0)
            self.assertEqual(e.immigration_rate,0)
            self.assertEqual(e.outside_option_mode,'fixed')


if __name__=='__main__':
    unittest.main()
