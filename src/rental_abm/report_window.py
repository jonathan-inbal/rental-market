"""Observation window for reports derived from complete model histories."""
import json
from pathlib import Path

DEFAULT_REPORT_BURN_IN = 120


def burn_in_for_run(path):
    config = Path(path) / "config_resolved.json"
    run = json.loads(config.read_text())["run"] if config.is_file() else {}
    return run.get("report_burn_in_months", DEFAULT_REPORT_BURN_IN)


def report_window(burn_in, horizon):
    count = max(0, horizon - burn_in)
    return dict(report_burn_in_months=burn_in, report_first_month=burn_in + 1 if count else None,
                report_last_month=horizon if count else None, report_month_count=count)


def reported_months(path):
    import pandas as pd
    frame = pd.read_csv(Path(path) / "monthly.csv")
    return frame.loc[frame.month.gt(burn_in_for_run(path))]


def window_rows(table, first, last):
    frame = table.loc[table.month.between(first, last)].sort_values("month")
    if frame.month.tolist() != list(range(first, last + 1)):
        raise ValueError(f"Expected one record per month from {first} through {last}")
    return frame


def window_surplus(run_folder, first, last):
    """Sum the standard monthly welfare ledger over an inclusive settlement window."""
    import numpy as np
    import pandas as pd
    from .welfare import period_welfare_totals
    fields = ["consumer_surplus", "producer_surplus", "social_surplus"]
    path = run_folder / "monthly_surplus.csv"
    ledger = pd.read_csv(path, float_precision="round_trip")
    try:
        months = window_rows(ledger, first, last)
    except ValueError as exc:
        raise ValueError(f"Incomplete surplus ledger for months {first}–{last} in {path}") from exc
    if not np.isfinite(months[fields]).all().all():
        raise ValueError(f"Incomplete surplus ledger for months {first}–{last} in {path}")
    if not np.allclose(months.social_surplus, months.consumer_surplus + months.producer_surplus,
                       rtol=1e-12, atol=1e-7):
        raise ValueError(f"Invalid monthly surplus components in {path}")
    return period_welfare_totals(months)
