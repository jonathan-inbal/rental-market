import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from common import config, Simulation
from rental_abm.attachment import attachment_bonus, forecast_attachment
from rental_abm.config import load_saved_config
from rental_abm.entities import BuyoutIncomeStream


class AttachmentTests(unittest.TestCase):
    def simulation(self, **extra):
        return Simulation(config(attachment_max_bonus=.2,initialize_missing_tenant_ages=True,**extra))

    def test_age_and_tenure_increase_bonus_without_exceeding_cap(self):
        s=self.simulation();t=s.city.tenants['T1'];t.head_age=25
        e=s.config.economy
        values=[attachment_bonus(t,months,0,e) for months in (0,12,60,120,10000)]
        self.assertEqual(values[0],0)
        self.assertEqual(values,sorted(values))
        self.assertLessEqual(max(values),.2)
        young=attachment_bonus(t,60,0,e);t.head_age=70
        self.assertGreater(attachment_bonus(t,60,0,e),young)
        t.head_age=1000
        self.assertLessEqual(attachment_bonus(t,100000,0,e),.2)
        self.assertAlmostEqual(attachment_bonus(t,60,0,e),.2*(1-math.exp(-1)))

    def test_stay_forecast_keeps_tenure_and_new_home_starts_at_zero(self):
        s=self.simulation();t=s.city.tenants['T1'];s.city.month=120
        stay=forecast_attachment(s.city,t,t.apartment_id,120,0,s.config.economy)
        move=forecast_attachment(s.city,t,'A6',120,0,s.config.economy)
        self.assertGreater(stay,move);self.assertEqual(move,0)
        self.assertGreater(forecast_attachment(s.city,t,'A6',120,12,s.config.economy),0)
        # A review updates rent/review dates, but not the start of residence.
        lease=s.city.leases[t.apartment_id];start=lease.start_month
        s._reviews()
        self.assertEqual(lease.start_month,start)
        self.assertEqual(forecast_attachment(s.city,t,t.apartment_id,120,0,s.config.economy),stay)

    def test_attachment_changes_utility_not_affordability_and_resets_on_move(self):
        s=self.simulation();t=s.city.tenants['T1'];s.city.month=120
        flows=s._settle();f=flows[t.id]
        self.assertEqual(f['consumption'],t.income_at(120)-s.current_rent(t))
        self.assertGreater(f['attachment_utility_bonus'],0)
        s.city.apartments['A6'].next_review_month=132
        s.transactions.move(t.id,'A6',1000)
        self.assertEqual(s.city.leases['A6'].start_month,120)
        self.assertEqual(s._settle()[t.id]['attachment_utility_bonus'],0)
        self.assertEqual(forecast_attachment(s.city,t,'A6',120,0,s.config.economy),0)
        self.assertEqual(s.value(t,'A6',t.income),float('-inf'))

    def test_missing_ages_are_reproducible_and_immigrants_inherit_arrival_ages(self):
        s=self.simulation(immigration_rate=12);other=self.simulation(immigration_rate=12)
        for tid,t in s.city.tenants.items():
            self.assertTrue(18<=t.head_age<=90)
            self.assertEqual(t.head_age,other.city.tenants[tid].head_age)
        s.city.month=24;s._immigration()
        for t in s.city.tenants.values():
            if t.immigration_source_id:
                self.assertEqual(t.age_at(24),t.head_age)
                self.assertEqual(t.head_age,next(p.head_age for p in s.city.immigration_templates if p.id==t.immigration_source_id))

    def test_buyout_preferences_include_staying_attachment(self):
        s=self.simulation();t=s.city.tenants['T1'];s.city.month=120
        stay=s.current_value(t)
        without=replace(s.config.economy,attachment_max_bonus=0)
        original=s.rules.valuation.economy;s.rules.valuation.economy=without
        plain=s.current_value(t);s.rules.valuation.economy=original
        self.assertGreater(stay,plain)
        values=[s.value(t,'A6',1500,transfer=b) for b in (0,1000,10000,100000)]
        self.assertEqual(values,sorted(values))

    def test_replay_preserves_ages_tenure_and_attachment_records(self):
        with TemporaryDirectory() as root:
            s=self.simulation();s.config=replace(s.config,run=replace(s.config.run,months=3))
            first=s.run(output_dir=Path(root)/'first')
            second=Simulation(load_saved_config(first)).run(output_dir=Path(root)/'second')
            for name in ('initial_state.json','final_state.json','monthly.csv','tenants.csv','events.jsonl'):
                self.assertEqual((first/name).read_bytes(),(second/name).read_bytes(),name)

    def test_validation_and_off_switch(self):
        for kw in ({'attachment_max_bonus':-1},{'attachment_tenure_scale_months':0},
                   {'attachment_age_min':80},{'attachment_young_age_factor':1.1}):
            with self.assertRaises(ValueError):config(**kw).validate()
        s=self.simulation();t=s.city.tenants['T1']
        self.assertEqual(attachment_bonus(t,1000,1000,replace(s.config.economy,attachment_max_bonus=0)),0)
