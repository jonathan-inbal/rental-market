"""Figures and tables for matched immigration and information sweeps."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
from matplotlib.ticker import FuncFormatter, MaxNLocator
import numpy as np
import pandas as pd

from .config import DEFAULT_REPORT_BURN_IN, ALL_SCENARIOS
from .plotting import COLORS, NAMES, plot_comparison, plot_surplus_comparison, save_figure
from .report_window import window_surplus


SUMMARY_PLOTS = {
    "final_rent": ("final_mean_occupied_rent", "Final mean rent", "Monthly rent ($)", "money"),
    "final_quality": ("final_mean_quality", "Final apartment quality", "Mean quality score", "quality"),
    "vacancy_all": ("mean_market_vacancy_rate", "Mean physical vacancy across all active apartments", "Physically vacant share of active rentals", "percent"),
    "vacancy_stabilized": ("mean_market_vacancy_rate_stabilized", "Mean physical vacancy among stabilized apartments", "Physically vacant share of active rentals", "percent"),
    "vacancy_unregulated": ("mean_market_vacancy_rate_unregulated", "Mean physical vacancy among unregulated apartments", "Physically vacant share of active rentals", "percent"),
    "withdrawn_units": ("final_withdrawn", "Apartments withdrawn at the end", "Withdrawn apartments", "count"),
    "outmigration": ("exits", "Households that left the city", "Cumulative exits", "count"),
    "income_change": ("resident_base_income_change", "Change in mean resident income",
                      "Final − first reporting month base income ($)", "money"),
}


def reported_policies(summary, expected=()):
    present = set(summary.scenario).union(expected)
    return [name for name in ALL_SCENARIOS if name in present]


def sweep_policy_names(shares):
    names = dict(NAMES)
    for policy, terms in (("stabilized", "no buyouts"), ("buyout_reset", "buyouts + resets")):
        if policy in shares:
            names[policy] = f"{100 * shares[policy]:g}% stabilized, {terms}"
    return names


def _surplus_window(manifest):
    first, last = manifest.get("surplus_window") or (1, manifest["months"])
    return max(first, manifest.get("report_burn_in_months", DEFAULT_REPORT_BURN_IN) + 1), last


def _window_totals(summary, folder, first, last):
    """Sum the checked monthly ledger once per run for both tables and surfaces."""
    keys = [key for key in ("seed", "scenario", "information_score", "immigration_rate") if key in summary]
    rows = []
    for run in summary.itertuples(index=False):
        totals = window_surplus(folder / run.run_directory, first, last)
        rows.append({**{key: getattr(run, key) for key in keys}, "first_month": first,
                     "last_month": last, "months": last-first+1, **totals})
    return pd.DataFrame(rows)


def save_grouped_surplus(summary, folder, manifest):
    """One stack per policy within each immigration rate, all at the same information score."""
    shares = manifest["stabilized_shares"]
    policies = ["free_market", "stabilized", "stabilized_full", "buyout_reset_half", "buyout_reset"]
    rates = sorted(manifest["immigration_rates"])
    grid = pd.MultiIndex.from_product([rates, policies], names=["immigration_rate", "scenario"])
    actual = pd.MultiIndex.from_frame(summary[grid.names])
    if (not actual.is_unique or set(grid) != set(actual) or set(policies) != set(shares)
            or not summary.information_score.eq(manifest["information_score"]).all()
            or not summary.seed.eq(manifest["seed"]).all()):
        raise ValueError("Expected one run per rate and standard policy with common information and seed")
    first, last = _surplus_window(manifest)
    if first > last:
        raise ValueError("Grouped surplus requires at least one month after burn-in")
    windows = [(first, "surplus_by_immigration")]
    if last - first + 1 > 120:
        windows.append((last - 119, "surplus_by_immigration_final_120"))
    names = sweep_policy_names(shares)
    ordered = summary.set_index(grid.names).loc[grid].reset_index()
    output = folder / "plots"
    output.mkdir(exist_ok=True)
    for start, stem in windows:
        totals = _window_totals(ordered, folder, start, last)
        totals["policy"] = totals.scenario.map(names)
        totals.to_csv(output / f"{stem}.csv", index=False)
        _plot_grouped_surplus(totals, rates, policies, manifest, output / stem)


def _plot_grouped_surplus(totals, rates, policies, manifest, output):
    """Use the comparison palette and a separate marker for the sum, including signed components."""
    shares = manifest["stabilized_shares"]
    def label(policy):
        if policy == "free_market":
            return "Free\nmarket"
        rule = "reset" if policy.startswith("buyout_") else "cap"
        return f"{shares[policy]:.0%}\n{rule}"

    count = len(policies)
    centers = np.arange(len(rates)) * (count + 1.1)
    x = (centers[:, None] + np.arange(count) - (count - 1) / 2).ravel()
    cs, ps, total = (totals[key].to_numpy() / 1e6 for key in
                     ("consumer_surplus", "producer_surplus", "social_surplus"))
    fig, ax = plt.subplots(figsize=(max(10, 3.3 * len(rates)), 8.4))
    fig.subplots_adjust(left=.075, right=.985, top=.79, bottom=.23)
    ink, muted = "#20364A", "#475E71"
    fig.text(.075, .922, "Social surplus by immigration rate and rental policy",
             fontsize=22, color=ink, weight="bold")
    row = totals.iloc[0]
    fig.text(.075, .872, f"Cumulative months {row.first_month}–{row.last_month}   ·   "
             f"Tenant and landlord information {row.information_score:.0%}   ·   Seed {row.seed}",
             fontsize=12, color=muted)
    for middle in (centers[:-1] + centers[1:]) / 2:
        ax.axvline(middle, color="#D0DAE1", lw=.9, zorder=0)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#E2E8EC")
    ax.spines[:].set_visible(False)
    ax.axhline(0, color=muted, lw=.9)
    ax.bar(x, cs, .78, color="#326B92", label="Consumer surplus")
    ax.bar(x, ps, .78, bottom=np.where(cs * ps >= 0, cs, 0), color="#E69F47", label="Producer surplus")
    ax.scatter(x, total, marker="D", s=21, color=ink, zorder=3, label="Total social surplus")
    for xpos, amount in zip(x, total, strict=True):
        ax.annotate(f"{amount:,.1f}", (xpos, amount), xytext=(0, 7 if amount >= 0 else -7),
                    textcoords="offset points", ha="center", va="bottom" if amount >= 0 else "top",
                    fontsize=9, weight="bold", color=ink)
    ax.set_ylabel("Millions of model dollars", color=muted, labelpad=10)
    ax.set_xticks(x, [label(k) for k in policies] * len(rates))
    ax.tick_params(length=0, pad=7, colors=ink, labelsize=9)
    ax.set_xlim(x.min() - .8, x.max() + .8)
    ax.margins(y=.12)
    for center, rate in zip(centers, rates, strict=True):
        ax.text(center, -.136, f"{rate:.0%}", transform=ax.get_xaxis_transform(),
                ha="center", fontsize=14, weight="bold", color=ink)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=3, borderaxespad=0, frameon=False)
    fig.text(.53, .105, "Annual potential immigration rate", ha="center", fontsize=12, color=ink)
    fig.text(.075, .051, "Percentages on bars indicate stabilized coverage.    "
             "Cap = perpetual stabilization without buyouts.    Reset = buyouts with vacancy resets.",
             fontsize=10, color=muted)
    save_figure(fig, output)


def save_welfare_surface(summary, folder, manifest):
    """Regenerate the surface directly from the saved household and owner welfare accounts."""
    first, last = _surplus_window(manifest)
    if first > last:
        raise ValueError("The requested surface has no months after the settling period")
    totals = _window_totals(summary, folder, first, last)
    result = _plot_welfare_surface(totals, folder, manifest)
    # Alongside the entire post-settling account, show the standard final
    # 120-month window without repeating a single simulation.
    if manifest.get("surplus_window") is None and last - first + 1 > 120:
        recent = dict(manifest, surplus_window=[last - 119, last])
        totals = _window_totals(summary, folder, last - 119, last)
        _plot_welfare_surface(totals, folder, recent, stem="welfare_surface_final_120")
    return result


def _plot_welfare_surface(totals, folder, manifest, *, stem="welfare_surface"):
    rates, scores = manifest["immigration_rates"], manifest["information_scores"]
    # Older single-policy surface archives store a scalar policy and coverage.
    if "scenarios" in manifest:
        policies, shares = manifest["scenarios"], manifest["stabilized_shares"]
    else:
        policies = [manifest["scenario"]]
        shares = {policies[0]: manifest["stabilized_share"]}
    if len(set(rates)) < 2 or len(set(scores)) < 2:
        raise ValueError("A welfare surface needs at least two distinct values on each axis")
    if totals.empty or not totals.seed.eq(manifest["seed"]).all():
        raise ValueError("Surface rows must match the requested seed")
    keys = ["scenario", "immigration_rate", "information_score"]
    expected = pd.MultiIndex.from_product([policies, rates, scores], names=keys)
    indexed = totals.set_index(keys)
    if (not indexed.index.is_unique or not expected.is_unique
            or not indexed.index.sort_values().equals(expected.sort_values())):
        raise ValueError("A welfare surface requires exactly one run for every requested policy, rate and score")
    results = indexed.reindex(expected)
    columns = ["seed", "scenario", "information_score", "immigration_rate", "first_month", "last_month",
               "consumer_surplus", "producer_surplus", "social_surplus"]
    results.reset_index().to_csv(folder / f"{stem}.csv", columns=columns, index=False)

    names = sweep_policy_names(shares)
    first, last = _surplus_window(manifest)
    x, y = np.meshgrid(scores, 100 * np.asarray(rates))
    millions = results.social_surplus / 1e6
    low, high = millions.min(), millions.max()
    pad = .05*(high-low) if high > low else max(.01, .025*abs(low))
    norm = Normalize(low-pad, high+pad)
    cols = min(3, len(policies))
    rows = (len(policies)+cols-1)//cols
    single = len(policies) == 1
    fig = plt.figure(figsize=(10., 8.6) if single else (6.4*cols+1., 5.4*rows+1.4))
    fig.subplots_adjust(left=.035, right=.94, bottom=.135 if single else .15, top=.815 if single else .79,
                        wspace=.28, hspace=.4)
    fig.text(.05, .94, "Social welfare by information and immigration", fontsize=19, weight="bold", color="#243449")
    fig.text(.05, .875, f"Cumulative consumer and producer surplus  ·  Months {first}–{last}  ·  Seed {manifest['seed']}",
             fontsize=11, color="#465668")
    for i, policy in enumerate(policies, 1):
        # Reindexing above fixes both coordinates, including nonuniform grids.
        z = millions.loc[policy].to_numpy().reshape(len(rates), len(scores))
        ax = fig.add_subplot(rows, cols, i, projection="3d")
        ax.plot_surface(x, y, z, cmap="viridis", norm=norm, edgecolor="#355661", linewidth=.65,
                        alpha=.86, rcount=len(rates), ccount=len(scores))
        ax.scatter(x.ravel(), y.ravel(), z.ravel(), s=28 if single else 20, color="#152C39",
                   edgecolor="white", linewidth=.6, depthshade=False)
        ax.set_title(names[policy], fontsize=12, fontweight="bold")
        ax.set_xticks(scores, [f"{s*100:g}%" for s in scores])
        ax.set_yticks(100*np.asarray(rates), [f"{r*100:g}%" for r in rates])
        ax.set_xlabel("Tenant and landlord information", labelpad=9)
        ax.set_ylabel("Annual potential immigration", labelpad=9)
        ax.set_zlabel("Social welfare ($ millions)", labelpad=6)
        ax.set_zlim(norm.vmin, norm.vmax)
        ax.view_init(elev=25, azim=-55)
        ax.set_box_aspect((1.15, 1, .8))
    caption = "Each dot is one simulation. The surface connects adjacent settings."
    if len(policies) > 1:
        caption += " Panels use the same welfare scale."
    fig.text(.05, .06, caption, color="#465668", fontsize=10)
    surface = save_figure(fig, folder / stem, source=folder)
    if single:
        save_welfare_curves(results.reset_index(), folder, manifest, suffix=stem.removeprefix("welfare_surface"))
    return surface


def save_welfare_curves(points, folder, manifest, *, suffix=""):
    """Read a single policy's surface in both directions without fitting or averaging points."""
    if "scenarios" in manifest:
        policy, = manifest["scenarios"]
        shares = manifest["stabilized_shares"]
    else:
        policy = manifest["scenario"]
        shares = {policy: manifest["stabilized_share"]}
    if (points.empty or not points.scenario.eq(policy).all() or not points.seed.eq(manifest["seed"]).all()
            or len(points[["first_month", "last_month"]].drop_duplicates()) != 1):
        raise ValueError("Welfare curves require one policy, seed and reporting window")
    grid = points.pivot(index="immigration_rate", columns="information_score", values="social_surplus").sort_index()
    grid = grid.sort_index(axis=1) / 1e6
    if (list(grid.index) != sorted(manifest["immigration_rates"])
            or list(grid.columns) != sorted(manifest["information_scores"])
            or not np.isfinite(grid.to_numpy()).all()):
        raise ValueError("Missing or unexpected welfare surface points")
    row = points.iloc[0]
    subtitle = (f"{sweep_policy_names(shares)[policy]}   ·   Cumulative months "
                f"{row.first_month}–{row.last_month}   ·   Seed {row.seed}")
    views = [
        ("information", grid, "Tenant and landlord information", "Annual potential immigration"),
        ("immigration", grid.T, "Annual potential immigration", "Tenant and landlord information"),
    ]
    for name, panels in [("by_information", views[:1]), ("by_immigration", views[1:]), ("curves", views)]:
        paired = len(panels) == 2
        fig, axes = plt.subplots(1, len(panels), figsize=(16 if paired else 10.8, 7.2), sharey=True, squeeze=False)
        left = .072 if paired else .105
        fig.subplots_adjust(left=left, right=.975, top=.725, bottom=.15, wspace=.07)
        title = ("Two views of total social welfare" if paired else
                 f"Total social welfare by {panels[0][0]} level")
        fig.text(left, .916, title, fontsize=21, weight="bold", color="#20364A")
        fig.text(left, .856, subtitle, fontsize=11, color="#475E71")
        for ax, (_, frame, horizontal, series) in zip(axes[0], panels, strict=True):
            _plot_welfare_curves(ax, frame, horizontal, series)
        axes[0, 0].set_ylabel("Social welfare ($ millions)", fontsize=11, labelpad=11, color="#20364A")
        save_figure(fig, folder / "plots" / f"welfare_{name}{suffix}", source=folder)


def _plot_welfare_curves(ax, frame, horizontal, series):
    colors = ("#1C5681", "#C66116", "#008170", "#9A3C84", "#B63D4A", "#5647AB")
    markers = ("o", "s", "^", "D", "P", "X")
    for i, (level, values) in enumerate(frame.iterrows()):
        ax.plot(frame.columns, values, color=colors[i % len(colors)], marker=markers[i % len(markers)],
                label=f"{100*level:g}%", linewidth=2.1, markersize=8, markeredgecolor="white", markeredgewidth=.85)
    ax.legend(title=series, ncol=min(len(frame), 6), loc="lower center", bbox_to_anchor=(.5, 1.01),
              fontsize=10, title_fontsize=10, columnspacing=1.2, frameon=False, borderaxespad=0)
    ax.set_xticks(frame.columns, [f"{100*x:g}%" for x in frame.columns])
    ax.set_xlabel(horizontal, labelpad=11, fontsize=11, weight="bold", color="#20364A")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda amount, _: f"{amount:,.5g}"))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=7))
    ax.margins(x=.045, y=.085)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, pad=8, labelsize=10, colors="#344C61")
    ax.grid(axis="y", color="#DCE4EB")
    ax.spines[:].set_visible(False)


def save_sweep_reports(summary, experiment, manifest, *, batch_plots=True):
    rates, information = manifest["immigration_rates"], manifest["information_scores"]
    utility_reference = manifest.get("surplus_utility_reference", "zero")
    if batch_plots and "batch" in summary:
        for batch, runs in summary.groupby("batch", sort=False):
            paths = [experiment / path for path in runs.run_directory]
            folder = experiment / batch / "plots"
            if manifest.get("batch_comparison_plots") == "standard":
                plot_comparison(paths, folder, surplus_window=manifest.get("surplus_window"))
            else:
                plot_surplus_comparison(paths, folder, window=manifest.get("surplus_window"))
    names = sweep_policy_names(manifest["stabilized_shares"])
    plot_sweep(summary, experiment/"plots", rates, information, names=names)
    save_surplus_matrices(summary, experiment, rates, information, utility_reference=utility_reference,
                          expected=manifest["stabilized_shares"], names=names)
    save_cumulative_surplus_tables(summary, experiment, manifest, utility_reference)
    if manifest.get("surplus_window") or manifest.get("response_surface"):
        first, last = _surplus_window(manifest)
        if first > last:
            if manifest.get("response_surface"):
                raise ValueError("The requested surface has no months after the settling period")
            return
        totals = _window_totals(summary, experiment, first, last)
        if manifest.get("surplus_window"):
            save_cumulative_surplus_tables(totals, experiment, manifest, utility_reference, window=(first, last))
        if manifest.get("response_surface"):
            _plot_welfare_surface(totals, experiment, manifest)


def save_cumulative_surplus_tables(summary, experiment, manifest, utility_reference, *, window=None):
    """Write the same cumulative comparison for any configured rates and information scores."""
    if "producer_surplus" in summary:
        profit = "producer_surplus"
        basis = manifest.get("producer_surplus_basis", "rent less maintenance and renovation costs")
    elif utility_reference == "suburbs":
        profit = "landlord_cash_profit"
        basis = "landlord cash profit after buyouts"
    else:
        profit = "landlord_profit"
        basis = "landlord profit before buyouts"
    amounts = ["consumer_surplus", "producer_surplus", "total_social_surplus"]
    ordering = {name: index for index, name in enumerate(ALL_SCENARIOS)}
    data = summary[["immigration_rate", "information_score", "scenario", "months",
                    "consumer_surplus", profit, "social_surplus"]].rename(columns={
                        profit: "producer_surplus", "social_surplus": "total_social_surplus"})
    data = data.assign(policy_order=data.scenario.map(ordering)).sort_values(
        ["immigration_rate", "information_score", "policy_order"]).drop(columns="policy_order")
    first, last = window or (manifest.get("report_burn_in_months", DEFAULT_REPORT_BURN_IN) + 1, manifest["months"])
    filename = "cumulative_surplus"
    data = data.assign(months=max(0, last-first+1), first_month=first if first <= last else None,
                       last_month=last if first <= last else None)
    if window:
        filename += f"_months_{first}_{last}"

    data.to_csv(experiment/f"{filename}.csv", index=False)
    names = sweep_policy_names(manifest["stabilized_shares"])
    period_label = f"Months {first}–{last}" if first <= last else "No post-settling months"
    many_scores = len(manifest["information_scores"]) > 1
    for rate, group in data.groupby("immigration_rate"):
        labels = ["Policy", "Consumer surplus", "Producer surplus", "Total social surplus"]
        widths = [.33, .22, .22, .23]
        if many_scores:
            labels.insert(0, "Information")
            widths = [.12, .33, .18, .18, .19]
        entries = []
        for row in group.itertuples(index=False):
            values = [getattr(row, field) for field in amounts]
            cells = [names[row.scenario], *[f"${value:,.0f}" if pd.notna(value) else "N/A" for value in values]]
            if many_scores:
                cells.insert(0, f"{100*row.information_score:g}%")
            entries.append(cells)
        fig, ax = plt.subplots(figsize=(12 if many_scores else 10.7, 2.2 + .48*len(entries)))
        ax.axis("off")
        ax.set_position([.05, .145, .90, .60])
        fig.text(.05, .90, "Cumulative surplus", fontsize=21, fontweight="bold", color="#243449")
        scores = "" if many_scores else f" · {100*group.information_score.iloc[0]:g}% information"
        fig.text(.05, .80, f"{100*rate:g}% annual potential immigration · {period_label}{scores}",
                 fontsize=11, color="#536174")
        table = ax.table(cellText=entries, colLabels=labels, colWidths=widths, cellLoc="right", bbox=[0, 0, 1, 1])
        table.auto_set_font_size(False)
        table.set_fontsize(10)
        policy_column = 1 if many_scores else 0
        for (row_index, column), cell in table.get_celld().items():
            label = cell.get_text()
            label.set_parse_math(False)
            label.set_ha("left" if column <= policy_column else "right")
            cell.set_edgecolor("white")
            if row_index == 0:
                cell.set_facecolor("#243449")
                label.set_color("white")
                label.set_fontweight("bold")
            else:
                total = column == len(labels)-1
                cell.set_facecolor("#E4EBF4" if total else ("#F1F4F8" if row_index % 2 else "#F8FAFC"))
                label.set_color(COLORS[group.scenario.iloc[row_index-1]] if column == policy_column else "#243449")
                if total or column == policy_column:
                    label.set_fontweight("bold")
        fig.text(.05, .075, f"Undiscounted model dollars. Producer surplus uses {basis}.",
                 fontsize=9, color="#536174")
        save_figure(fig, experiment/"plots"/f"{filename}_{100*rate:02g}pct")


def plot_sweep(summary, folder, rates, information, *, names=NAMES):
    """Compare policies over immigration rates, with one panel per information score."""
    styles = {"free_market": "-", "stabilized": "--", "buyout_reset": "-.", "stabilized_full": ":", "vacancy_reset": "--",
              "buyout_reset_half": "-."}
    markers = {"free_market": "o", "stabilized": "s", "buyout_reset": "^", "stabilized_full": "D", "vacancy_reset": "v",
               "buyout_reset_half": "P"}
    policies = reported_policies(summary)
    columns = min(2, len(information))
    rows = (len(information) + columns - 1) // columns
    for filename, (outcome, title, ylabel, axis_type) in SUMMARY_PLOTS.items():
        if outcome not in summary:  # Summaries saved before the statistic was introduced.
            continue
        fig, axes = plt.subplots(rows, columns, figsize=(5.3*columns + .7, 3.0*rows + 1.5),
                                 sharex=True, sharey=True, squeeze=False, layout="constrained")
        fig.get_layout_engine().set(rect=(.01, .065, .98, .92))
        fig.suptitle(title, fontsize=18, fontweight="bold", color="#243449")
        fig.supxlabel("Annual potential immigration rate", y=.035, fontsize=11)
        fig.supylabel(ylabel, fontsize=11)
        handles = {}
        for ax, score in zip(axes.flat, information):
            ax.set_title(f"{100*score:g}% information", loc="left", fontweight="bold", fontsize=11)
            for scenario in policies:
                selected = summary.loc[(summary.information_score == score) & (summary.scenario == scenario)]
                points = selected.set_index("immigration_rate")[outcome].reindex(rates)
                if points.notna().any():
                    line, = ax.plot(rates, points, label=names[scenario], color=COLORS[scenario],
                                    linestyle=styles[scenario], marker=markers[scenario], linewidth=1.8, markersize=5)
                    handles[scenario] = line
            ax.set_xticks(rates, [f"{100*rate:g}%" for rate in rates])
            ax.tick_params(labelbottom=True, labelsize=9)
            ax.grid(alpha=.22)
            ax.spines[["top", "right"]].set_visible(False)
            if axis_type == "money":
                ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
            elif axis_type == "count":
                ax.yaxis.set_major_locator(MaxNLocator(integer=True, min_n_ticks=2))
            elif axis_type == "percent":
                ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{100*value:g}%"))
        for ax in list(axes.flat)[len(information):]:
            ax.set_visible(False)
        if handles:
            axes[0, 0].legend(handles=[handles[key] for key in policies if key in handles],
                              fontsize=8, loc="best", frameon=False)
        save_figure(fig, folder / filename)


def surplus_matrix(summary, scenario, metric, rates, information):
    matrix = summary.loc[summary.scenario == scenario].pivot(
        index="immigration_rate", columns="information_score", values=metric)
    matrix = matrix.reindex(index=rates, columns=information).astype(float)
    matrix.index = [f"{100*rate:g}%" for rate in rates]
    matrix.columns = [f"{100*score:g}%" for score in information]
    matrix.index.name = "Immigration rate"
    matrix.columns.name = "Information score"
    return matrix


def save_surplus_matrices(summary, experiment, rates, information, *, utility_reference="zero", expected=(), names=NAMES):
    folder = experiment / "surplus"
    folder.mkdir(parents=True, exist_ok=True)
    reservation = ("at the household's current suburban utility" if utility_reference == "suburbs"
                   else "at zero monthly utility")
    lines = ["# Tenant consumer surplus", "",
             f"Each cell sums willingness to pay {reservation} minus actual rent over settled city resident months in the reporting window.",
             "Amounts are in undiscounted model dollars. Rows are annual potential immigration rates.",
             "Columns are the common information scores for tenants and landlords.", ""]
    if "buyout_lump_sums_received" in summary:
        lines.insert(3, "Each cell also credits completed buyouts to recipients at their full lump sum in the execution month.")
    social = {}
    for scenario in reported_policies(summary, expected):
        matrix = surplus_matrix(summary, scenario, "consumer_surplus", rates, information)
        matrix.to_csv(folder / f"consumer_surplus_{scenario}.csv")
        lines.extend([f"## {names[scenario]}", "",
                      "| Immigration rate | " + " | ".join(matrix.columns) + " |",
                      "|" + "---|" * (len(information)+1)])
        for rate, row in matrix.iterrows():
            values = [f"${value:,.0f}" if value == value else "—" for value in row]
            lines.append(f"| {rate} | " + " | ".join(values) + " |")
        lines.append("")
        social[scenario] = surplus_matrix(summary, scenario, "social_surplus", rates, information).T
        social[scenario].to_csv(folder / f"social_surplus_{scenario}.csv")
    (folder / "consumer_surplus.md").write_text("\n".join(lines), encoding="utf-8")
    plot_social_surplus(social, experiment / "plots" / "social_surplus_matrix", names=names)


def plot_social_surplus(matrices, output, *, names=NAMES):
    """Render the policy matrices in millions with a shared color range."""
    data = {scenario: matrix.to_numpy(dtype=float) / 1_000_000 for scenario, matrix in matrices.items()}
    values = np.concatenate([array[np.isfinite(array)] for array in data.values()])
    norm = Normalize(values.min(), values.max()) if values.size else Normalize(0, 1)
    cmap = plt.get_cmap("Blues").with_extremes(bad="#ECEFF2")
    information_count, rate_count = next(iter(data.values())).shape
    columns = min(3, len(matrices))
    rows = (len(matrices) + columns - 1) // columns
    fig, axes = plt.subplots(rows, columns, squeeze=False, sharey=True, layout="constrained",
                             figsize=(columns * max(4.3, .85*rate_count + 1), rows * max(4.5, .56*information_count + 2.3)))
    fig.get_layout_engine().set(rect=(.015, .095, .965, .88))
    fig.suptitle("Social surplus by policy", fontsize=18, fontweight="bold", color="#243449")
    fig.supxlabel("Annual potential immigration rate", y=.055, fontsize=11)
    fig.supylabel("Tenant and landlord information score", fontsize=11)
    for ax, (scenario, matrix) in zip(axes.flat, matrices.items()):
        ax.set_title(names[scenario], fontsize=12, fontweight="bold")
        image = ax.imshow(data[scenario], aspect="auto", cmap=cmap, norm=norm)
        ax.set_xticks(range(rate_count), matrix.columns)
        ax.set_yticks(range(information_count), matrix.index)
        ax.tick_params(length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
        for (row, column), value in np.ndenumerate(data[scenario]):
            present = np.isfinite(value)
            ax.text(column, row, f"{value:,.1f}" if present else "—", ha="center", va="center",
                    color="white" if present and norm(value) > .73 else "#14273D", fontsize=10)
    for ax in list(axes.flat)[len(matrices):]:
        ax.set_visible(False)
    fig.colorbar(image, ax=list(axes.flat)[:len(matrices)], label="Millions of model dollars", shrink=.9)
    save_figure(fig, output)
