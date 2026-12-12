"""Run paired opening-price diagnostics around the standard free-market city."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
import json
from pathlib import Path

from diagnostic import baseline, ORIGINS, HORIZON


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["baseline", "trials", "report", "renovations", "renovation-pairs", "renovation-pairs-report"])
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--appraisals",type=Path,help="Opening-state valuation folder for a saved renovation-pairs report")
    parser.add_argument("--seeds", type=int, nargs="+", default=[73129, 95843])
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--per-seed", type=int, default=15)
    args = parser.parse_args()
    folder = args.folder
    if args.stage == "baseline":
        if not folder:
            folder = Path("save/diagnostics")/datetime.now().strftime("paired_listing_prices_%Y-%m-%d--%H-%M-%S")
        folder.mkdir(parents=True, exist_ok=False)
        print(folder.resolve(), flush=True)
        (folder/"design.json").write_text(json.dumps(dict(seeds=args.seeds, origins=list(ORIGINS),
            horizon=HORIZON, per_seed=args.per_seed, workers=args.workers, policy="free_market",
            immigration_rate=.07), indent=2))
        with ProcessPoolExecutor(max_workers=min(args.workers, len(args.seeds))) as pool:
            list(pool.map(baseline, [folder]*len(args.seeds), args.seeds))
    elif folder is None:
        parser.error("--folder must identify an existing diagnostic")
    elif args.stage == "renovations":
        from investment_review import review_investments
        review_investments(folder)
    elif args.stage == "renovation-pairs":
        from renovation_pairs import run_investment_pairs
        run_investment_pairs(folder,args.workers)
    elif args.stage == "renovation-pairs-report":
        from renovation_pairs import report_investment_pairs
        report_investment_pairs(folder,args.appraisals)
    else:
        from trial_results import run_trials, report
        if args.stage == "trials":
            run_trials(folder, args.workers)
        else:
            report(folder)


if __name__ == "__main__":
    main()
