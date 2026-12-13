from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dataclasses import replace, asdict
from rental_abm.config import load_config
from rental_abm.simulation import Simulation


def config(scenario="buyout_reset", months=12, **economy):
    cfg = load_config(ROOT / "configs/example.toml")
    economy = {"income_inflation_enabled": False, "maintenance_cost_model": "input_linear", "immigration_sampling_mode": "bootstrap", "coethnic_preference_strength": 0.0, "attachment_max_bonus": 0.0, "initialize_missing_tenant_ages": False,"suburbs_pricing_mode": "feedback","spending_utility_multiplier": 1.0,"suburbs_maintenance_floor_enabled": False, "commuting_enabled": False, "minimum_quality": .5, "maximum_quality": None, "renovation_enabled": False, "degradation_enabled": False, "suburbs_rent_adjustment_speed": 0.0, "preference_noise_std": 0.0, "suburbs_affinity_std": 0.0, "inflation_rate": 0.0, "immigration_rate": 0.0, "outside_option_mode": "fixed", **economy}
    economy.setdefault("randomize_initial_renovation_timing", False)
    economy.setdefault("housing_forecast_rule", "fixed_horizon")
    economy.setdefault("suburbs_rent_index", "active_market_rents")
    # Legacy decision fixtures assert exact prices and opt into new pricing noise explicitly.
    return replace(cfg, run=replace(cfg.run, scenario=scenario, months=months, report_burn_in_months=0, initialization="assigned",initial_matching_reconsideration=False,initial_population_mode="fixed"),
                   pricing=replace(cfg.pricing, opening_listing_error_rate=0.),
                   economy=replace(cfg.economy, **economy))


def balance(city):
    return sum(l.cash for l in city.landlords.values()) + sum(p.escrow for p in city.pending)
