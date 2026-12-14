"""Standard saved-run figures, including rents, activity and neighborhood maps."""
from pathlib import Path
import json
import math
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator, PercentFormatter, StrMethodFormatter
import pandas as pd
from .report_window import burn_in_for_run, window_surplus
from .demographics import AGE_BANDS, GROUPS, age_band
from .config import BUYOUT_RESET_SCENARIOS, FIXED_POLICY_SHARES
from .stock_reporting import CONDITION_COHORTS, QUALITY_COUNTS, occupied_rent_by_quality, quality_statistics, renovation_activity
from .stock_reporting import is_regulated as is_regulated

COLORS = {"free_market": "#277DA8", "stabilized": "#D18028", "buyout_reset": "#7759A5", "vacancy_reset": "#936100",
          "stabilized_full": "#00776C", "buyout_reset_half": "#AD3947"}
NAMES = {"free_market": "Free market", "stabilized": "Rent stabilized", "buyout_reset": "Stabilized with buyouts", "vacancy_reset": "Vacancy resets without buyouts",
         "stabilized_full": "100% stabilized, no buyouts", "buyout_reset_half": "50% stabilized, buyouts + resets"}
UNIT_TYPE_COLORS = {
    ("buyout_reset", "stabilized"): COLORS["buyout_reset"],
    ("buyout_reset", "unregulated"): "#009E73",
    ("buyout_reset_half", "stabilized"): COLORS["buyout_reset_half"],
    ("buyout_reset_half", "unregulated"): "#536B30",
    ("stabilized", "stabilized"): COLORS["stabilized"],
    ("stabilized_full", "stabilized"): COLORS["stabilized_full"],
    ("stabilized", "unregulated"): "#CC79A7",
    ("vacancy_reset", "stabilized"): COLORS["vacancy_reset"],
    ("vacancy_reset", "unregulated"): "#34552A",
    ("free_market", "unregulated"): COLORS["free_market"],
}
QUALITY_COLUMNS = {"All apartments": "average_quality", "Stabilized": "average_quality_stabilized",
                   "Unregulated": "average_quality_unregulated"}
VACANCY_COLUMNS = {"All apartments": "market_vacancy_rate", "Stabilized": "market_vacancy_rate_stabilized",
                   "Unregulated": "market_vacancy_rate_unregulated"}
COMPOSITION_COLORS = {"A": "#277DA8", "B": "#D18028", "C": "#009E73",
                      "D": "#7759A5", "Unspecified": "#9CA3AF"}
AGE_COLORS = dict(zip(AGE_BANDS, ("#386CB0", "#F0027F", "#1B9E77", "#B75908", "#7570B3",
                                  "#A66D0A", "#9E3816", "#194E60", "#6A7731")),
                  Unspecified=COMPOSITION_COLORS["Unspecified"])


def find_runs(paths):
    found = set()
    for value in paths:
        path = Path(value)
        if path.is_file() and path.name == "monthly.csv":
            found.add(path.parent.resolve())
        elif (path / "monthly.csv").is_file():
            found.add(path.resolve())
        elif path.is_dir():
            found.update(p.parent.resolve() for p in path.rglob("monthly.csv"))
        else:
            raise FileNotFoundError(f"No run directory or monthly.csv at {path}")
    if not found:
        raise ValueError("No saved runs found")
    return sorted(found)


def axes_for(title, subtitle, titles=None, ylabels=None, footer=None):
    titles = titles or ["Market rent: average rent on new leases", "Average occupied rent by regulation status",
                        "Overall average occupied rent"]
    fig, panels = plt.subplots(len(titles), 1, figsize=(11, 10 if len(titles) == 3 else 7), sharex=True, squeeze=False)
    axes = panels[:, 0]
    fig.subplots_adjust(top=.85, bottom=.10, left=.10, right=.96, hspace=.44)
    fig.text(.10, .95, title, fontsize=20, weight="bold", color="#243449")
    fig.text(.10, .91, subtitle, fontsize=10, color="#536174")
    ylabels = ylabels or ["Rent / month"] * len(titles)
    for ax, title, ylabel in zip(axes, titles, ylabels):
        ax.set_title(title, loc="left", fontsize=12, pad=10)
        ax.set_ylabel(ylabel)
        ax.grid(alpha=.22)
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=9)
    axes[-1].set_xlabel("Simulation month")
    fig.text(.10, .025, footer or "Synthetic model output. Missing observations remain blank; new leases exclude renewals.", fontsize=9, color="#536174")
    return fig, axes


def line(ax, months, series, label, color, style="-"):
    if series.notna().any():
        ax.plot(months, series, label=label, color=color, linestyle=style, lw=1.8,
                marker="o", markersize=3)


def source_footer(fig, root):
    root = Path(root)
    metadata = next((p for p in (root/"manifest.json", root/"experiment.json") if p.is_file()), None)
    if metadata is not None:
        version = json.loads(metadata.read_text()).get("package_version", "unknown")
        fig.text(.10, .008, f"Source: {root.name} | Model v{version}", fontsize=7, color="#536174")


def finish(fig, axes, output, external_legend=False):
    for ax in axes:
        if ax.lines:
            if external_legend:
                ax.legend(fontsize=8, frameon=False, loc="center left", bbox_to_anchor=(1.01, .5))
            else:
                ax.legend(fontsize=8, frameon=False, loc="best")
        else:
            ax.text(.5, .5, "No observations in this period", ha="center", va="center", transform=ax.transAxes)
    return save_figure(fig, output)


def save_figure(fig, output, source=None):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    source_footer(fig, output.parent.parent if source is None else source)
    fig.savefig(output.with_suffix(".png"), dpi=180)
    fig.savefig(output.with_suffix(".pdf"))
    plt.close(fig)
    return output.with_suffix(".png")


def plot_run(run_dir):
    run_dir = Path(run_dir)
    frame = pd.read_csv(run_dir / "monthly.csv")
    if frame.empty:
        fig, axes = axes_for("Rental market over time", "No recorded monthly observations")
        return finish(fig, axes, run_dir / "plots" / "rents")
    scenario = frame.scenario.iloc[0]
    fig, axes = axes_for("Rental market over time", NAMES.get(scenario, scenario))
    line(axes[0], frame.month, frame.market_rent, "New leases (all regulation statuses)", "#277DA8")
    if "suburbs_rent" in frame:
        line(axes[0], frame.month, frame.suburbs_rent, "Suburbs benchmark", "#468B68", "--")
    line(axes[1], frame.month, frame.avg_rent_stabilized, "Stabilized", "#D18028")
    line(axes[1], frame.month, frame.avg_rent_unregulated, "Unregulated", "#277DA8", "--")
    line(axes[2], frame.month, frame.avg_rent_overall, "All occupied apartments", "#243449")
    output = finish(fig, axes, run_dir / "plots" / "rents")
    if {"resident_count", "immigration_candidates", "immigrant_entries"}.issubset(frame.columns):
        plot_population(frame, run_dir)
    plot_neighborhoods(run_dir)
    plot_neighborhood_compositions(run_dir)
    plot_commute_map(run_dir)
    plot_resident_income(frame, run_dir)
    quality = quality_history(frame, run_dir)
    plot_unit_history(quality, run_dir, vacancy=False)
    plot_condition_by_stock([quality], run_dir / "plots", comparison=False)
    plot_reserve_admissions([quality], run_dir / "plots", comparison=False)
    plot_rent_by_quality([rent_quality_profile(frame, run_dir)], run_dir / "plots", comparison=False)
    plot_unit_history(vacancy_history(frame, run_dir), run_dir, vacancy=True)
    if "suburbs_pricing_mode" in frame and frame.suburbs_pricing_mode.eq("median_ratio").any():
        plot_suburbs(frame,run_dir)
    if {"renovating_count", "average_quality", "renovation_costs"}.issubset(frame.columns):
        plot_renovations(frame, run_dir, quality)
        plot_renovations_by_type(quality, run_dir)
    if "mean_unit_maintenance" in frame:
        plot_market_activity(frame,run_dir)
    return output


def plot_market_activity(frame, run_dir):
    fig,axes=axes_for("Market activity, affordability and supply", "Separate transaction counts from prices and maintenance",
        titles=["New lease transactions (renewals excluded)","Monthly income, rent and maintenance","Units available to the rental market"],
        ylabels=["New leases / month","Currency / month","Units"],
        footer="A month without new leases has no transaction price. Vacancy and withdrawal follow the run’s configured listing rule.")
    line(axes[0],frame.month,frame.new_lease_count,"New leases","#277DA8")
    for col,label,color in [("mean_base_income","Mean resident base income","#468B68"),
                            ("avg_rent_overall","Mean occupied rent","#277DA8"),
                            ("mean_unit_maintenance","Mean unit maintenance","#D18028")]:
        line(axes[1],frame.month,frame[col],label,color)
    for col,label,color in [("occupied_count","Occupied","#277DA8"),("market_vacancy_count","Physically vacant active stock","#468B68"),
                            ("withdrawn_count","Withdrawn","#D18028"),("renovating_count","Renovating","#7759A5")]:
        line(axes[2],frame.month,frame[col],label,color)
    return finish(fig,axes,Path(run_dir)/"plots"/"market_activity")


def plot_population(frame, run_dir):
    fig, axes = axes_for("Population, migration and maintenance", "Household counts and realized monthly flows",
                        titles=["City residents and archived departures", "Monthly arrivals and departures",
                                "Rental receipts and maintenance costs"],
                        ylabels=["Households", "Households / month", "Currency / month"],
                        footer="Synthetic output. The suburbs source is unbounded; archived departures are frozen records.")
    departure_column = "migrated_out_count" if "migrated_out_count" in frame else "outside_count"
    departure_label = "Moved to suburbs (cumulative)" if departure_column == "migrated_out_count" else "Outside (historical model)"
    stocks = frame
    if "suburbs_exits" in frame:
        stocks = frame.copy()
        stocks[departure_column] = frame.suburbs_exits.cumsum()
        if "priced_out_exits" in frame:
            stocks["priced_out_count"] = frame.priced_out_exits.cumsum()
    for column, label, color in [("resident_count", "City residents", "#277DA8"),
                                 (departure_column, departure_label, "#D18028")]:
        line(axes[0], stocks.month, stocks[column], label, color)
    if "priced_out_count" in frame:
        line(axes[0], stocks.month, stocks.priced_out_count, "Priced out (cumulative)", "#BC4A3C")
    suburbs_exits = "suburbs_exits" if "suburbs_exits" in frame else "exits"
    for column, label, color in [("immigration_candidates", "Potential immigrants", "#7759A5"),
                                 ("immigrant_entries", "Immigrants entering city", "#277DA8"),
                                 (suburbs_exits, "Moves to suburbs", "#D18028")]:
        line(axes[1], frame.month, frame[column], label, color)
    if "priced_out_exits" in frame:
        line(axes[1], frame.month, frame.priced_out_exits, "Priced out", "#BC4A3C")
    line(axes[2], frame.month, frame.gross_rental_income, "Rental receipts", "#277DA8")
    line(axes[2], frame.month, frame.operating_costs, "Operating costs paid", "#D18028")
    return finish(fig, axes, Path(run_dir) / "plots" / "population")


def plot_renovations(frame, run_dir, quality=None):
    if quality is None:
        quality = quality_history(frame, Path(run_dir))
    fig, axes = axes_for("Housing quality and renovation", quality.policy_label.iloc[0],
                        titles=["Average apartment quality", "Apartment states", "Renovation spending"],
                        ylabels=["Quality points", "Units", "Currency / month"],
                        footer="Renovations are paid upfront; units return after construction and qualify again after the cooldown.")
    stocks = frame
    draw_unit_type_lines(axes[0], quality, QUALITY_COLUMNS)
    for column, label, color in [("active_apartment_count","On market","#277DA8"),
                                  ("withdrawn_count","Withdrawn","#D18028"),
                                  ("renovating_count","Being renovated","#7759A5")]:
        line(axes[1],stocks.month,stocks[column],label,color)
    if "unactivated_reserve_count" in stocks and stocks.unactivated_reserve_count.max() > 0:
        line(axes[1], stocks.month, stocks.unactivated_reserve_count, "Never activated", "#73757A", "--")
    line(axes[2],frame.month,frame.renovation_costs,"Upfront construction costs","#7759A5")
    return finish(fig,axes,Path(run_dir)/"plots"/"renovations")


def plot_suburbs(frame,run_dir):
    config_path = Path(run_dir) / "config_resolved.json"
    economy = json.loads(config_path.read_text())["economy"] if config_path.is_file() else {}
    fig,axes=axes_for("Suburbs pricing and city occupancy", "Nonlinear ratio to the city rent reference",
        titles=["City reference and suburban rent","Suburbs/city rent ratio","City occupancy used for pricing"],
        ylabels=["Monthly rent","Rent ratio","Occupancy (%)"],
        footer="The monthly quote uses occupancy and the city rent reference measured before tenants search.")
    for col,label,color in [("suburbs_city_rent_reference" if "suburbs_city_rent_reference" in frame else "suburbs_city_median_rent_reference","City rent reference","#277DA8"),
                            ("suburbs_rent","Suburbs quote","#7759A5")]:
        line(axes[0],frame.month,frame[col],label,color)
    line(axes[1],frame.month,frame.suburbs_target_rent_ratio,"Curve ratio","#277DA8")
    if frame.suburbs_maintenance_cost.notna().any():
        line(axes[0],frame.month,frame.suburbs_maintenance_cost,"Maintenance floor","#D18028")
        line(axes[1],frame.month,frame.suburbs_actual_rent_ratio,"Actual ratio after floor","#D18028","--")
    base = economy.get("suburbs_occupancy_base", "on_market")
    label = "Share of rental stock occupied" if base == "all_units" else "On-market occupancy"
    line(axes[2],frame.month,100*frame.suburbs_pricing_occupancy,label,"#277DA8")
    for anchor, default_occupancy, default_ratio, style in (("low", .70, 1, ":"), ("high", .95, .7, "--")):
        occupancy = 100 * economy.get(f"suburbs_ratio_occupancy_{anchor}", default_occupancy)
        ratio = economy.get(f"suburbs_ratio_at_{anchor}", default_ratio)
        axes[2].axhline(occupancy,color="gray",ls=style,label=f"{occupancy:g}% anchor ({ratio:g}×)")
    return finish(fig,axes,Path(run_dir)/"plots"/"suburbs")


def plot_surplus_comparison(run_dirs, output_dir, *, window=None):
    """Stack consumer and producer surplus over identical settlement months for every policy."""
    fields = ["consumer_surplus", "producer_surplus", "social_surplus"]
    runs = []
    for path in map(Path, run_dirs):
        history = pd.read_csv(path / "monthly.csv", usecols=["month", "scenario"])
        scenario = history.scenario.iat[0]
        runs.append((path, scenario, quality_policy_label(scenario, path, compact=True),
                     burn_in_for_run(path) + 1, int(history.month.max())))
    first = max(start for _, _, _, start, _ in runs)
    last = min(end for _, _, _, _, end in runs)
    if window is not None:
        first, last = max(first, window[0]), min(last, window[1])

    rows = []
    for path, scenario, label, _, _ in runs:
        totals = dict.fromkeys(fields, float("nan"))
        ledger = path / "monthly_surplus.csv"
        if first <= last and ledger.is_file() and set(fields).issubset(pd.read_csv(ledger, nrows=0)):
            totals = window_surplus(path, first, last)
        rows.append(dict(scenario=scenario, policy_label=label, **totals))
    grouped = pd.DataFrame(rows).groupby(["scenario", "policy_label"], sort=False)
    table = grouped[fields].mean().assign(runs=grouped.size(), runs_with_surplus=grouped.consumer_surplus.count(),
                                          first_month=first if first <= last else None,
                                          last_month=last if first <= last else None).reset_index()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    table.to_csv(output_dir / "surplus_comparison.csv", index=False)

    largest = table[fields].abs().max().max()
    scale, units = (1, "$")
    if largest >= 1e6:
        scale, units = 1e6, "$ millions"
    elif largest >= 1e3:
        scale, units = 1e3, "$ thousands"
    fig, ax = plt.subplots(figsize=(max(8, 2.2 * len(table)), 5.8))
    fig.subplots_adjust(left=.10, right=.97, top=.75, bottom=.17)
    fig.text(.10, .92, "Consumer and producer surplus by policy", fontsize=18, weight="bold", color="#243449")
    period = f"Months {first}–{last} · Cumulative surplus" if first <= last else "No shared months after the settling period"
    if table.runs.gt(1).any():
        period += " · Equal-weight mean of run totals"
    fig.text(.10, .86, period, fontsize=11, color="#465668")
    observed = table.loc[table.runs_with_surplus.gt(0)]
    consumer, producer, social = (observed[f] / scale for f in fields)
    ax.bar(observed.index, consumer, width=.58, color="#326B92", label="Consumer surplus")
    # Opposite-signed components extend on either side of zero. The diamond always marks their sum.
    ax.bar(observed.index, producer, width=.58, bottom=consumer.where(consumer * producer >= 0, 0),
           color="#E69F47", label="Producer surplus")
    ax.scatter(observed.index, social, marker="D", s=28, color="#243449", zorder=3, label="Total social surplus")
    for index, total in social.items():
        ax.annotate(f"{total:,.1f}", (index, total), xytext=(0, 7 if total >= 0 else -7),
                    textcoords="offset points", ha="center", va="bottom" if total >= 0 else "top", fontsize=9,
                    bbox=dict(facecolor="white", edgecolor="none", alpha=.85, pad=1))
    labels = []
    for row in table.itertuples():
        label = row.policy_label.replace(", ", ",\n", 1)
        if not row.runs_with_surplus:
            label += "\nNo data"
        elif row.runs_with_surplus < row.runs:
            label += f"\n{row.runs_with_surplus} of {row.runs} runs"
        labels.append(label)
    ax.set_xticks(table.index, labels)
    ax.set_xlim(-.6, len(table) - .4)
    ax.set_ylabel(f"Cumulative surplus ({units})")
    ax.axhline(0, color="#627383", linewidth=.8)
    ax.set_axisbelow(True)
    ax.grid(axis="y", alpha=.23)
    ax.spines[["top", "right"]].set_visible(False)
    ax.margins(y=.13)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=3, frameon=False, borderaxespad=0)
    return save_figure(fig, output_dir / "surplus_comparison")


def plot_displacement_comparison(frames, output_dir):
    fields = ["renovation_displacements", "priced_out_exits", "suburbs_exits"]
    keys = ["scenario", "policy_label", "month"]
    histories = []
    for frame in frames:
        if not set(fields).issubset(frame.columns):
            continue
        monthly = frame[keys + fields].sort_values("month")
        totals = monthly[fields].cumsum(skipna=False).add_prefix("cumulative_")
        histories.append(monthly.join(totals))
    if not histories:
        return
    # Average run totals at each month so a shorter run cannot contribute to later totals.
    moves = pd.concat(histories, ignore_index=True).groupby(keys, as_index=False).mean()
    moves.to_csv(output_dir / "displacement_comparison.csv", index=False)
    fig, axes = axes_for("Cumulative displacement and exits by policy",
                         "Running event counts from the first recorded month, averaged across runs of each policy",
                         titles=["Renovation displacements", "Households priced out", "Moves to suburbs"],
                         ylabels=["Cumulative events"] * 3,
                         footer="Each panel counts its own events. A household can experience more than one displacement.")
    fig.set_size_inches(13, 10)
    fig.subplots_adjust(right=.72)
    for (scenario, label), series in moves.groupby(["scenario", "policy_label"]):
        for ax, field in zip(axes, fields):
            ax.plot(series.month, series["cumulative_" + field], label=label,
                    color=COLORS.get(scenario, "gray"), linewidth=1.8)
    for ax in axes:
        ax.set_ylim(bottom=0)
    return finish(fig, axes, output_dir / "displacement_comparison", external_legend=True)


def plot_comparison(run_dirs, output_dir, *, surplus_window=None):
    columns = ["market_rent", "avg_rent_stabilized", "avg_rent_unregulated", "avg_rent_overall"]
    run_dirs = list(run_dirs)
    frames = [pd.read_csv(Path(p) / "monthly.csv") for p in run_dirs]
    for path, frame in zip(run_dirs, frames):
        frame["policy_label"] = (quality_policy_label(frame.scenario.iat[0], Path(path), compact=True)
                                 if not frame.empty else "")
    data = pd.concat(frames, ignore_index=True)
    # Equal weight per run. Missing-market months are excluded, not treated as zeros.
    keys = ["scenario", "policy_label", "month"]
    groups = data.groupby(keys)
    means = groups[columns].mean().reset_index()
    counts = groups[columns].count().add_suffix("_runs_observed").reset_index()
    summary = means.merge(counts, on=keys)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary.to_csv(output_dir / "rent_comparison.csv", index=False)
    fig, axes = axes_for("Rent-policy comparison", "Equal-weight means across supplied runs; panels use independent y-axis scales")
    fig.set_size_inches(13, 10)
    fig.subplots_adjust(right=.69)
    for (scenario, label), df in means.groupby(["scenario", "policy_label"], sort=False):
        color = COLORS.get(scenario, "gray")
        line(axes[0], df.month, df.market_rent, label, color)
        line(axes[1], df.month, df.avg_rent_stabilized, label + ": stabilized", UNIT_TYPE_COLORS.get((scenario,"stabilized"),color))
        line(axes[1], df.month, df.avg_rent_unregulated, label + ": unregulated", UNIT_TYPE_COLORS.get((scenario,"unregulated"),color), "--")
        line(axes[2], df.month, df.avg_rent_overall, label, color)
    output = finish(fig, axes, output_dir / "rents_comparison", external_legend=True)
    plot_surplus_comparison(run_dirs, output_dir, window=surplus_window)
    quality_frames = [quality_history(frame, Path(path)) for path, frame in zip(run_dirs, frames)]
    plot_quality_comparison(quality_frames, output_dir)
    plot_condition_by_stock(quality_frames, output_dir, comparison=True)
    plot_reserve_admissions(quality_frames, output_dir, comparison=True)
    plot_rent_by_quality([rent_quality_profile(frame, path) for frame, path in zip(frames, run_dirs)],
                         output_dir, comparison=True)
    vacancy_frames = [vacancy_history(frame, Path(path)) for path, frame in zip(run_dirs, frames)]
    plot_unit_comparison(vacancy_frames, output_dir, vacancy=True)
    plot_displacement_comparison(frames, output_dir)
    if not {"resident_count", "new_lease_count", "withdrawn_count"}.issubset(data.columns):
        return output
    activity = groups[["resident_count", "new_lease_count", "withdrawn_count"]].mean().reset_index()
    activity.to_csv(output_dir / "activity_comparison.csv", index=False)
    fig,axes=axes_for("Population and market activity by policy", "Equal-weight means across supplied runs",
        titles=["City residents", "New lease transactions (renewals excluded)", "Withdrawn units"],
        ylabels=["Households", "New leases / month", "Units"])
    for (scenario, label), frame in activity.groupby(["scenario", "policy_label"], sort=False):
        color=COLORS.get(scenario,"gray")
        for ax,col in zip(axes,("resident_count","new_lease_count","withdrawn_count")):
            line(ax,frame.month,frame[col],label,color)
    finish(fig,axes,output_dir/"activity_comparison")
    return output


def plot_neighborhoods(run_dir):
    """Map initial/final scores and resident incomes using the saved square cells."""
    from matplotlib.colors import Normalize
    from matplotlib.cm import ScalarMappable
    from matplotlib.patches import Rectangle
    run_dir = Path(run_dir)
    table = run_dir/'neighborhoods.csv'
    if not table.is_file():
        return None
    history = pd.read_csv(table)
    if not {"grid_x", "grid_y", "desirability", "mean_income"}.issubset(history):
        return None
    history = history.dropna(subset=["grid_x", "grid_y"])
    if history.empty:
        return None
    first_month, last_month = history.month.min(), history.month.max()
    final = history.loc[history.month.eq(last_month)]
    panels = [history.loc[history.month.eq(first_month)].to_dict('records'), final.to_dict('records')]
    fig,axes=plt.subplots(2,2,figsize=(12,10),constrained_layout=True)
    fig.suptitle('Neighborhoods at the beginning and end of the run',fontsize=18,weight='bold')
    for row,(column,title,cmap_name) in enumerate([('desirability','Desirability','YlGnBu'),
                                                ('mean_income','Mean resident monthly income','YlOrRd')]):
        values=[float(n[column]) for panel in panels for n in panel
                if n.get(column) is not None and pd.notna(n[column])]
        lo,hi=(min(values),max(values)) if values else (0,1)
        norm=Normalize(lo,hi if hi>lo else lo+1)
        cmap=plt.get_cmap(cmap_name)
        for col,panel in enumerate(panels):
            ax=axes[row,col]
            for n in panel:
                value=n.get(column)
                valid=value is not None and pd.notna(value)
                x,y=int(n['grid_x']),int(n['grid_y'])
                ax.add_patch(Rectangle((x,y),1,1,facecolor=cmap(norm(value)) if valid else '#eeeeee',
                                       edgecolor='white',linewidth=2))
                label=f'{value:,.0f}' if column=='mean_income' and valid else f'{value:.2f}' if valid else 'empty'
                text=f"{n['neighborhood_id']}\n{label}"
                if column=='desirability' and n.get('base_desirability') is not None:
                    text+=f"\n(base {n['base_desirability']:g})"
                ax.text(x+.5,y+.5,text,ha='center',va='center',fontsize=10,
                        color='white' if valid and norm(value)>.6 else '#18212c')
            width=int(final.grid_x.max())+1; height=int(final.grid_y.max())+1
            ax.set_xlim(0,width);ax.set_ylim(height,0);ax.set_aspect('equal')
            ax.set_xticks([x+.5 for x in range(width)],[str(x) for x in range(width)])
            ax.set_yticks([y+.5 for y in range(height)],[str(y) for y in range(height)])
            ax.set_title(f'Month {(first_month, last_month)[col]} — {title}')
        fig.colorbar(ScalarMappable(norm=norm,cmap=cmap),ax=axes[row,:],shrink=.8)
    return save_figure(fig, run_dir/'plots'/'neighborhoods')


def snapshot_age_band(tenant, month):
    age = tenant.get("head_age")
    # Older snapshots predate the age flag and always advanced calendar age.
    elapsed = (month - tenant.get("age_reference_month", 0))/12 if tenant.get("age_advances", True) else 0.
    return age_band(age + elapsed) if age is not None else None


def neighborhood_composition(state, dimension="group"):
    """Count actual occupied households, using leases rather than cached shares.

    Initial candidates, prospective entrants and archived departures are not
    residents. Missing legacy group labels stay visible as unspecified.
    """
    groups = (*(GROUPS if dimension == "group" else AGE_BANDS), "Unspecified")
    records = {nid: dict(neighborhood_id=nid, grid_x=n.get("grid_x"), grid_y=n.get("grid_y"),
                        resident_count=0, **{f"{dimension}_{g}_count": 0 for g in groups})
               for nid, n in state["neighborhoods"].items()}
    for aid, lease in state["leases"].items():
        tenant = state["tenants"][lease["tenant_id"]]
        group = (tenant.get("demographic_group") if dimension == "group"
                 else snapshot_age_band(tenant, state.get("month", 0)))
        if group not in groups:
            group = "Unspecified"
        row = records[state["apartments"][aid]["neighborhood_id"]]
        row["resident_count"] += 1
        row[f"{dimension}_{group}_count"] += 1
    for row in records.values():
        total = row["resident_count"]
        row.update({f"{dimension}_{g}_share": row[f"{dimension}_{g}_count"]/total if total else None for g in groups})
    return list(records.values())


def grid_positions(geography):
    """Use saved coordinates, adding display cells only where none are supplied."""
    positions = {nid: (int(x), int(y)) for nid, (x, y) in geography.items() if pd.notna(x) and pd.notna(y)}
    assigned_layout = len(positions) != len(geography)
    width = max(1, math.ceil(math.sqrt(len(geography))))
    used = set(positions.values())
    index = 0
    for nid in geography:
        if nid not in positions:
            while (index % width, index // width) in used:
                index += 1
            positions[nid] = (index % width, index // width)
            used.add(positions[nid])
    return positions, assigned_layout


def frame_grid(ax, positions):
    ax.set_xlim(min(x for x, y in positions.values()), max(x for x, y in positions.values())+1)
    ax.set_ylim(max(y for x, y in positions.values())+1, min(y for x, y in positions.values()))
    ax.set_aspect("equal")
    ax.set_frame_on(True)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)


def plot_neighborhood_compositions(run_dir, output_dir=None, *, dimensions=("group", "age")):
    """Use opening and final resident rosters, with a history fallback for archives."""
    run_dir = Path(run_dir)
    paths = [run_dir / "initial_state.json", run_dir / "final_state.json"]
    if all(p.is_file() for p in paths):
        states = [json.loads(p.read_text()) for p in paths]
        months = [state.get("month", 0) for state in states]
        panels = {d: [neighborhood_composition(state, d) for state in states] for d in dimensions}
    else:
        history = run_dir / "neighborhoods.csv"
        if not history.exists():
            return {}
        eligible = pd.read_csv(history)
        if eligible.empty:
            return {}
        months = (eligible.month.min(), eligible.month.max())
        tenants_path, units_path = run_dir/"tenants.csv", run_dir/"apartments.csv"
        if not tenants_path.is_file() or not units_path.is_file():
            return {}
        categories = {d: "demographic_group" if d == "group" else "age_band" for d in dimensions}
        def snapshots(path, columns):
            chunks = pd.read_csv(path, usecols=lambda col: col in columns, chunksize=100000, dtype={"apartment_id": str})
            return pd.concat([chunk.loc[chunk.month.isin(months)] for chunk in chunks], ignore_index=True)
        residents = snapshots(tenants_path, ["month", "apartment_id", "status", *categories.values()])
        units = snapshots(units_path, ["month", "apartment_id", "neighborhood_id"])
        residents = residents.loc[residents.status.eq("resident")].merge(units, on=["month", "apartment_id"], validate="one_to_one")
        panels = {d: _composition_from_history(eligible, months, residents, d, col) for d, col in categories.items()}
    return {d: _draw_neighborhood_composition(run_dir, output_dir, d, months, panels[d]) for d in dimensions}


def _composition_from_history(eligible, months, residents, dimension, category):
    groups = GROUPS if dimension == "group" else AGE_BANDS
    labels = residents[category].where(residents[category].isin(groups), "Unspecified") if category in residents else "Unspecified"
    counts = residents.assign(category=labels).groupby(["month", "neighborhood_id", "category"]).size()
    panels = []
    for month in months:
        panel = []
        for n in eligible.loc[eligible.month.eq(month)].itertuples():
            row = dict(neighborhood_id=n.neighborhood_id, grid_x=getattr(n, "grid_x", None), grid_y=getattr(n, "grid_y", None))
            tally = {g: int(counts.get((month, n.neighborhood_id, g), 0)) for g in (*groups, "Unspecified")}
            total = sum(tally.values())
            row["resident_count"] = total
            for g, count in tally.items():
                row[f"{dimension}_{g}_count"] = count
                row[f"{dimension}_{g}_share"] = count / total if total else None
            panel.append(row)
        panels.append(panel)
    return panels


def plot_neighborhood_composition(run_dir, output_dir=None, *, dimension="group"):
    """Render a single map and its underlying counts, also for read-only archives."""
    return plot_neighborhood_compositions(run_dir, output_dir, dimensions=(dimension,)).get(dimension)


def _draw_neighborhood_composition(run_dir, output_dir, dimension, months, panels):
    from matplotlib.patches import Circle, Patch, Rectangle

    if not any(panels):
        return None
    geography = {}
    for panel in panels:
        for row in panel:
            geography.setdefault(row["neighborhood_id"], (row["grid_x"], row["grid_y"]))
    positions, assigned_layout = grid_positions(geography)

    groups = list(GROUPS if dimension == "group" else AGE_BANDS)
    colors = COMPOSITION_COLORS if dimension == "group" else AGE_COLORS
    if any(row[f"{dimension}_Unspecified_count"] for panel in panels for row in panel):
        groups.append("Unspecified")
    fig, axes = plt.subplots(1, 2, figsize=(14, 8))
    fig.subplots_adjust(left=.05, right=.97, bottom=.19, top=.80, wspace=.15)
    title = "Neighborhood ethnic composition" if dimension == "group" else "Neighborhood age composition"
    fig.suptitle(title, y=.97, fontsize=20, weight="bold", color="#243449")
    scenario = None
    config_path = run_dir/"config_resolved.json"
    if config_path.is_file():
        scenario = json.loads(config_path.read_text())["run"]["scenario"]
    fig.text(.5, .92, NAMES.get(scenario, scenario) or "Resident households by demographic group",
             ha="center", fontsize=12, color="#536174")
    records = []
    for ax, phase, month, panel in zip(axes, ("Starting", "Final"), months, panels):
        total = sum(row["resident_count"] for row in panel)
        ax.set_title(f"{phase} · month {month}\n{total:,} resident households", fontsize=13, pad=14)
        for row in panel:
            x, y = positions[row["neighborhood_id"]]
            records.append({"phase": phase.lower(), "month": month, **row, "grid_x": x, "grid_y": y})
            ax.add_patch(Rectangle((x, y), 1, 1, facecolor="#F6F8FA", edgecolor="#CBD2DB", lw=1))
            ax.text(x+.5, y+.10, row["neighborhood_id"], ha="center", va="center", fontsize=11, weight="bold")
            center = (x+.5, y+.50)
            if row["resident_count"]:
                present = [g for g in groups if row[f"{dimension}_{g}_count"]]
                ax.pie([row[f"{dimension}_{g}_count"] for g in present], center=center, radius=.29,
                       colors=[colors[g] for g in present], startangle=90,
                       counterclock=False, normalize=True,
                       autopct=lambda percent: f"{percent:.0f}%" if percent >= 10 else "",
                       pctdistance=.62, textprops=dict(color="white", fontsize=8, weight="bold"),
                       wedgeprops=dict(edgecolor="white", linewidth=.7))
            else:
                ax.add_patch(Circle(center, .29, facecolor="white", edgecolor="#9CA3AF", linestyle="--"))
                ax.text(*center, "Empty", ha="center", va="center", fontsize=9, color="#6B7280")
            ax.text(x+.5, y+.88, f"n = {row['resident_count']:,}", ha="center", va="center", fontsize=9)
        frame_grid(ax, positions)
    handles = [Patch(facecolor=colors[g], label=f"Group {g}" if g in GROUPS else g) for g in groups]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(.5, .105), ncol=min(len(groups), 6), frameon=False, fontsize=11)
    note = "Fixed pie size; n = resident households. Vacant units and archived departures are excluded."
    if dimension == "age":
        note = "Household-head age at each snapshot. Fixed pie size; n = resident households."
    if assigned_layout:
        note += " Missing coordinates use an assigned display grid."
    fig.text(.5, .06, note, ha="center", fontsize=9, color="#536174")
    destination = Path(output_dir) if output_dir is not None else run_dir/"plots"
    destination.mkdir(parents=True, exist_ok=True)
    output = destination/("neighborhood_composition" if dimension == "group" else "neighborhood_age_composition")
    pd.DataFrame(records).to_csv(output.with_suffix(".csv"), index=False)
    return save_figure(fig, output, source=run_dir)


def plot_commute_map(run_dir):
    """One map per home neighborhood, showing times to every workplace."""
    from matplotlib.colors import Normalize
    from matplotlib.cm import ScalarMappable
    from matplotlib.patches import Rectangle

    run_dir = Path(run_dir)
    path = run_dir / "commute_times.csv"
    initial_path = run_dir / "initial_state.json"
    if not path.is_file() or not initial_path.is_file():
        return None
    times = pd.read_csv(path)
    if times.empty:
        return None
    state = json.loads(initial_path.read_text())
    positions, assigned_layout = grid_positions(
        {key: (value.get("grid_x"), value.get("grid_y")) for key, value in state["neighborhoods"].items()})
    if not positions:
        return None
    minutes = times.set_index(["home_neighborhood_id", "work_neighborhood_id"])["minutes"].to_dict()
    origins = sorted(positions, key=lambda key: (positions[key][1], positions[key][0], key))
    cols = min(3, len(origins))
    rows = math.ceil(len(origins) / cols)
    fig, axes = plt.subplots(rows, cols, figsize=(4.7*cols, 3.8*rows+1.1), squeeze=False)
    fig.subplots_adjust(left=.05, right=.90, top=.89, bottom=.08, wspace=.19, hspace=.34)
    fig.suptitle("Commute times between neighborhoods", y=.975, fontsize=20, weight="bold", color="#243449")
    fig.text(.475, .929, "Each grid shows travel from one home neighborhood to every work neighborhood",
             ha="center", fontsize=11, color="#536174")
    city_minutes = [time for (home, work), time in minutes.items() if home in positions and work in positions]
    ceiling = max(city_minutes, default=1)
    norm = Normalize(0, max(1, ceiling))
    cmap = plt.get_cmap("YlGnBu")
    for index, ax in enumerate(axes.flat):
        if index >= len(origins):
            ax.axis("off")
            continue
        home = origins[index]
        ax.set_title(f"Home: {home}", fontsize=12, weight="bold", pad=8)
        for work, (x, y) in positions.items():
            time = minutes.get((home, work))
            face = cmap(norm(time)) if time is not None else "#F1F3F5"
            ax.add_patch(Rectangle((x, y), 1, 1, facecolor=face,
                                   edgecolor="#222F3E" if home == work else "white",
                                   lw=2.0 if home == work else 1))
            label = f"{time:.1f}".rstrip("0").rstrip(".") if time is not None else "—"
            color = "white" if time is not None and norm(time) > .66 else "#232F3E"
            ax.text(x+.5, y+.5, f"{work}\n{label}", ha="center", va="center", fontsize=9, color=color)
        frame_grid(ax, positions)
    bar = fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), cax=fig.add_axes([.925, .22, .017, .55]))
    bar.set_label("Minutes")
    suburban = ", ".join(f"{work} {minutes[('suburbs', work)]:g}" for work in origins if ("suburbs", work) in minutes)
    note = "Outlined cell: home and work in the same neighborhood."
    if suburban:
        note += f"  Suburbs → work (minutes): {suburban}."
    if assigned_layout:
        note += " Missing coordinates use a display grid."
    fig.text(.05, .03, note, fontsize=8, color="#536174", wrap=True)
    return save_figure(fig, run_dir/"plots"/"commute_map")


def quality_policy_label(scenario, run_dir, *, compact=False):
    if scenario == "free_market":
        return "Free market"
    config_path = run_dir / "config_resolved.json"
    cfg = json.loads(config_path.read_text()) if config_path.is_file() else {}
    diagnostics_path = run_dir / "initialization_diagnostics.json"
    diagnostics = json.loads(diagnostics_path.read_text()) if diagnostics_path.is_file() else {}
    share = cfg.get("run", {}).get("initial_stabilized_share")
    if diagnostics.get("initial_rental_stock") and "initial_regulated_unit_count" in diagnostics:
        share = diagnostics["initial_regulated_unit_count"] / diagnostics["initial_rental_stock"]
    elif scenario in FIXED_POLICY_SHARES:
        share = FIXED_POLICY_SHARES[scenario]
    buyouts = scenario in BUYOUT_RESET_SCENARIOS and cfg.get("economy", {}).get("buyouts_enabled", True)
    resets = scenario in BUYOUT_RESET_SCENARIOS or scenario == "vacancy_reset"
    if compact:
        coverage = f"{100*share:.5g}% stabilized" if isinstance(share, (int, float)) else "Stabilized"
        terms = "buyouts + resets" if buyouts else "resets, no buyouts" if resets else "no buyouts"
        return f"{coverage}, {terms}"
    coverage = f"{100*share:.5g}% initially stabilized" if isinstance(share, (int, float)) else "Stabilized"
    turnover = "vacancy resets" if resets else "cap across vacancies"
    return f"{coverage} · {'buyouts allowed' if buyouts else 'no buyouts'} · {turnover}"


def quality_history(frame, run_dir):
    if frame.empty:
        return None
    run_dir = Path(run_dir)
    series = quality_statistics(frame, run_dir)
    if series is not None:
        scenario = frame.scenario.iat[0]
        return series.assign(scenario=scenario, policy_label=quality_policy_label(scenario, run_dir))
    return None


def rent_quality_profile(frame, run_dir):
    # This figure averages unit-months by condition, so it uses the summary window.
    frame = frame.loc[frame.month.gt(burn_in_for_run(run_dir))]
    if frame.empty:
        return None
    profile = occupied_rent_by_quality(run_dir, frame.month)
    if profile is None:
        return None
    scenario = frame.scenario.iat[0]
    return profile.assign(scenario=scenario, policy_label=quality_policy_label(scenario, Path(run_dir), compact=True),
                          first_month=frame.month.min(), last_month=frame.month.max())


def policy_curves(table):
    """Keep policy colors consistent, including comparisons with more than one coverage per scenario."""
    styles = ("-", "--", "-.", ":")
    seen = {}
    for (scenario, label), group in table.groupby(["scenario", "policy_label"], sort=False):
        index = seen.get(scenario, 0)
        yield label, group, dict(color=COLORS.get(scenario, "#536174"), ls=styles[index % len(styles)])
        seen[scenario] = index + 1


def plot_rent_by_quality(profiles, output_dir, *, comparison):
    profiles = [p for p in profiles if p is not None and not p.empty]
    if not profiles:
        return None
    data = pd.concat(profiles, ignore_index=True)
    table = data.groupby(["scenario", "policy_label", "quality_band"], as_index=False).agg(
        mean_contract_rent=("mean_contract_rent", "mean"), occupied_unit_months=("occupied_unit_months", "sum"),
        runs_observed=("mean_contract_rent", "count"), runs=("mean_contract_rent", "size"),
        first_month=("first_month", "min"), last_month=("last_month", "max"))
    output = Path(output_dir) / ("rent_by_quality_comparison" if comparison else "rent_by_quality")
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output.with_suffix(".csv"), index=False)

    same_window = data.first_month.nunique() == 1 and data.last_month.nunique() == 1
    window = (f"Simulation months {data.first_month.iat[0]}–{data.last_month.iat[0]}"
              if same_window else "Each run’s reporting window")
    fig, ax = plt.subplots(figsize=(11, 6))
    fig.subplots_adjust(left=.11, right=.96, top=.75 if comparison else .82, bottom=.17)
    fig.text(.11, .94, "Average contract rent by apartment condition", fontsize=19, weight="bold", color="#243449")
    fig.text(.11, .88, window + ("   ·   Equal weight per run within policy" if comparison else
                                 f"   ·   {data.policy_label.iat[0]}"), fontsize=10, color="#536174")
    for label, group, style in policy_curves(table):
        ax.plot(group.quality_band, group.mean_contract_rent, marker="o", markersize=5, label=label, **style)
    if comparison:
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=3, fontsize=8, frameon=False, borderaxespad=0)
    ax.set_xticks(sorted(table.quality_band.unique()))
    ax.set_xlabel("Apartment condition (nearest whole point)")
    ax.set_ylabel("Mean monthly rent")
    ax.yaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
    ax.grid(axis="y", alpha=.22)
    ax.spines[["top", "right"]].set_visible(False)
    if table.mean_contract_rent.isna().all():
        ax.text(.5, .5, "No occupied apartments in this period", ha="center", transform=ax.transAxes)
    fig.text(.11, .055, "Each occupied apartment contributes its contract rent once per month. Empty bands have no rent observation.",
             fontsize=9, color="#536174")
    return save_figure(fig, output)


def plot_reserve_admissions(frames, output_dir, *, comparison):
    measures = ["activated_reserve_count", "reserve_activations", "average_quality_admitted_reserve"]
    observed = [frame for frame in frames if frame is not None and frame.filter(items=measures).notna().any().any()]
    if not observed:
        return None
    keys = ["scenario", "policy_label", "month"]
    grouped = pd.concat(observed, ignore_index=True).groupby(keys, sort=True)[measures]
    table = grouped.mean().join(grouped.count().add_suffix("_runs_observed")).reset_index()
    output = Path(output_dir) / ("reserve_admissions_and_condition_comparison" if comparison else "reserve_admissions_and_condition")
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output.with_suffix(".csv"), index=False)

    subtitle = f"Simulation months {table.month.min()}–{table.month.max()}"
    subtitle += "   ·   Equal weight per run within policy" if comparison else f"   ·   {table.policy_label.iat[0]}"
    fig, axes = axes_for("Reserve admissions and apartment condition", subtitle,
                         titles=["Total reserve apartments admitted since simulation start", "First admissions this month",
                                 "Mean current condition of all admitted reserves"],
                         ylabels=["Apartments", "Apartments / month", "Condition points"],
                         footer="Each reserve counts once. Its condition updates when renovation finishes. The condition curve starts with the first admission.")
    fig.subplots_adjust(top=.77 if comparison else .84, bottom=.10, hspace=.52)
    legend = {}
    for label, group, style in policy_curves(table):
        caption = label.replace(" · ", "\n", 1)
        if group.activated_reserve_count.eq(0).all():
            caption += " (0 admitted)"
        for ax, column in zip(axes, measures):
            if group[column].notna().any():
                curve, = ax.plot(group.month, group[column], marker="o" if group[column].count() == 1 else None,
                                 drawstyle="steps-post" if column == "activated_reserve_count" else "default", **style)
                legend[caption] = curve
    if comparison and legend:
        fig.legend(legend.values(), legend.keys(), loc="upper center", bbox_to_anchor=(.5, .895),
                   ncol=min(3, len(legend)), frameon=False, fontsize=8)
    for ax in axes[:2]:
        top = max(1, ax.get_ylim()[1])
        ax.set_ylim(-.025 * top, top)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True, nbins=5))
    axes[2].set_ylim(-.25, max(10, axes[2].get_ylim()[1]))
    for ax in axes:
        if not ax.lines:
            ax.text(.5, .5, "No observations in this period", ha="center", transform=ax.transAxes)
    return save_figure(fig, output)


def vacancy_history(frame, run_dir):
    """Rates within active rental stock; reconstruct from unit states for older runs."""
    if frame.empty:
        return None
    columns = list(VACANCY_COLUMNS.values())
    rates = frame.set_index("month").reindex(columns=columns).astype(float)
    if not set(columns).issubset(frame):
        path = run_dir / "apartments.csv"
        fields = ["month", "state", "regulated", "occupied"]
        if path.is_file() and set(fields).issubset(pd.read_csv(path, nrows=0)):
            counts = []
            for rows in pd.read_csv(path, usecols=fields, chunksize=100_000):
                active = rows.loc[rows.month.isin(rates.index) & rows.state.eq("on_market")]
                counts.append(active.groupby(["month", "regulated"]).occupied.agg(["size", "sum"]))
            if counts:
                totals = pd.concat(counts).groupby(level=[0, 1]).sum()
                stock = totals.groupby(level="month").sum()
                recovered = (1 - stock["sum"] / stock["size"]).rename(columns[0]).to_frame()
                typed = (1 - totals["sum"] / totals["size"]).unstack("regulated")
                recovered = recovered.join(typed.rename(columns={True: columns[1], False: columns[2]}))
                rates = rates.combine_first(recovered).reindex(index=rates.index, columns=columns)
        elif columns[0] not in frame:
            return None
    scenario = frame.scenario.iat[0]
    return rates.reset_index().assign(scenario=scenario, policy_label=quality_policy_label(scenario, run_dir))


def draw_unit_type_lines(ax, series, columns):
    """Only repeat a type's mean as a separate overall curve when it adds information."""
    scenario = series.scenario.iloc[0]
    overall = series[columns["All apartments"]]
    types = [(name, col) for name, col in list(columns.items())[1:]
             if col in series and series[col].notna().any()]
    single = len(types) == 1 and overall.equals(series[types[0][1]])
    for label, column in types:
        color = UNIT_TYPE_COLORS.get((scenario, label.lower()), COLORS.get(scenario, "gray"))
        ax.plot(series.month, series[column], color=color, ls="--" if label == "Unregulated" and not single else "-",
                lw=2, marker="o" if series[column].count() == 1 else None,
                label=f"{label} apartments" + (" (all units)" if single else ""))
    if not single and overall.notna().any():
        ax.plot(series.month, overall, color="#243449", lw=2.5, ls=":" if types else "-",
                marker="o" if overall.count() == 1 else None, label="All apartments")


def unit_type_figure(series, output, *, comparison, vacancy):
    groups = list(series.groupby(["scenario", "policy_label"], sort=False))
    metric = "Physical vacancy of active rentals" if vacancy else "Average apartment quality"
    title = metric + (" by policy and apartment type" if comparison else " by apartment type")
    subtitle = f"Simulation months {series.month.min()}–{series.month.max()}"
    if comparison:
        subtitle += "   ·   Equal weight per run within each policy"
    fig, axes = axes_for(title, subtitle, titles=[label for (_, label), _ in groups],
                         ylabels=["Physically vacant share" if vacancy else "Quality points"] * len(groups),
                         footer=("Vacant / active rentals within each type. Withdrawn, renovating and never-admitted units are excluded."
                                 if vacancy else "Each admitted apartment counts once, including vacant, withdrawn and renovating units. Reserves enter at admission."))
    fig.set_size_inches(12, 3.1 + 2.15 * len(groups))
    fig.subplots_adjust(right=.74, hspace=.45)
    for ax, (_, group) in zip(axes, groups):
        if ax is not axes[0]:
            ax.sharey(axes[0])
        draw_unit_type_lines(ax, group.sort_values("month"), VACANCY_COLUMNS if vacancy else QUALITY_COLUMNS)
    if vacancy:
        axes[0].yaxis.set_major_formatter(PercentFormatter(1))
        axes[0].set_ylim(bottom=0, top=min(1, max(.05, axes[0].get_ylim()[1])))
    return finish(fig, axes, output, external_legend=True)


def plot_quality_history(frame, run_dir):
    return plot_unit_history(quality_history(frame, run_dir), run_dir, vacancy=False)


def plot_unit_history(series, run_dir, *, vacancy):
    if series is None:
        return None
    output = run_dir / "plots" / ("vacancy_by_unit_type" if vacancy else "quality_by_unit_type")
    output.parent.mkdir(parents=True, exist_ok=True)
    columns = VACANCY_COLUMNS if vacancy else QUALITY_COLUMNS
    series[["month", *columns.values(), "scenario", "policy_label"]].to_csv(output.with_suffix(".csv"), index=False)
    return unit_type_figure(series, output, comparison=False, vacancy=vacancy)


def plot_quality_comparison(frames, output_dir):
    return plot_unit_comparison(frames, output_dir, vacancy=False)


def plot_unit_comparison(frames, output_dir, *, vacancy):
    observed = [frame if "policy_label" in frame else frame.assign(policy_label=frame.scenario.replace(NAMES))
                for frame in frames if frame is not None and not frame.empty]
    if not observed:
        return None
    columns = list((VACANCY_COLUMNS if vacancy else QUALITY_COLUMNS).values())
    keys = ["scenario", "policy_label", "month"]
    grouped = pd.concat(observed, ignore_index=True).groupby(keys, sort=False)[columns]
    means = grouped.mean().reset_index()
    output = output_dir / ("vacancy_comparison" if vacancy else "quality_comparison")
    means.merge(grouped.count().add_suffix("_runs_observed").reset_index(), on=keys).to_csv(
        output.with_suffix(".csv"), index=False)
    return unit_type_figure(means, output, comparison=True, vacancy=vacancy)


def plot_condition_by_stock(frames, output_dir, *, comparison):
    """Compare the same original units, homes in use and the reserves admitted to date."""
    quality = list(CONDITION_COHORTS.values())
    sizes = [QUALITY_COUNTS[column] for column in quality]
    observed = [frame for frame in frames if frame is not None and not frame.empty]
    if not any(frame.filter(items=quality + sizes).notna().any().any() for frame in observed):
        return None
    keys = ["scenario", "policy_label", "month"]
    output = Path(output_dir) / ("condition_by_stock_comparison" if comparison else "condition_by_stock")
    output.parent.mkdir(parents=True, exist_ok=True)
    table = pd.concat(observed, ignore_index=True).reindex(columns=keys + quality + sizes)
    if comparison:
        groups = table.groupby(keys, sort=False)
        table = groups[quality + sizes].mean().join(groups[quality].count().add_suffix("_runs_observed"))
        table = table.join(groups.size().rename("runs")).reset_index()
    table.to_csv(output.with_suffix(".csv"), index=False)

    subtitle = f"Simulation months {table.month.min()}–{table.month.max()}"
    subtitle += "   ·   Equal weight per run within policy" if comparison else f"   ·   {table.policy_label.iat[0]}"
    footer = "Original and admitted reserve stock include withdrawn and renovating units. Occupied homes come from either group."
    if not comparison and table.activated_reserve_count.eq(0).all():
        footer += "\nThis run has no admitted reserves during the reporting period."
    fig, axes = axes_for("Apartment condition by stock and policy" if comparison else "Apartment condition by stock",
                         subtitle, titles=list(CONDITION_COHORTS) if comparison else ["Mean physical condition"],
                         ylabels=["Condition points"] * (len(quality) if comparison else 1), footer=footer)
    if comparison:
        policies = list(policy_curves(table))
        legend = {}
        for ax in axes[1:]:
            ax.sharey(axes[0])
        for label, group, style in policies:
            values = group.sort_values("month")
            for ax, column in zip(axes, quality):
                if values[column].notna().any():
                    curve, = ax.plot(values.month, values[column], marker="o" if values[column].count() == 1 else None, **style)
                    legend[label.replace(" · ", "\n", 1)] = curve
        # Reserve space once for the policy legend across the three aligned panels.
        legend_rows = max(1, math.ceil(len(legend) / 3))
        fig.set_size_inches(11, 9 + .55 * legend_rows)
        fig.subplots_adjust(top=.85 - .045 * legend_rows, right=.95, hspace=.48)
        if legend:
            fig.legend(legend.values(), legend.keys(), loc="upper center", bbox_to_anchor=(.51, .90),
                       ncol=min(3, len(legend)), frameon=False, fontsize=9)
        for ax, column in zip(axes, quality):
            empty = [label for label, group, _ in policies if group[QUALITY_COUNTS[column]].eq(0).all()]
            if not ax.lines:
                ax.text(.5, .5, "No condition observations in this period", ha="center", transform=ax.transAxes)
            elif empty:
                ax.text(.99, .04, "No units in this group for " + " / ".join(empty), ha="right",
                        fontsize=8, color="#536174", transform=ax.transAxes, wrap=True,
                        bbox=dict(facecolor="white", alpha=.85, edgecolor="none", pad=1))
        return save_figure(fig, output)
    fig.set_size_inches(11, 6)
    fig.subplots_adjust(top=.78, bottom=.18)
    for (label, column), color in zip(CONDITION_COHORTS.items(), ("#243449", "#277DA8", "#D18028")):
        if table[column].notna().any():
            axes[0].plot(table.month, table[column], color=color, label=label,
                         marker="o" if table[column].count() == 1 else None)
    return finish(fig, axes, output)


def plot_renovations_by_type(frame, run_dir, *, output_dir=None):
    run_dir = Path(run_dir)
    table = renovation_activity(frame, run_dir)
    if table is None:
        return None
    scenario = frame.scenario.iat[0]
    fig, axes = axes_for("Renovations by unit type", quality_policy_label(scenario, run_dir),
                         titles=["Projects started each month", "Cumulative sum of monthly starts per 100 admitted units"],
                         ylabels=["Projects", "Starts per 100 units"],
                         footer="Each month's denominator includes original and admitted reserve units of that type. Starts accumulate from the first reported month.")
    for unit_type, rows in table.groupby("unit_type", sort=False):
        color = UNIT_TYPE_COLORS.get((scenario, unit_type), COMPOSITION_COLORS["A"])
        for axis, column in zip(axes, ("starts", "starts_per_100_units")):
            line(axis, rows.month, rows[column], unit_type.capitalize(), color, "--" if unit_type == "unregulated" else "-")
    output = (Path(output_dir) if output_dir is not None else run_dir / "plots") / "renovations_by_unit_type"
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output.with_suffix(".csv"), index=False)
    return finish(fig, axes, output)


def resident_income_history(run_dir, scenario):
    """Recover resident incomes and effective regulation from new or archived logs."""
    tenant_path = run_dir / "tenants.csv"
    if not tenant_path.is_file():
        return None
    columns = set(pd.read_csv(tenant_path, nrows=0).columns)
    mandatory = {"month", "status", "apartment_id", "income"}
    if not mandatory.issubset(columns):
        return None
    selected = mandatory | {"base_income", "demographic_group", "regulated"}
    tenants = pd.read_csv(tenant_path, usecols=selected & columns, dtype={"apartment_id": str})
    tenants = tenants.loc[tenants.status.eq("resident") & tenants.apartment_id.notna()].copy()
    if "base_income" not in tenants:
        tenants["base_income"] = tenants.income
    if "demographic_group" not in tenants:
        tenants["demographic_group"] = None
    if "regulated" not in tenants:
        units_path = run_dir / "apartments.csv"
        if units_path.is_file() and {"month", "apartment_id", "regulated"}.issubset(pd.read_csv(units_path, nrows=0).columns):
            units = pd.read_csv(units_path, usecols=["month", "apartment_id", "regulated"], dtype={"apartment_id": str})
            tenants = tenants.merge(units, how="left", on=["month", "apartment_id"], validate="many_to_one")
        else:
            tenants["regulated"] = None
    return tenants


def plot_resident_income(frame, run_dir):
    run_dir = Path(run_dir)
    scenario = frame.scenario.iloc[0]
    tenants = resident_income_history(run_dir, scenario)
    if tenants is None:
        return None
    fig, axes = axes_for("Resident household income", NAMES.get(scenario, scenario),
                         titles=["Mean total income by demographic group", "Mean total income by current unit type"],
                         ylabels=["Income / month", "Income / month"],
                         footer="Total income includes active buyout payments. Only residents enter the averages.")
    months = pd.Index(frame.month, name="month").unique()
    groups = tenants.demographic_group.where(tenants.demographic_group.isin(GROUPS), "Unspecified")
    unit_types = tenants.regulated.map({"True": "stabilized", "False": "unregulated", True: "stabilized", False: "unregulated"})
    tables = []
    for axis, dimension, series in zip(axes, ("group", "unit_type"), (groups, unit_types)):
        for group, records in tenants.groupby(series, sort=True):
            stats = records.groupby("month").agg(resident_count=("income", "size"),
                                                  mean_total_income=("income", "mean"),
                                                  mean_base_income=("base_income", "mean")).reindex(months)
            stats["resident_count"] = stats.resident_count.fillna(0).astype(int)
            stats.insert(0, "category", group)
            stats.insert(0, "dimension", dimension)
            tables.append(stats.reset_index())
            label = f"Group {group}" if group in GROUPS else group.capitalize()
            color = COMPOSITION_COLORS[group] if dimension == "group" else UNIT_TYPE_COLORS.get((scenario, group), "#243449")
            line(axis, months, stats.mean_total_income, label, color, "--" if group == "unregulated" else "-")
    output = run_dir/"plots"/"resident_income"
    output.parent.mkdir(parents=True, exist_ok=True)
    columns = ["month", "dimension", "category", "resident_count", "mean_total_income", "mean_base_income"]
    (pd.concat(tables) if tables else pd.DataFrame(columns=columns)).to_csv(output.with_suffix(".csv"), index=False)
    return finish(fig, axes, output)
