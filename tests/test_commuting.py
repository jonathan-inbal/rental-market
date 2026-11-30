import math
import unittest
import csv
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation
from rental_abm.entities import City, Neighborhood, Tenant, Landlord, BuyoutIncomeStream
from rental_abm.commuting import initialize_commuting, commute_minutes, commute_penalty, assign_entrant_workplace
from rental_abm.config import load_saved_config
from rental_abm.transactions import TransactionError


class CommuteTests(unittest.TestCase):
    def neighborhoods(self):
        return {f'N{k+1}':Neighborhood(f'N{k+1}',1000,{'desirability':7 if k==4 else 5},
                   grid_x=k%3,grid_y=k//3,base_desirability=7 if k==4 else 5) for k in range(9)}

    def city(self, tenants=900, landlords=1000):
        return City({f'T{k}':Tenant(f'T{k}',6000,.4,{'desirability':.4}) for k in range(tenants)},
                    {f'L{k}':Landlord(f'L{k}',10000) for k in range(landlords)}, {}, self.neighborhoods())

    def simulation(self, **kwargs):
        cfg=config(commuting_enabled=True,**kwargs)
        from rental_abm.initialization import load_city
        city=load_city(cfg);city.neighborhoods=self.neighborhoods()
        return Simulation(cfg,city=city)

    def test_exact_initial_workplace_shares_and_peripheral_balance(self):
        city=self.city();e=config(commuting_enabled=True).economy
        initialize_commuting(city,e,123)
        self.assertEqual(city.core_neighborhood_id,'N5')
        for people,core in ((city.tenants,675),(city.landlords,750)):
            counts=Counter(p.work_neighborhood_id for p in people.values())
            self.assertEqual(counts['N5'],core)
            peripheral=[counts[n] for n in city.neighborhoods if n!='N5']
            self.assertLessEqual(max(peripheral)-min(peripheral),1)
            self.assertTrue(all(p.work_neighborhood_id in city.neighborhoods for p in people.values()))

    def test_matrix_rules_symmetry_and_fixed_draws(self):
        city=self.city(0,0);e=config(commuting_enabled=True).economy
        initialize_commuting(city,e,123);matrix=city.commute_times
        for a in city.neighborhoods:
            self.assertEqual(matrix[a][a],10)
            self.assertEqual(matrix['suburbs'][a],90 if a=='N5' else 60)
            if a!='N5':self.assertTrue(20<=matrix[a]['N5']<=40)
            for b in city.neighborhoods:
                self.assertEqual(matrix[a][b],matrix[b][a])
                if a==b or 'N5' in (a,b):continue
                na,nb=city.neighborhoods[a],city.neighborhoods[b]
                if abs(na.grid_x-nb.grid_x)+abs(na.grid_y-nb.grid_y)==1:
                    self.assertTrue(25<=matrix[a][b]<=35)
                else:self.assertAlmostEqual(matrix[a][b],matrix[a]['N5']+matrix['N5'][b])
        other=self.city(0,0);initialize_commuting(other,e,123)
        self.assertEqual(matrix,other.commute_times)
        initialize_commuting(city,replace(e,core_commute_min=100,core_commute_max=100),999)
        self.assertEqual(matrix,city.commute_times)
        # Corner adjacency is an optional alternative; the default requires a shared edge.
        other=self.city(0,0);initialize_commuting(other,replace(e,commute_diagonal_adjacency=True),123)
        self.assertTrue(25<=other.commute_times['N2']['N4']<=35)

    def test_income_dependent_penalty_includes_active_buyout(self):
        s=self.simulation();t=s.city.tenants['T1'];t.work_neighborhood_id='N1';t.income=6000
        reference=s.city.current_mean_income
        self.assertEqual(commute_minutes(s.city,t,None),60)
        expected=(1-t.alpha)*.6*math.log1p(6000/reference)
        self.assertAlmostEqual(commute_penalty(s.city,t,None,6000,s.config.economy),expected)
        t.buyout_income_streams=[BuyoutIncomeStream(1000,0,1)]
        higher=commute_penalty(s.city,t,None,t.income_at(0),s.config.economy)
        self.assertGreater(higher,expected)
        self.assertAlmostEqual(commute_penalty(s.city,t,None,t.income_at(1),s.config.economy),expected)
        t.work_neighborhood_id='N5'
        self.assertGreater(commute_penalty(s.city,t,None,6000,s.config.economy),expected)
        self.assertTrue(math.isfinite(s.value(t,None,s.outside_rent)))

    def test_shorter_commutes_improve_utility_without_affecting_budget(self):
        s=self.simulation();t=s.city.tenants['T1'];t.work_neighborhood_id='N1'
        a,b=s.city.apartments['A1'],s.city.apartments['A2']
        a.quality=b.quality=1;b.neighborhood_id='N2'
        s.city.neighborhoods['N2'].attributes=dict(s.city.neighborhoods['N1'].attributes)
        self.assertGreater(s.value(t,a.id,1000),s.value(t,b.id,1000))
        self.assertEqual(s.budget_consumption(t,1000),t.income_at(0)-1000)
        flows=s._settle();rent=s.current_rent(t)
        self.assertEqual(flows[t.id]['consumption'],t.income_at(0)-rent)
        self.assertEqual(flows[t.id]['utility_consumption'],flows[t.id]['consumption'])
        base=s.rules.utility(t,flows[t.id]['consumption'],a.quality,s.city.neighborhoods[a.neighborhood_id].attributes)
        self.assertAlmostEqual(flows[t.id]['utility'],base-flows[t.id]['commute_utility_penalty'])
        self.assertTrue(any(ev['event']=='rent_paid' and ev['tenant_id']==t.id and ev['amount']==rent for ev in s.events))

    def test_affordable_rent_remains_feasible_even_with_extreme_commute(self):
        s=self.simulation(outside_option_mode='initial_average',horizon=1)
        t=s.city.tenants['T4'];t.income=1000;t.work_neighborhood_id='N5'
        s.city.month=1
        s.city.commute_times['N2']['N5']=1000000
        s.transactions._check_move(t.id,'A6',999)
        self.assertTrue(math.isfinite(s.value(t,'A6',999)))
        with self.assertRaises(TransactionError):s.transactions._check_move(t.id,'A6',1000)
        s.city.suburbs_rent=999
        penalty=commute_penalty(s.city,t,None,t.income,s.config.economy)
        q,attrs=s.bundle(None)
        expected=(s.rules.utility(t,t.income-s.outside_rent,q,attrs)-penalty)/(1+s.config.economy.monthly_discount_rate)
        self.assertAlmostEqual(s.value(t,None,s.outside_rent),expected)

    def test_uniform_income_growth_leaves_relative_commute_penalty_unchanged(self):
        s=self.simulation();t=s.city.tenants['T1']
        before=commute_penalty(s.city,t,t.apartment_id,t.income,s.config.economy)
        for lease in s.city.leases.values():s.city.tenants[lease.tenant_id].income*=2
        s._refresh_neighborhoods()
        self.assertAlmostEqual(commute_penalty(s.city,t,t.apartment_id,t.income,s.config.economy),before)
        cfg=replace(s.config.economy,commute_utility_strength=0)
        self.assertEqual(commute_penalty(s.city,t,None,t.income,cfg),0)
        cfg=replace(s.config.economy,commute_income_sensitivity=0)
        self.assertEqual(commute_penalty(s.city,t,None,t.income,cfg),0)

    def test_buyout_valuation_with_commuting_stays_monotone(self):
        s=self.simulation();t=s.city.tenants['T1']
        for destination in ('A6',None):
            values=[s.value(t,destination,700,transfer=payment) for payment in (0,100,1000,10000,100000,1000000)]
            self.assertEqual(values,sorted(values))

    def test_entrants_get_fixed_valid_jobs_and_archives_freeze_them(self):
        s=self.simulation(immigration_rate=12)
        s.city.month=1;s._immigration()
        arrivals=[t for t in s.city.tenants.values() if t.immigration_source_id]
        self.assertEqual(len(arrivals),len(s.city.immigration_templates))
        for t in arrivals:
            self.assertIn(t.work_neighborhood_id,s.city.neighborhoods)
            before=t.work_neighborhood_id
            assign_entrant_workplace(s.city,t,s.config.economy,999)
            self.assertEqual(before,t.work_neighborhood_id)

    def test_commutes_and_jobs_replay_with_immigration_and_outputs(self):
        with TemporaryDirectory() as temporary:
            s=self.simulation(immigration_rate=12)
            s.config=replace(s.config,run=replace(s.config.run,months=3))
            first=s.run(output_dir=Path(temporary)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(temporary)/'second')
            for name in ('initial_state.json','final_state.json','commute_times.csv','tenants.csv','landlords.csv','monthly.csv','events.jsonl'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)
            with (first/'commute_times.csv').open() as f: self.assertEqual(len(list(csv.DictReader(f))),100)

    def test_invalid_configuration_is_rejected(self):
        for override in ({'core_workplace_share':1.1},{'commute_income_sensitivity':-1},{'same_neighborhood_commute':-1},
                         {'core_commute_min':50,'core_commute_max':40},{'commute_utility_strength':float('nan')},{'commute_income_sensitivity':-1}):
            with self.assertRaises(ValueError):config(**override).validate()
        with self.assertRaises(ValueError):self.simulation(core_neighborhood_id='unknown')
