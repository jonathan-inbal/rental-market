"""Append and flush each month; retain a manifest even when a run fails."""
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import csv
import gzip
import json
import math
import numpy as np
import shutil
import sys
import platform
import hashlib
import subprocess
from importlib.metadata import version
from .initialization import INPUT_FILES
from .report_window import report_window
from . import __version__


def json_safe(value):
    kind = type(value)
    if kind is float:
        return value if math.isfinite(value) else None
    if kind is str or kind is int or kind is bool or value is None:
        return value
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_safe(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


_event_encoder = json.JSONEncoder(allow_nan=False)


def write_json(path, data, *, sort_keys=True):
    Path(path).write_text(json.dumps(json_safe(data), indent=2, sort_keys=sort_keys, allow_nan=False), encoding="utf-8")


def create_output_directory(root, name):
    """Create a fresh directory even when concurrent runs share a timestamp."""
    root.mkdir(parents=True, exist_ok=True)
    collision = 0
    while True:
        path = root / (name if collision == 0 else f"{name}_{collision:03d}")
        try:
            path.mkdir()
            return path
        except FileExistsError:
            collision += 1


class RunStore:
    def __init__(self, config, source_config=None, output_dir=None):
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        root = Path(output_dir) if output_dir is not None else Path(config.run.save_dir)
        name = f"{timestamp}_{config.run.scenario}_seed{config.run.seed}"
        self.path = create_output_directory(root, name)
        self.tables = {}
        # Large event histories from concurrent policies flush at the same monthly checkpoint as the CSVs.
        self.events = (self.path / "events.jsonl").open("w", encoding="utf-8", buffering=64 * 1024)
        self.log = (self.path / "run.log").open("w", encoding="utf-8", buffering=1)
        self.event_id = 0
        self.manifest = dict(status="running", started_at=timestamp, scenario=config.run.scenario,
                             output_directory=str(self.path.resolve()),
                             replay_source="initial_state.json",
                             seed=config.run.seed, package_version=__version__, python=sys.version,
                             platform=platform.platform(), last_completed_month=0,
                             dependencies={p: version(p) for p in ("numpy", "pandas", "scipy", "matplotlib")})
        from .condition_curves import pool_rows
        from .landlord_calendar import _native_period
        from .successor_spells import fill_spell_period
        self.manifest["native_kernels_available"] = {"lease_calendar": _native_period is not None,
                                                     "successor_listing_calendar": fill_spell_period is not None,
                                                     "condition_curve_pooling": pool_rows is not None}
        self.manifest.update(report_window(config.run.report_burn_in_months, config.run.months))
        write_json(self.path / "manifest.json", self.manifest)
        self.manifest["discount_rates"] = dict(annual_effective=config.economy.annual_discount_rate,
                                                monthly_effective=config.economy.monthly_discount_rate,
                                                monthly_factor=config.economy.monthly_discount_factor)
        write_json(self.path / "manifest.json", self.manifest)
        write_json(self.path / "config_resolved.json", config.as_dict())
        # Preserve the actual model code as well as its parameters. This project
        # is developed iteratively, so a timestamped run must remain reviewable
        # after the working source changes again.
        project=Path(__file__).resolve().parents[2]
        try:
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True,
                                               stderr=subprocess.DEVNULL).strip()
            dirty = subprocess.check_output(["git", "status", "--porcelain", "--", "src", "scripts", "configs",
                                             "pyproject.toml", "setup.py"], cwd=project, text=True)
            self.manifest.update(model_git_revision=revision, model_working_tree_modified=bool(dirty.strip()))
        except (OSError, subprocess.CalledProcessError):
            self.manifest["model_git_revision"] = None
        sources=sorted([* (project/"src/rental_abm").rglob("*.py"), * (project/"src/rental_abm").glob("*.c"),
                        project/"src/rental_abm/tenancy_forecast.json", * (project/"scripts").glob("*.py"),
                        project/"pyproject.toml", project/"setup.py"])
        hashes={}
        for source in sources:
            if not source.is_file():continue
            relative=source.relative_to(project)
            destination=self.path/"source_code"/relative
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,destination)
            hashes[relative.as_posix()]=hashlib.sha256(destination.read_bytes()).hexdigest()
        combined=hashlib.sha256("".join(f"{name}\0{digest}\n" for name,digest in sorted(hashes.items())).encode()).hexdigest()
        write_json(self.path/"source_code_manifest.json",dict(sha256=combined,files=hashes))
        self.manifest.update(source_code_directory="source_code",source_code_sha256=combined)
        if source_config:
            shutil.copyfile(source_config, self.path / "config_source.toml")
        (self.path / "inputs").mkdir()
        for name in INPUT_FILES:
            source = Path(config.run.data_dir) / name
            if source.is_file():
                shutil.copyfile(source, self.path / "inputs" / name)
        for name in ("generation_parameters.json", "demographics_generation.json", "demographics_summary.csv", "demographics_age_summary.csv"):
            source = Path(config.run.data_dir) / name
            if source.is_file():
                shutil.copyfile(source, self.path / "inputs" / name)
        self.ensure_table("commute_times.csv", ["home_neighborhood_id", "work_neighborhood_id", "minutes"])
        self.ensure_table("new_leases.csv", ["month", "tenant_id", "apartment_id", "neighborhood_id",
                                              "rent", "quality", "regulated", "reason", "listing_wait", "market_priced"])
        self.ensure_table("renovation_starts.csv", ["month", "apartment_id", "landlord_id",
                                                   "quality_gain", "project_type", "full_target", "cost", "completion_month",
                                                   "occupied", "advance_move_tenant_id"])
        if config.economy.renovation_evidence == "shared_profit":
            self.ensure_table("renovation_decisions.csv.gz", [
                "month", "apartment_id", "landlord_id", "state", "current_quality", "quality_gain", "full_target",
                "target_quality", "duration", "horizon", "cost", "available_cash", "cash_at_allocation",
                "appraisal_month", "landlord_information_score", "valuation_result",
                "ordinary_eligible_month", "opening_ask", "pre_renovation_ask", "match_probability", "target_peer_rounds",
                "as_is_ask", "as_is_first_probability", "as_is_own_rounds", "as_is_floor_failures", "as_is_peer_rounds",
                "as_is_operating_pv", "as_is_exit_pv", "immediate_outside_pv", "comparison", "comparison_pv",
                "construction_upkeep_pv", "construction_tax_pv", "project_operating_pv_after_bill", "project_exit_pv", "project_pv",
                "reservation_hurdle_pv", "incremental_pv", "project_pv_upper_bound", "result"])
        # Empty cities still publish valid, header-only agent tables.
        self.ensure_table("tenants.csv", ["month", "tenant_id", "status", "arrival_month", "entry_month", "exit_month",
                         "regulated", "demographic_group", "information_score",
                         "head_age", "age_band", "immigration_source_id", "apartment_id", "apartment_quality", "income", "quality_center_offset", "suburbs_affinity", "alpha", "theta", "work_neighborhood_id", "tenure_months", "attachment_utility_bonus", "neighborhood_tenure_months", "neighborhood_attachment_utility_bonus", "commute_minutes", "commute_utility_penalty", "utility_consumption", "base_income", "annuity_income",
                         "coethnic_preference", "coethnic_share", "coethnic_utility_bonus", "rent", "consumption", "utility",
                         "retirement_month", "demographic_exit_month", "priced_out_cause", "suburbs_nonspending_utility", "suburbs_utility", "suburbs_spending", "continuation_value", "value_change_from_initial"])
        self.ensure_table("apartments.csv", ["month", "apartment_id", "owner_id", "neighborhood_id",
                         "quality", "operating_cost", "maintenance_rent_surcharge", "eligible_for_stabilization", "regulated",
                         "occupied", "tenant_id", "contract_rent", "last_rent", "last_charged_rent", "awaiting_first_lease",
                         "asking_rent", "estimated_market_rent",
                         "next_review_month", "available_from", "reserved", "withdrawn", "state", "renovation_end_month", "last_renovation_month",
                         "initial_renovation_eligible_month", "next_renovation_eligible_month",
                         "renovation_quality_gain", "last_degradation_month", "initial_wear_age_months",
                         "next_degradation_month", "maintenance_paid", "fixed_upkeep_paid", "rent_tax_paid", "withdrawn_cost_paid", "reserve_value", "reservation_profit", "reservation_profit_share", "reserve_stock", "renovation_target", "reserve_first_entry_month", "reserve_first_lease_month"])
        self.ensure_table("landlords.csv", ["month", "landlord_id", "cash", "owned_count", "work_neighborhood_id", "information_score",
                         "gross_rental_income", "operating_costs", "withdrawn_costs", "operating_profit", "renovation_costs",
                         "buyout_payments", "turnover_costs", "rent_assessment", "total_expenses", "net_income_after_expenses", "escrow", "unactivated_reserve_rights"])
        self.ensure_table("neighborhoods.csv", ["month", "neighborhood_id", "grid_x", "grid_y",
                         "base_desirability", "desirability", "income_adjustment", "mean_income",
                         "condition_adjustment", "mean_condition",
                         "city_mean_income", "resident_count", "group_A_count", "group_B_count", "group_C_count", "group_D_count",
                         "group_A_share", "group_B_share", "group_C_share", "group_D_share", "apartment_count", "avg_rent"])

    def ensure_table(self, name, fields):
        if name not in self.tables:
            path = self.path / name
            handle = (gzip.open(path, "wt", encoding="utf-8", newline="", compresslevel=1)
                      if path.suffix == ".gz" else path.open("w", newline="", encoding="utf-8"))
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            self.tables[name] = handle, writer

    def write_renovation_decisions(self, rows):
        self.tables["renovation_decisions.csv.gz"][1].writerows(rows)

    def append(self, name, row):
        row = json_safe(row)
        if name not in self.tables:
            self.ensure_table(name, list(row))
        self.tables[name][1].writerow(row)

    def emit(self, event):
        self.event_id += 1
        record = dict(event_id=self.event_id, **event)
        try:
            line = _event_encoder.encode(record)
        except (TypeError, ValueError):
            # Scientific scalars and non-finite utilities need normalization.
            line = _event_encoder.encode(json_safe(record))
        self.events.write(line + "\n")
        if event["event"] == "lease_started":
            fields = self.tables["new_leases.csv"][1].fieldnames
            self.append("new_leases.csv", {k: event.get(k) for k in fields})
        elif event["event"] == "renovation_started":
            fields = self.tables["renovation_starts.csv"][1].fieldnames
            self.append("renovation_starts.csv", {key: event.get(key) for key in fields})

    def checkpoint(self, month, metrics):
        for handle, _ in self.tables.values():
            handle.flush()
        self.events.flush()
        self.manifest["last_completed_month"] = month
        write_json(self.path / "manifest.json", self.manifest)
        self.log.write(f"month={month} occupied={metrics['occupied_count']} new_leases={metrics['new_lease_count']} buyouts={metrics['buyouts_completed']}\n")

    def finish(self, city, status="completed", error=None):
        write_json(self.path / "final_state.json", asdict(city))
        self.manifest.update(status=status, finished_at=datetime.now(timezone.utc).isoformat())
        if error:
            self.manifest["error"] = error
            self.log.write(error + "\n")
        write_json(self.path / "manifest.json", self.manifest)
        for handle, _ in self.tables.values():
            handle.close()
        self.events.close()
        self.log.close()

    def finish_visualization(self, error=None):
        """Mark completion only after the standard graphs have been produced."""
        self.manifest.update(status="failed" if error else "completed",
                             visualization_status="failed" if error else "completed",
                             finished_at=datetime.now(timezone.utc).isoformat())
        if error:
            self.manifest["error"] = error
            with (self.path / "run.log").open("a", encoding="utf-8") as log:
                log.write(error + "\n")
        else:
            self.manifest["plots"] = sorted(
                f"plots/{path.name}" for path in (self.path / "plots").iterdir()
                if path.suffix in (".png", ".pdf") and path.is_file())
            self.manifest["plot_data"] = sorted(f"plots/{path.name}" for path in (self.path / "plots").glob("*.csv"))
            if (self.path/"plots/neighborhood_composition.csv").is_file():
                self.manifest["neighborhood_composition"] = "plots/neighborhood_composition.csv"
        write_json(self.path / "manifest.json", self.manifest)
