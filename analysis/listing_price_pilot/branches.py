"""Experimental coupling and single-listing intervention around the production simulation."""
from collections import Counter
import csv
import hashlib
import json
import pickle
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from rental_abm.information import information_rng, sample_size
from rental_abm.simulation import Simulation

FIRST, LAST, FOLLOW, INTERVAL = 241, 349, 12, 6


def event_digest(events):
    return hashlib.sha256(json.dumps(events, sort_keys=True, default=float).encode()).hexdigest()


def append_csv(path, rows):
    if not rows:
        return
    new = not path.exists()
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        if new:
            writer.writeheader()
        writer.writerows(rows)


class MatchedOrder:
    def __init__(self, seed, month):
        self.prefix = f"{seed}|order|{month}|"

    def permutation(self, ids):
        return sorted(ids, key=lambda tid: hashlib.sha256((self.prefix + tid).encode()).digest())


class ListingExperiment(Simulation):
    output = None
    checkpoint_dir = None
    intervention = None
    applied = None

    def __getstate__(self):
        # Only boundary states are restored. step() resets its event list and
        # rebuilds the appraisal before taking any decision in the next month.
        return dict(self.__dict__, store=None, output=None, checkpoint_dir=None, events=[])

    def step(self):
        month = self.city.month + 1
        if FIRST <= month <= LAST and self.checkpoint_dir and (month-FIRST) % INTERVAL == 0:
            with (self.checkpoint_dir / f"{month}.pkl").open("wb") as f:
                pickle.dump(self, f, protocol=pickle.HIGHEST_PROTOCOL)
        if month >= FIRST:
            self.order_rng = MatchedOrder(self.config.run.seed, month)
            if not hasattr(self, "unit_index"):
                self.unit_index = {uid: i for i, uid in enumerate(sorted(a.id for a in self.city.physical_units()))}
        metrics = super().step()
        if self.output and month >= FIRST:
            append_csv(self.output / "baseline_event_hashes.csv", [dict(month=month, digest=event_digest(self.events))])
        return metrics

    def _visible_units(self, tenant, available, rng, *, complete_legacy_search=False):
        if self.city.month < FIRST:
            return super()._visible_units(tenant, available, rng, complete_legacy_search=complete_legacy_search)
        # Uniform fixed-size samples. The same tenant assigns the same random
        # priorities to the same physical units in every branch that month.
        n = sample_size(len(available), tenant.information_score)
        if n == 0:
            return []
        if n < len(available):
            draw = information_rng(self.config.run.seed, "paired visibility", self.city.month, tenant.id)
            priority = draw.random(len(self.unit_index))
            keys = [priority[self.unit_index[a.id]] for a in available]
            available = [available[i] for i in np.argpartition(keys, n-1)[:n]]
        return sorted(available, key=lambda a: a.id)

    def _price_vacancies(self, snapshot):
        super()._price_vacancies(snapshot)
        month = self.city.month
        if not FIRST <= month <= LAST:
            return
        openings = [e for e in self.events if e["event"] == "listing_priced" and e.get("optimized_opening")
                    and e["listing_age"] == 0]
        if self.output and openings:
            stock = Counter(a.neighborhood_id for a in self.city.apartments.values() if a.on_market)
            occupied = Counter(self.city.apartments[k].neighborhood_id for k in self.city.leases)
            rows = []
            for event in openings:
                unit = self.city.apartments[event["apartment_id"]]
                n = unit.neighborhood_id
                rows.append(dict(month=month, unit=unit.id, neighborhood=n, quality=unit.quality,
                                 vacancy=1-occupied[n]/stock[n], normal=unit.asking_rent,
                                 floor=self.appraisal.forecast(unit).floor))
            append_csv(self.output / "eligible_listings.csv", rows)
        if self.intervention is None or month != self.intervention[0]:
            return
        _, uid, discount = self.intervention
        if not any(e["apartment_id"] == uid for e in openings):
            raise ValueError(f"Missing fresh quote for {uid} at month {month}")
        unit = self.city.apartments[uid]
        forecast = self.appraisal.forecast(unit)
        quote = max(forecast.floor, unit.asking_rent*(1-discount))
        self.applied = quote
        if quote != unit.asking_rent:
            decision = self.appraisal.opening(unit, rent=quote)
            unit.opening_expected_wait = decision.wait
            self.city.post_listing(unit, quote)
            self.emit("experimental_quote", apartment_id=uid, asking_rent=quote, expected_wait=decision.wait)
