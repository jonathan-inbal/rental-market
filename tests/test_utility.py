import unittest
import math
from common import config, Simulation
from rental_abm.entities import BuyoutIncomeStream
from rental_abm.decisions.utility import log_housing_utility, income_budget


class UtilityTests(unittest.TestCase):
    def setUp(self):
        self.tenant = Simulation(config()).city.tenants['T1']

    def test_monotonicity_and_diminishing_marginal_utility(self):
        u = lambda c, q=1: log_housing_utility(self.tenant, c, q, {})
        self.assertLess(u(1000), u(1100))
        self.assertLess(u(1000, 1), u(1000, 1.2))
        self.assertGreater(u(1100)-u(1000), u(2100)-u(2000))

    def test_budget_identity_without_assets(self):
        t=self.tenant
        t.income=4000
        t.buyout_income_streams=[BuyoutIncomeStream(60,0,120)]
        c=income_budget(t.income_at(0),1200)
        self.assertEqual(c,2860)
        self.assertEqual(t.income_at(0),c+1200)
        self.assertFalse(hasattr(t,'wealth'))

    def test_nonpositive_consumption_is_infeasible(self):
        s=Simulation(config())
        t=s.city.tenants['T1']
        t.income=1000
        t.buyout_income_streams=[BuyoutIncomeStream(50,0,120)]
        self.assertEqual(s.value(t,'A1',1050),-math.inf)
        self.assertTrue(math.isfinite(s.value(t,'A1',1049)))
        self.assertEqual(log_housing_utility(t,0,1,{}),-math.inf)


if __name__ == '__main__':
    unittest.main()
