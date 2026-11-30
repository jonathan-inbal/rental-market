"""Four NYC calibration moments and comparable welfare reports from standard runs."""
from pathlib import Path

import numpy as np
import pandas as pd

from .calibration import TARGETS as NYC
from .plotting import plt, save_figure


RGB = "https://rentguidelinesboard.cityofnewyork.us/wp-content/uploads/2025/03/2025-IE-Study.pdf"
# RGB's adjusted operating cost / rental receipts in 2023 was 69.5%.
TARGETS = {key: NYC[key] for key in ("available_rental_vacancy", "recent_mover_share", "median_monthly_rent")}
TARGETS["owner_operating_margin"] = 1 - .695
SCALES = dict(zip(TARGETS, (.05, .05, 250., .10)))


def window_rows(table, first, last):
    frame = table.loc[table.month.between(first, last)].sort_values("month")
    if frame.month.tolist() != list(range(first, last + 1)):
        raise ValueError(f"Expected one record per month from {first} through {last}")
    return frame


def baseline_moments(path, first, last):
    calibration = window_rows(pd.read_csv(path/"nyc_calibration.csv"), first, last)
    accounts = window_rows(pd.read_csv(path/"monthly_surplus.csv"), first, last)
    fields = list(TARGETS)[:-1]
    if not np.isfinite(calibration[fields]).all().all():
        raise ValueError(f"Undefined calibration moment in {path}")
    revenue = accounts.gross_rental_income.sum()
    if revenue <= 0:
        raise ValueError(f"Cannot calculate an operating margin without rent in {path}")
    return {**calibration[fields].mean().to_dict(),
            "owner_operating_margin": 1 - accounts.operating_costs.sum() / revenue}


def joint_loss(moments, scales):
    return np.mean([((moments[key] - target) / scales[key])**2 for key, target in TARGETS.items()])


def welfare_row(path, matched, first, last, monthly_inflation):
    w = window_rows(pd.read_csv(path/"monthly_surplus.csv"), first, last).sum()
    m = window_rows(matched, first, last)
    forgone = 0.
    for units in pd.read_csv(path/"apartments.csv", usecols=["month","state","reserve_value"], chunksize=120000):
        used = units.loc[units.month.between(first, last) & units.state.isin(["on_market","renovating"])]
        forgone += (used.reserve_value * (1 + monthly_inflation)**used.month).sum()
    return dict(consumer_surplus=w.consumer_surplus, producer_surplus=w.producer_surplus,
                housing_social_surplus=w.social_surplus, landlord_cash_profit=w.landlord_cash_profit,
                common_price_consumer_surplus=m.common_price_consumer_surplus.sum(),
                common_price_social_surplus=m.common_price_social_surplus.sum(),
                resource_adjusted_social_surplus=w.social_surplus - w.fixed_upkeep - w.turnover_costs - forgone,
                fixed_upkeep=w.fixed_upkeep, turnover_costs=w.turnover_costs, reserve_opportunity_cost=forgone,
                opening_cohort_income_gain=m.realized_bundle_income_gain.sum(min_count=1),
                opening_cohort_unvalued_months=m.unvalued_households.sum(), resident_months=w.resident_months,
                buyout_receipts=w.get("buyout_lump_sums_received", 0.), buyouts_paid=w.buyout_payments)


def save_summary_figure(folder, report, fit):
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.5), layout="constrained")
    policies = ["Free market", "50% perpetual", "100% reset, no buyouts", "100% reset, buyouts"]
    data = report.set_index("policy").loc[["free_market","stabilized","vacancy_reset","buyout_reset"]]
    axes[0].set_yticks(range(len(policies)), policies)
    for key, label, marker in [("housing_social_surplus","Policy-specific outside rent","o"),
                               ("common_price_social_surplus","Common outside rent","s"),
                               ("resource_adjusted_social_surplus","Including resource costs","^")]:
        axes[0].scatter(data[key]/1e6, np.arange(len(data)), label=label, marker=marker)
    axes[0].set_xlabel("Cumulative surplus ($ millions)")
    axes[0].set_title("Welfare over the reporting window")
    axes[0].legend(fontsize=8)
    axes[1].barh(["Listed vacancy","Recent movers","Contract rent","Owner margin"], fit.standardized_gap, color="#477989")
    axes[1].axvline(0,color="black",linewidth=.8)
    axes[1].set_xlabel("Held-out mean minus NYC target, in loss-scale units")
    axes[1].set_title("Fit of the selected baseline")
    save_figure(fig, Path(folder)/"joint_results")
