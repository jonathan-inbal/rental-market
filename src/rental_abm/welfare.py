"""Realized, undiscounted housing surplus from the standard settlement histories."""
from pathlib import Path
from .report_window import report_window
from .decisions.utility import spending_weight, supports_log_rent_inverse
import json

import numpy as np
import pandas as pd


PRODUCER_SURPLUS_BASIS = "rent less renovations of admitted stock and completed buyout payments"


def period_welfare_totals(monthly):
    fields = ("consumer_surplus", "housing_consumer_surplus", "buyout_lump_sums_received", "producer_surplus",
              "landlord_profit", "landlord_cash_profit", "social_surplus", "unaffordable_suburbs_months",
              "consumer_surplus_with_affordable_suburbs", "housing_surplus_at_affordability_ceiling", "resident_months")
    totals = {field: float(monthly[field].sum()) if len(monthly) else None for field in fields if field in monthly}
    if "consumer_surplus_with_affordable_suburbs" in totals and "housing_surplus_at_affordability_ceiling" not in totals:
        # Older ledgers already recorded the two inputs, including transfers separately.
        housing = monthly.get("housing_consumer_surplus", monthly.consumer_surplus)
        totals["housing_surplus_at_affordability_ceiling"] = float((housing - monthly.consumer_surplus_with_affordable_suburbs).sum()) if len(monthly) else None
    return totals


def zero_utility_willingness_to_pay(rent, consumption, utility, alpha, spending_multiplier):
    return willingness_to_pay(rent, consumption, utility, 0., alpha, spending_multiplier)


def willingness_to_pay(rent, consumption, utility, reservation_utility, alpha, spending_multiplier):
    """Find the city rent where monthly utility equals the outside alternative."""
    coefficient = spending_weight(alpha, spending_multiplier)
    return rent - consumption * np.expm1((reservation_utility - utility) / coefficient)


def welfare_transactions(run_dir):
    """Read actual completions and match first-admission projects to their invoices."""
    path = run_dir / "events.jsonl"
    transfers = []
    admissions = set()
    invoices = {}
    if path.exists():
        with path.open(encoding="utf-8") as events:
            for line in events:
                if '"buyout_completed"' in line:
                    event = json.loads(line)
                    if event["event"] == "buyout_completed":
                        transfers.append((event["month"], event["tenant_id"], event["payment"]))
                elif '"reserve_activated"' in line or '"renovation_started"' in line:
                    event = json.loads(line)
                    if event["event"] == "reserve_activated" and event.get("reason") == "renovation investment":
                        admissions.add((event["month"], event["landlord_id"], event["apartment_id"]))
                    elif event["event"] == "renovation_started":
                        key = (event["month"], event["landlord_id"], event["apartment_id"])
                        if key in invoices:
                            raise ValueError(f"Duplicate renovation invoice for {key}")
                        invoices[key] = event["cost"]
    elif (run_dir / "monthly.csv").exists():
        monthly = pd.read_csv(run_dir / "monthly.csv", usecols=lambda c: c == "reserve_activations")
        if "reserve_activations" in monthly and monthly.reserve_activations.sum():
            raise ValueError("Reserve admissions require their transaction history for welfare reporting")
    if not admissions.issubset(invoices):
        raise ValueError("Reserve conversion is missing its renovation invoice")
    outlays = [(m, owner, invoices[m, owner, unit]) for m, owner, unit in sorted(admissions)]
    costs = pd.DataFrame(outlays, columns=["month", "landlord_id", "reserve_conversion_costs"]).astype(
        {"month": int, "landlord_id": str, "reserve_conversion_costs": float})
    return transfers, costs.groupby(["month", "landlord_id"]).reserve_conversion_costs.sum()


def completed_buyout_receipts(run_dir, owner_payments, *, transfers=None):
    """Match each completed transfer to its recipient, including departures."""
    if transfers is None:
        transfers, _ = welfare_transactions(run_dir)
    fields = ["month", "tenant_id", "buyout_lump_sums_received"]
    receipts = pd.DataFrame(transfers, columns=fields).astype(
        {"month": int, "tenant_id": str, "buyout_lump_sums_received": float})
    amounts = receipts.buyout_lump_sums_received
    if not np.isfinite(amounts).all() or amounts.lt(0).any():
        raise ValueError("Invalid completed buyout payment")
    credited, debited = receipts.groupby("month").buyout_lump_sums_received.sum().align(
        owner_payments, fill_value=0.)
    if not np.allclose(credited.to_numpy(dtype=float), debited.to_numpy(dtype=float), rtol=1e-12, atol=1e-7):
        raise ValueError("Completed tenant buyout receipts do not reconcile with landlord payments")
    return receipts.groupby(["month", "tenant_id"], as_index=False).buyout_lump_sums_received.sum()


def save_welfare(run_dir, config, *, output_dir=None, write_monthly=True):
    """Write household and owner totals as well as monthly city totals."""
    if not supports_log_rent_inverse(config.components):
        raise ValueError("Housing surplus requires a supported log-spending utility and income budget")
    run_dir = Path(run_dir)
    output_dir = run_dir if output_dir is None else Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    compare_suburbs = config.economy.surplus_utility_reference == "suburbs"
    tenant_fields = ["month", "status", "tenant_id", "rent", "utility_consumption", "utility", "alpha"]
    if compare_suburbs:
        tenant_fields.extend(["suburbs_utility", "suburbs_spending"])
    tenant_header = pd.read_csv(run_dir / "tenants.csv", nrows=0).columns
    if "arrival_month" in tenant_header:
        tenant_fields.append("arrival_month")
    if "annuity_income" in tenant_header:
        tenant_fields.append("annuity_income")
    tenants = pd.read_csv(run_dir / "tenants.csv", usecols=tenant_fields, dtype={"tenant_id": str})
    residents = tenants.loc[tenants.month.gt(0) & tenants.status.eq("resident")].copy()
    inputs = residents[["rent", "utility_consumption", "utility", "alpha"]].to_numpy(dtype=float)
    if (not np.isfinite(inputs).all() or residents.utility_consumption.le(0).any()
            or (~residents.alpha.between(0, 1, inclusive="neither")).any()):
        raise ValueError(f"Invalid settled utility or consumption in {run_dir}")
    reservation_utility = 0.
    if compare_suburbs:
        affordable = residents.suburbs_spending.gt(0)
        if (not np.isfinite(residents.suburbs_spending.to_numpy(dtype=float)).all()
                or not np.isfinite(residents.loc[affordable, "suburbs_utility"].to_numpy(dtype=float)).all()):
            raise ValueError(f"Invalid settled suburbs utility or spending in {run_dir}")
        residents["unaffordable_suburbs_months"] = ~affordable
        reservation_utility = residents.suburbs_utility.where(affordable, -np.inf)
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        residents["willingness_to_pay"] = willingness_to_pay(
            residents.rent, residents.utility_consumption, residents.utility, reservation_utility, residents.alpha,
            config.economy.spending_utility_multiplier)
    residents["consumer_surplus"] = residents.willingness_to_pay - residents.rent
    tenant_amounts = ["rent", "willingness_to_pay", "consumer_surplus"]
    if compare_suburbs:
        # With an infeasible suburban option, WTP is the city's affordability
        # ceiling. Report that contribution so the two cases remain identifiable.
        residents["consumer_surplus_with_affordable_suburbs"] = residents.consumer_surplus.where(affordable, 0.)
        residents["housing_surplus_at_affordability_ceiling"] = residents.consumer_surplus.where(~affordable, 0.)
        tenant_amounts.extend(["unaffordable_suburbs_months", "consumer_surplus_with_affordable_suburbs",
                               "housing_surplus_at_affordability_ceiling"])
    owner_amounts = ["gross_rental_income", "operating_costs", "renovation_costs", "turnover_costs", "buyout_payments"]
    columns = pd.read_csv(run_dir / "landlords.csv", nrows=0).columns
    owner_amounts.extend(name for name in ("rent_assessment","withdrawn_costs") if name in columns)
    owners = pd.read_csv(run_dir / "landlords.csv", usecols=["month", "landlord_id", *owner_amounts],
                         dtype={"landlord_id": str})
    transfers, conversions = welfare_transactions(run_dir)
    owner_keys = ["month", "landlord_id"]
    if not conversions.index.isin(owners.set_index(owner_keys).index).all():
        raise ValueError("Reserve conversion is missing its owner settlement")
    owners = owners.join(conversions, on=owner_keys, validate="one_to_one")
    owners["reserve_conversion_costs"] = owners.reserve_conversion_costs.fillna(0.)
    owners["existing_stock_renovation_costs"] = owners.renovation_costs - owners.reserve_conversion_costs
    if (owners[["reserve_conversion_costs", "existing_stock_renovation_costs"]] < -1e-7).any().any():
        raise ValueError("Reserve conversion invoices do not reconcile with owner renovation spending")
    owner_amounts.extend(["reserve_conversion_costs", "existing_stock_renovation_costs"])
    owners["producer_surplus"] = owners.gross_rental_income - owners.existing_stock_renovation_costs - owners.buyout_payments
    owners["landlord_profit"] = (owners.gross_rental_income - owners.operating_costs
                                 - owners.renovation_costs - owners.turnover_costs)
    owners["landlord_cash_profit"] = owners.landlord_profit - owners.buyout_payments
    profit_columns = ["producer_surplus", "landlord_profit", "landlord_cash_profit"]
    burn_in = config.run.report_burn_in_months
    owner_totals = owners.loc[owners.month.gt(burn_in)].groupby("landlord_id")[[*owner_amounts, *profit_columns]].sum()
    owner_totals.to_csv(output_dir / "landlord_profit.csv")

    months = pd.RangeIndex(1, config.run.months + 1, name="month")
    accounts = residents
    accounts["resident_months"] = 1
    transfer_fields = []
    if config.economy.buyout_surplus_accounting == "lump_sum_at_completion":
        receipts = completed_buyout_receipts(run_dir, owners.groupby("month").buyout_payments.sum(), transfers=transfers)
        if not receipts.month.isin(months).all():
            raise ValueError("Completed buyout outside the settlement horizon")
        accounts = residents.merge(receipts, on=["month", "tenant_id"], how="outer", validate="one_to_one")
        if "arrival_month" in accounts and not receipts.empty:
            arrivals = tenants.drop_duplicates("tenant_id").set_index("tenant_id").arrival_month
            accounts["arrival_month"] = accounts.tenant_id.map(arrivals)
            if accounts.arrival_month.isna().any():
                raise ValueError("Buyout recipient missing from tenant history")
        accounts["resident_months"] = accounts.resident_months.fillna(0).astype(int)
        accounts["housing_consumer_surplus"] = accounts.consumer_surplus.fillna(0.)
        accounts["buyout_lump_sums_received"] = accounts.buyout_lump_sums_received.fillna(0.)
        accounts["consumer_surplus"] = accounts.housing_consumer_surplus + accounts.buyout_lump_sums_received
        transfer_fields = ["housing_consumer_surplus", "buyout_lump_sums_received"]
        tenant_amounts.extend(transfer_fields)
    fields = ["resident_months", *tenant_amounts]
    tenant_totals = accounts.loc[accounts.month.gt(burn_in)].groupby("tenant_id")[fields].sum()
    tenant_totals.to_csv(output_dir / "tenant_surplus.csv")
    monthly = accounts.groupby("month")[tenant_amounts].sum().reindex(months, fill_value=0)
    if "annuity_income" in residents:
        monthly["resident_buyout_installments"] = residents.groupby("month").annuity_income.sum().reindex(months, fill_value=0)
    monthly["resident_months"] = accounts.groupby("month").resident_months.sum().reindex(months, fill_value=0)
    monthly[profit_columns] = owners.groupby("month")[profit_columns].sum().reindex(months, fill_value=0)
    monthly[owner_amounts] = owners.groupby("month")[owner_amounts].sum().reindex(months, fill_value=0)
    if "rent_assessment" in owners:
        monthly["fixed_upkeep"] = monthly.operating_costs - monthly.rent_assessment - monthly.get("withdrawn_costs", 0.)
    if "arrival_month" in accounts:
        for name, mask in (("opening_residents", accounts.arrival_month.eq(0)), ("entrants", accounts.arrival_month.gt(0))):
            group = accounts[mask].groupby("month")
            monthly[name + "_consumer_surplus"] = group.consumer_surplus.sum().reindex(months, fill_value=0)
            monthly[name + "_resident_months"] = group.resident_months.sum().reindex(months, fill_value=0)
    monthly["consumer_surplus_per_resident_month"] = monthly.consumer_surplus / monthly.resident_months.replace(0, np.nan)
    monthly["resident_surplus_plus_cash_profit"] = monthly.consumer_surplus + monthly.landlord_cash_profit
    monthly["social_surplus"] = monthly.consumer_surplus + monthly.producer_surplus
    if write_monthly:
        monthly.to_csv(output_dir / "monthly_surplus.csv")
    return {**report_window(burn_in, config.run.months), **period_welfare_totals(monthly.loc[monthly.index > burn_in])}
