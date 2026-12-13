"""Generate a reproducible synthetic city. This is not empirical calibration."""
from pathlib import Path
import argparse
import csv
import json
import math
import shutil
import tempfile
from types import SimpleNamespace
import sys
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rental_abm.config import EconomyConfig, RunConfig
from rental_abm.initial_rents import INITIAL_RENT_MODES, initial_rent_targets
from rental_abm.maintenance import quality_factor, validate_bands
from rental_abm.demographics import census_spec, draw_tenants

DEFAULT_OCCUPANCY = .70

FIELDS = {
    "neighborhoods": ["id", "reference_rent", "attributes", "grid_x", "grid_y", "base_desirability"],
    "landlords": ["id", "cash"],
    "apartments": ["id", "owner_id", "neighborhood_id", "quality", "operating_cost",
                   "stabilized", "last_rent", "next_review_month", "maintenance_base_cost"],
    "tenants": ["id", "income", "alpha", "theta", "apartment_id", "arrival_month", "demographic_group", "head_age"],
}


def write_csv(path, records, fields):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


BAND_PARAMETERS = ("maintenance_middle_factor", "maintenance_low_threshold", "maintenance_high_threshold",
                   "maintenance_low_entry", "maintenance_low_curvature", "maintenance_high_curvature",
                   "maintenance_discount_start_quality", "maintenance_discount_at_ten")


def apply_stock_settings(args, config):
    """Use the run's opening-rent rule and upkeep schedule when regenerating its stock."""
    run, economy = config.run, config.economy
    if run.initial_rent_maintenance_multiplier is not None:
        args.initial_rent_mode = run.initial_rent_mode
        args.initial_rent_maintenance_multiplier = run.initial_rent_maintenance_multiplier
        args.initial_rent_condition_premium = run.initial_rent_condition_premium
    args.maintenance_model = "linear" if economy.maintenance_cost_model == "input_linear" else economy.maintenance_cost_model
    for key in (*BAND_PARAMETERS, "maintenance_quality_sensitivity"):
        setattr(args, key, getattr(economy, key))


def generate(args, *, demographic_spec=None):
    out = Path(args.output_dir)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("Output directory is not empty; choose a new directory")
    dimensions = {name: getattr(args, name) for name in
                  ("apartments", "neighborhoods", "months", "entries_per_month", "seed")}
    for name, value in dimensions.items():
        minimum = 1 if name in ("neighborhoods", "months") else 0
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")
    count = getattr(args, "tenants", None)
    occupancy = DEFAULT_OCCUPANCY if args.occupancy is None else args.occupancy
    if count is not None:
        if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= args.apartments:
            raise ValueError("tenants must be an integer between 0 and apartments")
        if args.occupancy is not None:
            raise ValueError("Choose tenants or occupancy, not both")
    if not 0 <= occupancy <= 1 or not 0 <= args.stabilized_share <= 1:
        raise ValueError("Occupancy and stabilization share must be between 0 and 1")
    numeric = (args.min_reference_rent, args.max_reference_rent, args.min_income,
               args.max_income, args.landlord_cash, args.operating_cost,
               args.min_quality, args.max_quality, args.central_desirability, args.peripheral_desirability,
               args.maintenance_quality_sensitivity, args.initial_rent_maintenance_multiplier,
               args.initial_rent_condition_premium)
    if not all(math.isfinite(x) for x in numeric):
        raise ValueError("All monetary parameters must be finite")
    if not (0 < args.min_reference_rent <= args.max_reference_rent
            and 0 < args.min_income <= args.max_income and args.operating_cost >= 0 and args.landlord_cash >= 0
            and 0 < args.min_quality <= args.max_quality):
        raise ValueError("Invalid rent/income/quality bounds or operating cost")
    cost_settings = SimpleNamespace(**vars(args), maintenance_cost_model=(
        "input_linear" if args.maintenance_model == "linear" else args.maintenance_model))
    validate_bands(cost_settings)
    if args.maintenance_quality_sensitivity < 0:
        raise ValueError("Maintenance quality sensitivity must be nonnegative")
    if args.initial_rent_maintenance_multiplier < 1:
        raise ValueError("Initial rent/maintenance multiplier must be >= 1")
    if args.initial_rent_condition_premium < 0:
        raise ValueError("Initial rent condition premium must be nonnegative")
    spec = demographic_spec or census_spec(income_means=tuple(args.group_income_means))
    spec.validate()
    rng = np.random.default_rng(args.seed)
    side = math.ceil(math.sqrt(args.neighborhoods))
    cells = [(k % side, k // side) for k in range(args.neighborhoods)]
    center = min(range(len(cells)), key=lambda k: ((cells[k][0]-(side-1)/2)**2 +
                                                 (cells[k][1]-(math.ceil(args.neighborhoods/side)-1)/2)**2, k))
    neighborhoods = []
    for k, (x, y) in enumerate(cells):
        base = args.central_desirability if k == center else args.peripheral_desirability
        reference = args.max_reference_rent if k == center else args.min_reference_rent
        neighborhoods.append(dict(id=f"N{k+1}", reference_rent=reference,
                                  attributes=json.dumps({"desirability": base}),
                                  grid_x=x, grid_y=y, base_desirability=base))
    landlords, apartments, tenants = [], [], []
    initial_count = count if count is not None else int(round(args.apartments * occupancy))
    for i in range(args.apartments):
        nid = i % args.neighborhoods
        quality = float(rng.uniform(args.min_quality, args.max_quality))
        stabilized = bool(rng.random() < args.stabilized_share)
        market = neighborhoods[nid]["reference_rent"] * quality
        # Draw the reference rent in every mode to preserve paired stock and household draws.
        reference_initial_rent = market * (float(rng.uniform(.45,.8)) if stabilized else .95)
        maintenance = args.operating_cost * quality_factor(quality, cost_settings)
        landlords.append(dict(id=f"L{i+1:05d}", cash=args.landlord_cash))
        apartments.append(dict(id=f"A{i+1:05d}", owner_id=f"L{i+1:05d}", neighborhood_id=f"N{nid+1}",
                               quality=quality, operating_cost=maintenance,
                               stabilized=str(stabilized).lower(),
                               maintenance_base_cost=args.operating_cost,
                               last_rent=reference_initial_rent,
                               next_review_month=int(rng.integers(2,14))))
    if args.initial_rent_mode != "reference":
        targets = initial_rent_targets(
            ((unit["quality"], unit["operating_cost"]) for unit in apartments),
            mode=args.initial_rent_mode, multiplier=args.initial_rent_maintenance_multiplier,
            condition_premium=args.initial_rent_condition_premium)
        for unit, target in zip(apartments, targets, strict=True):
            unit["last_rent"] = target
    def add_tenant(arrival_month):
        tenants.append(dict(id=f"T{len(tenants)+1:05d}", income=float(rng.uniform(args.min_income, args.max_income)),
                            alpha=float(rng.uniform(.25,.45)),
                            theta=json.dumps({"desirability":float(rng.uniform(.25,.65))}),
                            apartment_id="", arrival_month=arrival_month))

    for _ in range(initial_count):
        add_tenant(0)
    for month in range(1, args.months+1):
        for _ in range(args.entries_per_month):
            add_tenant(month)
    if args.demographic_mode == "census":
        # Separate stream keeps the apartment stock and preference draws stable.
        samples = draw_tenants(len(tenants), spec, np.random.SeedSequence([args.seed, 2024]))
        for tenant, sample in zip(tenants, samples):
            tenant.update({k: sample[k] for k in ("income", "demographic_group", "head_age")})
    # Stage all files so validation failures never leave a partially generated city.
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="city_", dir=out.parent) as temporary:
        stage = Path(temporary) / "data"
        stage.mkdir()
        for name, records in (("neighborhoods",neighborhoods),("landlords",landlords),
                              ("apartments",apartments),("tenants",tenants)):
            write_csv(stage / f"{name}.csv", records, FIELDS[name])
        settings = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
        settings["initial_tenants"] = initial_count
        settings["initialization"] = "All apartments vacant; initial tenants search in month 0"
        if args.demographic_mode == "census":
            settings["demographic_spec"] = spec.as_dict()
            settings["age_source"] = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/national/asrh/nc-est2024-agesex-res.csv"
            settings["income_shape_source"] = "https://www2.census.gov/library/publications/2025/demo/acsbr-025.pdf"
        (stage / "generation_parameters.json").write_text(json.dumps(settings, indent=2, allow_nan=False))
        if out.exists():
            if any(out.iterdir()):
                raise ValueError("Output directory became nonempty")
            for path in stage.iterdir():
                shutil.move(str(path), out / path.name)
        else:
            shutil.move(str(stage), out)
    print(f"Generated {len(apartments)} apartments and {len(tenants)} households in {out}")
    return out


def make_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--apartments", type=int, default=120)
    p.add_argument("--neighborhoods", type=int, default=9)
    p.add_argument("--central-desirability", type=float, default=5.)
    p.add_argument("--peripheral-desirability", type=float, default=5.)
    population = p.add_mutually_exclusive_group()
    population.add_argument("--tenants", type=int, help="Exact initial household count, from 0 to apartments")
    population.add_argument("--occupancy", type=float, help=f"Initial tenant count as a fraction of apartment count (default: {DEFAULT_OCCUPANCY}); occupancy is determined by matching")
    p.add_argument("--stabilized-share", type=float, default=.7)
    p.add_argument("--months", type=int, default=36)
    p.add_argument("--entries-per-month", type=int, default=0, help="Additional future entrants (default: 0)")
    p.add_argument("--seed", type=int, default=456)
    p.add_argument("--min-reference-rent", type=float, default=500.)
    p.add_argument("--max-reference-rent", type=float, default=1100.)
    p.add_argument("--min-income", type=float, default=4000.)
    p.add_argument("--max-income", type=float, default=7500.)
    p.add_argument("--demographic-mode", choices=("census", "legacy_uniform"), default="census")
    p.add_argument("--group-income-means", type=float, nargs=4, default=(5000.,4000.,6000.,4500.), metavar=("A","B","C","D"),
                   help="Monthly synthetic group means; used with census demographics")
    p.add_argument("--landlord-cash", type=float, default=0.)
    p.add_argument("--min-quality", type=float, default=3., help="Minimum starting quality (default: 3)")
    p.add_argument("--max-quality", type=float, default=7., help="Maximum starting quality (default: 7)")
    p.add_argument("--operating-cost", type=float, default=200.,
                   help="Base monthly maintenance, before quality scaling and inflation (default: 200)")
    p.add_argument("--initial-rent-mode", choices=(*INITIAL_RENT_MODES, "reference"), default=RunConfig.initial_rent_mode)
    p.add_argument("--initial-rent-maintenance-multiplier", type=float, default=2.,
                   help="Fixed-upkeep multiplier for the opening rent level (default: 2)")
    p.add_argument("--initial-rent-condition-premium", type=float, default=RunConfig.initial_rent_condition_premium,
                   help="Monthly dollars per condition point in condition_premium mode (default: 50)")
    for key in BAND_PARAMETERS:
        p.add_argument("--" + key.replace("_", "-"), type=float, default=getattr(EconomyConfig, key))
    p.add_argument("--maintenance-model", choices=("condition", "banded", "affine", "linear"), default=EconomyConfig.maintenance_cost_model)
    p.add_argument("--maintenance-quality-sensitivity", type=float, default=1.)
    return p


if __name__ == "__main__":
    parser = make_parser()
    args = parser.parse_args()
    try:
        generate(args)
    except ValueError as exc:
        parser.error(str(exc))
