"""Backward-looking landlord evidence available before each decision month."""
import json
from collections import defaultdict
from math import comb
from statistics import mean

import pandas as pd

from .report_window import burn_in_for_run
from .information import information_rng, sample_size


def sparse_sample_probabilities(total, comparable, observed):
    """Chance of observing zero or at most two comparables without replacement."""
    ways = comb(total, observed)
    probabilities = [
        comb(comparable, k) * comb(total-comparable, observed-k) / ways
        if k <= comparable and 0 <= observed-k <= total-comparable else 0.
        for k in range(3)]
    return probabilities[0], sum(probabilities)


def forecast_diagnostics(path, first, last, quality=5.):
    """Use distinct market-priced move-ins, excluding renewals and the current month.

    Compare the production estimate at listing with a same-quality signed-rent
    mean on the same successful transactions. The neighborhood-month
    diagnostic includes every neighborhood even when there were no signings.
    """
    config = json.loads((path/"config_resolved.json").read_text())
    prices = config["pricing"]
    months = prices["lookback_months"]
    if first <= months:
        raise ValueError("The evidence window requires a full prior lookback of simulated new leases")
    band = prices["comparable_quality_band"]
    state = json.loads((path/"initial_state.json").read_text())
    neighborhoods = sorted(state["neighborhoods"])
    owners = {a["id"]: a["owner_id"] for pool in ("apartments", "reserve_apartments")
              for a in state.get(pool, {}).values()}
    scores = {key: owner["information_score"] for key, owner in state["landlords"].items()}
    unique_scores = pd.Series([1. if s is None else s for s in scores.values()]).value_counts(normalize=True)
    leases = pd.read_csv(path/"new_leases.csv")
    eligible = leases.loc[leases.market_priced.eq(True)].sort_values("month", kind="stable")
    postings = {}
    wanted = set(zip(eligible.month, eligible.apartment_id))
    with (path/"events.jsonl").open("rb") as events:
        for line in events:
            if b'"listing_priced"' in line:
                event = json.loads(line)
                key = (event["month"], event["apartment_id"])
                if first <= key[0] <= last and key in wanted:
                    public_ask = event.get("comparable_listed_rent",event["market_estimate"])
                    if event.get("priced_rivals",1) == 0:
                        public_ask = None
                    postings[key] = (public_ask,event["market_estimate"])
    area_rows, signing_rows = [], []
    for month in range(first, last+1):
        prior = eligible.loc[eligible.month.between(month-months, month-1)]
        latest = prior.drop_duplicates("apartment_id", keep="last").sort_values("apartment_id")
        by_area = {area: list(group.itertuples()) for area, group in latest.groupby("neighborhood_id")}
        samples = {}
        for area in neighborhoods:
            pool = by_area.get(area, [])
            matches = sum(abs(record.quality-quality) <= band for record in pool)
            zero = few = 0.
            for fraction, weight in unique_scores.items():
                p0, p2 = sparse_sample_probabilities(len(pool), matches, sample_size(len(pool), fraction))
                zero += weight * p0
                few += weight * p2
            area_rows.append(dict(month=month, neighborhood=area, target_quality=quality,
                                  local_distinct_move_ins=len(pool), comparable_move_ins=matches,
                                  probability_zero_visible=zero, probability_at_most_two_visible=few))
        for lease in eligible.loc[eligible.month.eq(month)].itertuples():
            owner = owners[lease.apartment_id]
            key = (owner, lease.neighborhood_id)
            if key not in samples:
                pool = by_area.get(lease.neighborhood_id, [])
                fraction = scores[owner]
                n = sample_size(len(pool), 1. if fraction is None else fraction)
                rng = information_rng(config["run"]["seed"], "rent-observations", month, *key)
                samples[key] = pool if n == len(pool) else [pool[i] for i in rng.choice(len(pool), n, replace=False)]
            comparable = [rec.rent for rec in samples[key] if abs(rec.quality-lease.quality) <= band]
            signing_rows.append(dict(month=month, apartment_id=lease.apartment_id, signed_rent=lease.rent,
                                     comparable_count=len(comparable),
                                     signed_estimate=mean(comparable) if comparable else None,
                                     posted_estimate=postings.get((month, lease.apartment_id),(None,None))[0],
                                     production_reference=postings.get((month, lease.apartment_id),(None,None))[1]))
    return pd.DataFrame(area_rows), pd.DataFrame(signing_rows, columns=[
        "month", "apartment_id", "signed_rent", "comparable_count", "signed_estimate", "posted_estimate", "production_reference"])


def save_profit_scores(path, offers, horizon, annual_rate, last_month):
    """Compare prospective unit forecasts with complete discounted operating ledgers."""
    import numpy as np

    offers = pd.DataFrame(((*row,horizon) if len(row)==4 else row for row in offers),
                          columns=["decision","month","apartment_id","forecast","window"])
    offers = offers.loc[offers.month.gt(burn_in_for_run(path))].copy()
    offers["length"] = np.ceil(offers.window.astype(float)).astype(int)
    offers["end"] = offers.month+offers.length-1
    matured = offers[offers.end.le(last_month)].copy()
    if len(matured):
        ids = pd.Index(matured.apartment_id.unique())
        # Only the previous H months and units with a scoreable forecast are required.
        capacity = int(matured.length.max())
        ring = np.zeros((capacity,len(ids)))
        weights = (1.+annual_rate)**(-np.arange(1,capacity+1)/12)
        due = matured.groupby("end").groups
        def close_month(month):
            if month not in due:
                return
            for length,group in matured.loc[due[month]].groupby("length"):
                cols = ids.get_indexer(group.apartment_id)
                slots = np.arange(month-length+1,month+1)%capacity
                net = ring[np.ix_(slots,cols)]
                pv = weights[:length]@net
                matured.loc[group.index,"actual"] = pv-(length-group.window)*weights[length-1]*net[-1]
        current = None
        for chunk in pd.read_csv(path/"apartments.csv",usecols=["month","apartment_id","contract_rent","maintenance_paid"],
                                 chunksize=100000):
            for m,g in chunk.groupby("month",sort=False):
                if m != current:
                    close_month(current)
                    ring[m%capacity]=0.
                    current=m
                positions = ids.get_indexer(g.apartment_id)
                keep = positions>=0
                net = g.contract_rent.fillna(0.)-g.maintenance_paid.fillna(0.)
                ring[m%capacity,positions[keep]]=net.to_numpy()[keep]
        close_month(current)
    rows = []
    for kind in ("opening","renewal"):
        subset=matured[matured.decision.eq(kind)]
        errors = subset.forecast-subset.actual if len(subset) else pd.Series(dtype=float)
        windows = offers.loc[offers.decision.eq(kind),"window"]
        rows.append(dict(decision=kind,horizon_months=windows.iloc[0] if windows.nunique()==1 else None,
                         mean_horizon_months=windows.mean(),offers=len(windows),
                         complete_windows=len(errors),mean_realized_pv=subset.actual.mean() if len(subset) else None,
                         mean_error=errors.mean(),mean_absolute_error=errors.abs().mean(),
                         root_mean_squared_error=np.sqrt(errors.pow(2).mean())))
    pd.DataFrame(rows).to_csv(path/"landlord_profit_forecast_errors.csv",index=False)

def logged_profit_offers(path):
    """Read only decision events with a genuine prospective operating forecast."""
    with (path/"events.jsonl").open("rb") as events:
        for line in events:
            if b'"opening_net_income_pv"' in line or b'"expected_profit_pv"' in line:
                e = json.loads(line)
                if e.get("effective_month", e["month"]) > 0:
                    yield profit_offer(e)


def profit_offer(event):
    opening = event["event"] == "listing_priced"
    row = ("opening" if opening else "renewal",event.get("effective_month", event["month"]),event["apartment_id"],
           event["opening_net_income_pv"] if opening else event["expected_profit_pv"])
    return (*row,event["valuation_months"]) if event.get("valuation_months") else row
