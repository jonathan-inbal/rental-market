"""Evaluate controlled tradeoffs and saved menus without advancing the model."""
import argparse
import ast
import json
from pathlib import Path
from math import expm1, log
from types import SimpleNamespace
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from rental_abm.social_preferences import composition_score
from rental_abm.attachment import attachment_bonus
from rental_abm.commuting import commute_penalty
from rental_abm.config import load_config, load_saved_config
from rental_abm.decisions.utility import IncomeSensitiveUtility, QualityCurve, income_budget
from rental_abm.entities import Tenant
from rental_abm.moving_cost import move_surcharge, moving_utility_consumption


INCOME_EXPONENTS = (0., .5, 1.)


def equivalent_premium(consumption, utility_gain, spending_coefficient):
    return -consumption * expm1(-utility_gain / spending_coefficient)


def controlled_trades(economy):
    mean_income, reference_rent = 6000, 2500
    utility = IncomeSensitiveUtility(economy.income_preference_sensitivity, economy.spending_utility_multiplier,
                                     QualityCurve.from_settings(vars(economy)))
    utility.set_reference(mean_income, 1.0, {"desirability": 4.0})
    commuting = SimpleNamespace(
        month=60, displaced_sources={}, current_mean_income=mean_income, commute_initialized=True,
        apartments={str(minutes): SimpleNamespace(neighborhood_id=str(minutes)) for minutes in (10, 30, 60, 90)},
        commute_times={str(minutes): {"work": minutes} for minutes in (10, 30, 60, 90)})
    rows = []
    for income in (4000, 6000, 10000):
        tenant = Tenant("example", income, .35, {"desirability": .45}, apartment_id="60", head_age=45.0,
                        work_neighborhood_id="work", coethnic_preference=.3)
        spending = income_budget(income, reference_rent, fixed_expenses=economy.monthly_nonhousing_expenses)
        coefficient = economy.spending_utility_multiplier * (1 - tenant.alpha)
        baseline = utility.with_income(tenant, spending, 5, {"desirability": 5}, income)
        for improvement, quality, desirability in (
            ("Quality 5 → 6", 6, 5), ("Quality 5 → 8", 8, 5),
            ("Neighborhood income +10% vs city", 5, 5 + economy.neighborhood_income_effect*log(1.1)),
            ("Neighborhood desirability +1 point", 5, 6)):
            gain = utility.with_income(tenant, spending, quality, {"desirability": desirability}, income) - baseline
            rows.append((improvement, income, spending, gain, equivalent_premium(spending, gain, coefficient), "Monthly"))
        for slower, faster in ((60, 30), (90, 30), (60, 10)):
            gain = (commute_penalty(commuting, tenant, str(slower), income, economy)
                    - commute_penalty(commuting, tenant, str(faster), income, economy))
            rows.append((f"Commute {slower} → {faster} min", income, spending, gain,
                         equivalent_premium(spending, gain, coefficient), "Monthly"))
        target = economy.coethnic_target_share
        composition_gain = composition_score(.5, target) - composition_score(.25, target)
        for label, gain in (
            ("Same-group share 25% → 50%", tenant.coethnic_preference * composition_gain),
            ("5 years of attachment at age 50", attachment_bonus(tenant, 60, 60, economy)),
            ("Suburban affinity +1 point", 1.0),
        ):
            rows.append((label, income, spending, gain, equivalent_premium(spending, gain, coefficient), "Monthly"))

        discounts = [(1+economy.monthly_discount_rate)**(-k-1) for k in range(economy.horizon)]
        attachment_gain = sum((attachment_bonus(tenant, 60+k, 60+k, economy)
                               - attachment_bonus(tenant, k, 60+k, economy))*discount
                              for k, discount in enumerate(discounts)) / sum(discounts)
        _, moving_charge = move_surcharge(commuting, tenant, economy)
        moving_gain = (coefficient * log(spending / moving_utility_consumption(spending, moving_charge))
                       * sum(discounts[:economy.tenant_moving_cost_months]) / sum(discounts))
        for label, gain in (("Keep 5 years of tenure", attachment_gain),
                            ("Avoid moving expense", moving_gain)):
            rows.append((label, income, spending, gain, equivalent_premium(spending, gain, coefficient),
                         "36-month forecast"))
    return pd.DataFrame(rows, columns=["change", "income", "discretionary_spending", "utility_gain",
                                      "monthly_rent_equivalent", "basis"])


def menu_diagnostics(experiment, months, source, sample_size):
    summary = pd.read_csv(experiment / "summary.csv")
    chosen = summary.loc[summary.immigration_rate.eq(.05) & summary.information_score.eq(.5)]
    rows = []
    for run in chosen.itertuples(index=False):
        folder = experiment / run.run_directory
        economy = load_saved_config(folder).economy
        city = json.loads((folder/"initial_state.json").read_text())
        curve = QualityCurve.from_settings(vars(economy), city.get("quality_income_ratios"), city.get("commute_times"))
        benchmark = city["outside_benchmark"]
        neighborhoods = pd.read_csv(folder/"neighborhoods.csv")
        monthly = pd.read_csv(folder/"monthly.csv").set_index("month")
        units = pd.read_csv(folder/"apartments.csv", usecols=[
            "month", "apartment_id", "neighborhood_id", "quality", "state", "occupied", "reserved",
            "available_from", "asking_rent"])
        tenants = pd.read_csv(folder/"tenants.csv", usecols=lambda key: key in [
            "month", "status", "apartment_id", "work_neighborhood_id", "base_income", "income", "alpha", "theta",
            "demographic_group", "coethnic_preference", "quality_center_offset"])
        for month in months:
            loc = neighborhoods[neighborhoods.month.eq(month)].set_index("neighborhood_id")
            stock = units[units.month.eq(month)]
            available = stock.loc[stock.state.eq("on_market") & ~stock.occupied & ~stock.reserved
                                  & stock.available_from.le(month) & stock.asking_rent.notna()]
            residents = tenants.loc[tenants.month.eq(month) & tenants.status.eq("resident")]
            if residents.empty or available.empty:
                continue
            residents = residents.sample(n=min(sample_size, len(residents)), random_state=753+month)
            reference_income = monthly.get("utility_income_reference", monthly.city_mean_income).loc[month]
            home_neighborhoods = stock.set_index("apartment_id").neighborhood_id
            quality_floor = min(stock.quality.min(), benchmark["quality"])
            neighborhood_floor = min(loc.desirability.min(), benchmark["attributes"]["desirability"])
            if economy.utility_quality_reference is not None:
                quality_floor, neighborhood_floor = economy.utility_quality_reference, economy.utility_attribute_reference
            ask = available.asking_rent.to_numpy()
            area = available.neighborhood_id.to_numpy()
            q = available.quality.to_numpy()
            desirability = np.maximum(0, loc.loc[area].desirability.to_numpy() - neighborhood_floor)
            for tenant in residents.itertuples(index=False):
                spending = income_budget(tenant.income, ask, fixed_expenses=economy.monthly_nonhousing_expenses)
                affordable = spending > 0
                if affordable.sum() < 2:
                    continue
                neighborhood = home_neighborhoods[tenant.apartment_id]
                commute = np.array([city["commute_times"][name][tenant.work_neighborhood_id] for name in area])
                relative_income = tenant.income/reference_income
                income_weight = relative_income**economy.income_preference_sensitivity
                commute_scale = economy.commute_utility_strength*commute/60
                same = area == neighborhood
                total = loc.loc[area].resident_count.to_numpy() - same
                group = tenant.demographic_group
                weights = economy.demographics["pop_dist"]
                prior = weights["ABCD".index(group)] / sum(weights)
                matching = loc.loc[area, f"group_{group}_count"].to_numpy() - same
                share = np.divide(matching, total, out=np.full(len(area), prior), where=total > 0)
                components = {
                    "spending": economy.spending_utility_multiplier * (1-tenant.alpha) * np.log(spending[affordable]),
                    "quality": (curve.contribution(q, tenant.alpha, tenant.quality_center_offset, relative_income)
                                if curve else income_weight*tenant.alpha*np.maximum(0, np.log(q/quality_floor)))[affordable],
                    "desirability": (income_weight*ast.literal_eval(tenant.theta)["desirability"]*desirability)[affordable],
                    "commute": (-(1-tenant.alpha)*commute_scale/(1+commute_scale)*
                                np.log1p(economy.commute_income_sensitivity*relative_income))[affordable],
                    "coethnic": (tenant.coethnic_preference*composition_score(share, economy.coethnic_target_share))[affordable],
                }
                score = sum(components.values())
                winner = int(np.argmax(score))
                prices = ask[affordable]
                chosen_premium = prices[winner] - prices.min()
                other_winners = {key: score[winner] > score[int(np.argmax(score-term))] + 1e-9
                                 for key, term in components.items()}
                ranges = {f"{key}_utility_range": np.ptp(term) for key, term in components.items()}
                lower_beta = score - .5*components["spending"]
                higher_beta = score + .5*components["spending"]
                housing_premium = components["desirability"] if curve else components["quality"] + components["desirability"]
                selected_quality = available.quality.to_numpy()[affordable]
                income_scaling = {}
                for exponent in INCOME_EXPONENTS:
                    adjustment = relative_income**(exponent-economy.income_preference_sensitivity)
                    alternative = int(np.argmax(score + (adjustment-1)*housing_premium))
                    suffix = f"{exponent:g}"
                    income_scaling[f"rent_premium_gamma_{suffix}"] = prices[alternative] - prices.min()
                    income_scaling[f"quality_gamma_{suffix}"] = selected_quality[alternative]
                    income_scaling[f"best_option_changes_gamma_{suffix}"] = score[winner] > score[alternative] + 1e-9
                rows.append(dict(source=source, scenario=run.scenario, month=month, income=tenant.income,
                                 relative_income=relative_income, affordable_options=len(score),
                                 picked_cheapest=np.isclose(chosen_premium, 0, atol=1e-8),
                                 best_premium_over_cheapest=chosen_premium,
                                 cheaper_rent_wins_if_beta_1=np.isclose(prices[np.argmax(lower_beta)], prices.min()),
                                 cheaper_rent_wins_if_beta_3=np.isclose(prices[np.argmax(higher_beta)], prices.min()),
                                 best_option_changes_if_beta_1=score[winner] > score[np.argmax(lower_beta)] + 1e-9,
                                 **{f"changes_without_{key}": result for key, result in other_winners.items()},
                                 **ranges, **income_scaling))
    return pd.DataFrame(rows)


def income_scaling_trades(economy):
    city_income = 6000
    expenses = economy.monthly_nonhousing_expenses
    rows = []
    for exponent in INCOME_EXPONENTS:
        utility = IncomeSensitiveUtility(exponent, economy.spending_utility_multiplier, QualityCurve.from_settings(vars(economy)))
        utility.set_reference(city_income, 1.0, {"desirability": 4.0})
        for income in range(3000, 12001, 100):
            tenant = Tenant("example", income, .35, {"desirability": .45})
            k = economy.spending_utility_multiplier * (1-tenant.alpha)
            for rent_rule, rent in (("Fixed rent", 2500), ("Fixed rent share", income*2500/city_income)):
                spending = income_budget(income, rent, fixed_expenses=expenses)
                baseline = utility.with_income(tenant, spending, 5, {"desirability": 5}, income)
                for name, quality, desirability in (
                    ("Apartment quality 5 → 6", 6, 5),
                    ("Neighborhood mean income +10%", 5, 5 + economy.neighborhood_income_effect*log(1.1)),
                ):
                    gain = utility.with_income(tenant, spending, quality, {"desirability": desirability}, income) - baseline
                    premium = equivalent_premium(spending, gain, k)
                    rows.append(dict(income_exponent=exponent, improvement=name, rent_rule=rent_rule, income=income,
                                     rent=rent, spending=spending, utility_gain=gain,
                                     monthly_rent_premium=premium, share_of_discretionary_spending=premium/spending))
    return pd.DataFrame(rows)


def summarize_income_scaling(menus):
    groups = pd.cut(menus.relative_income, [0, .75, 1.25, np.inf],
                    labels=["At most 75% of city mean", "75–125% of city mean", "Above 125% of city mean"])
    rows = []
    for label, group in menus.groupby(groups, observed=True):
        for exponent in INCOME_EXPONENTS:
            suffix = f"{exponent:g}"
            premium = group[f"rent_premium_gamma_{suffix}"]
            rows.append(dict(income_group=label, income_exponent=exponent, comparisons=len(group),
                             median_premium_above_cheapest=premium.median(),
                             share_within_200_of_cheapest=premium.le(200).mean(),
                             mean_quality=group[f"quality_gamma_{suffix}"].mean(),
                             changed_winner_share=group[f"best_option_changes_gamma_{suffix}"].mean()))
    return pd.DataFrame(rows)


def plot_income_scaling(trades, output):
    matched = trades[trades.rent_rule.eq("Fixed rent share")]
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.8), sharex=True, sharey=True, layout="constrained")
    fig.get_layout_engine().set(rect=(.015, .12, .965, .85))
    for ax, (improvement, group) in zip(axes, matched.groupby("improvement", sort=False)):
        for (exponent, points), color in zip(group.groupby("income_exponent"), ("#488C74", "#286187", "#7967A9")):
            label = "Current exponent 1" if exponent == 1 else f"Exponent {exponent:g}"
            ax.plot(points.income, points.monthly_rent_premium, color=color, label=label, linewidth=2)
        ax.axvline(6000, color="#76879A", linewidth=1, linestyle="--")
        ax.set_title(improvement, loc="left", fontweight="bold", fontsize=11)
        ax.xaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
        ax.yaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
        ax.grid(alpha=.23)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].legend(frameon=False)
    fig.supxlabel("Household monthly income", y=.086, fontsize=11)
    fig.supylabel("Equivalent extra monthly rent", fontsize=11)
    fig.suptitle("How income scales willingness to pay for housing", fontsize=17, fontweight="bold", color="#243449")
    fig.text(.03, .035, "Each household starts at 41.7% of income spent on rent and pays $300 in fixed expenses. City mean income is $6,000.",
             fontsize=9, color="#35495D", parse_math=False)
    fig.savefig(output/"income_preference_scaling.png", dpi=180)
    fig.savefig(output/"income_preference_scaling.pdf")
    plt.close(fig)


def plot_trades(trades, output):
    displayed = ["Quality 5 → 6", "Quality 5 → 8", "Neighborhood income +10% vs city",
                 "Neighborhood desirability +1 point", "Commute 60 → 30 min",
                 "Commute 60 → 10 min", "Same-group share 25% → 50%",
                 "Keep 5 years of tenure", "Avoid moving expense"]
    table = trades.pivot(index="change", columns="income", values="monthly_rent_equivalent").loc[displayed]
    fig, ax = plt.subplots(figsize=(11, 6.6), layout="constrained")
    fig.get_layout_engine().set(rect=(.015, .09, .965, .86))
    colors = ["#488C74", "#286187", "#7967A9"]
    locations = np.arange(len(table))
    for index, (income, color) in enumerate(zip(table.columns, colors)):
        ax.barh(locations + (index-1)*.22, table[income], height=.2, color=color, label=f"${income:,.0f} income")
    ax.set_yticks(locations, table.index)
    ax.invert_yaxis()
    ax.set_xlabel("Equivalent additional rent per month")
    ax.xaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
    ax.set_axisbelow(True)
    ax.grid(axis="x", alpha=.23)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.legend(frameon=False, loc="lower right")
    fig.suptitle("How much rent offsets each housing benefit?", fontsize=19, fontweight="bold", color="#243449")
    fig.text(.03, .062, "Starting rent $2,500; city mean income $6,000; fixed expenses $300; same preferences in all three profiles.",
             fontsize=10, color="#35495D")
    fig.text(.03, .035, "Tenure and moving expense use the 36-month forecast. Other bars use one month's utility.",
             fontsize=9, color="#35495D")
    fig.savefig(output/"monthly_rent_tradeoffs.png", dpi=180)
    fig.savefig(output/"monthly_rent_tradeoffs.pdf")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--short-experiment", type=Path)
    parser.add_argument("--long-experiment", type=Path, required=True)
    args = parser.parse_args()
    output = Path(__file__).resolve().parent
    economy = load_config(ROOT/"configs/city_900_units_540_households_360_months.toml").economy
    trades = controlled_trades(economy)
    trades.to_csv(output/"controlled_tradeoffs.csv", index=False)
    plot_trades(trades, output)
    menus = [menu_diagnostics(args.long_experiment, (60, 120, 240, 360), "archived 360-month runs", 200)]
    if args.short_experiment:
        menus.append(menu_diagnostics(args.short_experiment, (1, 12), "current 12-month checks", 200))
    menus = pd.concat(menus, ignore_index=True)
    menus.to_csv(output/"saved_listing_sensitivity.csv", index=False)
    scaling = income_scaling_trades(economy)
    scaling.to_csv(output/"income_scaling_tradeoffs.csv", index=False)
    summarize_income_scaling(menus).to_csv(output/"income_scaling_listing_summary.csv", index=False)
    plot_income_scaling(scaling, output)


if __name__ == "__main__":
    main()
