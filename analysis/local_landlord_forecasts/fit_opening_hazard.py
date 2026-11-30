"""Estimate the one-month lease-up model from an archived paired validation experiment."""
from argparse import ArgumentParser
from pathlib import Path
import json

import numpy as np
import pandas as pd
from scipy.special import expit

from regression import FEATURES, dataset, wait_fit


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    runs = json.loads((args.archive / "experiment.json").read_text())["runs"]
    samples = []
    for run in runs:
        if run["stage"] == "validation" and run["seed"] in (125, 126):
            data = dataset((run["policy"], run["seed"], args.archive / run["path"]))
            samples.append(data[["seed", "month", "wait", *FEATURES]])
    data = pd.concat(samples, ignore_index=True)
    train = data[data.seed.eq(125) & data.month.between(120, 227)]
    test = data[data.seed.eq(126) & data.month.between(240, 349)]
    terms = list(range(len(FEATURES)))
    weights = wait_fit(train[list(FEATURES)].to_numpy(), train.wait.gt(0).to_numpy(float), terms, True,
                       min_mean_age=0.2)
    print("opening_hazard_weights =", weights.tolist())
    for label, frame in [("training", train), ("held out", test)]:
        signed = frame.wait.eq(0).to_numpy()
        p = expit(-(frame[list(FEATURES)].to_numpy() @ weights))
        print(label, "postings", len(frame), "actual", signed.mean(), "predicted", p.mean(),
              "Brier", np.mean((signed - p)**2),
              "constant Brier", np.mean((signed - train.wait.eq(0).mean())**2))


if __name__ == "__main__":
    main()
