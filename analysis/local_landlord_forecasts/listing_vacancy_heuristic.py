"""Backtest a listings-only quote against next-month freely priced move-ins."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from rental_abm.report_window import burn_in_for_run
from rental_abm.information import information_rng, sample_size


def rival_evidence(book, unit, subject_quality, fraction, seed, month, owner):
    if book is None or not np.isfinite(subject_quality):
        return np.nan, np.nan
    ids, quality, prices = book
    rivals = np.flatnonzero(ids != unit)
    n = sample_size(len(rivals), fraction)
    if not n:
        return np.nan, np.nan
    rng = information_rng(seed, "listing-heuristic", month, owner, unit)
    sample = rng.choice(rivals, n, replace=False)
    matches = sample[np.abs(quality[sample] - subject_quality) <= 1.]
    return np.median(prices[matches if len(matches) else sample]), n / fraction


def observations(folder, first, last, score_exposure=False):
    config = json.loads((folder / "config_resolved.json").read_text())
    first = max(first, burn_in_for_run(folder) + 1)
    seed = config["run"]["seed"]
    state = json.loads((folder / "initial_state.json").read_text())
    owners = {a["id"]: a["owner_id"] for pool in ("apartments", "reserve_apartments")
              for a in state[pool].values()}
    scores = {key: owner["information_score"] for key, owner in state["landlords"].items()}
    leases = pd.read_csv(folder / "new_leases.csv")
    leases = leases[leases.market_priced & leases.month.between(first, last)]
    columns = ["month", "apartment_id", "neighborhood_id", "quality", "occupied", "state",
               "reserved", "available_from", "asking_rent"]
    # One completed snapshot per forecast. Never include the subject's own asking rent.
    units = pd.read_csv(folder / "apartments.csv", usecols=columns)
    units = units[units.month.between(first - 1, last - 1)]
    unit_quality = units.set_index(["month", "apartment_id"]).quality
    reserved = set(zip(units.month[units.reserved], units.apartment_id[units.reserved]))
    listed = units[units.state.eq("on_market") & ~units.occupied & ~units.reserved
                   & units.available_from.le(units.month) & units.asking_rent.gt(0)]
    books = {(m, n): (g.apartment_id.to_numpy(), g.quality.to_numpy(), g.asking_rent.to_numpy())
             for (m, n), g in listed.groupby(["month", "neighborhood_id"])}
    rows = []
    for lease in leases.itertuples(index=False):
        month, unit = lease.month - 1, lease.apartment_id
        if (month, unit) in reserved:
            continue  # A price was already agreed in the snapshot.
        owner = owners[unit]
        fraction = scores[owner] if scores[owner] is not None else 1.
        book = books.get((month, lease.neighborhood_id))
        median, rivals = rival_evidence(book, unit, unit_quality.get((month, unit), np.nan),
                                        fraction, seed, month, owner)
        rows.append((lease.month, lease.rent, median, rivals))
    exposures = []
    if score_exposure:
        # End-of-month listings still available after search. A later signing
        # can follow a markdown, and a unit leaving the market counts as unlet.
        starts = set(zip(leases.month, leases.apartment_id))
        for row in listed.itertuples():
            unit, month = row.apartment_id, row.month
            owner = owners[unit]
            fraction = scores[owner] if scores[owner] is not None else 1.
            median, rivals = rival_evidence(books[month, row.neighborhood_id], unit, row.quality,
                                            fraction, seed, month, owner)
            if np.isfinite(median):
                exposures.append((month + 1, row.asking_rent / median, rivals, (month + 1, unit) in starts))
    return (pd.DataFrame(rows, columns=["month", "rent", "median", "vacancies"]),
            pd.DataFrame(exposures, columns=["month", "relative_price", "vacancies", "leased"]))


def fit(train):
    # Fit log rent relative to the median ask. Coefficients are per competing unit.
    v = train.vacancies.to_numpy()
    y = np.log(train.rent / train["median"]).to_numpy()
    center = np.median(v)
    x = v - center
    with_intercept = np.var(x)
    slope = min(0., np.mean((x - x.mean()) * (y - y.mean())) / with_intercept) if with_intercept else 0.
    anchored = min(0., np.dot(x, y) / np.dot(x, x)) if np.dot(x, x) else 0.
    return center, {"median ask": (0., 0.), "constant adjustment": (y.mean(), 0.),
                    "vacancy only": (0., anchored),
                    "constant and vacancy": (y.mean() - slope * x.mean(), slope)}


def report_windows(rows, exposed, inventory, cutoffs, split_month):
    """Score fixed coefficients and a same-window refit on an independent seed."""
    scored = rows.dropna(subset=["median"])
    train, test = scored[scored.train], scored[~scored.train]
    fixed = fit(train[train.month <= split_month])
    for cutoff in sorted(set(cutoffs)):
        valid = test[test.month > cutoff]
        window_train = train[train.month > cutoff]
        if valid.empty or window_train.empty:
            raise ValueError(f"No scored transactions after month {cutoff} for one or both seeds")
        print(f"After month {cutoff}: {len(valid)} test leases; {len(window_train)} for window refit")
        for name, (center, rules) in [("original fit", fixed), ("window refit", fit(window_train))]:
            for rule, (a, b) in rules.items():
                pred = valid["median"] * np.exp(a + b * (valid.vacancies - center))
                print(f"{name} | {rule}: MAE={(pred - valid.rent).abs().mean():.2f}, "
                      f"center={center:.2f}, intercept={a:.6f}, slope={b:.6f}")
        # Fixed bands keep the low/high comparison consistent across windows.
        offers = exposed[exposed.month > cutoff].copy()
        offers["competition"] = np.where(offers.vacancies < fixed[0], "low", "high")
        offers["price"] = pd.cut(offers.relative_price, [0, .9, 1.1, np.inf], right=False,
                                 labels=["below", "near", "above"])
        print(offers.groupby(["competition", "price"], observed=True).leased.agg(["size", "mean"]))
        occupied = inventory[inventory.month > cutoff]
        print("Mean monthly occupied share of on-market stock", occupied.occupancy.mean())
        print(occupied.groupby("policy").occupancy.mean())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("--train-seed", required=True, type=int)
    parser.add_argument("--test-seed", required=True, type=int)
    parser.add_argument("--split-month", default=240, type=int)
    parser.add_argument("--after-months", type=int, nargs="+",
                        help="Compare outcomes strictly after each cutoff through the end of each run.")
    args = parser.parse_args()
    if args.train_seed == args.test_seed:
        parser.error("Supply distinct training and test seeds.")
    summary = pd.read_csv(args.sweep / "summary.csv")
    policies = ["buyout_reset", "free_market"]
    parts, exposures, inventory = [], [], []
    for run in summary[summary.scenario.isin(policies) & summary.seed.isin([args.train_seed, args.test_seed])].itertuples():
        train = run.seed == args.train_seed
        first, last = (1, args.split_month) if train else (args.split_month + 1, run.months)
        if args.after_months:
            # Keep the entire post-burn-in period for the original training fit.
            first, last = 1, run.months
            if not train:
                monthly = pd.read_csv(args.sweep / run.run_directory / "monthly.csv",
                                      usecols=["month", "occupied_count", "active_apartment_count"])
                monthly = monthly[monthly.month > burn_in_for_run(args.sweep / run.run_directory)]
                inventory.append(monthly.assign(policy=run.scenario,
                    occupancy=monthly.occupied_count / monthly.active_apartment_count))
        rows, exposure = observations(args.sweep / run.run_directory, first, last,
                                      score_exposure=not train and run.scenario == "free_market")
        if len(exposure):
            exposures.append(exposure)
        parts.append(rows.assign(policy=run.scenario, immigration=run.immigration_rate, train=train))
    rows = pd.concat(parts)
    if args.after_months:
        report_windows(rows, pd.concat(exposures), pd.concat(inventory), args.after_months, args.split_month)
        return
    for label, group in rows.groupby("train"):
        print("Train" if label else "Test", "eligible", len(group), "with visible quotes", group["median"].count())
    scored = rows.dropna()
    training, test = scored[scored.train], scored[~scored.train].copy()
    center, rules = fit(training)
    print(f"Reference competing listings: {center:.4f}")
    for rule, (a, b) in rules.items():
        pred = test["median"] * np.exp(a + b * (test.vacancies - center))
        error = pred - test.rent
        print(f"{rule}: intercept={a:.6f} slope={b:.6f} MAE={error.abs().mean():.2f} bias={error.mean():.2f}")
        test[rule] = error.abs()
    print(test.groupby(["policy", "immigration"])[list(rules)].mean().round(2).to_string())
    print("Test policy means")
    print(test.groupby("policy")[list(rules)].mean().round(2).to_string())

    exposed = pd.concat(exposures)
    exposed["rival_count"] = np.where(exposed.vacancies < center, "low", "high")
    exposed["ask_vs_median"] = pd.cut(exposed.relative_price, [0, .9, 1.1, np.inf],
                                      labels=["below", "near", "above"], right=False)
    print("Held-out free-market continuing offers, next-month lease starts")
    print(exposed.groupby(["rival_count", "ask_vs_median"], observed=True).leased.agg(["size", "mean"]))


if __name__ == "__main__":
    main()
