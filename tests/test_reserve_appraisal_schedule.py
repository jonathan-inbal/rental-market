"""Annual forecasts and monthly allocation at isolated decision dates."""
import csv
from dataclasses import asdict, replace
import gzip
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rental_abm.entities import Landlord
from rental_abm.renovations import RenovationOption
from rental_abm.reserve_appraisal import ReserveSchedule
from rental_abm.storage import RunStore
from test_shared_landlord_profit import fixture


class ReserveAppraisalTests(unittest.TestCase):
    def test_annual_batch_monthly_cash_order_and_new_year_replacement(self):
        sim, base = fixture(month=1)
        city = sim.city
        city.apartments.clear()
        owner = city.landlords["L"]
        owner.apartment_ids.clear()
        owner.cash = 0.
        city.landlords["other"] = Landlord("other", 0.)
        for uid, who in (("A", "L"), ("B", "L"), ("C", "L"), ("D", "other")):
            city.reserve_apartments[uid] = replace(base, id=uid, owner_id=who, reserve_stock=True,
                                                    quality=0., minimum_rental_quality=1.)
        appraised_units = []
        def price_batch(app, units, audit, *, screen_cash):
            self.assertFalse(screen_cash)
            appraised_units.append((city.month, [u.id for u, _ in units]))
            offers = []
            for unit, _ in units:
                for target, cost in ((4, 100000.), (6, 135000.)):
                    gain = {("A", 4): 60000., ("A", 6): 90000., ("B", 4): 100000.,
                            ("C", 4): 40000., ("D", 6): 95000.}.get((unit.id, target), -500.)
                    if city.month == 13:
                        gain = -100.
                    result = "eligible" if gain > 0. else "does_not_beat_stay_off_market"
                    audit[unit.id, float(target), target] = dict(cost=cost, incremental_pv=gain, result=result,
                                                                 available_cash=city.landlords[unit.owner_id].cash)
                    if gain > 0:
                        option = RenovationOption(float(target), 8, cost, 1000., 450., 0., 1., gain+cost, 0., gain,
                                                  full_target=target, valuation_months=240)
                        offers.append((option, unit.id))
            return offers

        with patch("rental_abm.reserve_appraisal.portfolio_investments", side_effect=price_batch):
            sim._start_renovations()
            self.assertEqual(len(city.reserve_apartments), 4)
            saved = json.loads(json.dumps(asdict(city.reserve_appraisal)))
            city.reserve_appraisal = ReserveSchedule.from_snapshot(saved)
            self.assertEqual(city.reserve_appraisal.targets["B"][1].npv, -500.)

            city.month = 2
            owner.cash = 200000.
            with TemporaryDirectory() as directory:
                store = sim.store = RunStore(sim.config, output_dir=directory)
                try:
                    sim._start_renovations()
                finally:
                    store.finish(city)
                    sim.store = None
                with gzip.open(store.path / "renovation_decisions.csv.gz", "rt") as stream:
                    ledger = list(csv.DictReader(stream))
                self.assertEqual([(r["apartment_id"], r["month"], r["appraisal_month"], r["result"]) for r in ledger],
                                 [("B", "2", "1", "selected"), ("A", "2", "1", "selected")])
                self.assertEqual([float(r["cash_at_allocation"]) for r in ledger], [200000., 100000.])
                self.assertTrue(all(float(r["landlord_information_score"]) == saved["information_scores"]["L"]
                                    for r in ledger))
            starts = [e for e in sim.events if e["event"] == "renovation_valued"]
            self.assertEqual([(e["apartment_id"], e["full_target"], e["appraisal_month"]) for e in starts],
                             [("B", 4, 1), ("A", 4, 1)])
            self.assertEqual(owner.cash, 0.)
            self.assertEqual(set(city.reserve_apartments), {"C", "D"})
            city.month = 12
            city.landlords["other"].cash = 135000.
            sim._start_renovations()
            self.assertEqual((city.apartments["D"].renovation_target, city.landlords["other"].cash), (6, 0.))
            city.month = 13
            owner.cash = 150000.
            sim._start_renovations()
            sim._start_renovations()
            self.assertEqual(appraised_units, [(1, ["A", "B", "C", "D"]), (13, ["C"])])
            self.assertEqual((set(city.reserve_apartments), owner.cash), ({"C"}, 150000.))
            self.assertEqual(city.reserve_appraisal.targets["C"][0].npv, -100.)
