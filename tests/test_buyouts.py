import unittest
import math
from dataclasses import asdict, replace
from common import config, Simulation, balance
from rental_abm.decisions.valuation import annuity_factor, annuity_bid, minimum_ask, annuity_payment
from rental_abm.decisions.bargaining import split_surplus
from rental_abm.entities import PendingBuyout, BuyoutIncomeStream
from rental_abm.transactions import TransactionError


class BuyoutTests(unittest.TestCase):
    def test_annuity_against_independent_sum(self):
        expected = sum((1.01)**(-k) for k in range(1,25))
        self.assertAlmostEqual(annuity_factor(24,.01), expected, places=10)
        self.assertEqual(annuity_factor(24,0), 24)
        self.assertAlmostEqual(annuity_bid(1600,1000,24,.01,300), 600*expected-300)
        self.assertEqual(annuity_bid(900,1000,24,.01,300), 0)

    def test_global_rate_and_finite_annuity_present_value(self):
        e = config().economy
        r = e.monthly_discount_rate
        self.assertAlmostEqual((1+r)**12, 1.07, places=13)
        self.assertAlmostEqual(e.monthly_discount_factor, 1/(1+r))
        payment = 10000
        a = annuity_payment(payment, 120, r)
        self.assertAlmostEqual(a, 115.003300045173, places=8)
        # Independently discount all 120 equal payments.
        pv = sum(a/(1+r)**k for k in range(1,121))
        self.assertAlmostEqual(pv, payment, places=7)
        self.assertEqual(annuity_payment(12000,120,0),100)
        for invalid in (-0.1, math.nan, math.inf):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                config(annual_discount_rate=invalid).validate()

    def test_ask_against_closed_form_across_horizons(self):
        for horizon in (1, 36, 240):
            s = Simulation(config(horizon=horizon))
            t = s.city.tenants['T1']
            r = s.config.economy.monthly_discount_rate
            stay = s.value(t, 'A1', 1000)
            move = lambda b: s.value(t, 'A1', 1500, transfer=b)
            # Closed form for log utility, including expiration inside H when H>M.
            total = annuity_factor(horizon,r)
            early = annuity_factor(min(horizon,120),r)
            later = total-early
            c_stay, c_move = t.income-1000, t.income-1500
            required_c = math.exp((total*math.log(c_stay)-later*math.log(c_move))/early)
            expected = (required_c-c_move)*annuity_factor(120,r)
            ask = minimum_ask(move, stay, expected*2)
            self.assertAlmostEqual(ask, expected, places=5)
            self.assertLess(move(ask-1), stay)
            self.assertGreaterEqual(move(ask), stay-1e-10)
            self.assertIsNone(minimum_ask(move, stay, expected-1))

    def test_tenant_and_landlord_use_same_rate(self):
        s = Simulation(config(annual_discount_rate=.12, horizon=7))
        r = 1.12**(1/12)-1
        t = s.city.tenants['T1']
        q, z = s.bundle('A1')
        u = s.rules.utility(t, t.income_at(s.city.month)-1000, q, z)
        self.assertAlmostEqual(s.value(t, 'A1', 1000), sum(u/(1+r)**k for k in range(1,8)))
        self.assertAlmostEqual(s.rules.landlord_valuation(1500,1000,7,s.config.economy.monthly_discount_rate,0), sum(500/(1+r)**k for k in range(1,8)))

    def test_forecast_accounts_for_expiration_and_future_execution(self):
        s=Simulation(config(horizon=3))
        t=s.city.tenants['T1']
        t.income=1000
        t.buyout_income_streams=[BuyoutIncomeStream(500,1,3)]
        s.city.month=1
        self.assertEqual(s.value(t,'A1',1200),-math.inf)  # month 3 income is only 1000
        q,z=s.bundle('A1')
        r=s.config.economy.monthly_discount_rate
        expected=sum(s.rules.utility(t,t.income_at(m)-800,q,z)/(1+r)**k
                     for k,m in enumerate((2,3,4),1))
        self.assertAlmostEqual(s.value(t,'A1',800,start_month=2),expected)

    def test_invalid_payout_durations(self):
        for years in (0,-1,1.1,math.nan,math.inf):
            with self.subTest(years=years), self.assertRaises(ValueError):
                config(buyout_payout_years=years).validate()
        cfg=config(buyout_payout_years=.5,annual_discount_rate=0)
        cfg.validate()
        self.assertEqual(cfg.economy.buyout_payout_months,6)

    def test_bargaining_interval(self):
        self.assertEqual(split_surplus(100,300,.25),150)
        self.assertIsNone(split_surplus(100,100,.5))

    def setup_deal(self, cost=0):
        s = Simulation(config())
        s.city.month = 1
        p = PendingBuyout('T1','A1','A4',1200,1000,500,1500,2,cost,1000+cost)
        return s,p

    def test_conversion_once_and_no_income_before_execution(self):
        s,p = self.setup_deal()
        before = balance(s.city)
        t=s.city.tenants['T1']
        base = t.income
        s.transactions.schedule_buyout(p)
        self.assertAlmostEqual(balance(s.city),before)
        self.assertEqual(t.annuity_income_at(s.city.month),0)
        self.assertIn('A4',s.city.reserved_ids())
        s.city.month=2
        s.transactions.execute_buyout(p)
        self.assertAlmostEqual(balance(s.city),before-p.payment)
        self.assertEqual(t.income,base)
        self.assertAlmostEqual(t.annuity_income_at(s.city.month),annuity_payment(1000,120,s.config.economy.monthly_discount_rate))
        self.assertEqual(t.apartment_id,'A4')
        self.assertEqual(s.city.apartments['A1'].available_from,2)
        self.assertEqual(s.city.leases['A4'].next_review_month,14)
        state=asdict(s.city)
        with self.assertRaises(TransactionError):
            s.transactions.execute_buyout(p)
        self.assertEqual(asdict(s.city),state)
        s.city.assert_invariants()

    def test_overlapping_stream_math_and_frozen_departure_archive(self):
        s,p=self.setup_deal()
        s.transactions.schedule_buyout(p)
        s.city.month=2
        s.transactions.execute_buyout(p)
        s.city.apartments['A4'].stabilized=True
        s.city.apartments['A4'].next_review_month=3
        s.city.leases['A4'].next_review_month=3
        second=PendingBuyout('T1','A4',None,700,2000,1000,3000,3,0,2000)
        s.transactions.schedule_buyout(second)
        s.city.month=3
        s.transactions.execute_buyout(second)
        t=s.city.tenants['T1']
        s._archive_departures()
        frozen=asdict(s.city)['archived_tenants']['T1']
        a=annuity_payment(1000,120,s.config.economy.monthly_discount_rate)
        for month,expected in ((3,3*a),(4,3*a),(121,3*a),(122,2*a),(123,0),(150,0)):
            s.city.month=month
            flows=s._settle()
            self.assertAlmostEqual(t.annuity_income_at(month),expected)
            self.assertNotIn(t.id,flows)
            self.assertEqual(s.city.archived_tenants['T1'],frozen)
        self.assertEqual(t.status,'migrated_out')

    def test_income_shock_changes_base_only(self):
        s,p=self.setup_deal()
        s.transactions.schedule_buyout(p)
        s.city.month=2
        s.transactions.execute_buyout(p)
        t=s.city.tenants['T1']
        before_base, before_annuity=t.income,t.annuity_income_at(s.city.month)
        s.city.month=13
        s._income_changes()
        self.assertAlmostEqual(t.income,before_base*1.04)
        self.assertEqual(t.annuity_income_at(s.city.month),before_annuity)

    def test_turnover_cost_and_payment_leave_landlord_funds(self):
        s,p = self.setup_deal(cost=100)
        before = balance(s.city)
        s.transactions.schedule_buyout(p)
        s.city.month = 2
        s.transactions.execute_buyout(p)
        self.assertAlmostEqual(balance(s.city),before-1100)

    def test_failed_transaction_is_atomic(self):
        s,p = self.setup_deal()
        p.destination_id = 'A2'
        before = asdict(s.city)
        with self.assertRaises(TransactionError):
            s.transactions.schedule_buyout(p)
        self.assertEqual(asdict(s.city),before)

    def test_reservation_blocks_competitor_and_cancel_refunds(self):
        s,p = self.setup_deal()
        before = balance(s.city)
        s.transactions.schedule_buyout(p)
        state = asdict(s.city)
        with self.assertRaises(TransactionError):
            s.transactions.move('T2','A4',1200)
        self.assertEqual(asdict(s.city),state)
        s.transactions.cancel_buyout(p,'test')
        self.assertAlmostEqual(balance(s.city),before)
        self.assertEqual(s.city.tenants['T1'].annuity_income_at(s.city.month),0)
        self.assertNotIn('A4',s.city.reserved_ids())


if __name__ == '__main__':
    unittest.main()
