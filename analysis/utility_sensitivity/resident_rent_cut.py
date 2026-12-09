"""Evaluate one-factor monthly utility changes on observed city resident budgets."""
import argparse
import ast
from functools import lru_cache
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from rental_abm.attachment import attachment_bonus
from rental_abm.commuting import commute_penalty
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.decisions import make_rules
from rental_abm.entities import Tenant
from rental_abm.moving_cost import moving_utility_consumption
from rental_abm.report_window import burn_in_for_run
from rental_abm.social_preferences import composition_score


@lru_cache(maxsize=4096)
def tastes(serialized):
    return ast.literal_eval(serialized)


def observe(folder, first, last, percentiles, cfg):
    first = max(first, burn_in_for_run(folder) + 1)
    e = cfg.economy
    rules = make_rules(cfg)
    fields = ["month", "status", "apartment_id", "income", "rent", "base_income", "alpha", "theta",
              "head_age", "coethnic_preference", "coethnic_share", "commute_minutes", "suburbs_affinity",
              "utility_consumption", "attachment_utility_bonus"]
    people = pd.read_csv(folder / "tenants.csv", usecols=fields)
    people = people[people.status.eq("resident") & people.month.between(first, last)]
    bands = []
    for rank in percentiles:
        low, high = people.income.quantile([(rank-1)/100, (rank+1)/100])
        bands.append(people[people.income.between(low, high)].assign(percentile=rank))
    sample = pd.concat(bands)
    units = pd.read_csv(folder / "apartments.csv", usecols=["month", "apartment_id", "quality", "neighborhood_id"])
    areas = pd.read_csv(folder / "neighborhoods.csv", usecols=["month", "neighborhood_id", "desirability"])
    monthly = pd.read_csv(folder / "monthly.csv", usecols=["month", "utility_income_reference"])
    sample = (sample.merge(units, on=["month", "apartment_id"], validate="many_to_one", how="left")
              .merge(areas, on=["month", "neighborhood_id"], validate="many_to_one", how="left")
              .merge(monthly, on="month", validate="many_to_one", how="left"))
    assert sample[["quality", "desirability", "utility_income_reference"]].notna().all().all()
    commute_city = SimpleNamespace(month=0, commute_initialized=True, apartments={
        "long": SimpleNamespace(neighborhood_id="long"), "short": SimpleNamespace(neighborhood_id="short")},
        commute_times={"long": {"work": 30.}, "short": {"work": 10.}})
    rows = []
    for r in sample.itertuples():
        y, q, d = r.income, r.quality, r.desirability
        c = rules.consumption(y, r.rent)
        assert np.isclose(c, r.utility_consumption) and r.rent >= 300
        t = Tenant("observed", y, r.alpha, tastes(r.theta), head_age=r.head_age, work_neighborhood_id="work")
        ref = r.utility_income_reference
        rules.utility.set_reference(ref, e.utility_quality_reference, {"desirability": e.utility_attribute_reference})
        def utility(cash=c, quality=q, score=d):
            return rules.utility.with_income(t, cash, quality, {"desirability": score}, y)
        base = utility()
        rent_gain = utility(cash=c+300) - base
        assert np.isclose(rent_gain, e.spending_utility_multiplier*(1-r.alpha)*np.log1p(300/c))
        commute_city.utility_income_reference = ref
        commute_gain = (commute_penalty(commute_city, t, "long", y, e)
                        - commute_penalty(commute_city, t, "short", y, e)) if r.commute_minutes > 0 else np.nan
        charge = e.tenant_moving_cost_income_share*r.base_income/e.tenant_moving_cost_months
        target = e.coethnic_target_share
        rows.append(dict(percentile=r.percentile, income=y, rent=r.rent, discretionary_spending=c,
            rent_cut=rent_gain, quality_point=utility(quality=min(e.maximum_quality, q+1))-base,
            desirability_point=utility(score=d+1)-base,
            neighborhood_income_plus_10pct=utility(score=d+e.neighborhood_income_effect*np.log1p(.1))-base,
            commute_30_to_10_workers=commute_gain, actual_attachment=r.attachment_utility_bonus,
            five_year_attachment=attachment_bonus(t, 60, 0, e),
            moving_expense_avoided=base-utility(cash=moving_utility_consumption(c, charge)),
            composition_actual_to_target=r.coethnic_preference*(target-composition_score(r.coethnic_share, target)),
            composition_quarter_to_target=r.coethnic_preference*(target-composition_score(.25, target)),
            suburbs_affinity=r.suburbs_affinity))
    return pd.DataFrame(rows)


def plot_tradeoffs(report, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    labels = {"rent_cut": "$300 monthly rent cut", "quality_point": "Quality rises one point",
              "desirability_point": "Desirability rises one point",
              "neighborhood_income_plus_10pct": "Neighborhood mean income rises 10%",
              "commute_30_to_10_workers": "Commute falls from 30 to 10 min (workers)",
              "composition_actual_to_target": "Own-group share reaches two-thirds",
              "five_year_attachment": "Retain five years of attachment",
              "moving_expense_avoided": "Avoid amortized moving expense"}
    fig, ax = plt.subplots(figsize=(9.5, 4.8), layout="constrained")
    positions = np.arange(len(labels))
    for idx, (rank, color, marker) in enumerate(zip(report.index, ["#0072B2", "#C45100", "#007D61"], ["o", "s", "^"])):
        ax.scatter(report.loc[rank, list(labels)], positions + (idx - 1) * .18,
                   label=f"{rank}th percentile", color=color, marker=marker)
    ax.set_yticks(positions, list(labels.values()))
    ax.invert_yaxis()
    ax.set_xlim(left=0)
    ax.set_xlabel("Median gain in monthly utility")
    ax.set_title("Housing tradeoffs by resident income")
    ax.grid(axis="x", alpha=.2)
    ax.legend(frameon=False)
    fig.savefig(path, dpi=190)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sweep", type=Path)
    p.add_argument("--seed", required=True, type=int)
    p.add_argument("--first", type=int, default=241)
    p.add_argument("--last", type=int, default=360)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    summary = pd.read_csv(args.sweep / "summary.csv")
    runs = summary[summary.seed.eq(args.seed) & summary.scenario.isin(["free_market", "buyout_reset"])]
    cfg = load_config(DEFAULT_CONFIG_PATH)
    obs = pd.concat([observe(args.sweep / r.run_directory, args.first, args.last, (20, 50, 80), cfg)
                     .assign(policy=r.scenario) for r in runs.itertuples()])
    by = pd.concat([obs, obs.assign(policy="pooled")]).groupby(["policy", "percentile"])
    report = by.median()
    report["resident_months"] = by.size()
    report["rent_gain_p25"] = by.rent_cut.quantile(.25)
    report["rent_gain_p75"] = by.rent_cut.quantile(.75)
    report.to_csv(args.output)
    plot_tradeoffs(report.loc["pooled"], args.output.with_suffix(".png"))
    print(report.loc["pooled"].T.round(4).to_string())
    print(report[["rent_cut", "rent_gain_p25", "rent_gain_p75"]].round(4))


if __name__ == "__main__":
    main()
