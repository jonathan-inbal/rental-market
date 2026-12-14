"""Decision-date checks and independent settlement ledgers. No city is advanced."""
import math
import unittest
from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from rental_abm import landlord_calendar as calendar
from rental_abm.config import STANDARD_TEST_SHARES
from rental_abm.entities import ExpiryOutcome, Lease, Tenant
from rental_abm.investment import DiscountedInvestment
from rental_abm.landlord_calendar import RenewalEvidence, RelettingTerms, expiring_tenants, record_expiries, signed_income
from rental_abm.landlord_profit import annuity
from rental_abm.maintenance import cost_at_quality
from rental_abm.metrics import monthly_metrics
from rental_abm.renovations import Project
from rental_abm.vacancy_beliefs import VacancyDemand
from test_shared_landlord_profit import fixture


def forward_rent(price, n, term, retention, v, reserved, permanent, *, start=0):
    """Enumerate each month's transitions, independently of the backward valuation."""
    states = {("paid", price, term): 1.}
    income = 0.
    for t in range(start, n):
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
    @unittest.skipIf(calendar._native_period is None, "optional compiled lease calendar unavailable")
    def test_native_period_checks_the_shape_type_and_terminal_padding(self):
        paying = np.zeros(13)
        work = np.zeros(26)
        for bad_input in (paying.astype(np.float32), paying.reshape(1, 13), paying[::2]):
            with self.assertRaises((ValueError, BufferError)):
                calendar._native_period(bad_input, work, work, work, 0, 12, 12,
                                        .99, .99**12, .5, 1000., .2, 0.)
        with self.assertRaises(ValueError):
            calendar._native_period(paying, work, work, work, 0, 12, 15,
                                    .99, .99**15, .5, 1000., .2, 0.)

    @unittest.skipIf(calendar._native_period is None, "optional compiled lease calendar unavailable")
    def test_native_calendar_matches_each_portable_forecast_date_and_cap(self):
        rng = np.random.default_rng(353)
        for n, term in ((6, 12), (36, 1), (120, 12), (232, 15), (240, 240)):
            for retention in (0., .37, 1.):
                v = .995
                paying = calendar.retained_months(n, term, retention, v)
                offers = [RelettingTerms(start, rng.uniform(300., 1650.), 400., 1800.,
                                         lambda rent: np.minimum(1., 500./rent), reserved)
                          for start, reserved in ((0, 1.), (n//2, .35), (n-1, 0.))]
                tiers = np.unique([500., 1000., 1600., *(offer.rent for offer in offers)])
                for permanent, caps in ((False, [np.inf]), (True, [700.]), (True, tiers)):
                    args = (paying, term, retention, v, np.asarray(caps), offers, permanent)
                    with patch.object(calendar, "_native_period", None):
                        expected = calendar._successor_values(*args)
                    np.testing.assert_array_equal(calendar._successor_values(*args), expected)

    def test_wide_perpetual_price_grid_matches_independent_lease_transitions(self):
        prices = np.linspace(390.,1050.,15)[None,:]
        offers = [RelettingTerms(0,700.,0.,math.inf,lambda r: 1.-r/2000.,.4),
                  RelettingTerms(16,450.,0.,math.inf,lambda r: 1.-r/1000.,.4)]
        # The change of condition splits a seven-month block partway through.
        actual = signed_income(np.ones_like(prices),prices,42,7,.25,.99,0.,True,offers)
        expected = [forward_rent(r,42,7,.25,.99,.4,True) for r in prices[0]]
        np.testing.assert_allclose(actual,expected,rtol=0.,atol=1e-9)

    def test_delayed_initial_signings_with_rising_and_falling_successor_caps(self):
        mass = np.array([[.2, .3], [.1, .15], [.25, .12]])
        prices = np.array([[500., 600.], [450., 570.], [420., 390.]])
        offers = [RelettingTerms(0,700.,0.,math.inf,lambda r: 1.-r/2000.,.4),
                  RelettingTerms(16,450.,0.,math.inf,lambda r: 1.-r/1000.,.4)]
        for permanent in (False, True):
            for n in (5, 6, 35):
                with self.subTest(permanent=permanent, horizon=n):
                    expected = np.zeros(prices.shape[1])
                    for (t, column), chance in np.ndenumerate(mass):
                        for delay, share in ((0,.7),(1,.3)):
                            expected[column] += chance*share*forward_rent(
                                prices[t,column],n,5,.35,.99,.4,permanent,start=t+delay)
                    actual = signed_income(mass,prices,n,5,.35,.99,.3,permanent,offers[:1] if n < 16 else offers)
                    np.testing.assert_allclose(actual, expected, rtol=0., atol=1e-9)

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

    def test_vector_withdrawal_deadlines_preserve_each_quotes_cost_calendar(self):
        sim, unit = fixture()
        f = sim.appraisal.forecast(unit)
        f.outlook = None
        f.costs = replace(f.costs,fixed=400.,surcharge=90.,reassessed=125.,review_in=7,monthly_growth=1.01)
        delay, horizon = 2, 22
        ends, probabilities = np.array([0,10,20]), np.array([.4,.7,.2])
        costs, outside = f.calendar_costs(horizon,delay,ends,probabilities)
        expected_costs, expected_outside = np.zeros(3), np.zeros(3)
        for t in range(delay,horizon):
            withdrawn = np.where(t-delay >= ends, probabilities, 0.)
            fixed = 400.*1.01**t
            bill = (fixed + (90. if t < 7 else 125.))*(1.-withdrawn) + f.withdrawn_cost*withdrawn
            expected_costs += f.v**(t+1)*bill
            expected_outside += f.v**(t+1)*fixed*withdrawn
        np.testing.assert_allclose(costs,expected_costs,atol=1e-9,rtol=0.)
        np.testing.assert_allclose(outside,expected_outside,atol=1e-9,rtol=0.)

    def test_known_withdrawal_switches_bills_once_and_reserve_does_not_pay(self):
        sim,u = fixture()
        reserve = replace(u,id="reserve",reserve_stock=True)
        activated = replace(reserve,id="activated",withdrawn=True,reserve_first_entry_month=2)
        listed = replace(u,id="listed")
        building = replace(u,id="building",renovation_end_month=30)
        sim.city.reserve_apartments[reserve.id] = reserve
        u.withdrawn = True
        sim.city.apartments.update({a.id:a for a in (listed,building,activated)})
        owner = sim.city.landlords[u.owner_id]
        owner.apartment_ids += [a.id for a in (listed,building,activated)]
        before = owner.cash
        sim._settle()
        self.assertEqual(owner.cash, before-2*100.-400.)
        self.assertEqual({e["apartment_id"] for e in sim.events if e.get("cost_type") == "withdrawn"},
                         {u.id,activated.id})
        sim.store = Mock()
        sim.city.neighborhoods["N"].group_counts = dict.fromkeys("ABCD",0)
        sim._save_agents({}, {})
        reports = [c.args for c in sim.store.append.call_args_list]
        bills = {row["apartment_id"]:row for name,row in reports if name == "apartments.csv"}
        self.assertEqual(bills[reserve.id]["withdrawn_cost_paid"],0.)
        self.assertEqual(bills[u.id]["maintenance_paid"],0.)
        self.assertEqual(bills[building.id]["maintenance_paid"],0.)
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
        sim,u = fixture(month=119, tax_rate=.15)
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
        u.last_charged_rent = 1550.
        expected = .15 * 1550. * annuity(8, f.v)
        charges = app._construction_flows(u,0,8)
        self.assertAlmostEqual(charges.tax, expected)
        self.assertEqual(charges.operating, charges.tax)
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

    def test_construction_tax_uses_actual_charge_and_agrees_across_forecast_and_cash_ledgers(self):
        for gain, duration, invoice, target in ((1.,1,15000.,None),(2.,3,40000.,None),(3.,8,100000.,8)):
            with self.subTest(duration=duration):
                sim,u = fixture(tax_rate=.15)
                city, owner = sim.city, sim.city.landlords[u.owner_id]
                # The lease, old local assessment and subsequent advertised ask deliberately differ.
                u.operating_cost, u.maintenance_rent_surcharge = 470., 70.
                lease = Lease("tenant",u.id,1600.,1,60)
                city.tenants["tenant"] = Tenant("tenant",6000.,.35,{},apartment_id=u.id,status="resident")
                city.leases[u.id] = lease
                notice_tax = sim.appraisal._construction_flows(u,1,duration)
                v = sim.config.economy.monthly_discount_factor
                self.assertAlmostEqual(notice_tax.tax, 240.*v*annuity(duration,v))
                self.assertIsNone(u.last_charged_rent)
                sim._settle()
                self.assertEqual(u.last_charged_rent,1600.)
                del city.leases[u.id], city.tenants["tenant"]
                city.post_listing(u,3100.)
                owner.cash = invoice
                costs = sim.appraisal._construction_flows(u,0,duration)
                self.assertAlmostEqual(costs.tax,240.*annuity(duration,v))
                self.assertEqual(costs.operating,costs.tax)
                sim.transactions.start_renovation(u.id,gain,invoice,duration,120,full_target=target,fixed_project=True)
                sim._settle()
                self.assertEqual(owner.cash,-240.)
                self.assertEqual(u.rent_tax_paid(.15),240.)
                self.assertFalse(u.upkeep_due)
                sim.store = Mock()
                city.neighborhoods["N"].group_counts = dict.fromkeys("ABCD",0)
                sim._save_agents({}, {})
                reports = [call.args for call in sim.store.append.call_args_list]
                row = next(row for name,row in reports if name == "apartments.csv")
                self.assertEqual((row["fixed_upkeep_paid"],row["rent_tax_paid"],row["last_charged_rent"]), (0.,240.,1600.))
                owner_row = next(row for name,row in reports if name == "landlords.csv")
                self.assertEqual((owner_row["operating_costs"],owner_row["rent_assessment"]),(240.,240.))
                self.assertEqual(monthly_metrics(city,sim.policy,"free_market",[],{},tax_rate=.15)["operating_costs"],240.)
                city.month = u.renovation_end_month
                sim._complete_renovations()
                self.assertTrue(u.upkeep_due)
                self.assertEqual(u.rental_operating_bill(.15),u.operating_cost)

    def test_all_policies_discount_the_own_rent_construction_tax_once(self):
        for policy in STANDARD_TEST_SHARES:
            with self.subTest(policy=policy):
                sim, unit = fixture(policy, tax_rate=.1)
                project = Project(1., 15000., 1, 120, None)
                untaxed = DiscountedInvestment(sim.appraisal, unit, 0).renovated(project)
                unit.last_charged_rent = 1800.
                taxed = DiscountedInvestment(sim.appraisal, unit, 0).renovated(project)
                self.assertEqual(taxed.rent, untaxed.rent)
                expected_tax = 180. * sim.config.economy.monthly_discount_factor
                self.assertAlmostEqual(taxed.construction_tax, expected_tax)
                self.assertAlmostEqual(untaxed.operating - taxed.operating, expected_tax)
                self.assertEqual(taxed.invoice_pv, 15000.)

    def test_previous_full_construction_bill_can_replay(self):
        sim, unit = fixture(tax_rate=.1)
        app = sim.appraisal
        app.economy = replace(app.economy, renovation_operating_cost_rule="full")
        unit.construction_cost_rule = "full"
        unit.renovation_end_month = sim.city.month + 3
        unit.operating_cost, unit.maintenance_rent_surcharge = 500., 75.
        unit.last_charged_rent = 2000.
        self.assertEqual(unit.rental_operating_bill(.1), 500.)
        self.assertEqual(unit.rent_tax_paid(.1), 75.)
        bills = app._construction_flows(unit,0,3)
        discount = annuity(3, app.economy.monthly_discount_factor)
        self.assertAlmostEqual(bills.operating, 500.*discount)
        self.assertAlmostEqual(bills.tax, 75.*discount)

    def test_renewal_parity_is_the_same_turnover_aware_operating_ledger(self):
        for scenario in ("free_market","stabilized"):
            sim,u = fixture(scenario)
            f = sim.appraisal.forecast(u)
            f.retention = .25
            decision = f.parity_renewal(0., math.inf, f.floor)
            own = f.evaluate(decision.parity_rent,36,occupied=True)
            self.assertAlmostEqual(own.net,decision.replacement_profit,delta=1e-5)
            self.assertAlmostEqual(decision.rent,.98*min(decision.parity_rent,decision.replacement_quote))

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
        with patch.object(calendar, "spell_draw", side_effect=AssertionError("deterministic visibility")):
            self.assertAlmostEqual(evidence.retention(owner,"N",False),3./5)
            owner.information_score = 1.
            self.assertAlmostEqual(evidence.retention(owner,"N",False),4./6)
        city.leases[u.id] = Lease("T",u.id,800.,1,31)
        candidates = expiring_tenants(city)
        city.leases.clear()
        record_expiries(city,candidates,sim.policy,24)
        self.assertFalse(city.expiry_history[-1].renewed)
        self.assertTrue(all(x.month > 7 for x in city.expiry_history))
