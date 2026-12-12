"""Isolated investment decisions, with no simulation months advanced."""
from dataclasses import replace
from unittest.mock import patch
import unittest

from test_shared_landlord_profit import fixture
from rental_abm.config import load_config, DEFAULT_CONFIG_PATH
from rental_abm.entities import Lease, Tenant
from rental_abm.initialization import load_city
from rental_abm.investment import Entry
from rental_abm.landlord_profit import Value, annuity
from rental_abm.renovations import RenovationOption, full_renovation_cost, project_menu, renovation_eligible_month
from rental_abm.reserve import assign_reservation_profit, initialize_reserve
from rental_abm.transactions import TransactionError


class FixedInvestments(unittest.TestCase):
    def test_opening_stock_and_persistent_hurdles(self):
        cfg = load_config(DEFAULT_CONFIG_PATH)
        city = load_city(cfg)
        for unit in city.apartments.values():
            assign_reservation_profit(unit, cfg)
            self.assertAlmostEqual(unit.last_rent, 900.)
            self.assertTrue(.1 <= unit.reservation_profit_share <= .4)
        initialize_reserve(city, cfg)
        self.assertEqual(len(city.reserve_apartments), 900)
        for unit in city.reserve_apartments.values():
            self.assertEqual(unit.quality, 1.)
            self.assertEqual(unit.state, "reserve")
            self.assertAlmostEqual(unit.operating_cost, 1000.)
            self.assertTrue(500 <= unit.reservation_profit <= 2000.)
            saved = unit.reservation_profit_share
            assign_reservation_profit(unit, cfg)
            self.assertEqual(unit.reservation_profit_share, saved)
            self.assertFalse(unit.upkeep_due)

    def test_cash_menu_and_cooldown_independent_of_rent(self):
        sim, unit = fixture()
        unit.quality = 1.
        e = sim.config.economy
        self.assertEqual([full_renovation_cost(q,e) for q in range(4,11)],
                         [100000,115000,135000,160000,190000,225000,265000])
        for last_rent in [0., 7500.]:
            unit.last_rent = last_rent
            self.assertEqual(list(project_menu(unit,e,25,39999)), [(1.,15000.,1,120,None)])
            menu = list(project_menu(unit,e,25,265000))
            self.assertEqual([(gain, months) for gain, _, months, _, target in menu if target is None],
                             [(1., 1), (2., 3)])
            self.assertEqual([(target, months) for _, _, months, _, target in menu if target is not None],
                             [(q, 8) for q in range(4, 11)])
            self.assertEqual(list(project_menu(unit,e,25,40000))[1], (2.,40000.,3,120,None))
        unit.last_renovation_month = 20
        self.assertEqual(list(project_menu(unit,e,25,100000)), [(3.,100000.,8,240,4)])

    def test_positive_profit_below_hurdle_withdraws_and_can_reenter(self):
        for policy in ("free_market","stabilized","buyout_reset","buyout_reset_half"):
            sim,u=fixture(policy,previous_listing_rule=True)
            u.reservation_profit_share = .4
            f=Value(800., 5000., 4000., 10., 1., .4, .4)
            with patch.object(sim.appraisal, "vacant_operation", return_value=f):
                self.assertTrue(sim._withdraw_if_operating_loss(u,{}))
            self.assertTrue(u.withdrawn)
            event=sim.events[-1]
            self.assertEqual(event["expected_operating_profit_pv"],1000.)
            self.assertEqual(event["required_profit_pv"],1600.)
            self.assertFalse(u.upkeep_due)
            withdrawn = sim.city.month
            eligible = event["earliest_reentry_month"]
            self.assertEqual(u.earliest_reentry_month, eligible)
            self.assertIn(eligible - withdrawn, range(6, 19))
            u.withdrawn_profit_pv = 1e9
            improved = replace(f, receipts=6000.)
            with patch.object(sim.appraisal,"vacant_operation", return_value=improved), patch.object(
                    sim.appraisal, "entry",return_value=Entry(improved,1600.,True)) as entry:
                for month in range(withdrawn, eligible):
                    sim.city.month = month
                    sim._reactivate_withdrawn({})
                    self.assertTrue(u.withdrawn)
                entry.assert_not_called()
                sim.city.month = eligible
                sim._reactivate_withdrawn({})
            self.assertTrue(u.on_market)
            self.assertIsNone(u.earliest_reentry_month)
            with patch.object(sim.appraisal, "vacant_operation", return_value=f):
                self.assertTrue(sim._withdraw_if_operating_loss(u, {}))
            self.assertIn(sim.events[-1]["earliest_reentry_month"] - eligible, range(6, 19))

    def test_withdrawal_cooldown_blocks_renovation_selection_and_cash_spending(self):
        for full_target, duration, cost in ((None, 1, 15000.), (7., 8, 100000.)):
            sim, unit = fixture()
            unit.withdrawn, unit.withdrawn_month = True, sim.city.month
            owner = sim.city.landlords[unit.owner_id]
            cash = owner.cash
            sim.city.month = sim.transactions.withdrawal_reentry_month(unit) - 1
            with patch("rental_abm.simulation.renovation_options") as options:
                sim._start_renovations()
                options.assert_not_called()
            gain = full_target - unit.quality if full_target else 1.
            with self.assertRaisesRegex(TransactionError, "withdrawal cooldown"):
                sim.transactions.start_renovation(unit.id, gain, cost, duration, 120,
                                                  full_target=full_target, fixed_project=True)
            self.assertEqual((unit.state, owner.cash, sim.events), ("withdrawn", cash, []))
            sim.city.month += 1
            sim.transactions.start_renovation(unit.id, gain, cost, duration, 120,
                                              full_target=full_target, fixed_project=True)
            self.assertEqual(unit.state, "renovating")
            self.assertEqual(unit.renovation_end_month, sim.city.month + duration)

    def test_configurable_withdrawal_cooldown(self):
        from common import config, Simulation

        cfg = config("free_market")
        for invalid in (-1, .5, True, (), (3,), (2, 3, 4), (-1, 8), (9, 8), (6, True)):
            with self.assertRaisesRegex(ValueError, "withdrawal_cooldown_months"):
                replace(cfg, pricing=replace(cfg.pricing, withdrawal_cooldown_months=invalid)).validate()
        for delay in (0, 2, 9):
            sim = Simulation(replace(cfg, pricing=replace(cfg.pricing, withdrawal_cooldown_months=delay)))
            unit = sim.city.apartments["A6"]
            unit.withdrawn, unit.withdrawn_month = True, 10
            for offset in range(delay + 1):
                sim.city.month = 10 + offset
                self.assertEqual(sim.transactions.in_withdrawal_cooldown(unit), offset < delay)

    def test_random_cooldowns_are_inclusive_and_repeatable_across_policies(self):
        sim, unit = fixture()
        paired, _ = fixture("stabilized_full")
        units = [replace(unit, id=str(i), withdrawn=True, withdrawn_month=10) for i in range(128)]
        dates = {u.id: sim.transactions.withdrawal_reentry_month(u) for u in units}
        self.assertEqual(set(dates.values()), set(range(16, 29)))
        self.assertEqual(dates, {u.id: paired.transactions.withdrawal_reentry_month(u) for u in reversed(units)})

    def test_dormant_project_competes_with_as_is_admission_and_pays_upkeep(self):
        sim,u=fixture()
        u.quality,u.operating_cost,u.reserve_stock,u.reservation_profit_share=1.,1000.,True,.5
        sim.city.reserve_apartments[u.id]=sim.city.apartments.pop(u.id)
        sim.city.landlords[u.owner_id].apartment_ids.remove(u.id)
        owner=sim.city.landlords[u.owner_id]
        owner.cash=115000.
        u.initial_renovation_eligible_month=100
        decision=Entry(Value(0,0,100,1,1,0,0),0.,True)
        def opening(f, floor, horizon=None, **kwargs):
            h = horizon or 12
            delay=kwargs.get("delay",0)
            active=f.v**delay * annuity(h-delay,f.v)
            return Value(10000.,10000.*active,f.costs.fixed*active,active,2.,.5,.5,0.,active)
        with patch.object(sim.appraisal, "entry", return_value=decision), patch(
                "rental_abm.landlord_profit.RentForecast.opening", opening):
            options=sim.appraisal.projects(u)
            self.assertEqual({o.full_target for o in options},{4,5})
            best=max(options,key=lambda o:o.equivalent_monthly_gain)
            self.assertAlmostEqual(best.construction_upkeep_pv,1000*annuity(8,sim.config.economy.monthly_discount_factor))
            self.assertEqual(best.comparison_alternative,"stay_off_market")
            self.assertAlmostEqual(best.baseline_outside_use_pv,500*annuity(240,sim.config.economy.monthly_discount_factor))
            self.assertAlmostEqual(best.net_present_value,best.project_operating_pv-best.cost-best.baseline_outside_use_pv)
            sim._start_renovations()
        self.assertEqual(u.renovation_target,best.full_target)
        self.assertEqual(u.state,"renovating")
        self.assertIn(u.id, owner.apartment_ids)
        self.assertNotIn(u.id,sim.city.reserve_apartments)
        self.assertEqual(owner.cash,115000-best.cost)
        self.assertTrue(u.upkeep_due)
        sim._settle()
        self.assertEqual(owner.cash,115000-best.cost-1000.)
        self.assertEqual(renovation_eligible_month(u,120),100)
        u.quality=.8  # A wear event during construction cannot lower an absolute target.
        sim.city.month=u.renovation_end_month
        sim._complete_renovations()
        self.assertEqual(u.quality,best.full_target)
        self.assertTrue(u.on_market)

    def test_reserve_projects_share_rental_values_but_keep_their_own_hurdles(self):
        sim, unit = fixture()
        app = sim.appraisal
        low = replace(unit, id="reserve-low", quality=1., operating_cost=1000.,
                      reserve_stock=True, reservation_profit_share=.5)
        high = replace(low, id="reserve-high", reservation_profit_share=2.)
        sim.city.reserve_apartments.update({low.id: low, high.id: high})
        quality, delay, horizon = 4., 8, 240
        low_forecast = app.forecast(low, quality, delay)
        high_forecast = app.forecast(high, quality, delay)
        rental = app._project_rental(low, low_forecast, quality, horizon, delay)
        self.assertEqual(rental, high_forecast.opening(high_forecast.floor, horizon, delay=delay))
        with patch.object(high_forecast, "opening", side_effect=AssertionError("repeated valuation")):
            self.assertIs(app._project_rental(high, high_forecast, quality, horizon, delay), rental)
        self.assertGreater(app.required_profit(high, rental, high_forecast.costs.fixed),
                           app.required_profit(low, rental, low_forecast.costs.fixed))
        high.maintenance_rent_surcharge = 50.
        high.operating_cost += 50.
        revised = app.forecast(high, quality, delay)
        changed = app._project_rental(high, revised, quality, horizon, delay)
        self.assertEqual(changed, revised.opening(revised.floor, horizon, delay=delay))
        self.assertNotEqual(changed.expenses, rental.expenses)

    def test_ranks_ten_and_twenty_year_jobs_by_monthly_gain(self):
        sim, u = fixture()
        u.quality = 1.
        sim.city.landlords[u.owner_id].cash = 200000.
        minor = RenovationOption(1., 1, 15000., 3000., 621.25, 0., 1000., 90000., 0., 75000.,
                                 valuation_months=120, equivalent_monthly_gain=860.)
        full = replace(minor, gain=3., duration=8, full_target=4, cost=100000.,
                       net_present_value=95000., valuation_months=240, equivalent_monthly_gain=730.)
        with patch("rental_abm.simulation.renovation_options", return_value=[full, minor]):
            sim._start_renovations()
        self.assertEqual(u.renovation_quality_gain, 1.)
        self.assertIsNone(u.renovation_target)
        self.assertEqual(sim.city.landlords[u.owner_id].cash, 185000.)

    def test_full_notice_preserves_tenancy_escrow_and_target(self):
        sim,unit=fixture("stabilized")
        sim.city.leases[unit.id]=Lease("T",unit.id,500.,0,sim.city.month+1)
        sim.city.tenants["T"]=Tenant("T",4000.,.4,{},apartment_id=unit.id,status="resident")
        unit.next_review_month=sim.city.month+1
        unit.quality=2.
        unit.last_renovation_month=20
        tx=sim.transactions
        tx.announce_renovation(unit.id,2.,100000.,8,120,full_target=4)
        self.assertEqual(sim.city.landlords[unit.owner_id].cash,0.)
        self.assertIn(unit.id, sim.city.leases)
        sim.city.month+=1
        with self.assertRaises(TransactionError):
            tx.start_renovation(unit.id,2.,100000.,8,120,full_target=5,fixed_project=True)
        tx.start_renovation(unit.id,2.,100000.,8,120,full_target=4,fixed_project=True)
        self.assertEqual(sim.city.landlords[unit.owner_id].cash,0.)
        self.assertEqual(unit.renovation_target,4)
        self.assertEqual(renovation_eligible_month(unit,120),140)
