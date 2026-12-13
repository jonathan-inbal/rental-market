"""Compare replicated policy outcomes at identical potential immigration rates."""
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .calibration import listed_vacancy_rate
from .joint_calibration import window_rows
from .plotting import COLORS, save_figure
from .report_window import burn_in_for_run


METRICS = (
    "final_mean_occupied_rent", "final_occupancy", "final_mean_quality",
    "final_residents", "final_rental_stock", "final_withdrawn", "reserve_activations",
    "immigrant_entries", "exits", "new_leases", "renovations", "buyouts",
    "consumer_surplus", "producer_surplus", "social_surplus",
)

POLICY_LABELS = {
    "free_market": "Free market",
    "stabilized": "50% stabilized, no buyouts, perpetual cap",
    "buyout_reset": "100% stabilized, buyouts, vacancy resets",
    "stabilized_full": "100% stabilized, no buyouts, perpetual cap",
    "buyout_reset_half": "50% stabilized, buyouts, vacancy resets",
}

SEED_METRICS = {"final_mean_occupied_rent": "Final mean rent",
                "final_occupancy_pct": "Final occupancy",
                "final_mean_quality": "Final mean quality",
                "social_surplus": "Social surplus"}


def housing_window(path, first, last, columns):
    """Read settled housing outcomes and the share of rentable units available for lease."""
    monthly = pd.read_csv(path / "monthly.csv", usecols=["month", "occupied_count", *columns],
                          float_precision="round_trip")
    market = window_rows(monthly, first, last).set_index("month")
    calibration = path / "nyc_calibration.csv"
    if calibration.is_file():
        saved = pd.read_csv(calibration, usecols=["month", "available_rental_vacancy"], float_precision="round_trip")
        vacancy = window_rows(saved, first, last).set_index("month").available_rental_vacancy
    else:
        vacancy = listed_vacancy_rate(path, market.occupied_count)
    return market.assign(available_rental_vacancy=vacancy).reset_index()


def save_window_tables(summary, seeds, rates, folder, first, last):
    """Sum monthly welfare and equally weight months and seeds for market averages."""
    keys = ["immigration_rate", "scenario", "seed"]
    grid = pd.MultiIndex.from_product([rates, list(dict.fromkeys(summary.scenario)), seeds], names=keys)
    runs = summary.set_index(keys)
    if not runs.index.is_unique or set(runs.index) != set(grid):
        raise ValueError("The window report requires one run per rate, policy, and seed")
    if "report_burn_in_months" in runs:
        if runs.report_burn_in_months.nunique() != 1:
            raise ValueError("Seed outcomes must cover the same reporting period")
        first = max(first, int(runs.report_burn_in_months.iloc[0]) + 1)
    else:
        first = max(first, max(burn_in_for_run(folder / p) for p in runs.run_directory) + 1)
    if first < 1 or last < first or runs.months.lt(last).any():
        raise ValueError(f"Invalid report window {first} through {last}")
    welfare = {"consumer_surplus": "consumer_surplus_usd", "producer_surplus": "producer_surplus_usd",
               "social_surplus": "total_social_welfare_usd"}
    housing = {"avg_rent_overall": "average_monthly_rent_usd", "available_rental_vacancy": "average_listed_available_vacancy_rate_pct",
               "average_quality": "average_apartment_condition"}
    records = []
    for run in runs.loc[grid].itertuples():
        path = folder / run.run_directory
        accounts = pd.read_csv(path / "monthly_surplus.csv", usecols=["month", *welfare], float_precision="round_trip")
        accounts = window_rows(accounts, first, last)
        if (not np.isfinite(accounts[list(welfare)]).all().all()
                or not np.allclose(accounts.social_surplus, accounts.consumer_surplus + accounts.producer_surplus,
                                   rtol=1e-12, atol=1e-7)):
            raise ValueError(f"Monthly welfare accounts do not reconcile in {path}")
        market = housing_window(path, first, last, ["avg_rent_overall", "average_quality"])
        totals = accounts[list(welfare)].sum().rename(welfare)
        means = market[list(housing)].mean(skipna=False).rename(housing)
        means["average_listed_available_vacancy_rate_pct"] *= 100
        records.append({**totals.to_dict(), **means.to_dict()})

    results = pd.DataFrame(records, index=grid)
    for name, metrics in [("welfare", welfare), ("housing", housing)]:
        data = results[list(metrics.values())]
        by_seed = [data.xs(seed, level="seed") for seed in seeds]
        means = sum(by_seed) / len(seeds)
        parts = [means.add_suffix("_mean_across_seeds")]
        parts.extend(part.add_suffix(f"_seed_{seed}") for seed, part in zip(seeds, by_seed))
        table = pd.concat(parts, axis=1).reset_index()
        table["immigration_rate"] = (table.immigration_rate * 100).round(12)
        table["scenario"] = table.scenario.map(POLICY_LABELS)
        table.rename(columns={"immigration_rate": "annual_immigration_rate_pct", "scenario": "policy"},
                     inplace=True)
        table.to_csv(folder / f"{name}_months_{first}_{last}.csv", index=False)
    return folder / f"welfare_months_{first}_{last}.csv"


def plot_average_rent(housing_csv):
    """Plot mean occupied contract rent against immigration from the saved housing table."""
    path = Path(housing_csv)
    rate = "annual_immigration_rate_pct"
    rent = "average_monthly_rent_usd_mean_across_seeds"
    rows = pd.read_csv(path, usecols=[rate, "policy", rent], float_precision="round_trip")
    data = rows.pivot(index=rate, columns="policy", values=rent).sort_index()
    fig, ax = plt.subplots(figsize=(9, 6))
    fig.subplots_adjust(left=.12, right=.97, top=.70, bottom=.13)
    fig.text(.12, .93, "Average monthly rent by immigration rate", fontsize=20, weight="bold", color="#243449")
    window = re.fullmatch(r"housing_months_(\d+)_(\d+)", path.stem)
    period = f"Months {window[1]}–{window[2]}  ·  " if window else ""
    fig.text(.12, .87, period + "Occupied leases  ·  Equal weight per month and seed", color="#465668")
    for (scenario, policy), marker in zip(POLICY_LABELS.items(), ["o", "s", "^", "D", "P"]):
        if policy not in data:
            continue
        ax.plot(data.index, data[policy], label=policy, color=COLORS[scenario], marker=marker, lw=2)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.02), ncol=2, frameon=False, fontsize=9)
    ax.set_xticks(data.index, [f"{value:g}%" for value in data.index])
    ax.set_xlabel("Annual potential immigration rate")
    ax.set_ylabel("Mean monthly contract rent")
    ax.yaxis.set_major_formatter("${x:,.0f}")
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", alpha=.22)
    ax.spines[["top", "right"]].set_visible(False)
    return save_figure(fig, path.with_name(path.stem.replace("housing_", "average_rent_", 1)), source=path.parent)


def plot_free_market_rent_vacancy(summary, folder, first, last):
    """Plot monthly rent and vacancy pairs, plus an equal-weight mean per immigration rate."""
    runs = summary.loc[summary.scenario.eq("free_market")].sort_values(["immigration_rate", "seed"])
    expected = pd.MultiIndex.from_product([summary.immigration_rate.unique(), summary.seed.unique()])
    observed = pd.MultiIndex.from_frame(runs[["immigration_rate", "seed"]])
    if runs.empty or not observed.is_unique or set(observed) != set(expected):
        raise ValueError("Expected one free-market run for every immigration rate and seed")
    first = max(first, 1 + max(burn_in_for_run(folder / p) for p in runs.run_directory))
    if first > last:
        raise ValueError("The scatter plot requires months after the settling period")

    records = []
    for run in runs.itertuples():
        months = housing_window(folder / run.run_directory, first, last, ["scenario", "avg_rent_overall"])
        if not months.scenario.eq("free_market").all():
            raise ValueError(f"Expected free-market history in {run.run_directory}")
        records.append(months.rename(columns={"avg_rent_overall": "mean_monthly_rent_usd"}).assign(
            annual_immigration_rate_pct=round(100 * run.immigration_rate, 12), seed=run.seed,
            vacancy_rate_pct=100 * months.available_rental_vacancy))
    columns = ["annual_immigration_rate_pct", "seed", "month", "vacancy_rate_pct", "mean_monthly_rent_usd"]
    points = pd.concat(records, ignore_index=True)[columns]
    output = folder / f"free_market_rent_vs_vacancy_months_{first}_{last}"
    points["listed_available_vacancy_rate_pct"] = points.vacancy_rate_pct
    points.to_csv(output.with_suffix(".csv"), index=False)

    fig, ax = plt.subplots(figsize=(9, 5.7))
    fig.subplots_adjust(left=.11, right=.97, top=.81, bottom=.16)
    fig.text(.11, .94, "Free-market rent and publicly listed vacancy", size=19, weight="bold", color="#243449")
    seed_count = runs.seed.nunique()
    fig.text(.11, .887, f"Months {first}–{last}  ·  {seed_count} seeds  ·  Labels give annual potential immigration",
             color="#465668")
    rates = points.groupby("annual_immigration_rate_pct", sort=True)
    colors = plt.get_cmap("viridis")(np.linspace(.12, .82, len(rates)))
    for (rate, group), color in zip(rates, colors):
        coords = group[["vacancy_rate_pct", "mean_monthly_rent_usd"]]
        ax.scatter(coords.vacancy_rate_pct, coords.mean_monthly_rent_usd, s=14, color=color,
                   alpha=.32, edgecolors="none")
        if coords.notna().all().all():
            x, y = coords.mean()
            ax.scatter(x, y, s=90, marker="D", color=color, edgecolors="#243449", lw=1.2, zorder=3)
            ax.annotate(f"{rate:g}%", (x, y), xytext=(9, 7), textcoords="offset points",
                        fontsize=10, weight="bold", color="#243449", zorder=4,
                        bbox=dict(boxstyle="round,pad=.16", facecolor="white", edgecolor="none", alpha=.86))
    ax.set_xlabel("Available listings as a share of occupied units plus available listings", labelpad=7)
    ax.set_ylabel("Mean monthly rent on occupied leases", labelpad=7)
    ax.xaxis.set_major_formatter("{x:g}%")
    ax.yaxis.set_major_formatter("${x:,.0f}")
    ax.margins(x=.09, y=.12)
    ax.set_axisbelow(True)
    ax.grid(alpha=.22)
    ax.spines[["top", "right"]].set_visible(False)
    fig.text(.11, .037, "Each dot is one seed-month. Diamonds average all months and seeds at each immigration rate.",
             fontsize=9, color="#465668")
    return save_figure(fig, output, source=folder)


def plot_stacked_welfare(welfare_csv):
    """Plot the across-seed means from a saved seed-sweep welfare table."""
    path = Path(welfare_csv)
    rate = "annual_immigration_rate_pct"
    consumer = "consumer_surplus_usd_mean_across_seeds"
    producer = "producer_surplus_usd_mean_across_seeds"
    social = "total_social_welfare_usd_mean_across_seeds"
    data = pd.read_csv(path, usecols=["policy", rate, consumer, producer, social],
                       float_precision="round_trip")
    rates = sorted(data[rate].unique())
    policies = [label for label in POLICY_LABELS.values() if label in set(data.policy)]
    grid = pd.MultiIndex.from_product([policies, rates], names=["policy", rate])
    data = data.set_index(["policy", rate]).reindex(grid)
    if not rates or not np.isfinite(data.to_numpy()).all():
        raise ValueError("Expected a welfare value for each policy and immigration rate")
    if not np.allclose(data[consumer] + data[producer], data[social], rtol=1e-12, atol=1e-7):
        raise ValueError("The mean consumer and producer surpluses do not sum to mean social surplus")

    values = data / 1e6
    fig, axes = plt.subplots((len(policies)+1)//2, 2, squeeze=False, sharey=True,
                             figsize=(max(11, len(rates) * 1.55), 3.2*((len(policies)+1)//2)+1.4))
    for ax in list(axes.flat)[len(policies):]:
        ax.set_visible(False)
    fig.subplots_adjust(left=.10, right=.98, top=.80, bottom=.11, hspace=.43, wspace=.12)
    fig.text(.09, .94, "Social surplus by immigration rate", fontsize=21, weight="bold", color="#243449")
    window = re.fullmatch(r"welfare_months_(\d+)_(\d+)", path.stem)
    period = f"Months {window[1]}–{window[2]}  ·  " if window else ""
    fig.text(.09, .899, period + "Mean across seeds  ·  Totals in millions of dollars",
             fontsize=11, color="#465668")
    for ax, policy in zip(axes.flat, policies):
        group = values.loc[policy]
        x = np.arange(len(rates))
        ax.bar(x, group[consumer], width=.68, color="#326B92", label="Consumer surplus")
        ax.bar(x, group[producer], bottom=group[consumer], width=.68, color="#E69F47", label="Producer surplus")
        for pos, total in zip(x, group[social]):
            ax.annotate(f"{total:,.1f}", (pos, total), xytext=(0, 4), textcoords="offset points",
                        ha="center", va="bottom", fontsize=9, color="#243449")
        ax.set_xticks(x, [f"{r:g}%" for r in rates])
        ax.set_title(policy, loc="left", fontsize=11, weight="bold", pad=8)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#DBE2E6", linewidth=.7)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(length=0)
        ax.margins(y=.12)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="center left", bbox_to_anchor=(.083, .853),
               frameon=False, ncol=2)
    fig.supxlabel("Annual potential immigration rate", y=.035, fontsize=11)
    fig.supylabel("Cumulative surplus ($ millions)", x=.025, fontsize=11)
    return save_figure(fig, path.with_name(path.stem + "_stacked"), source=path.parent)


def save_seed_comparison(summary, seeds, rates, folder):
    """Positive differences mean the second seed produced a higher outcome."""
    keys = ["immigration_rate", "scenario"]
    grid = pd.MultiIndex.from_product([rates, list(dict.fromkeys(summary.scenario))], names=keys)
    sides = []
    for seed in seeds:
        side = summary.loc[summary.seed.eq(seed)].set_index(keys)
        if not side.index.is_unique or set(side.index) != set(grid):
            raise ValueError(f"Incomplete or duplicate policy/rate cells for seed {seed}")
        side = side.loc[grid, list(METRICS)].rename(columns={"final_occupancy": "final_occupancy_pct"})
        side["final_occupancy_pct"] *= 100
        if not summary.get("report_month_count", pd.Series([1])).eq(0).all() and not np.isfinite(side.to_numpy(dtype=float)).all():
            raise ValueError(f"Nonfinite seed comparison metric for seed {seed}")
        sides.append(side.astype(float))
    first, second = sides
    table = {}
    for column in first:
        table[f"{column}_seed_{seeds[0]}"] = first[column]
        table[f"{column}_seed_{seeds[1]}"] = second[column]
        delta = "final_occupancy_delta_pp" if column == "final_occupancy_pct" else column + "_delta"
        table[delta] = second[column] - first[column]
    comparison = pd.DataFrame(table)
    comparison.to_csv(folder / "seed_comparison.csv")
    window = None
    if "report_first_month" in summary and summary.report_first_month.notna().any():
        windows = summary[["report_first_month", "report_last_month"]].drop_duplicates()
        if len(windows) != 1:
            raise ValueError("Seed outcomes must cover the same reporting period")
        window = tuple(map(int, windows.iloc[0]))
    plot_seed_comparison(comparison, seeds, rates, folder, window=window)


def plot_seed_comparison(comparison, seeds, rates, folder, *, window=None):
    """Plot signed percentage changes relative to the first seed in each cell."""
    changes = {}
    for metric in SEED_METRICS:
        baseline = comparison[f"{metric}_seed_{seeds[0]}"]
        difference = comparison[f"{metric}_seed_{seeds[1]}"] - baseline
        changes[metric] = difference.div(baseline.where(baseline.ne(0))) * 100
    period = f" · months {window[0]}–{window[1]}" if window else ""
    _plot_seed_grid(pd.DataFrame(changes), list(comparison.index.get_level_values("scenario").unique()), rates,
                        f"Percentage change from seed {seeds[0]} to seed {seeds[1]}{period}",
                        "Change relative to the first seed", folder / "seed_comparison.png")


def save_seed_variation(summary, seeds, rates, scenarios, folder):
    """One equally weighted observation per seed for each rate and policy."""
    keys = ["immigration_rate", "scenario", "seed"]
    expected = pd.MultiIndex.from_product([rates, scenarios, seeds], names=keys)
    runs = summary.assign(final_occupancy_pct=100 * summary.final_occupancy).set_index(keys)
    if len(set(seeds)) < 2 or not runs.index.is_unique or set(runs.index) != set(expected):
        raise ValueError("Each policy and rate needs one observation for every seed")
    outcomes = runs.loc[expected, list(SEED_METRICS)]
    if (not (runs.get("report_month_count", pd.Series(1, index=runs.index)) == 0).all()
            and not np.isfinite(outcomes.to_numpy(dtype=float)).all()):
        raise ValueError("Nonfinite observation in the seed variation report")
    grouped = outcomes.astype(float).groupby(level=keys[:2], sort=False)
    means, deviations = grouped.mean(), grouped.std(ddof=1)
    variation = deviations.div(means.where(means.ne(0))) * 100
    table = pd.concat([means.add_suffix("_mean"), deviations.add_suffix("_sample_sd"),
                       variation.add_suffix("_cv_pct")], axis=1)
    window = ""
    if "report_month_count" in summary:
        dates = summary[["report_first_month", "report_last_month", "report_month_count"]].drop_duplicates()
        if len(dates) != 1:
            raise ValueError("Seed outcomes must cover the same reporting period")
        dates = dates.iloc[0]
        for col, value in dates.items():
            table[col] = value
        if dates.report_month_count:
            window = f" · months {int(dates.report_first_month)}–{int(dates.report_last_month)}"
    table.insert(0, "seed_count", len(seeds))
    table.to_csv(folder / "seed_variation.csv")
    _plot_seed_grid(variation, scenarios, rates, f"Variation across {len(seeds)} random seeds{window}",
                        "Sample standard deviation as % of mean", folder / "seed_variation.png", variation=True)


def _plot_seed_grid(changes, scenarios, rates, title, scale_label, output, *, variation=False):
    limit = changes.abs().max().max()
    if pd.isna(limit) or limit == 0:
        limit = 1.0
    cmap = plt.get_cmap("RdBu")
    minimum = -limit
    if variation and not changes.lt(0).any().any():
        cmap = matplotlib.colors.ListedColormap(cmap(np.linspace(.5, 1, 128)))
        minimum = 0
    cmap = cmap.with_extremes(bad="#e5e7eb")
    # A row represents one policy at one rate for both comparison statistics.
    order = pd.MultiIndex.from_product([scenarios, rates], names=["scenario", "immigration_rate"])
    data = changes.reorder_levels(order.names).loc[order, list(SEED_METRICS)].to_numpy(dtype=float)
    policy_names = {"free_market": "Free market", "stabilized": "50% stabilized, perpetual cap",
                    "buyout_reset": "100% stabilized, buyouts + resets",
                    "stabilized_full": "100% stabilized, perpetual cap"}
    row_labels = [policy_names[scenario] if len(rates) == 1 else f"{policy_names[scenario]}  ·  {100*rate:g}%"
                  for scenario, rate in order]
    rate_note = (f"{100*rates[0]:g}% annual potential immigration" if len(rates) == 1
                 else "Rows grouped by policy and annual potential immigration rate")
    fig, ax = plt.subplots(figsize=(10.8, 1.8 + .57 * len(order)), layout="constrained")
    fig.suptitle(title, fontsize=16, fontweight="bold")
    ax.set_title(rate_note, fontsize=10, pad=14, color="#465668")
    heatmap = ax.imshow(data, cmap=cmap, aspect="auto", vmin=minimum, vmax=limit)
    ax.set_xticks(range(len(SEED_METRICS)), SEED_METRICS.values())
    ax.set_yticks(range(len(order)), row_labels)
    ax.xaxis.tick_top()
    ax.tick_params(axis="both", which="both", length=0, pad=7)
    ax.set_xticks(np.arange(1, data.shape[1]) - .5, minor=True)
    ax.set_yticks(np.arange(1, data.shape[0]) - .5, minor=True)
    ax.grid(which="minor", color="white", linewidth=1.4)
    ax.spines[:].set_visible(False)
    for (row, col), value in np.ndenumerate(data):
        red, green, blue, _ = heatmap.to_rgba(value)
        brightness = .299 * red + .587 * green + .114 * blue
        label = "N/A" if pd.isna(value) else (f"{value:.1f}%" if variation else f"{value:+.1f}%")
        ax.text(col, row, label, ha="center", va="center", fontsize=12,
                color="white" if brightness < .5 else "#17232c")
    bar = fig.colorbar(heatmap, ax=ax, pad=.025, aspect=16, format=matplotlib.ticker.PercentFormatter(xmax=100))
    bar.outline.set_visible(False)
    ax.set_xlabel(scale_label, fontsize=10, color="#465668", labelpad=9)
    fig.savefig(output, dpi=170)
    plt.close(fig)
