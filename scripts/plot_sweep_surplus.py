"""Draw stacked surplus bars from a saved seed-sweep welfare CSV."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rental_abm.seed_comparison import plot_stacked_welfare


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("welfare_csv", type=Path, help="Path to welfare_months_FIRST_LAST.csv")
    png = plot_stacked_welfare(parser.parse_args().welfare_csv)
    print(png, png.with_suffix(".pdf"), sep="\n")
