"""Run one policy. Usable directly from an unpacked source tree."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import argparse
from dataclasses import replace
from rental_abm.config import load_config, load_saved_config, ALL_SCENARIOS, DEFAULT_CONFIG_PATH, FIXED_POLICY_SHARES
from rental_abm.simulation import Simulation
from rental_abm.vacancy_beliefs import RULES as VACANCY_BELIEF_RULES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--config", type=Path)
    source.add_argument("--replay", type=Path, help="Run today's model with the saved opening city and settings")
    parser.add_argument("--scenario", choices=ALL_SCENARIOS)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--vacancy-belief-rule", choices=VACANCY_BELIEF_RULES)
    parser.add_argument("--months", type=int)
    parser.add_argument("--opening-horizon-months", type=int, help="Fixed lease-pricing window in standard cities, including months spent vacant.")
    parser.add_argument("--reserve-horizon-months", type=int, help="Direct-entry horizon for historical alternative-use reserves. Standard conversions use economy.full_renovation_horizon_months.")
    parser.add_argument("--vacancy-deadline-months", type=int, help="Complete vacant months before the first withdrawal review in the standard city")
    parser.add_argument("--renovation-horizon-months", type=int, help="Discounted project months, including construction in the shared model")
    parser.add_argument("--save-dir", type=Path, help="Parent directory; each run creates a new timestamped folder inside it")
    parser.add_argument("--annual-discount-rate", type=float, help="Shared effective annual rate; 0.07 means 7%% (overrides TOML)")
    parser.add_argument("--buyout-payout-years", type=float, help="Buyout income duration in years; must correspond to whole months (overrides TOML)")
    parser.add_argument("--buyout-landlord-years", type=float, help="Years of incremental rent included in the landlord's buyout valuation")
    parser.add_argument("--initial-stabilized-share", type=float, help="Fraction of units initially designated for stabilization (0.50 means 50%%)")
    parser.add_argument("--inflation-rate", type=float, help="Shared annual income and maintenance inflation; 0.03 means 3%%")
    parser.add_argument("--immigration-rate", type=float, help="Annual arrivals / initial households; 0.005 means 0.5%%")
    parser.add_argument("--plot", action="store_true", help="Accepted for compatibility; graphs are always generated")
    args = parser.parse_args()
    config_path = args.config or DEFAULT_CONFIG_PATH
    cfg = load_saved_config(args.replay) if args.replay else load_config(config_path)
    horizons = {name:getattr(args,name) for name in ("opening_horizon_months","reserve_horizon_months","vacancy_deadline_months")
                if getattr(args,name) is not None}
    if horizons:
        cfg = replace(cfg, pricing=replace(cfg.pricing, **horizons))
    if args.renovation_horizon_months is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, renovation_horizon_months=args.renovation_horizon_months))
    if args.initial_stabilized_share is not None:
        scenario = args.scenario or cfg.run.scenario
        if scenario in FIXED_POLICY_SHARES and args.initial_stabilized_share != FIXED_POLICY_SHARES[scenario]:
            parser.error(f"{scenario} requires {FIXED_POLICY_SHARES[scenario]:.0%} coverage")
        if args.replay or cfg.run.initial_state_path:
            parser.error("--initial-stabilized-share cannot change a saved initial state")
        cfg = replace(cfg, run=replace(cfg.run, initial_stabilized_share=args.initial_stabilized_share))
    if args.annual_discount_rate is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, annual_discount_rate=args.annual_discount_rate))
    if args.buyout_payout_years is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, buyout_payout_years=args.buyout_payout_years))
    if args.buyout_landlord_years is not None:
        cfg = replace(cfg, economy=replace(cfg.economy, buyout_landlord_years=args.buyout_landlord_years))
    for name in ("inflation_rate", "immigration_rate"):
        if getattr(args, name) is not None:
            cfg = replace(cfg, economy=replace(cfg.economy, **{name: getattr(args, name)}))
    if args.vacancy_belief_rule:
        cfg = replace(cfg, pricing=replace(cfg.pricing, vacancy_belief_rule=args.vacancy_belief_rule))
    cfg.validate()
    overrides = {k: getattr(args, k) for k in ("scenario", "seed", "months") if getattr(args, k) is not None}
    if args.save_dir:
        overrides["save_dir"] = str(args.save_dir.resolve())
    cfg = replace(cfg, run=replace(cfg.run, **overrides))
    path = Simulation(cfg).run(source_config=None if args.replay else config_path)
    print(f"Saved run: {path}")
    graphs = ", ".join(p.name for p in sorted((path / "plots").iterdir()) if p.suffix in (".png", ".pdf"))
    print(f"Saved graphs: {path / 'plots'} ({graphs})")


if __name__ == "__main__":
    main()
