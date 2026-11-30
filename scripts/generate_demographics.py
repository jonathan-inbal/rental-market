"""Replace tenant incomes and add demographics to a COPY of an existing city."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import argparse
import csv
from dataclasses import replace
import json
import os
import re
import shutil
import tempfile
import numpy as np
from rental_abm.config import load_config
from rental_abm.demographics import DemographicSpec, census_spec, draw_tenants, GROUPS, AGE_BANDS
from rental_abm.initialization import INPUT_FILES, load_city, rows


def generate(config_path, output_dir, spec, seed=789, unaffordable="error"):
    """Keep IDs, preferences and entry schedule; sample every tenant row.

    'release' explicitly converts an unaffordable initial incumbent to a month-1
    prospect. It never clips/resamples income or charges a fictitious move.
    """
    if unaffordable not in ("error", "release"):
        raise ValueError("unaffordable must be 'error' or 'release'")
    cfg = load_config(config_path)
    spec.validate()
    out = Path(output_dir).resolve()
    if out.exists():
        raise FileExistsError(f"Choose a new output directory: {out}")
    tenants = rows(Path(cfg.run.data_dir) / "tenants.csv")
    apartments = {a["id"]: a for a in rows(Path(cfg.run.data_dir) / "apartments.csv")}
    draws = draw_tenants(len(tenants), spec, seed)
    released = []
    for tenant, draw in zip(tenants, draws):
        tenant.pop("wealth", None)  # strip obsolete input column; never used economically
        tenant.update(draw)
        if cfg.run.initialization == "matching":
            tenant["apartment_id"] = ""
        aid = tenant["apartment_id"]
        if aid and draw["income"] <= float(apartments[aid]["last_rent"]):
            released.append(dict(tenant_id=tenant["id"], apartment_id=aid))
            tenant["apartment_id"], tenant["arrival_month"] = "", 1
    if released and unaffordable == "error":
        raise ValueError(f"{len(released)} incumbents cannot afford their assigned rents. "
                         "Use --unaffordable release to make them month-1 housing seekers, "
                         "or revise the city/distributions. No files written.")
    # Preserve original policy configuration, rebasing just its two path fields.
    source = Path(config_path).read_text(encoding="utf-8")
    save_relative = Path(os.path.relpath(cfg.run.save_dir, out)).as_posix()
    run_section = False
    found = set()
    lines = []
    for line in source.splitlines():
        if line.strip().startswith("["):
            run_section = line.strip() == "[run]"
        match = re.match(r"\s*(data_dir|save_dir)\s*=", line) if run_section else None
        if match:
            key = match.group(1)
            found.add(key)
            line = f'{key} = {json.dumps("." if key == "data_dir" else save_relative)}'
        lines.append(line)
    if found != {"data_dir", "save_dir"}:
        raise ValueError("Expected data_dir and save_dir on separate lines in [run]")
    summary = []
    probabilities = spec.probabilities()
    for g, label in enumerate(GROUPS):
        subset = [t for t in tenants if t["demographic_group"] == label]
        summary.append(dict(group=label, count=len(subset), target_share=float(probabilities[g]),
                            realized_share=len(subset)/len(tenants) if tenants else None,
                            target_mean_age=spec.age_means[g] if spec.age_model == "beta" else None, target_mean_income=spec.income_means[g],
                            realized_mean_age=float(np.mean([t["head_age"] for t in subset])) if subset else None,
                            realized_mean_income=float(np.mean([t["income"] for t in subset])) if subset else None))
    age_summary = []
    for label in GROUPS:
        for band in AGE_BANDS:
            subset = [t for t in tenants if t["demographic_group"] == label and t["age_band"] == band]
            age_summary.append(dict(group=label, age_band=band, count=len(subset),
                                    realized_mean_income=float(np.mean([t["income"] for t in subset])) if subset else None))
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="demographics_", dir=out.parent) as temporary:
        stage = Path(temporary) / "city"
        stage.mkdir()
        for name in INPUT_FILES:
            if name != "tenants.csv":
                shutil.copyfile(Path(cfg.run.data_dir) / name, stage / name)
        with (stage / "tenants.csv").open("w", newline="", encoding="utf-8") as f:
            fields = list(tenants[0]) if tenants else ["id", "income", "alpha", "theta", "apartment_id", "arrival_month", "demographic_group", "head_age", "age_band"]
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(tenants)
        # Full existing initialization validation, including scheduled income drops.
        # Invalid low incomes fail here; no silent truncation or resampling.
        load_city(replace(cfg, run=replace(cfg.run, data_dir=str(stage), initial_state_path=None)))
        (stage / "run.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        manifest = dict(seed=seed, spec=spec.as_dict(), normalized_pop_dist=probabilities.tolist(),
                        source_config=str(Path(config_path).resolve()), source_data_dir=cfg.run.data_dir,
                        unaffordable=unaffordable, released_assignments=released, summary=summary,
                        age_bands=AGE_BANDS, age_summary=age_summary,
                        mean_matching="Exact realized demographic mean, by scaling income above income_floor; empty groups have no realized mean",
                        interpretation="Synthetic abstract groups, not calibrated ethnic populations; monthly household income")
        (stage / "demographics_generation.json").write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
        with (stage / "demographics_summary.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(summary[0]))
            writer.writeheader()
            writer.writerows(summary)
        with (stage / "demographics_age_summary.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(age_summary[0]))
            writer.writeheader()
            writer.writerows(age_summary)
        # No overwrite; publish only after input validation succeeds.
        if out.exists():
            raise FileExistsError(out)
        shutil.move(str(stage), out)
    return out, len(released)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=Path("configs/demo.toml"))
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--spec", type=Path, help="JSON settings; CLI values override it")
    p.add_argument("--seed", type=int, default=789)
    p.add_argument("--unaffordable", choices=("error", "release"), default="error")
    for name in ("pop_dist", "age_means", "income_means", "age_concentration", "income_log_sigma", "age_income_rho"):
        p.add_argument("--" + name.replace("_", "-"), nargs=4, type=float)
    for name in ("age_min", "age_max", "income_floor"):
        p.add_argument("--" + name.replace("_", "-"), type=float)
    args = p.parse_args()
    settings = json.loads(args.spec.read_text()) if args.spec else {}
    for name in DemographicSpec.__dataclass_fields__:
        value = getattr(args, name, None)
        if value is not None:
            settings[name] = value
    try:
        out, released = generate(args.config, args.output_dir, census_spec(**settings), args.seed, args.unaffordable)
    except (ValueError, TypeError, FileExistsError) as exc:
        p.error(str(exc))
    print(f"Created {out}; released {released} initially unaffordable assignments.")
    print(f'Run: python scripts/run_simulation.py --config "{out / "run.toml"}" --plot')


if __name__ == "__main__":
    main()
