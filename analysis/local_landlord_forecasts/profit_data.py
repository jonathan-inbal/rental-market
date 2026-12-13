"""Reconstruct each owner's information and subsequent realized cash from completed archives."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from rental_abm.config import normalize_tax_rate
from rental_abm.landlord_market import FEATURES, TENANCY_FEATURES, MarketMonth, Observation


def decisions(path, seed, policy, first, last, horizon=36, lookback=24, *, tenancy=False, outcome_cutoff=None):
    path = Path(path)
    cfg = json.loads((path / "config_resolved.json").read_text())
    normalize_tax_rate(cfg["economy"])
    opening = json.loads((path / "initial_state.json").read_text())
    units = opening["apartments"] | opening["reserve_apartments"]
    owners = opening["landlords"]
    columns = ["month", "apartment_id", "quality", "occupied", "reserved", "state", "available_from",
               "contract_rent", "maintenance_rent_surcharge", "maintenance_paid", "last_rent", "asking_rent"]
    stock = pd.read_csv(path / "apartments.csv", usecols=columns+(["tenant_id"] if tenancy else []))
    index = stock.pivot(index="month", columns="apartment_id", values="quality")
    quality = index.to_numpy()
    ids = dict(zip(index.columns, range(len(index.columns))))
    gross = stock.pivot(index="month", columns="apartment_id", values="contract_rent").fillna(0.).to_numpy()
    upkeep = stock.pivot(index="month", columns="apartment_id", values="maintenance_paid").fillna(0.).to_numpy()
    monthly = pd.read_csv(path / "monthly.csv").set_index("month")
    np.testing.assert_allclose(gross[1:].sum(axis=1), monthly.loc[1:, "gross_rental_income"])
    np.testing.assert_allclose(upkeep[1:].sum(axis=1), monthly.loc[1:, "operating_costs"])
    investments = np.zeros_like(gross)
    leases = pd.read_csv(path / "new_leases.csv")
    new_signings = set(zip(leases.month, leases.apartment_id))
    signed_wait={(int(r.month),r.apartment_id):int(r.listing_wait) for r in leases.dropna(subset=["listing_wait"]).itertuples()}
    move_ins=defaultdict(list)
    for m,aid in new_signings:
        move_ins[m].append(aid)
    tenancy_start={aid:lease["start_month"] for aid,lease in opening["leases"].items()}
    sign_lag = {(r.apartment_id, int(r.month-r.listing_wait)): int(r.listing_wait)
                for r in leases.dropna(subset=["listing_wait"]).itertuples()}
    signed = defaultdict(dict)
    for r in opening["initial_market_rents"]:
        signed[0][r["apartment_id"]] = (r["quality"], r["rent"])
    for r in leases.itertuples():
        signed[r.month][r.apartment_id] = (r.quality, r.rent)
    offers, postings = defaultdict(dict), defaultdict(dict)
    renewed = set()
    tokens = (b'"listing_priced"', b'"renewal_offered"', b'"rent_review"', b'"renovation_started"', b'"buyout_completed"')
    with (path / "events.jsonl").open("rb") as stream:
        for line in stream:
            if not any(token in line for token in tokens):
                continue
            e = json.loads(line)
            t, event = e["month"], e["event"]
            aid = e.get("apartment_id")
            if event == "listing_priced":
                postings[t][aid] = e
            elif event == "renewal_offered" and e["rent"] is not None:
                offers[t][aid] = e
            elif event == "rent_review" and aid and e.get("occupied"):
                signed[t][aid] = (quality[t, ids[aid]], e["rent"])
                renewed.add((t, aid, e.get("tenant_id")))
            elif event == "renovation_started":
                investments[t, ids[aid]] += e["cost"]
            elif event == "buyout_completed":
                investments[t, ids[e["source_id"]]] += e["payment"] + e["turnover_cost"]
    # Time labels start in the decision month (rent is paid that month if a lease starts).
    rate = cfg["economy"]["annual_discount_rate"]
    discount = (1 + rate)**(-np.arange(1, horizon + 1) / 12)
    paid = np.lib.stride_tricks.sliding_window_view(gross, horizon, axis=0) @ discount
    op = np.lib.stride_tricks.sliding_window_view(gross-upkeep, horizon, axis=0) @ discount
    capital = np.lib.stride_tricks.sliding_window_view(investments, horizon, axis=0) @ discount
    nmonths = len(index) - 1
    spell_lengths = {}
    remaining = {}
    for t in range(nmonths,0,-1):
        remaining = {aid: 1+(remaining.get(aid,0) if aid not in signed[t] else 0) for aid in postings[t]}
        if first <= t <= last:
            spell_lengths[t] = remaining

    last = min(last, (nmonths if outcome_cutoff is None else outcome_cutoff)-horizon+1)
    history, starts = {}, {aid: 0 for aid in opening["posted_rents"].get("0", {})}
    area_of = {aid: u["neighborhood_id"] for aid, u in units.items()}
    prev_groups = stock.groupby("month")
    review_period = round(12 * cfg["economy"]["maintenance_rent_review_years"])
    share = cfg["economy"].get("tax_rate", 0.)
    rows = []
    for month in range(1, last+1):
        for aid, (q, rent) in signed[month-1].items():
            history[aid] = month-1, Observation(aid, q, rent, new_lease=month==1 or (month-1,aid) in new_signings,
                                                 signed_wait=signed_wait.get((month-1,aid)))
        for aid in move_ins[month-1]:
            tenancy_start[aid]=month-1
        prior_starts = starts
        starts = {aid: prior_starts.get(aid, month) if aid not in signed[month-1] else month for aid in postings[month]}
        if month < first:
            continue
        signed_pool, vacancy_pool = defaultdict(list), defaultdict(list)
        for aid, (t, record) in history.items():
            if t >= month-lookback:
                signed_pool[area_of[aid]].append(record)
        prev = prev_groups.get_group(month-1)
        admitted = prev[prev.state.ne("reserve")]
        area_stock = Counter(admitted.apartment_id.map(area_of))
        last_rent = dict(zip(prev.apartment_id, prev.last_rent))
        roster = prev[prev.state.eq("on_market") & ~prev.occupied & ~prev.reserved & prev.available_from.le(month)]
        for r in roster.itertuples():
            aid = r.apartment_id
            age = month - prior_starts.get(aid, month) if pd.notna(r.asking_rent) else 0
            has_ask = pd.notna(r.asking_rent)
            if tenancy:
                has_ask = (opening["apartments"].get(aid,{}).get("last_listing_month")==0 if month==1
                           else aid in postings[month-1]) and has_ask
                age = max(0,month-max(1,prior_starts.get(aid,month))) if has_ask else 0
            vacancy_pool[area_of[aid]].append(Observation(
                aid, r.quality, float(r.asking_rent) if has_ask else None, age))
        contracts = defaultdict(list)
        for r in prev[prev.occupied].itertuples():
            contracts[area_of[r.apartment_id]].append(Observation(r.apartment_id, r.quality, r.contract_rent))
        market = MarketMonth(month, seed, signed_pool, vacancy_pool, area_stock, contracts=contracts,
                             core=opening.get("core_neighborhood_id") or cfg["economy"].get("core_neighborhood_id"),
                             price_index=(1+cfg["economy"]["inflation_rate"])**(month/12))
        surcharge = prev_groups.get_group(month).set_index("apartment_id").maintenance_rent_surcharge
        decisions_now = [(aid, e, False) for aid, e in postings[month].items() if starts[aid] == month and
                         (not tenancy or "opening_net_income_pv" in e or
                          cfg["pricing"].get("opening_rent_rule") != "shared_profit")]
        decisions_now.extend((aid, e, True) for aid, e in offers[month].items())
        for aid, event, incumbent in decisions_now:
            # Use only information available on the offer date, and measure
            # acceptance and realized cash from the date the new term would start.
            effective = event.get("effective_month", month) if incumbent else month
            if effective > last:
                continue
            i, u = ids[aid], units[aid]
            q, cost = quality[month, i], event["operating_cost"]
            old = event["current_rent"] if incumbent else last_rent[aid]
            ask = event["rent"] if incumbent else event["asking_rent"]
            if ask <= 0:
                continue
            ev = market.evidence(u["owner_id"], area_of[aid], owners[u["owner_id"]]["information_score"],
                                 aid, q, old)
            assessed = market.assessment(u["owner_id"], area_of[aid], owners[u["owner_id"]]["information_score"],
                                         aid, q, share, surcharge[aid])
            reg = bool(u["stabilized"] and policy != "free_market")
            x = list(ev.tenancy_features(q, reg) if tenancy else ev.features(q, reg))
            x[1] = math.log(ask/ev.base)
            rows.append(dict(seed=seed, policy=policy, month=effective, decision_month=month, unit=aid, incumbent=incumbent, rent=ask,
                             old=old, base=ev.base, cost=cost, lag=sign_lag.get((aid,month), nmonths+1),
                             ask_path=tuple(postings[month+d][aid]["asking_rent"] for d in
                                 range(min(horizon, spell_lengths[month].get(aid,0)))) if not incumbent else (),
                             observed_rounds=spell_lengths[month].get(aid,0),
                             surcharge=surcharge[aid], reassessed=assessed, review_in=review_period-month%review_period,
                             horizon_rate=rate, regulated_reset=reg and policy in ("vacancy_reset","buyout_reset"),
                             renewed=(effective,aid,event.get("tenant_id")) in renewed,
                             receipts=paid[effective,i], profit=op[effective,i], investment=capital[effective,i],
                             legal_cap=event["legal_ceiling"], new_reference=ev.new_lease_rent,price_index=ev.price_index,
                             tenure=max(0,month-tenancy_start.get(aid,month)) if incumbent else 0,
                             logged_pv=event.get("expected_profit_pv" if incumbent else "opening_net_income_pv"),
                             **dict(zip(TENANCY_FEATURES if tenancy else FEATURES,x))))
    frame = pd.DataFrame(rows)
    frame["legal_cap"] = pd.to_numeric(frame["legal_cap"],errors="raise")
    frame["logged_pv"]=pd.to_numeric(frame["logged_pv"],errors="raise")
    if not tenancy:
        return frame
    # Preserve the spell boundary at a withdrawal, reservation, or new opening. The
    # last posted round may sign immediately or be reserved for next-month settlement.
    for row in frame[~frame.incumbent].itertuples():
        if row.lag > row.observed_rounds:
            frame.at[row.Index,"lag"] = nmonths+1
    if outcome_cutoff is None:
        return frame, None
    from tenancy_data import cohort_totals
    people = stock.pivot(index="month",columns="apartment_id",values="tenant_id")
    tenant = pd.factorize(people.to_numpy().ravel())[0].reshape(people.shape)
    active = stock.pivot(index="month",columns="apartment_id",values="state").eq("on_market").to_numpy()
    return frame, cohort_totals(frame, ids, gross, tenant, active, outcome_cutoff)
