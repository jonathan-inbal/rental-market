"""Paired one-household waiting experiments and fixed-menu attachment sensitivities.

Input: trusted local restart states from analysis/listing_price_pilot/baseline.py.
The diagnostic writes new observations without changing production rules or archives.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import pickle
import sys

import numpy as np
import pandas as pd
from scipy.optimize import brentq

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis/listing_price_pilot"))
from branches import ListingExperiment
from rental_abm.attachment import attachment_bonus
from rental_abm.decisions.valuation import annuity_factor
from rental_abm.information import information_rng
from rental_abm.report_window import burn_in_for_run

OUT = "suburbs"
STAY = "renew"
NONE = "no_feasible_option"
VARIANTS = {"current": (.5, 0), "add_0.125": (.5, .125), "add_0.25": (.5, .25),
            "split_0.125": (.375, .125), "split_0.25": (.25, .25)}


def best(scores, tol):
    finite = {key: v for key, v in scores.items() if math.isfinite(v)}
    if not finite:
        return NONE, -math.inf
    key = min(finite, key=lambda k: (-finite[k], k == OUT, k))
    if STAY in finite and finite[STAY] >= finite[key] - tol:
        key = STAY
    return key, finite[key]


def category(key, units, neighborhood):
    if key in (STAY, OUT, NONE):
        return key
    return "within" if units[key].neighborhood_id == neighborhood else "across"


def tenure_history(path, months):
    units = json.loads((path/"initial_state.json").read_text())
    areas = {uid: u["neighborhood_id"] for name in ("apartments", "reserve_apartments")
             for uid, u in units.get(name, {}).items()}
    h = pd.read_csv(path/"tenants.csv", usecols=["month", "tenant_id", "status", "apartment_id", "rent"])
    h = h[h.status.eq("resident")].sort_values(["tenant_id", "month"]).copy()
    h["area"] = h.apartment_id.map(areas)
    assert h.area.notna().all()
    prev = h.groupby("tenant_id").shift()
    continued = h.month.eq(prev.month + 1)
    same_area = continued & h.area.eq(prev.area)
    h["area_start"] = h.month.where(~same_area).groupby(h.tenant_id).ffill().astype(int)
    observed = h.month.between(min(months), max(months)+1) & continued & h.apartment_id.ne(prev.apartment_id)
    actual = dict(first_month=min(months), last_month=max(months)+1, city_to_city_moves=int(observed.sum()),
                  within_neighborhood_moves=int((observed & same_area).sum()))
    return {m: {r.tenant_id: (r.area, r.area_start, r.apartment_id, r.rent) for r in h[h.month.eq(m-1)].itertuples()}
            for m in months}, actual


def matching_rent(prepared, unit, attrs, target, income_cap):
    """A nonnegative monthly rent that reproduces a specified discounted value."""
    if not math.isfinite(target) or income_cap <= 0:
        return np.nan
    def residual(r):
        v = prepared(r, unit.quality, attrs, unit.id)
        return v - target if math.isfinite(v) else -1e20
    if residual(0.) < 0 or residual(income_cap) > 0:
        return np.nan
    x = brentq(residual, 0., income_cap, xtol=1e-7)
    return x if abs(residual(x)) < 1e-4 else np.nan


class Diagnostic(ListingExperiment):
    def _ordinary_choices(self, moved, offers=None, snapshot=None, renewal_quotes=None, *, notices=None):
        self.current_notices = notices or {}
        self.current_expiries = renewal_quotes or {}
        return super()._ordinary_choices(moved, offers, snapshot, renewal_quotes, notices=notices)

    def _visible_units(self, tenant, available, rng, **kwargs):
        fresh = super()._visible_units(tenant, available, rng, **kwargs)
        tid, m = tenant.id, self.city.month
        if self.focal is not None and tid != self.focal:
            return fresh
        if m == self.first and tid in self.current_notices:
            self.observe_notice(tenant, fresh)
        elif m == self.first+1 and tid in self.first_choices:
            self.observe_expiry(tenant, fresh, available)
        return fresh

    def menu(self, tenant, units, renewal):
        city = self.city
        home = tenant.apartment_id
        prep = self.rules.valuation.prepare(tenant, city, self.first+1)
        suburbs = self.value(tenant, None, self.outside_rent, start_month=self.first+1)
        scores = {OUT: suburbs}
        if home and math.isfinite(renewal):
            u = city.apartments[home]
            scores[STAY] = prep(renewal, u.quality, city.neighborhoods[u.neighborhood_id].attributes, home)
        if units:
            values = prep.vacant_unit_values([(a.id, a.asking_rent) for a in units])
            scores.update((a.id, v) for a, v in zip(units, values, strict=True))
        return scores, prep

    def observe_notice(self, t, fresh):
        city, e = self.city, self.config.economy
        renewal = self.current_notices[t.id]
        scores, prep = self.menu(t, fresh, renewal)
        key, value = best(scores, e.utility_tolerance)
        uid = t.apartment_id
        unit = city.apartments[uid]
        area, since, _, _ = self.tenures[t.id]
        assert area == unit.neighborhood_id
        if self.budget_consumption(t, city.leases[uid].rent) <= 0:
            return  # An immediate forced move does not have a second search.
        fallback = max(scores.get(STAY, -math.inf), scores[OUT])
        city_options = {u.id: scores[u.id] for u in fresh}
        fav, _ = best(city_options, e.utility_tolerance)
        self.first_choices[t.id] = dict(key=key, favorite=fav, source=uid, renewal=renewal,
            price=city.apartments[key].asking_rent if key not in (STAY, OUT, NONE) else None,
            seen={a.id:a.listing_start_month for a in fresh}, value=value, fallback=fallback)
        start = self.first + 1
        income_cap = min(t.income_at(start+k) for k in range(e.horizon)) - e.monthly_nonhousing_expenses
        if self.first_choices[t.id]["price"] is not None:
            u = city.apartments[key]
            attrs = city.neighborhoods[u.neighborhood_id].attributes
            self.first_choices[t.id]["cushion"] = matching_rent(prep, u, attrs, fallback, income_cap) - u.asking_rent
        if self.focal is not None:
            return
        horizon = e.horizon
        annuity = annuity_factor(horizon, e.monthly_discount_rate)
        lease = city.leases[uid]
        # Use the actual age dependence and accrual from move-in through the forecast.
        def shape(months):
            return sum(attachment_bonus(t, months+k, start+k, e) / e.attachment_max_bonus
                       * e.monthly_discount_factor**(k+1) for k in range(horizon))
        home_adv = shape(start-lease.start_month)-shape(0)
        area_adv = shape(start-since)-shape(0)
        attrs = city.neighborhoods[area].attributes
        old_value = prep(lease.rent, unit.quality, attrs, uid)
        common = dict(month=self.first, tenant=t.id, home=uid, notice="renewal" if math.isfinite(renewal) else "nonrenewal",
                      income=t.income_at(start), information=t.information_score, visible=len(fresh),
                      visible_within=sum(a.neighborhood_id == area for a in fresh), baseline=category(key, city.apartments, area),
                      home_months=start-lease.start_month, area_months=start-since,
                      initial_lead=(value-fallback)/annuity if math.isfinite(fallback) else np.nan,
                      neighborhood_premium_util=.25*area_adv/annuity,
                      neighborhood_premium_dollars=matching_rent(prep, unit, attrs, old_value-.25*area_adv, income_cap)-lease.rent)
        for name, (home_weight, area_weight) in VARIANTS.items():
            # New places (including the suburban dwelling) accrue from zero. The common
            # new-place accrual cancels in rankings. Only pre-existing tenure differs.
            adjusted = {k:v + (home_weight-e.attachment_max_bonus)*home_adv*(k == STAY)
                        + area_weight*area_adv*(k == STAY or (k in city.apartments and city.apartments[k].neighborhood_id == area))
                        for k,v in scores.items()}
            winner, _ = best(adjusted, e.utility_tolerance)
            self.attachment_rows.append(dict(**common, variant=name, choice=category(winner, city.apartments, area)))

    def observe_expiry(self, t, fresh, available):
        prior = self.first_choices[t.id]
        city, e = self.city, self.config.economy
        live = {a.id:a for a in available}
        recalled = {uid for uid, spell in prior["seen"].items()
                    if uid in live and live[uid].listing_start_month == spell}
        new = {a.id for a in fresh}
        menu = [live[uid] for uid in sorted(recalled | new)]
        renewal = self.current_expiries.get(t.id, math.inf)
        scores, prep = self.menu(t, menu, renewal)
        key, value = best(scores, e.utility_tolerance)
        fresh_key, fresh_value = best({k:v for k,v in scores.items() if k in new or k in (STAY, OUT)}, e.utility_tolerance)
        locked = cash_gain = np.nan
        if prior["price"] is not None:
            unit = city.apartments[prior["key"]]
            locked = prep(prior["price"], unit.quality, city.neighborhoods[unit.neighborhood_id].attributes, unit.id)
            cap = min(t.income_at(city.month+k) for k in range(e.horizon)) - e.monthly_nonhousing_expenses
            eq_rent = matching_rent(prep, unit, city.neighborhoods[unit.neighborhood_id].attributes, value, cap)
            cash_gain = prior["price"] - eq_rent
        annuity = annuity_factor(e.horizon, e.monthly_discount_rate)
        difference = (value-locked)/annuity if math.isfinite(value) and math.isfinite(locked) else np.nan
        self.expiry_rows.append(dict(month=self.first, tenant=t.id, cohort="forced_wait" if self.focal else "natural_wait",
            visible_first=len(prior["seen"]), visible_fresh=len(new), remembered_live=len(recalled),
            extra_from_recall=len(recalled-new), first_choice=prior["key"], first_favorite=prior["favorite"],
            favorite_survived=prior["favorite"] in recalled if prior["favorite"] != NONE else None,
            choice_fresh=fresh_key, choice_recall=key, chooses_old_favorite=key in recalled and key==prior["favorite"],
            recall_strict_gain=value>fresh_value+e.utility_tolerance, expiry_best_value=value, locked_value=locked,
            waiting_gain_monthly_utility=difference,
            waiting_gain_monthly_dollars=cash_gain, notice_cushion_dollars=prior.get("cushion"),
            notice_lead=(prior["value"]-prior["fallback"])/annuity if math.isfinite(prior["fallback"]) else np.nan,
            recall_gain_monthly_utility=(value-fresh_value)/annuity if math.isfinite(fresh_value) else np.nan))


def historical_start(checkpoint, first, tenures):
    """Advance the archived rule only up to the preceding settled month."""
    with checkpoint.open("rb") as f:
        saved = pickle.load(f)
    if not hasattr(saved.city, "renovation_notices"):
        saved.city.renovation_notices = {}
    saved.transactions.renovation_notice_required = False
    while saved.city.month < first-1:
        saved.step()
    assert saved.city.month == first-1
    assert len(tenures) == len(saved.city.leases)
    for uid, l in saved.city.leases.items():
        area, since, archived_unit, rent = tenures[l.tenant_id]
        if uid != archived_unit or not math.isclose(l.rent, rent, abs_tol=1e-7, rel_tol=1e-12):
            raise ValueError(f"Historical rent roll mismatch in month {first-1}: {uid}")
    return pickle.dumps(saved, protocol=pickle.HIGHEST_PROTOCOL)


def setup(start_state, first, tenures, focal=None):
    saved = pickle.loads(start_state)
    cfg = saved.config
    assert cfg.run.scenario == "free_market" and cfg.economy.inflation_rate == 0 and cfg.economy.attachment_max_bonus == .5
    sim = Diagnostic(replace(cfg, economy=replace(cfg.economy, renewal_timing="notice_and_expiry",
                                                  notice_search_rule="best_visible", neighborhood_attachment_max_bonus=0.)), city=saved.city)
    for key in ("initialization_rng", "immigration_rng", "search_rng"):
        setattr(sim, key, getattr(saved, key))
    sim.first = first
    assert sim.city.month+1 == sim.first
    sim.focal, sim.tenures = focal, tenures
    sim.first_choices, sim.attachment_rows, sim.expiry_rows = {}, [], []
    sim.suppressed = []
    book = sim.transactions.schedule_move
    def schedule(move):
        if move.tenant_id == focal and sim.city.month == sim.first:
            sim.suppressed.append(move)
        else:
            book(move)
    sim.transactions.schedule_move = schedule
    return sim


def checkpoint_task(args):
    checkpoint, first, tenures, limit = args
    start_state = historical_start(checkpoint, first, tenures)
    base = setup(start_state, first, tenures)
    base.step()
    reserved = {m.tenant_id:m for m in base.city.pending_moves if m.tenant_id in base.first_choices}
    classified = {tid:c["key"] for tid,c in base.first_choices.items() if c["price"] is not None}
    assert classified == {tid:m.destination_id for tid,m in reserved.items()}
    # Check that shadow values really reproduce the production notice decisions.
    for event in base.events:
        if event["event"] == "tenant_choice" and event["tenant_id"] in base.first_choices:
            v = base.first_choices[event["tenant_id"]]["value"]
            assert np.isclose(v, max(event["stay_value"], event["best_value"] if event["best_value"] is not None else -math.inf))
    base.step()
    completed = {e["tenant_id"] for e in base.events if e["event"] == "move_completed"}
    rng = information_rng(base.config.run.seed, "waiting diagnostic", base.first, "sample")
    selected = sorted(rng.choice(sorted(reserved), min(len(reserved), limit), replace=False)) if limit else sorted(reserved)
    rows = list(base.expiry_rows)
    for tid in selected:
        case = setup(start_state, first, tenures, tid)
        case.step()
        original = reserved[tid]
        assert case.suppressed == [original]
        assert case.first_choices[tid]["seen"] == base.first_choices[tid]["seen"]
        case.step()
        for row in case.expiry_rows:
            row["control_move_completed"] = tid in completed
            row["sample_weight"] = len(reserved)/len(selected)
            rows.append(row)
    return (base.attachment_rows, rows, dict(month=base.first, notices=len(base.first_choices), booked=len(reserved),
                natural_found=len(base.expiry_rows), paired_sample=len(selected), paired_found=len(rows)-len(base.expiry_rows)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pilot", type=Path)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--per-date", type=int, default=0, help="Maximum individual booking branches per date (zero takes all)")
    p.add_argument("--months", nargs="+", type=int)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    path = args.pilot / json.loads((args.pilot/"baseline.json").read_text())["path"]
    states = args.pilot/"restart_states"
    available = sorted(int(f.stem) for f in states.glob("*.pkl"))
    # Five-month spacing over ten years visits every annual renewal phase twice.
    months = sorted(args.months or range(241, 357, 5))
    assert min(months) > burn_in_for_run(path)
    tenures, actual = tenure_history(path, months)
    jobs = [(states/f"{max(k for k in available if k<=m)}.pkl", m, tenures[m], args.per_date) for m in months]
    output = args.output or ROOT/"save"/datetime.now(timezone.utc).strftime("tenant_search_diagnostic_%Y%m%dT%H%M%S_%fZ")
    output.mkdir(parents=True, exist_ok=False)
    print(output.resolve(), flush=True)
    attachment, waiting, dates = [], [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for a,w,d in pool.map(checkpoint_task, jobs):
            attachment.extend(a)
            waiting.extend(w)
            dates.append(d)
            print(d, flush=True)
    pd.DataFrame(attachment).to_csv(output/"attachment_choices.csv", index=False)
    pd.DataFrame(waiting).to_csv(output/"waiting_choices.csv", index=False)
    pd.DataFrame(dates).to_csv(output/"cohorts.csv", index=False)
    (output/"design.json").write_text(json.dumps(dict(archive=str(path.resolve()), months=months, per_date=args.per_date,
        notice_rule="notice_and_expiry", variants=VARIANTS, archive_moves=actual), indent=2)+"\n")


if __name__ == "__main__":
    main()
