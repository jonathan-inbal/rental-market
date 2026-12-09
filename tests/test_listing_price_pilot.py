from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

import pandas as pd
from common import ROOT, config

sys.path.insert(0, str(ROOT / "analysis/listing_price_pilot"))
from branches import FIRST, ListingExperiment, MatchedOrder
from run_branches import select_listings


class ListingPricePilotTests(unittest.TestCase):
    def test_common_draws_preserve_order_and_visibility_of_remaining_options(self):
        ids = [f"A{i:02}" for i in range(40)]
        city = SimpleNamespace(month=FIRST)
        sim = SimpleNamespace(city=city, config=config(), unit_index={k: i for i, k in enumerate(ids)})
        tenant = SimpleNamespace(id="T1", information_score=.5)
        options = [SimpleNamespace(id=k) for k in ids]
        def visible(options):
            return {a.id for a in ListingExperiment._visible_units(sim, tenant, options, None)}
        first = visible(options)
        self.assertEqual(len(first), 20)
        self.assertEqual(first, visible(options[::-1]))
        removed = next(iter(first))
        after = visible([item for item in options if item.id != removed])
        self.assertTrue(first - {removed} <= after)
        order = MatchedOrder(95843, FIRST)
        self.assertEqual([i for i in order.permutation(ids) if i != removed],
                         order.permutation([i for i in ids if i != removed]))

    def test_stratified_draw_uses_distinct_units(self):
        pool = pd.DataFrame([dict(unit=str(i), month=FIRST+m, vacancy=i/100)
                             for m in range(3) for i in range(60)])
        sample = select_listings(pool, 95843)
        self.assertEqual(sample.groupby("band", observed=True).size().tolist(), [10, 10, 10])
        self.assertEqual(sample.unit.nunique(), 30)
