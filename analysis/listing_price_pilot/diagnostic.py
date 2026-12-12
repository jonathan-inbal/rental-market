"""Matched continuations from the production city, with one focal opening ask changed."""
from dataclasses import replace
import json
from pathlib import Path
import pickle
from unittest.mock import patch

from branches import FIRST, ListingExperiment, append_csv, event_digest
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.initialization import apply_stabilization_to_opening_city
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.simulation import Simulation

ORIGINS = range(FIRST, 326, 6)
HORIZON = 36


class TrialCity(ListingExperiment):
    focal = None
    trial_price = None
    forecast_at_origin = None

    def __getstate__(self):
        state = super().__getstate__()
        # The next step always rebuilds the market. Persist the RNGs and economic state.
        state["appraisal"] = LandlordAppraisal(self.config, self.city, self.policy)
        return state

    def _visible_units(self, tenant, available, rng, **kwargs):
        visible = super()._visible_units(tenant, available, rng, **kwargs)
        if self.focal is not None:
            uid = self.focal[1]
            for unit in visible:
                if unit.id == uid:
                    self.focal_viewers.add(tenant.id)
                    if self.budget_consumption(tenant, unit.asking_rent) > 0:
                        self.focal_affordable.add(tenant.id)
                    break
        return visible

    def _price_vacancies(self, snapshot):
        target = self.focal
        if target is None or self.city.month != target[0]:
            return Simulation._price_vacancies(self, snapshot)
        uid = target[1]
        unit = self.city.apartments[uid]
        f = self.appraisal.forecast(unit)
        normal = self.appraisal.opening
        # Change the first posted price itself. A second posting would leak an
        # unobserved lower price into the trailing minimum used next month.
        def quoted(apartment, *, rent=None, age=0):
            if apartment.id == uid and rent is None:
                if self.trial_price is not None:
                    rent = self.trial_price
                    if not f.floor <= rent <= f.quote_ceiling:
                        raise ValueError("Experimental ask is outside executable bounds")
                self.forecast_at_origin = f
            return normal(apartment, rent=rent, age=age)
        with patch.object(self.appraisal, "opening", quoted):
            Simulation._price_vacancies(self, snapshot)


def observe_round(sim, folder):
    month = sim.city.month
    city = sim.city
    reserved = city.reserved_ids()
    rows, openings = [], []
    for event in sim.events:
        if event["event"] != "listing_priced":
            continue
        uid = event["apartment_id"]
        u = city.apartments[uid]
        matched = uid in city.leases or uid in reserved
        rows.append(dict(month=month, unit=uid, start=month-event["listing_age"],
                         owner=u.owner_id, area=u.neighborhood_id, quality=u.quality,
                         ask=event["asking_rent"], match=int(matched), reservation=int(uid in reserved),
                         signed_rent=(city.leases[uid].rent if uid in city.leases else
                                      event["asking_rent"] if uid in reserved else None)))
        if month in ORIGINS and "opening_quote" in event and event["listing_age"] == 0:
            openings.append(dict(month=month, unit=uid, area=u.neighborhood_id, owner=u.owner_id,
                                 quality=u.quality, score=city.landlords[u.owner_id].information_score,
                                 ask=event["asking_rent"], floor=sim.appraisal.forecast(u).floor,
                                 ceiling=event["quote_ceiling"], source=event["listing_reference_source"]))
    append_csv(folder/"listing_rounds.csv", rows)
    append_csv(folder/"openings.csv", openings)


def baseline(root, seed):
    root = Path(root)
    folder = root/str(seed)
    folder.mkdir(parents=True, exist_ok=True)
    base = load_config(DEFAULT_CONFIG_PATH)
    base = replace(base, run=replace(base.run, seed=seed, months=360),
                   economy=replace(base.economy, immigration_rate=.07))
    city = Simulation(base).city
    apply_stabilization_to_opening_city(city, 0., seed)
    cfg = replace(base, run=replace(base.run, scenario="free_market", initial_stabilized_share=0.))
    sim = TrialCity(cfg, city=city)
    (folder/"config_resolved.json").write_text(json.dumps(cfg.as_dict(), indent=2))
    for month in range(1, 361):
        if month in ORIGINS:
            with (folder/f"before_{month}.pkl").open("wb") as f:
                pickle.dump(sim, f, protocol=pickle.HIGHEST_PROTOCOL)
        metrics = sim.step()
        append_csv(folder/"baseline_months.csv", [dict(month=month, population=len(sim.city.leases),
                   event_digest=event_digest(sim.events) if month >= FIRST else None)])
        if month >= FIRST-12:
            observe_round(sim, folder)
        if month % 30 == 0:
            print(f"seed {seed} month {month}, {len(sim.city.leases)} occupied", flush=True)
    return seed
