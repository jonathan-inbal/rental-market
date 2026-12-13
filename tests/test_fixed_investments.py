"""Isolated investment decisions, with no simulation months advanced."""
from dataclasses import asdict, replace
import json
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from test_shared_landlord_profit import fixture
from rental_abm.config import load_config, load_saved_config, DEFAULT_CONFIG_PATH
from rental_abm.entities import Lease, PostedRent, Tenant
from rental_abm.initialization import load_city, load_initial_state
from rental_abm.investment import Entry
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_profit import Value, annuity
from rental_abm.maintenance import cost_at_quality
from rental_abm.renovations import RenovationOption, full_renovation_cost, project_menu, renovation_eligible_month
from rental_abm.reserve import admit_reserve, assign_reservation_profit, initialize_reserve
from rental_abm.transactions import TransactionError


class FixedInvestments(unittest.TestCase):
    def test_opening_stock_profit_shares_and_zero_value_conversion_reserves(self):
        cfg = load_config(DEFAULT_CONFIG_PATH)
        city = load_city(cfg)
        mean_condition = fmean(unit.quality for unit in city.apartments.values())
        mean_upkeep = fmean(unit.operating_cost for unit in city.apartments.values())
        self.assertAlmostEqual(fmean(unit.last_rent for unit in city.apartments.values()), 2 * mean_upkeep)
        for unit in city.apartments.values():
            assign_reservation_profit(unit, cfg)
            self.assertAlmostEqual(unit.last_rent, 2 * mean_upkeep + 50 * (unit.quality - mean_condition))
            self.assertTrue(.1 <= unit.reservation_profit_share <= .4)
        initialize_reserve(city, cfg)
        self.assertEqual(len(city.reserve_apartments), 900)
        for unit in city.reserve_apartments.values():
            self.assertEqual(unit.quality, 0.)
            self.assertEqual(unit.state, "reserve")
            self.assertAlmostEqual(unit.operating_cost, 1631.25)
            self.assertEqual((unit.reservation_profit_share, unit.reservation_profit), (0., 0.))
            self.assertIsNone(unit.reserve_value)
            assign_reservation_profit(unit, cfg)
            self.assertEqual(unit.reservation_profit, 0.)
            self.assertFalse(unit.upkeep_due)

    def test_below_threshold_only_full_projects_and_no_direct_admission_or_reentry(self):
        for condition in (0., .5, .999):
            sim, unit = fixture()
            unit.quality = condition
            unit.reserve_stock = True
            sim.city.reserve_apartments[unit.id] = sim.city.apartments.pop(unit.id)
            owner = sim.city.landlords[unit.owner_id]
            owner.apartment_ids.remove(unit.id)
            owner.cash = 99999.
            self.assertEqual(list(project_menu(unit, sim.config.economy, 125, owner.cash)), [])
            self.assertEqual([p.full_target for p in project_menu(unit, sim.config.economy, 125, 265000.)], list(range(4,11)))
            entry = sim.appraisal.entry(unit)
            self.assertFalse(entry.feasible)
            self.assertIsNone(entry.rental)
            with patch.object(sim.appraisal, "entry", side_effect=AssertionError("ineligible direct entry")):
                sim._activate_reserve({"N": 1000000.})
            with self.assertRaisesRegex(ValueError, "full renovation"):
                admit_reserve(sim.city, unit, 12)
            with self.assertRaisesRegex(TransactionError, "full renovation"):
                sim.transactions.start_renovation(unit.id, 2., 40000., 3, 120, fixed_project=True)
            with self.assertRaisesRegex(TransactionError, "full renovation target"):
                sim.transactions.start_renovation(unit.id, 1., 1000., 8, 120, fixed_project=True, full_target=1)
            sim._start_renovations()
            self.assertEqual((owner.cash, owner.apartment_ids, unit.state), (99999., [], "reserve"))
            sim.city.apartments[unit.id] = sim.city.reserve_apartments.pop(unit.id)
            owner.apartment_ids.append(unit.id)
            unit.reserve_first_entry_month, unit.withdrawn, unit.earliest_reentry_month = 1, True, 2
            sim._reactivate_withdrawn({"N": 1000000.})
            self.assertEqual(unit.state, "withdrawn")
            self.assertTrue(unit.withdrawn)
            self.assertEqual(sim.city.available(), [])
            with self.assertRaisesRegex(ValueError, "full renovation"):
                sim.city.post_listing(unit, 1500.)
            sim.city.assert_invariants()
        unit.quality = 1.
        self.assertFalse(unit.requires_full_renovation)
        self.assertIsNone(next(project_menu(unit, sim.config.economy, 125, 15000.)).full_target)

    def test_zero_condition_conversion_from_real_appraisal_to_first_listing(self):
        sim, unit = fixture()
        unit.quality, unit.operating_cost = 0., 1631.25
        unit.reserve_stock, unit.reservation_profit_share = True, .5
        sim.city.reserve_apartments[unit.id] = sim.city.apartments.pop(unit.id)
        owner = sim.city.landlords[unit.owner_id]
        owner.apartment_ids.remove(unit.id)
        owner.vacancy_belief_weights = (10., 0., 0.)
        owner.cash = 100000.
        t = sim.city.month
        sim.city.posted_rents[t-1] = {"P": PostedRent(t-1, "P", "N", 6000., 4., t-1)}
        audit = {}
        options = sim.appraisal.projects(unit, audit=audit)
        self.assertEqual([p.full_target for p in options], [4])
        plan = options[0]
        self.assertEqual((plan.cost, plan.duration, plan.valuation_months), (100000., 8, 240))
        self.assertEqual(plan.comparison_alternative, "stay_off_market")
        self.assertIsNone(plan.pre_renovation_ask)
        self.assertIsNone(audit[unit.id, 4., 4]["as_is_ask"])
        self.assertEqual(plan.construction_upkeep_pv, 0.)
        self.assertEqual(audit[unit.id, 4., 4]["construction_upkeep_pv"], 0.)
        self.assertEqual(audit[unit.id, 4., 4]["construction_tax_pv"], 0.)
        self.assertEqual((plan.baseline_outside_use_pv, plan.project_outside_use_pv, plan.reservation_profit_pv), (0.,0.,0.))
        self.assertEqual(audit[unit.id, 4., 4]["comparison_pv"], 0.)
        self.assertAlmostEqual(plan.net_present_value, plan.project_operating_pv - plan.cost)
        sim._start_renovations()
        self.assertEqual((unit.state, unit.reserve_first_entry_month, unit.renovation_end_month), ("renovating", t, t+8))
        self.assertEqual(owner.cash, 0.)
        sim.city.assert_invariants()
        for offset in range(8):
            sim.city.month = t + offset
            if offset == 7:
                unit.last_degradation_month = sim.city.month-sim.config.economy.degradation_interval_months
                sim._degrade_quality()
            sim._complete_renovations()
            self.assertEqual((unit.quality, sim.city.available()), (0., []))
            sim._settle()
            self.assertEqual(owner.cash, 0.)
        sim.city.month = t+8
        sim._complete_renovations()
        sim.city.assert_invariants()
        self.assertEqual((unit.state, unit.quality), ("on_market", 4.))
        self.assertAlmostEqual(unit.operating_cost, 450.)
        sim._price_vacancies({})
        self.assertEqual(sim.city.posted_rents[sim.city.month][unit.id].quality, 4.)
        self.assertGreater(unit.asking_rent, 0.)
        sim._settle()
        self.assertEqual(owner.cash, -450.)  # Upkeep resumes at handover, even before a lease.

    def test_unused_reserve_has_no_construction_tax_even_with_a_quote_and_nonzero_assessment(self):
        sim, unit = fixture(tax_rate=.15)
        unit.quality, unit.reserve_stock = 0., True
        unit.last_rent, unit.maintenance_rent_surcharge = 3000., 225.
        unit.operating_cost = 1631.25 + 225.
        sim.city.reserve_apartments[unit.id] = sim.city.apartments.pop(unit.id)
        owner = sim.city.landlords[unit.owner_id]
        owner.apartment_ids.remove(unit.id)
        sim.transactions.start_renovation(unit.id, 4., 100000., 8, 120, full_target=4, fixed_project=True)
        charges = sim.appraisal._construction_flows(unit,0,8)
        self.assertEqual((charges.operating, charges.tax), (0., 0.))
        sim._settle()
        self.assertEqual((owner.cash, unit.rental_operating_bill(.15), unit.rent_tax_paid(.15)), (0., 0., 0.))
        # An admitted reserve with a previous paying tenant follows the same tax rule as the original stock.
        unit.last_charged_rent = 1800.
        self.assertEqual(unit.rental_operating_bill(.15), 270.)
        self.assertEqual(unit.rental_operating_bill(0.), 0.)

    def test_new_and_legacy_reserve_settings_and_saved_cities(self):
        sim, unit = fixture(month=0)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            settings = sim.config.as_dict()
            settings["economy"]["reserve_profit_share"] = [.5, 2.]  # Superseded combined rule in an archive.
            config_file = folder / "config_resolved.json"
            config_file.write_text(json.dumps(settings))
            saved = load_saved_config(folder)
            self.assertIsNone(saved.economy.reserve_profit_share)
            checkpoint = object.__new__(type(saved.economy))
            checkpoint.__setstate__({**vars(saved.economy), "reserve_profit_share": [.5, 2.]})
            self.assertIsNone(checkpoint.reserve_profit_share)
            self.assertEqual((saved.economy.reserve_initial_quality, saved.economy.rental_quality_floor), (0., 1.))
            self.assertEqual(saved.economy.renovation_operating_cost_rule, "tax_only")
            unit.quality = .75
            old_city = asdict(sim.city)
            del old_city["apartments"][unit.id]["minimum_rental_quality"]
            snapshot = folder / "initial_state.json"
            snapshot.write_text(json.dumps(old_city))
            replay = load_city(replace(saved, run=replace(saved.run, initial_state_path=str(snapshot))))
            self.assertEqual(replay.apartments[unit.id].state, "withdrawn")
            self.assertEqual(replay.available(), [])
            self.assertTrue(load_initial_state(snapshot).apartments[unit.id].on_market)
            del settings["economy"]["require_full_renovation_below_minimum"]
            del settings["economy"]["renovation_operating_cost_rule"]
            settings["economy"]["reserve_initial_quality"] = 1.
            config_file.write_text(json.dumps(settings))
            legacy = load_saved_config(folder)
            self.assertEqual((legacy.economy.reserve_initial_quality, legacy.economy.rental_quality_floor), (1., 0.))
            self.assertEqual(tuple(legacy.economy.reserve_profit_share), (.5, 2.))
            self.assertEqual(legacy.economy.renovation_operating_cost_rule, "full")
            self.assertTrue(load_city(legacy).apartments[unit.id].on_market)
            settings["economy"]["reservation_profit_rule"] = "opening_margin"
            config_file.write_text(json.dumps(settings))
            self.assertIsNone(load_saved_config(folder).economy.reserve_initial_quality)

    def test_current_supply_cleans_old_reserve_rights_and_preserves_acquired_condition(self):
        sim, original = fixture()
        original.reservation_profit_share = .25
        dormant = replace(original, id="unconverted", quality=5., maintenance_base_cost=200., reserve_value=600.)
        admitted = replace(original, id="converted", quality=6., reserve_first_entry_month=1,
                           reserve_first_lease_month=9, withdrawn=True)
        sim.city.reserve_apartments[dormant.id] = dormant
        sim.city.apartments[admitted.id] = admitted
        sim.city.landlords[original.owner_id].apartment_ids.append(admitted.id)
        expected_fixed_upkeep = cost_at_quality(dormant, 0., sim.config.economy)
        appraisal = LandlordAppraisal(sim.config, sim.city, sim.policy)
        self.assertEqual((dormant.state, dormant.quality, dormant.operating_cost), ("reserve", 0., expected_fixed_upkeep))
        self.assertFalse(appraisal.entry(dormant).feasible)
        self.assertIsNone(dormant.reserve_value)
        self.assertEqual((admitted.state, admitted.quality), ("withdrawn", 6.))
        self.assertEqual([u.reservation_profit_share for u in (dormant, admitted, original)], [0., 0., .25])

    def test_zero_condition_with_linear_input_costs_keeps_the_upgrade_cost_basis(self):
        sim, unit = fixture(month=0)
        cfg = replace(sim.config, economy=replace(sim.config.economy, maintenance_cost_model="input_linear"))
        unit.quality, unit.operating_cost = 5., 400.
        initialize_reserve(sim.city, cfg)
        reserve, = sim.city.reserve_apartments.values()
        self.assertEqual((reserve.quality, reserve.operating_cost, reserve.maintenance_base_cost), (0., 0., 80.))
        self.assertEqual(cost_at_quality(reserve, 4., cfg.economy), 320.)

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

    def test_historical_rentable_reserve_competes_with_as_is_admission(self):
        sim,u=fixture()
        sim.config=replace(sim.config,economy=replace(sim.config.economy,reserve_initial_quality=1.,reserve_profit_share=(.5,2.)))
        sim.appraisal=LandlordAppraisal(sim.config,sim.city,sim.policy)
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
            self.assertEqual(best.construction_upkeep_pv,0.)
            self.assertEqual(best.comparison_alternative,"stay_off_market")
            self.assertAlmostEqual(best.baseline_outside_use_pv,500*annuity(240,sim.config.economy.monthly_discount_factor))
            self.assertAlmostEqual(best.net_present_value,best.project_operating_pv-best.cost-best.baseline_outside_use_pv)
            sim._start_renovations()
        self.assertEqual(u.renovation_target,best.full_target)
        self.assertEqual(u.state,"renovating")
        self.assertIn(u.id, owner.apartment_ids)
        self.assertNotIn(u.id,sim.city.reserve_apartments)
        self.assertEqual(owner.cash,115000-best.cost)
        self.assertFalse(u.upkeep_due)
        sim._settle()
        self.assertEqual(owner.cash,115000-best.cost)
        self.assertEqual(renovation_eligible_month(u,120),100)
        u.quality=.8  # A wear event during construction cannot lower an absolute target.
        sim.city.month=u.renovation_end_month
        sim._complete_renovations()
        self.assertEqual(u.quality,best.full_target)
        self.assertTrue(u.on_market)

    def test_reserve_projects_share_rental_values_and_ignore_obsolete_hurdles(self):
        sim, unit = fixture(tax_rate=.15)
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
        for reserve in (low, high):
            self.assertEqual(app.required_profit(reserve, rental), 0.)
        high.maintenance_rent_surcharge = 50.
        high.operating_cost += 50.
        revised = app.forecast(high, quality, delay)
        changed = app._project_rental(high, revised, quality, horizon, delay)
        self.assertEqual(changed, revised.opening(revised.floor, horizon, delay=delay))
        self.assertNotEqual(changed.expenses, rental.expenses)

    def test_portfolio_ranks_incremental_dollars_with_historical_monthly_rule_selectable(self):
        minor = RenovationOption(1., 1, 15000., 3000., 621.25, 0., 1000., 90000., 0., 75000.,
                                 valuation_months=120, equivalent_monthly_gain=860.)
        full = replace(minor, gain=3., duration=8, full_target=4, cost=100000.,
                       net_present_value=95000., valuation_months=240, equivalent_monthly_gain=730.)
        for priority, winner in (("net_present_value", full), ("equivalent_monthly_gain", minor)):
            with self.subTest(priority=priority):
                sim, u = fixture()
                sim.config = replace(sim.config, economy=replace(sim.config.economy, investment_priority=priority))
                u.quality = 1.
                sim.city.landlords[u.owner_id].cash = 200000.
                with patch("rental_abm.simulation.renovation_options", return_value=[full, minor]):
                    sim._start_renovations()
                self.assertEqual(u.renovation_target, winner.full_target)
                self.assertEqual(sim.city.landlords[u.owner_id].cash, 200000.-winner.cost)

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
