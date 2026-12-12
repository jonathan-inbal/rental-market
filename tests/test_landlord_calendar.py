"""Decision-date checks and independent settlement ledgers. No city is advanced."""
import math
import unittest
from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import numpy as np

from rental_abm.entities import ExpiryOutcome, Lease
from rental_abm.investment import DiscountedInvestment
from rental_abm.landlord_calendar import RenewalEvidence, RelettingTerms, expiring_tenants, record_expiries, signed_income
from rental_abm.landlord_profit import annuity
from rental_abm.maintenance import cost_at_quality
from rental_abm.renovations import Project
from rental_abm.vacancy_beliefs import VacancyDemand
from test_shared_landlord_profit import fixture


def forward_rent(price, n, term, retention, v, reserved, permanent):
    """Enumerate each month's transitions, independently of the backward valuation."""
    states = {("paid", price, term): 1.}
    income = 0.
    for t in range(n):
        successors = defaultdict(float)
        for (kind, rent, remaining), probability in states.items():
            outcomes = []
            if kind == "release":
                successors["empty", rent, 0] += probability
            elif kind == "empty":
                ask = 700. if t < 16 else 450.
                ask = min(ask, rent) if permanent else ask
                chance = (1. - ask/2000.) if t < 16 else (1. - ask/1000.)
                successors["empty", rent, 0] += probability*(1.-chance)
                successors["paid", ask, term] += probability*chance*reserved
                outcomes.append((ask,term,probability*chance*(1.-reserved)))
            else:
                outcomes.append((rent, remaining, probability))
            for r, left, prob in outcomes:
                income += v**(t+1)*r*prob
                if left > 1:
                    successors["paid",r,left-1] += prob
                else:
                    successors["paid",r,term] += prob*retention
                    successors["release",r,0] += prob*(1.-retention)
        states = {k: p for k,p in successors.items() if p}
        np.testing.assert_allclose(sum(states.values()), 1.)
    return income


class LandlordCalendarTests(unittest.TestCase):
    def test_repeated_expiries_quality_specific_reletting_reservations_and_inherited_caps(self):
        prices = np.array([[600., 1000.]])
        mass = np.ones_like(prices)
        for permanent in (False, True):
            for reserved in (0., .4, 1.):
                offers = [RelettingTerms(0,700.,0.,math.inf,lambda r: 1.-r/2000.,reserved),
                          RelettingTerms(16,450.,0.,math.inf,lambda r: 1.-r/1000.,reserved)]
                actual = signed_income(mass,prices,45,12,.35,.99,0.,permanent,offers)
                expected = [forward_rent(r,45,12,.35,.99,reserved,permanent) for r in prices[0]]
                np.testing.assert_allclose(actual, expected, atol=1e-8, rtol=0)

    def test_no_automatic_renewals_and_no_future_takers(self):
        sim,u = fixture()
        sim.appraisal.economy = replace(sim.config.economy, degradation_enabled=False)
        f = sim.appraisal.forecast(u)
        f.v = 1.
        f.vacancy_demand = VacancyDemand(1000., 0., (-1000.,0.,0.))
        f.retention = .5
        for horizon, expected in ((12,12.), (24,18.), (36,21.)):
            self.assertAlmostEqual(f.evaluate(1000., horizon, occupied=True).receipts, 1000.*expected)
        f.retention = 0.
        self.assertEqual(f.evaluate(1000., 240, occupied=True).receipts,12000.)
        f.retention = 1.
        self.assertEqual(f.evaluate(1000., 240, occupied=True).receipts,240000.)

    def test_known_withdrawal_switches_bills_once_and_reserve_does_not_pay(self):
        sim,u = fixture()
        reserve = replace(u,id="reserve",reserve_stock=True)
        activated = replace(reserve,id="activated",withdrawn=True,reserve_first_entry_month=2)
        listed = replace(u,id="listed")
        building = replace(u,id="building",renovation_end_month=30,construction_upkeep=True)
        sim.city.reserve_apartments[reserve.id] = reserve
        u.withdrawn = True
        sim.city.apartments.update({a.id:a for a in (listed,building,activated)})
        owner = sim.city.landlords[u.owner_id]
        owner.apartment_ids += [a.id for a in (listed,building,activated)]
        before = owner.cash
        sim._settle()
        self.assertEqual(owner.cash, before-2*100.-2*400.)
        self.assertEqual({e["apartment_id"] for e in sim.events if e.get("cost_type") == "withdrawn"},
                         {u.id,activated.id})
        sim.store = Mock()
        sim.city.neighborhoods["N"].group_counts = dict.fromkeys("ABCD",0)
        sim._save_agents({}, {})
        reports = [c.args for c in sim.store.append.call_args_list]
        bills = {row["apartment_id"]:row for name,row in reports if name == "apartments.csv"}
        self.assertEqual(bills[reserve.id]["withdrawn_cost_paid"],0.)
        self.assertEqual(bills[u.id]["maintenance_paid"],0.)
        landlord = next(row for name,row in reports if name == "landlords.csv")
        self.assertEqual(landlord["withdrawn_costs"],200.)
        self.assertEqual(landlord["total_expenses"],before-owner.cash)
        dormant = DiscountedInvestment(sim.appraisal,reserve,0)
        withdrawn = DiscountedInvestment(sim.appraisal,u,0)
        self.assertEqual(dormant.outside(36).operating,0.)
        self.assertAlmostEqual(withdrawn.outside(36).operating,-100.*annuity(36,withdrawn.current.v))
        f = withdrawn.current
        f.quote_ceiling = f.floor-1.
        quote = f.opening(f.floor,36)
        expected = sum(f.v**(t+1)*(400. if t<12 else 100.) for t in range(36))
        self.assertAlmostEqual(quote.expenses,expected)

    def test_notice_construction_handover_and_subsequent_wear_share_the_physical_clock(self):
        sim,u = fixture(month=119)
        e = sim.config.economy
        u.quality, u.operating_cost = 3.25, 450.
        u.initial_wear_age_months, u.last_degradation_month = 0,0
        app = sim.appraisal
        # Comparable occupied contracts change the assessment on its scheduled date.
        for q,r in ((3.8,2000.),(1.7,1200.)):
            peer = replace(u,id=str(q),quality=q)
            sim.city.apartments[peer.id] = peer
            sim.city.leases[peer.id] = Lease("t"+peer.id,peer.id,r,1,130)
        sim.city.last_maintenance_rent_review_month = 109  # next review at offset 2
        f = app.forecast(u)
        periods = {p.start:p for p in f.condition_periods(125)}
        self.assertEqual([periods[t].quality for t in (0,1,121)],[3.25,2.25,1.25])
        self.assertAlmostEqual(periods[1].fixed,cost_at_quality(u,2.25,e))
        self.assertEqual(periods[1].assessment,0.)
        self.assertEqual(periods[2].assessment,180.)
        expected = sum(f.v**(i+1)*(cost_at_quality(u,3.25 if i==0 else 2.25,e)+(180. if i>=2 else 0.)) for i in range(8))
        self.assertAlmostEqual(app._construction_flows(u,0,8)[0],expected)
        offer = app.forecast(u,rent_month=120)
        self.assertEqual(offer.condition_periods(2)[0].quality,2.25)
        u.reservation_profit_share = .4
        u.withdrawn = True
        values = DiscountedInvestment(app,u,0)
        self.assertAlmostEqual(values.outside(8).outside_use, .4*sum(f.v**(i+1)*cost_at_quality(u,3.25 if i==0 else 2.25,e) for i in range(8)))
        minor = values.renovated(Project(1.,15000.,1,120,None))
        self.assertEqual(minor.quality,3.25)
        self.assertTrue(all(p.quality == 3.25 for p in minor.forecast.condition_periods(120)))
        full = values.renovated(Project(2.75,135000.,8,240,6))
        future = {p.start:p for p in full.forecast.condition_periods(240)}
        self.assertEqual(future[0].assessment,180.)
        self.assertEqual(future[0].quality,6.)
        self.assertEqual(future[121].quality,5.)

    def test_renewal_parity_is_the_same_turnover_aware_operating_ledger(self):
        for scenario in ("free_market","stabilized"):
            sim,u = fixture(scenario)
            f = sim.appraisal.forecast(u)
            f.retention = .25
            decision = f.parity_renewal(0., math.inf, f.floor)
            own = f.evaluate(decision.parity_rent,36,occupied=True)
            self.assertAlmostEqual(own.net,decision.replacement_profit,delta=1e-5)
            self.assertAlmostEqual(decision.rent,.95*min(decision.parity_rent,decision.replacement_quote))

    def test_learning_uses_prior_and_completed_visible_expiries_in_same_regime(self):
        sim,u = fixture(month=31)
        city,p = sim.city,sim.config.pricing
        owner = city.landlords[u.owner_id]
        owner.information_score = 0.
        peer = replace(u,id="B",owner_id="other")
        city.apartments[peer.id] = peer
        city.expiry_history = [ExpiryOutcome(m, who, regulated, outcome) for m,who,regulated,outcome in
                               ((1,u.id,False,True), (30,u.id,False,False), (30,u.id,True,True),
                                (30,"B",False,True), (31,u.id,False,True))]
        evidence = RenewalEvidence(city,31,p,77)
        self.assertAlmostEqual(evidence.retention(owner,"N",False),3./5)
        owner.information_score = 1.
        self.assertAlmostEqual(evidence.retention(owner,"N",False),4./6)
        city.leases[u.id] = Lease("T",u.id,800.,1,31)
        candidates = expiring_tenants(city)
        city.leases.clear()
        record_expiries(city,candidates,sim.policy,24)
        self.assertFalse(city.expiry_history[-1].renewed)
        self.assertTrue(all(x.month > 7 for x in city.expiry_history))
