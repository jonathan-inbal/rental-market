import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from rental_abm.entities import Apartment, City, Lease, Tenant
from rental_abm.metrics import monthly_metrics
from rental_abm.plotting import (plot_condition_by_stock, plot_rent_by_quality, plot_reserve_admissions,
                                 plot_renovations_by_type, quality_history, rent_quality_profile)
from rental_abm.policies import make_policy
from rental_abm.stock_reporting import renovation_activity


class StockReportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.frame = pd.DataFrame({"month": [121, 122], "scenario": "stabilized"})
        opening = {"apartments": {"A": {"stabilized": True}, "B": {"stabilized": False}},
                   "reserve_apartments": {"C": {"stabilized": True}, "D": {"stabilized": False},
                                          "E": {"stabilized": True}}}
        (self.root / "initial_state.json").write_text(json.dumps(opening))
        # D entered during burn-in. C's first project is its admission. E never enters.
        months = {121: [(2, "renovating", False), (6, "on_market", True), (1, "reserve", False),
                        (4, "on_market", True), (10, "reserve", False)],
                  122: [(3, "withdrawn", False), (6, "on_market", True), (1, "renovating", False),
                        (4, "renovating", False), (10, "reserve", False)]}
        rows = [dict(month=m, apartment_id=k, quality=q, state=state, occupied=occ,
                     regulated=k in "ACE", reserve_stock=k in "CDE")
                for m, units in months.items() for k, (q, state, occ) in zip("ABCDE", units)]
        pd.DataFrame(rows).to_csv(self.root / "apartments.csv", index=False)
        starts = [(120, "D", 40000), (121, "A", 15000), (122, "C", 100000), (122, "D", 15000)]
        self.starts = pd.DataFrame(starts, columns=["month", "apartment_id", "cost"])
        self.starts.to_csv(self.root / "renovation_starts.csv", index=False)

    def test_condition_and_renovations_include_the_correct_unit_months(self):
        history = quality_history(self.frame, self.root)
        self.assertEqual(history.average_quality_original.tolist(), [4, 4.5])
        self.assertEqual(history.average_quality_occupied.tolist(), [5, 6])
        self.assertEqual(history.average_quality_admitted_reserve.tolist(), [4, 2.5])
        self.assertEqual(history.activated_reserve_count.tolist(), [1, 2])
        self.assertEqual(history.occupied_count.tolist(), [2, 1])
        self.assertEqual(history.original_apartment_count.tolist(), [2, 2])
        plot_renovations_by_type(history, self.root)
        table = pd.read_csv(self.root / "plots/renovations_by_unit_type.csv")
        regulated = table[table.unit_type.eq("stabilized")]
        self.assertEqual(regulated.units.tolist(), [1, 2])
        self.assertEqual(regulated.starts.tolist(), [1, 1])
        self.assertEqual(regulated.monthly_starts_per_100_units.tolist(), [100, 50])
        self.assertEqual(regulated.starts_per_100_units.tolist(), [100, 150])
        self.assertEqual(table.starts.sum(), 3)
        self.assertEqual(table.spending.sum(), 130000)

    def test_archived_event_ledger_and_post_burn_in_denominators(self):
        (self.root / "renovation_starts.csv").unlink()
        events = [dict(month=120, event="reserve_activated", apartment_id="D"),
                  dict(month=122, event="reserve_activated", apartment_id="C")]
        events.extend(dict(event="renovation_started", **row) for row in self.starts.to_dict("records"))
        (self.root / "events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
        plot_renovations_by_type(self.frame.assign(scenario="free_market"), self.root)
        table = pd.read_csv(self.root / "plots/renovations_by_unit_type.csv")
        self.assertEqual(table.unit_type.unique().tolist(), ["unregulated"])
        self.assertEqual(table.units.tolist(), [3, 4])
        self.assertEqual(table.starts.tolist(), [1, 2])
        self.assertAlmostEqual(table.starts_per_100_units.iat[-1], 100/3 + 50)

    def test_empty_cohorts_and_equal_weight_across_seeds(self):
        history = quality_history(self.frame, self.root)
        other = history.copy()
        other["activated_reserve_count"] = [0, 100]
        other["average_quality_admitted_reserve"] = [float("nan"), 8]
        data = [history, other]
        for compare in (False, True):
            graph = plot_condition_by_stock(data if compare else [other], self.root, comparison=compare)
            self.assertTrue(graph.read_bytes().startswith(b"\x89PNG"))
            self.assertTrue(graph.with_suffix(".pdf").read_bytes().startswith(b"%PDF"))
        combined = pd.read_csv(self.root / "condition_by_stock_comparison.csv")
        self.assertEqual(combined.average_quality_admitted_reserve.tolist(), [4, 5.25])
        self.assertEqual(combined.average_quality_admitted_reserve_runs_observed.tolist(), [1, 2])
        self.assertEqual(combined.activated_reserve_count.tolist(), [.5, 51])
        self.assertEqual(combined.runs.tolist(), [2, 2])
        single = pd.read_csv(self.root / "condition_by_stock.csv")
        self.assertTrue(pd.isna(single.average_quality_admitted_reserve.iat[0]))

    def test_reserve_figure_distinguishes_monthly_starts_from_cumulative_admissions_and_condition(self):
        history = quality_history(self.frame.assign(activated_reserve_count=[3, 4], reserve_activations=[0, 1],
                                  average_quality_admitted_reserve=[0., 1.]), self.root)
        empty = history.assign(activated_reserve_count=0, reserve_activations=0, average_quality_admitted_reserve=float("nan"))
        graph = plot_reserve_admissions([history, empty], self.root, comparison=True)
        self.assertTrue(graph.read_bytes().startswith(b"\x89PNG"))
        combined = pd.read_csv(graph.with_suffix(".csv"))
        self.assertEqual(combined.activated_reserve_count.tolist(), [1.5, 2])
        self.assertEqual(combined.reserve_activations.tolist(), [0, .5])
        self.assertEqual(combined.average_quality_admitted_reserve.tolist(), [0, 1])
        self.assertEqual(combined.average_quality_admitted_reserve_runs_observed.tolist(), [1, 1])
        archived = quality_history(self.frame, self.root)
        self.assertTrue(pd.isna(archived.reserve_activations.iat[0]))
        self.assertEqual(archived.reserve_activations.iat[1], 1)

    def test_rent_by_quality_weights_occupied_months_then_runs_and_leaves_empty_bands_blank(self):
        rents = [(120, 4., True, 9000), (121, 3.5, True, 800), (121, 4.49, True, 1000),
                 (122, 4., True, 1200), (121, 4., False, 8000), (122, 4.5, True, 1600)]
        rows = pd.DataFrame(rents, columns=["month", "quality", "occupied", "contract_rent"])
        rows.assign(asking_rent=9900).to_csv(self.root / "apartments.csv", index=False)
        first = rent_quality_profile(self.frame, self.root)
        graph = plot_rent_by_quality([first], self.root, comparison=False)
        saved = pd.read_csv(graph.with_suffix(".csv")).set_index("quality_band")
        self.assertEqual(saved.loc[4, "mean_contract_rent"], 1000)
        self.assertEqual(saved.loc[4, "occupied_unit_months"], 3)
        self.assertEqual(saved.loc[5, "mean_contract_rent"], 1600)
        self.assertEqual(saved.loc[6, "occupied_unit_months"], 0)
        self.assertTrue(pd.isna(saved.loc[6, "mean_contract_rent"]))
        rows.iloc[[3]].assign(contract_rent=2000).to_csv(self.root / "apartments.csv", index=False)
        second = rent_quality_profile(self.frame, self.root)
        combined = plot_rent_by_quality([first, second], self.root, comparison=True)
        saved = pd.read_csv(combined.with_suffix(".csv")).set_index("quality_band")
        self.assertTrue(combined.with_suffix(".pdf").read_bytes().startswith(b"%PDF"))
        self.assertEqual(saved.loc[4, "mean_contract_rent"], 1500)
        self.assertEqual(saved.loc[4, "occupied_unit_months"], 4)
        self.assertEqual(saved.loc[5, "runs_observed"], 1)
        self.assertEqual(saved.loc[5, "mean_contract_rent"], 1600)

    def test_reserve_admission_can_create_a_regulation_group(self):
        opening_path = self.root / "initial_state.json"
        opening = json.loads(opening_path.read_text())
        opening["apartments"]["A"]["stabilized"] = False
        opening_path.write_text(json.dumps(opening))
        file = self.root / "apartments.csv"
        units = pd.read_csv(file)
        # Some archives identify reserve stock by its alternative-use value.
        units["reserve_value"] = units.reserve_stock.map({True: 500., False: None})
        units.loc[units.apartment_id.eq("A"), "regulated"] = False
        units.drop(columns="reserve_stock").to_csv(file, index=False)
        history = quality_history(self.frame, self.root)
        self.assertEqual(history.average_quality_admitted_reserve.tolist(), [4., 2.5])
        rates = renovation_activity(history, self.root).query("unit_type == 'stabilized'")
        self.assertEqual(rates.units.tolist(), [0, 1])
        self.assertEqual(rates.starts.tolist(), [0, 1])
        self.assertTrue(pd.isna(rates.starts_per_100_units.iat[0]))
        self.assertEqual(rates.starts_per_100_units.iat[1], 100.)

    def test_snapshot_ids_and_entry_dates_recover_older_cohorts(self):
        file = self.root / "apartments.csv"
        units = pd.read_csv(file)
        units["reserve_first_entry_month"] = units.apartment_id.map({"C": 122, "D": 120})
        units.drop(columns=["state", "reserve_stock"]).to_csv(file, index=False)
        history = quality_history(self.frame, self.root)
        self.assertEqual(history.original_apartment_count.tolist(), [2, 2])
        self.assertEqual(history.activated_reserve_count.tolist(), [1, 2])
        self.assertEqual(history.average_quality_admitted_reserve.tolist(), [4., 2.5])

    def test_monthly_metrics_agree_with_saved_history(self):
        units = {
            "A": Apartment("A", "L", "N", 3, 450, True, 900, 12, withdrawn=True),
            "B": Apartment("B", "L", "N", 6, 450, False, 900, 12),
            "C": Apartment("C", "L", "N", 1, 1000, True, 0, 12, reserve_stock=True,
                           reserve_first_entry_month=122, renovation_end_month=130),
            "D": Apartment("D", "L", "N", 4, 450, False, 0, 12, reserve_stock=True,
                           reserve_first_entry_month=120, renovation_end_month=123),
        }
        city = City(month=122, neighborhoods={}, apartments=units,
                    reserve_apartments={"E": Apartment("E", "L", "N", 10, 450, True, 0, 12, reserve_stock=True)},
                    tenants={"T": Tenant("T", 3000, .3, {}, apartment_id="B", status="resident")}, landlords={},
                    leases={"B": Lease("T", "B", 900, 120, 132)})
        metrics = monthly_metrics(city, make_policy("stabilized", 0.), "stabilized", [], {})
        saved = quality_history(self.frame, self.root).iloc[-1]
        for col in ("average_quality_original", "average_quality_admitted_reserve", "average_quality_occupied",
                    "original_apartment_count", "occupied_count", "activated_reserve_count",
                    "admitted_apartment_count_stabilized", "admitted_apartment_count_unregulated"):
            self.assertEqual(metrics[col], saved[col])
        with patch("rental_abm.stock_reporting._archived_quality") as scan:
            native = quality_history(pd.DataFrame([metrics]), self.root)
            scan.assert_not_called()
        self.assertEqual(native.average_quality_original.item(), 4.5)
