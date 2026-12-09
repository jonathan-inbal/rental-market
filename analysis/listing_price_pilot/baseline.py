"""Run the baseline and retain restart states for the paired continuations."""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
from time import monotonic
from pathlib import Path
import sys

from branches import ListingExperiment, ROOT
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.demographics import census_spec
from rental_abm.initialization import apply_stabilization_to_opening_city
from rental_abm.simulation import Simulation
from rental_abm.storage import write_json
sys.path.insert(0, str(ROOT / "scripts"))
from generate_demographics import generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=95843)
    args = parser.parse_args()
    start = monotonic()
    base = load_config(DEFAULT_CONFIG_PATH)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    root = Path(base.run.save_dir) / f"listing_price_pilot_{stamp}"
    root.mkdir()
    print(root, flush=True)
    folder, _ = generate(DEFAULT_CONFIG_PATH, root/"inputs", census_spec(**base.economy.demographics), args.seed)
    cfg = load_config(folder/"run.toml")
    cfg = replace(cfg, run=replace(cfg.run, seed=args.seed, months=360),
                  economy=replace(cfg.economy, immigration_rate=.07))
    opening = Simulation(cfg).city
    apply_stabilization_to_opening_city(opening, 0., args.seed)
    cfg = replace(cfg, run=replace(cfg.run, scenario="free_market", initial_stabilized_share=0.))
    sim = ListingExperiment(cfg, city=opening)
    sim.output = root
    sim.checkpoint_dir = root/"restart_states"
    sim.checkpoint_dir.mkdir()
    path = sim.run(source_config=folder/"run.toml", output_dir=root)
    write_json(root/"baseline.json", dict(path=path.name, seed=args.seed, baseline_seconds=monotonic()-start))
    print(f"Baseline complete {path}", flush=True)


if __name__ == "__main__":
    main()
