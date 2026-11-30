"""Rolling, local-only landlord forecasts scored on archived validation cities."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from functools import partial
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "src"))
from rental_abm.decisions.pricing import NeighborhoodPricing
from rental_abm.forecast_diagnostics import sparse_sample_probabilities
from rental_abm.information import information_rng, sample_size

LOOKBACKS = (6, 12, 24)
HORIZON = 12
# Opening asks within a factor 1.25 in either direction; six local exposure
# months regularize age/price/quality cells with little or no experience.
ASK_FACTOR = 1.25
PRIOR_MONTHS = 6
AGE_BOUNDARIES = (1, 3, 6)
AGES = np.searchsorted(AGE_BOUNDARIES, np.arange(1, HORIZON + 1))


def read_panel(path, first, last):
    config = json.loads((path / "config_resolved.json").read_text())
    if last + HORIZON - 1 > config["run"]["months"]:
        raise ValueError("All evaluated listings require twelve months of follow-up")
    state = json.loads((path / "initial_state.json").read_text())
    units = {u["id"]: u for pool in ("apartments", "reserve_apartments")
             for u in state[pool].values()}
    scores = {key: float(owner["information_score"]) for key, owner in state["landlords"].items()}
    leases = pd.read_csv(path / "new_leases.csv")
    leases = leases.loc[leases.market_priced.eq(True)].copy()
    ads = []
    with (path / "events.jsonl").open("rb") as stream:
        for line in stream:
            if b'"listing_priced"' not in line:
                continue
            e = json.loads(line)
            if e["month"] > 0 and e["legal_ceiling"] is None:
                ads.append((e["apartment_id"], e["month"], e["asking_rent"], e["market_estimate"]))
    ads = pd.DataFrame(ads, columns=["apartment_id", "month", "ask", "posted_estimate"])
    keys = ["apartment_id", "month"]
    stock = pd.read_csv(path / "apartments.csv", usecols=keys + ["quality", "contract_rent", "occupied"])
    signed = leases[keys + ["rent"]]
    ads = ads.merge(stock[keys + ["quality"]], on=keys, validate="one_to_one").merge(
        signed, on=keys, how="left", validate="one_to_one").sort_values(keys)
    ads["neighborhood"] = ads.apartment_id.map(lambda key: units[key]["neighborhood_id"])
    ads["owner"] = ads.apartment_id.map(lambda key: units[key]["owner_id"])
    ads["signed"] = ads.rent.notna()
    by_unit = ads.groupby("apartment_id")
    start = by_unit.month.diff().ne(1) | by_unit.signed.shift(fill_value=False)
    ads["spell"] = start.cumsum()
    by_spell = ads.groupby("spell")
    ads["age"] = by_spell.cumcount() + 1
    ads["band"] = np.searchsorted(AGE_BOUNDARIES, ads.age)
    ads["opening_ask"] = by_spell.ask.transform("first")
    ads["end_unsigned"] = ~ads.signed & by_spell.month.transform("max").eq(ads.month)
    starts = ads.loc[start & ads.month.between(first, last)].copy()
    outcomes = ads.loc[ads.signed].set_index("spell")
    starts["first_signed_rent"] = starts.spell.map(outcomes.rent)
    starts["signing_offset"] = starts.spell.map(outcomes.month) - starts.month
    starts.loc[starts.signing_offset.ge(HORIZON), ["first_signed_rent", "signing_offset"]] = np.nan
    paid = stock.loc[stock.occupied, keys + ["contract_rent"]]
    monthly = pd.read_csv(path / "monthly.csv").set_index("month")
    receipts = paid.groupby("month").contract_rent.sum().reindex(monthly.index, fill_value=0.)
    np.testing.assert_allclose(receipts, monthly.gross_rental_income)
    panel = paid.pivot(index="apartment_id", columns="month", values="contract_rent").reindex(
        index=list(units), columns=range(1, config["run"]["months"]+1)).fillna(0.)
    starts["cash_12"] = [panel.loc[r.apartment_id, r.month:r.month+HORIZON-1].sum()
                         for r in starts.itertuples()]
    return config, scores, sorted(state["neighborhoods"]), leases, ads, starts


def visible_indices(units, score, seed, label, month, owner, area):
    count = sample_size(len(units), score)
    if count == len(units):
        return np.arange(count)
    rng = information_rng(seed, label, month, owner, area)
    return np.sort(rng.choice(len(units), count, replace=False))


def smoothed_rate(n, successes, broad_n, broad_successes, default):
    """Six months of same-neighborhood, same-listing-age evidence as prior."""
    prior = np.divide(broad_successes, broad_n, out=np.full(4, default, dtype=float), where=broad_n > 0)
    return (successes + PRIOR_MONTHS * prior) / (n + PRIOR_MONTHS)


def duration_curve(history, quality, ask, band, month):
    """Competing lease and delisting hazards, conditional on still advertising."""
    if history.empty:
        return None
    ages = history.band.to_numpy()
    let = history.signed.to_numpy()
    # Inferring disappearance requires observing the following month.
    observable_exit = ~let & (history.month.to_numpy() + 1 < month)
    gone = history.end_unsigned.to_numpy() & observable_exit
    match = ((np.abs(history.quality.to_numpy() - quality) <= band)
             & (history.opening_ask.to_numpy() >= ask / ASK_FACTOR)
             & (history.opening_ask.to_numpy() <= ask * ASK_FACTOR))
    def counts(mask):
        return np.bincount(ages[mask], minlength=4)
    all_exposures = np.bincount(ages, minlength=4)
    lease = smoothed_rate(counts(match), counts(match & let), all_exposures, counts(let), let.mean())
    # The fallback when there are zero observable non-signing transitions is
    # continued marketing; the citywide market never enters this estimate.
    exit_rate = smoothed_rate(counts(match & observable_exit), counts(match & gone),
                              counts(observable_exit), counts(gone), gone.sum()/max(1, observable_exit.sum()))
    survive = 1.
    cdf = np.empty(HORIZON)
    cumulative = 0.
    for j, age in enumerate(AGES):
        cumulative += survive * lease[age]
        survive *= (1 - lease[age]) * (1 - exit_rate[age])
        cdf[j] = cumulative
    return cdf


def backtest_run(entry, *, root, first, last):
    path = root / entry["path"]
    cfg, scores, areas, leases, ads, starts = read_panel(path, first, last)
    seed, policy = entry["seed"], entry["policy"]
    pricing = NeighborhoodPricing(SimpleNamespace(**cfg["pricing"]), seed)
    band = pricing.config.comparable_quality_band
    area_listings = {a: ads.loc[ads.neighborhood.eq(a)] for a in areas}
    area_leases = {a: leases.loc[leases.neighborhood_id.eq(a)].sort_values("month",kind="stable") for a in areas}
    groups = {k: g for k, g in starts.groupby(["neighborhood", "month"])}
    score_weights = pd.Series(scores).value_counts(normalize=True)
    coverage, forecasts = [], []
    for area in areas:
        offers = area_listings[area]
        rent_history = area_leases[area]
        for month in range(first, last+1):
            subjects = groups.get((area, month))
            for window in LOOKBACKS:
                prior = rent_history.loc[rent_history.month.between(month-window, month-1)]
                prior = prior.drop_duplicates("apartment_id", keep="last").sort_values("apartment_id")
                records = list(prior.itertuples())
                comparable = sum(abs(r.quality - 5.) <= band for r in records)
                none = sum(weight * sparse_sample_probabilities(len(records), comparable,
                                      sample_size(len(records), value))[0] for value, weight in score_weights.items())
                coverage.append((seed, policy, area, month, window, none))
                if subjects is None:
                    continue
                past = offers.loc[offers.month.between(month-window, month-1)]
                neighbors = np.sort(past.apartment_id.unique())
                for owner, owner_starts in subjects.groupby("owner"):
                    score = scores[owner]
                    signed_idx = visible_indices(records, score, seed, "rent-observations", month, owner, area)
                    sample = [records[k] for k in signed_idx]
                    ids = visible_indices(neighbors, score, seed, "exposure-observations", month, owner, area)
                    seen = past.loc[past.apartment_id.isin(neighbors[ids])]
                    for r in owner_starts.itertuples():
                        count = sum(abs(s.quality - r.quality) <= band for s in sample)
                        rent = pricing.comparable_rent(sample, r.quality) if sample else r.ask
                        curve = duration_curve(seen, r.quality, r.ask, band, month)
                        forecasts.append(dict(seed=seed, policy=policy, month=month, apartment_id=r.apartment_id,
                            lookback=window, comparable_count=count, visible_signings=len(sample),
                            visible_exposures=len(seen), opening_ask=r.ask, signed_forecast=rent,
                            posted_forecast=r.posted_estimate, first_signed_rent=r.first_signed_rent,
                            signing_offset=r.signing_offset, cash_12=r.cash_12, immediate_cash=HORIZON*rent,
                            forecast_paid_months=curve.sum() if curve is not None else np.nan,
                            vacancy_cash=rent*curve.sum() if curve is not None else np.nan,
                            lease_p1=curve[0] if curve is not None else np.nan,
                            lease_p6=curve[5] if curve is not None else np.nan,
                            lease_p12=curve[-1] if curve is not None else np.nan))
    print(f"{policy} seed {seed}: {len(starts)} listing starts", flush=True)
    return pd.DataFrame(coverage, columns=["seed","policy","neighborhood","month","lookback","no_comparable"]), pd.DataFrame(forecasts)


def score_rows(g):
    achieved = g.first_signed_rent.notna()
    metrics = dict(openings=len(g), leased=achieved.sum(),
        mean_signed_actual=g.first_signed_rent.mean(), signed_mae=(g.signed_forecast-g.first_signed_rent).abs().mean(),
        posted_mae=(g.posted_forecast-g.first_signed_rent).abs().mean(), fallback_ask=g.visible_signings.eq(0).mean(),
        actual_cash=g.cash_12.mean(), immediate_cash=g.immediate_cash.mean(), vacancy_cash=g.vacancy_cash.mean(),
        immediate_mae=(g.immediate_cash-g.cash_12).abs().mean(), vacancy_mae=(g.vacancy_cash-g.cash_12).abs().mean(),
        posted_immediate_mae=(HORIZON*g.posted_forecast-g.cash_12).abs().mean())
    for horizon in (1, 6, 12):
        outcome = g.signing_offset.lt(horizon)
        pred = g[f"lease_p{horizon}"]
        metrics[f"actual_p{horizon}"] = outcome.mean()
        metrics[f"pred_p{horizon}"] = pred.mean()
        metrics[f"brier_{horizon}"] = ((pred-outcome)**2).mean()
    return metrics


def compare_windows(common):
    """Vary the rent and vacancy horizons independently on identical openings."""
    keys = ["seed", "policy", "month", "apartment_id"]
    frames = {w: g.set_index(keys).sort_index() for w, g in common.groupby("lookback")}
    short = frames[LOOKBACKS[0]]
    assert all(short.index.equals(g.index) for g in frames.values())
    all_comparable = np.logical_and.reduce([g.comparable_count.gt(0) for g in frames.values()])
    rents = {f"signed_{w}": g.signed_forecast for w, g in frames.items()}
    rents["posted_6"] = short.posted_forecast
    # Most recent window with a direct match, then most recent local evidence
    # with a quality adjustment, then the owner's own opening ask.
    recent = np.select([g.visible_signings.gt(0) for g in frames.values()],
                       [g.signed_forecast for g in frames.values()], short.opening_ask)
    rents["extend_if_no_match"] = pd.Series(np.select(
        [g.comparable_count.gt(0) for g in frames.values()],
        [g.signed_forecast for g in frames.values()], recent), index=short.index)
    result = []
    for rule, rent in rents.items():
        difference = (rent - short.first_signed_rent).abs()
        for window, vacancy in frames.items():
            cash = rent * vacancy.forecast_paid_months
            result.append(dict(rent_rule=rule, vacancy_lookback=window, openings=len(cash),
                               rent_mae=difference.mean(), common_direct_signings=difference[all_comparable].count(),
                               rent_mae_with_direct_comps=difference[all_comparable].mean(),
                               forecast_cash=cash.mean(), cash_mae=(cash-short.cash_12).abs().mean()))
    return pd.DataFrame(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path, help="Completed joint calibration experiment")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    manifest = json.loads((args.experiment / "experiment.json").read_text())
    first, end = manifest["window"]
    last = end - HORIZON + 1
    if manifest["status"] != "completed" or first <= max(LOOKBACKS) or last < first:
        parser.error("Need a completed experiment with two years of prior data and twelve months of follow-up")
    folder = PROJECT / "save" / ("local_forecasts_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    folder.mkdir()
    print(folder, flush=True)
    entries = [r for r in manifest["runs"] if r["stage"]=="validation"]
    info = dict(source=str(args.experiment.resolve()), opening_months=[first,last], lookbacks=LOOKBACKS,
                horizon=HORIZON, ask_factor=ASK_FACTOR, prior_months=PRIOR_MONTHS, status="running")
    (folder / "experiment.json").write_text(json.dumps(info, indent=2))
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(partial(backtest_run,root=args.experiment,first=first,last=last), entries))
    coverage = pd.concat([r[0] for r in results], ignore_index=True)
    rows = pd.concat([r[1] for r in results], ignore_index=True)
    rows.to_csv(folder / "listing_forecasts.csv.gz", index=False)
    coverage.groupby(["policy","lookback"]).no_comparable.mean().to_csv(folder / "comparable_availability.csv")
    keys = ["seed","policy","month","apartment_id"]
    assert not rows.duplicated(keys+["lookback"]).any()
    # Use identical listing decisions in every score, even if a short-lookback
    # landlord saw zero exposed units and abstained on vacancy duration.
    keep = rows.groupby(keys).vacancy_cash.transform("count").eq(len(LOOKBACKS))
    common = rows[keep]
    compare_windows(common).to_csv(folder / "rent_and_vacancy_windows.csv", index=False)
    summaries = []
    for grouping in (["lookback"], ["lookback","policy"], ["lookback","seed"], ["lookback","policy","seed"]):
        for key, group in common.groupby(grouping):
            summaries.append({**dict(zip(grouping, key if isinstance(key,tuple) else [key])), **score_rows(group)})
    pd.DataFrame(summaries).to_csv(folder / "scores.csv", index=False)
    info.update(status="completed", openings=int(len(rows)/len(LOOKBACKS)), scored=int(len(common)/len(LOOKBACKS)))
    (folder / "experiment.json").write_text(json.dumps(info, indent=2))
    print(info, flush=True)


if __name__ == "__main__":
    main()
