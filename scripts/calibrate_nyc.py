"""Fit a bounded grid against NYC 2023 rental moments and evaluate the selected setting on held-out seeds."""
import argparse
from dataclasses import replace
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
import numpy as np
import pandas as pd
from rental_abm.calibration import NYCHVS, TARGETS
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.simulation import Simulation
from rental_abm.storage import write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--months", type=int)
    parser.add_argument("--window", type=int, default=12)
    parser.add_argument("--spending", nargs="+", type=float, default=[1.5,2.,2.5])
    parser.add_argument("--vacancy-markdown", nargs="+", type=float, default=[.01,.02,.03])
    parser.add_argument("--training-seeds", nargs="+", type=int, default=[123,124])
    parser.add_argument("--validation-seeds", nargs="+", type=int, default=[125,126])
    parser.add_argument("--save-dir", type=Path)
    args = parser.parse_args()
    cfg = load_config(args.config)
    months = cfg.run.months if args.months is None else args.months
    if not 1 <= args.window <= months-max(11, cfg.run.report_burn_in_months) or not cfg.economy.utility_quality_reference:
        parser.error("requires an active review preset and an observation window starting at month 12 or later")
    if (set(args.training_seeds) & set(args.validation_seeds) or
        any(len(x)!=len(set(x)) for x in (args.training_seeds,args.validation_seeds,args.spending,args.vacancy_markdown))):
        parser.error("use distinct grid values and disjoint seeds")
    root = (args.save_dir or Path(cfg.run.save_dir))/("nyc_calibration_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    root.mkdir(parents=True)
    manifest = dict(source=NYCHVS,targets=TARGETS,months=months,window=args.window,
                    training_seeds=args.training_seeds,validation_seeds=args.validation_seeds,
                    config=str(args.config.resolve()),status="running")
    write_json(root/"experiment.json",manifest)
    rows = []
    def evaluate(stage, spending, markdown, seed):
        config = replace(cfg,run=replace(cfg.run,months=months,seed=seed),
                         pricing=replace(cfg.pricing,vacancy_discount_rate=markdown),
                         economy=replace(cfg.economy,spending_utility_multiplier=spending))
        path = Simulation(config).run(source_config=args.config,output_dir=root/stage)
        data = pd.read_csv(path/"nyc_calibration.csv").tail(args.window)
        moments = data[list(TARGETS)].mean()
        if not np.isfinite(moments).all():
            raise ValueError("Insufficient observed NYC calibration moments")
        loss = ((moments/pd.Series(TARGETS)-1)**2).mean()
        rows.append(dict(stage=stage,seed=seed,spending=spending,vacancy_markdown=markdown,
                         loss=loss,run=str(path.relative_to(root)),**moments))
        pd.DataFrame(rows).to_csv(root/"fit.csv",index=False)
    try:
        for spending,markdown,seed in product(args.spending,args.vacancy_markdown,args.training_seeds):
            evaluate("training",spending,markdown,seed)
        scores=pd.DataFrame(rows).groupby(["spending","vacancy_markdown"]).loss.mean()
        spending,markdown=scores.idxmin()
        for seed in args.validation_seeds:
            evaluate("validation",spending,markdown,seed)
        manifest.update(status="completed",selected_spending=spending,selected_vacancy_markdown=markdown,
                        training_loss=scores.min(),validation_loss=pd.DataFrame(rows).query("stage=='validation'").loss.mean())
    except BaseException:
        manifest["status"]="failed"
        raise
    finally:
        write_json(root/"experiment.json",manifest)
    print(root)


if __name__ == "__main__":
    main()

