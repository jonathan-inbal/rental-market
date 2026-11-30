"""Reproduce the review tables from the archived reserve-supply sweep."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
SWEEP = PROJECT / "save/policy_sweep_900_20261119T002516_546864Z"
WINDOW = slice(240, 360)


def records(path, name):
    return pd.read_csv(path / name).set_index("month")


def reserve_cost(path):
    """Conditional on alternative use resuming when an admitted unit withdraws."""
    fields = ["month", "state", "reserve_value"]
    total = 0.0
    for units in pd.read_csv(path / "apartments.csv", usecols=fields, chunksize=120000):
        used = units.month.between(WINDOW.start, WINDOW.stop) & units.state.isin(["on_market", "renovating"])
        total += units.loc[used, "reserve_value"].sum()
    return total


def index_composition(state, monthly):
    new = pd.DataFrame(state["rental_history"])
    new = new.loc[new.market_priced.eq(True)].assign(renewal=False)
    renewals = pd.DataFrame(state["renewal_history"])
    records = pd.concat([new, renewals.loc[~renewals.regulated].assign(renewal=True)])
    records["standard_rent"] = records.rent * (5 / records.quality) ** 0.5
    shares, new_only_quotes = [], []
    for month, row in monthly.iterrows():
        observed = records.loc[records.month.between(month - 12, month - 1)]
        if observed.empty:
            continue
        assert np.isclose(observed.standard_rent.median(), row.suburbs_city_median_rent_reference)
        shares.append(observed.renewal.mean())
        new_rents = observed.loc[~observed.renewal, "standard_rent"]
        if len(new_rents):
            new_only_quotes.append(new_rents.median() * row.suburbs_target_rent_ratio)
    return np.mean(shares), np.mean(new_only_quotes), len(new_only_quotes)


def buyout_reletting(path, state):
    """Follow each bought-out source to its next lease with at least 60 months of follow-up."""
    offers, deals = {}, []
    leases = pd.DataFrame(state["rental_history"]).sort_values("month")
    by_unit = {unit: group for unit, group in leases.groupby("apartment_id")}
    with (path / "events.jsonl").open("rb") as events:
        for line in events:
            if b'"buyout_offered"' in line:
                event = json.loads(line)
                offers[event["month"], event["tenant_id"]] = event
            elif b'"buyout_completed"' in line:
                event = json.loads(line)
                month = event["month"]
                if month > 300:
                    continue
                offer = offers[month, event["tenant_id"]]
                future = by_unit.get(event["source_id"], leases.iloc[:0])
                future = future.loc[future.month.ge(month)]
                achieved = future.iloc[0] if len(future) else None
                deals.append(dict(renewal=offer["renewal_rent"], expected=offer["market_rent_estimate"],
                                  achieved=achieved.rent if achieved is not None else np.nan,
                                  wait=achieved.month-month if achieved is not None else np.nan))
    deals = pd.DataFrame(deals)
    observed = deals.dropna()
    return dict(deals_to_month_300=len(deals), relettings_observed=len(observed),
                mean_wait_observed=observed.wait.mean(), share_relet_within_12_months=deals.wait.le(12).mean(),
                mean_expected_premium_observed=(observed.expected-observed.renewal).mean(),
                mean_achieved_premium_observed=(observed.achieved-observed.renewal).mean(),
                share_no_positive_premium_observed=observed.achieved.le(observed.renewal).mean())


def main():
    results, buyouts = [], []
    for run in pd.read_csv(SWEEP / "summary.csv").itertuples():
        path = SWEEP / run.run_directory
        archive = json.loads((path / "source_code_manifest.json").read_text())
        # Verify the archived files independently of any later changes to the working model.
        for filename, expected in archive["files"].items():
            assert hashlib.sha256((path / "source_code" / filename).read_bytes()).hexdigest() == expected
        monthly = records(path, "monthly.csv").loc[WINDOW]
        welfare = records(path, "monthly_surplus.csv").loc[WINDOW]
        matched = records(path.parents[1], "matched_monthly_accounts.csv")
        matched = matched.loc[matched.policy.eq(run.scenario)].loc[WINDOW]
        assert len(matched) == len(welfare) == len(monthly) == 121
        assert np.allclose(welfare.social_surplus, welfare.consumer_surplus + welfare.producer_surplus)
        assert np.allclose(welfare.producer_surplus,
                           welfare.gross_rental_income - welfare.renovation_costs - welfare.buyout_payments)
        costs = reserve_cost(path)
        w = welfare.sum()
        c = records(path, "nyc_calibration.csv").loc[WINDOW].mean()
        projects = pd.read_csv(path / "renovation_forecast_errors.csv").query("completion_month <= 300")
        owners = records(path, "landlords.csv").loc[360]
        state = json.loads((path / "final_state.json").read_text())
        reserve = [a for a in state["apartments"].values() if a["reserve_first_entry_month"] is not None]
        renewal_share, new_only, n = index_composition(state, monthly)
        results.append(dict(
            immigration_rate=run.immigration_rate, policy=run.scenario, source_sha256=archive["sha256"],
            social_m=w.social_surplus/1e6, common_price_social_m=matched.common_price_social_surplus.sum()/1e6,
            opening_cohort_income_gain_m=matched.realized_bundle_income_gain.sum()/1e6,
            unvalued_opening_cohort_months=matched.unvalued_households.sum(),
            resident_months=w.resident_months, cs_per_resident_month=w.consumer_surplus/w.resident_months,
            producer_m=w.producer_surplus/1e6, cash_profit_m=w.landlord_cash_profit/1e6,
            fixed_upkeep_m=w.fixed_upkeep/1e6, imputed_alternative_use_m=costs/1e6, turnover_m=w.turnover_costs/1e6,
            resource_sensitivity_m=(w.social_surplus-w.fixed_upkeep-costs-w.turnover_costs)/1e6,
            unavailable_suburbs_share=w.unaffordable_suburbs_months/w.resident_months,
            mean_outside_quote=monthly.suburbs_rent.mean(), mean_index_renewal_share=renewal_share,
            mean_new_leases_only_implied_quote=new_only, months_with_new_leases_in_index=n,
            available_vacancy=c.available_rental_vacancy, recent_mover_share=c.recent_mover_share,
            mean_monthly_median_rent=c.median_monthly_rent, mean_monthly_median_burden=c.median_rent_burden,
            mean_monthly_median_annual_income=c.median_annual_household_income,
            end_negative_cash_owners=(owners.cash < 0).sum(), end_combined_negative_balances_m=owners.cash.clip(upper=0).sum()/1e6,
            reserve_ever_admitted=len(reserve), reserve_ever_leased=sum(a["reserve_first_lease_month"] is not None for a in reserve),
            projects_complete_by_300=len(projects), observed_relettings=projects.achieved_rent.count(),
            mean_achieved_minus_forecast_rent=projects.rent_error.mean(), mean_actual_minus_forecast_wait=projects.wait_error.mean()))
        if run.scenario == "buyout_reset":
            buyouts.append(dict(immigration_rate=run.immigration_rate, **buyout_reletting(path, state)))
    pd.DataFrame(results).sort_values(["immigration_rate","policy"]).to_csv(HERE / "policy_diagnostics.csv", index=False)
    pd.DataFrame(buyouts).sort_values("immigration_rate").to_csv(HERE / "buyout_reletting.csv", index=False)


if __name__ == "__main__":
    main()
