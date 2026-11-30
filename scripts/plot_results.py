"""Plot saved runs without rerunning simulations; accepts runs or experiment folders."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import argparse
from rental_abm.plotting import find_runs, plot_run, plot_comparison


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="Run directories, monthly.csv files, or an experiment folder")
    parser.add_argument("--output-dir", type=Path, help="Directory for the combined comparison (per-run plots stay with each run)")
    args = parser.parse_args()
    runs = find_runs(args.paths)
    for path in runs:
        print(plot_run(path))
    if len(runs) > 1:
        output = args.output_dir or args.paths[0] / "plots"
        if args.paths[0].is_file() and args.output_dir is None:
            output = args.paths[0].parent / "plots"
        print(plot_comparison(runs, output))


if __name__ == "__main__":
    main()
