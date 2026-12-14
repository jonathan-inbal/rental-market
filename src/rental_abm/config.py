"""TOML configuration with explicit validated baseline parameters."""
from dataclasses import asdict, dataclass, field
from pathlib import Path
import math
import json
import tomllib
from .report_window import DEFAULT_REPORT_BURN_IN
from .initial_rents import INITIAL_RENT_MODES
from .maintenance import DEFAULT_RENOVATION_OPERATING_COST_RULE, validate_bands
from .profit_coefficients import ProfitModel, standard_profit_model

SCENARIOS = ("free_market", "stabilized", "buyout_reset")
SWEEP_STABILIZED_SHARES = {"free_market": 0., "stabilized": .5, "buyout_reset": 1.}
FOUR_POLICY_SHARES = {**SWEEP_STABILIZED_SHARES, "stabilized_full": 1.}
FIXED_POLICY_SHARES = {"stabilized_full": 1., "buyout_reset_half": .5}
STANDARD_TEST_SHARES = {**SWEEP_STABILIZED_SHARES, "buyout_reset_half": FIXED_POLICY_SHARES["buyout_reset_half"],
                        "stabilized_full": FIXED_POLICY_SHARES["stabilized_full"]}
BUYOUT_RESET_SCENARIOS = ("buyout_reset", "buyout_reset_half")
PERPETUAL_STABILIZATION = ("stabilized", "stabilized_full")
MATCHED_BUYOUT_SCENARIOS = (*SCENARIOS, "vacancy_reset")
ALL_SCENARIOS = (*MATCHED_BUYOUT_SCENARIOS, *FIXED_POLICY_SHARES)
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs/city_900_units_630_households_360_months.toml"
DEFAULT_WITHDRAWN_MONTHLY_COST = 100.


def normalize_tax_rate(settings: dict) -> None:
    """Read the former name in saved settings. An explicit tax_rate takes precedence."""
    if "maintenance_rent_share" in settings:
        settings.setdefault("tax_rate", settings.pop("maintenance_rent_share"))


def normalize_risk_discount(settings: dict) -> None:
    """Preserve the explicit renewal discount in older TOMLs and saved runs."""
    if "renewal_discount" in settings:
        settings.setdefault("risk_discount", settings.pop("renewal_discount"))


def restore_reserve_settings(settings: dict) -> None:
    if "require_full_renovation_below_minimum" not in settings:
        settings["require_full_renovation_below_minimum"] = False
        if settings.get("reservation_profit_rule") == "maintenance_share":
            settings.setdefault("reserve_initial_quality", 1.)
        else:
            # The older opening-margin rule always copied each original's condition.
            settings["reserve_initial_quality"] = None
    if settings.get("reservation_profit_rule") == "maintenance_share" and settings.get("reserve_initial_quality") != 0:
        settings.setdefault("reserve_profit_share", [.50, 2.])  # Historical rentable reserves.


@dataclass(frozen=True)
class RunConfig:
    scenario: str
    months: int
    seed: int
    data_dir: str
    save_dir: str
    initial_state_path: str | None = None
    initialization: str = "matching"
    initial_price_discovery: bool = False
    initial_price_discovery_max_rounds: int = 240
    initial_rent_maintenance_multiplier: float | None = None
    initial_matching_reconsideration: bool = True
    comparison_shared_initialization: bool = True
    initial_population_mode: str = "city_choice"
    initial_selection_max_rounds: int = 240
    initial_listing_limit: int | None = None
    initial_stabilized_share: float | str = 0.5
    units_per_landlord: int | None = None
    reserve_units_per_initial_unit: int = 0
    report_burn_in_months: int = DEFAULT_REPORT_BURN_IN
    initial_rent_mode: str = "condition_premium"
    initial_rent_condition_premium: float = 50.0  # Monthly dollars per physical-condition point.
    reassign_information_roles: tuple[str, ...] = ()

    def __post_init__(self):
        roles = tuple(self.reassign_information_roles)
        if any(role not in ("landlord", "tenant") for role in roles):
            raise ValueError("Information overrides must name landlord or tenant")
        object.__setattr__(self, "reassign_information_roles", roles)
        if self.scenario in FIXED_POLICY_SHARES:
            object.__setattr__(self, "initial_stabilized_share", FIXED_POLICY_SHARES[self.scenario])


@dataclass(frozen=True)
class EconomyConfig:
    annual_cap: float
    review_interval: int
    horizon: int
    annual_discount_rate: float  # effective annual rate, shared by all agents
    buyout_payout_years: float  # duration of each purchased monthly income stream
    turnover_cost: float
    bargaining_share: float
    utility_tolerance: float
    root_tolerance: float
    search_limit: int | str
    outside_rent: float
    outside_quality: float
    outside_attributes: dict[str, float]
    inflation_rate: float = 0.0  # constant-dollar default; optional shared annual price-level change
    income_inflation_enabled: bool = False
    maintenance_cost_model: str = "condition"
    maintenance_middle_factor: float = 2.25
    maintenance_low_threshold: float = 3.
    maintenance_high_threshold: float = 7.
    maintenance_low_entry: float = .10
    maintenance_low_curvature: float = 101 / 360
    maintenance_high_curvature: float = 5 / 81
    maintenance_discount_start_quality: float = 4.
    maintenance_discount_at_ten: float = 1 / 9  # Fraction of middle upkeep saved at quality 10, at sensitivity 1.
    maintenance_quality_sensitivity: float = 1.0
    tax_rate: float = 0.0  # Fraction of comparable annual rent, billed monthly.
    maintenance_rent_review_years: float = 1.0
    withdrawn_monthly_cost: float = DEFAULT_WITHDRAWN_MONTHLY_COST
    immigration_sampling_mode: str = "census"
    demographics: dict = field(default_factory=dict)
    coethnic_preference_strength: float = 0.3
    coethnic_target_share: float = 2 / 3
    immigration_rate: float = 0.005  # annual arrivals as a fraction of initial households
    outside_option_mode: str = "initial_average"
    neighborhood_income_effect: float = 1.0
    neighborhood_condition_effect: float = 0.25
    neighborhood_condition_reference: float = 5.0
    neighborhood_income_feedback_start_month: int = 0
    neighborhood_income_feedback_after_matching: bool = False
    income_reference_mode: str = "initial"
    utility_quality_reference: float | None = None
    quality_utility_rule: str = "centered"
    quality_weight_rule: str = "preference"
    quality_center_base: float = 2.5
    quality_center_p95: float = 4.
    quality_center_p99: float = 5.
    quality_center_std: float = .6
    quality_utility_strength: float = 3.
    quality_utility_softness: float = 2.
    utility_attribute_reference: float = 0.
    suburbs_rent_index: str = "vacancy_listings"
    suburbs_index_months: int = 12
    suburbs_index_quality: float = 5.
    suburbs_quality_elasticity: float = 0.5
    renovation_evidence: str = "rent_per_quality"
    renovation_decision_rule: str = "feasible_alternatives"
    renovation_npv_screening: bool = True
    renovation_valuation_rule: str = "discounted_cash_flow"
    reserve_appraisal_interval_months: int = 12
    investment_priority: str = "net_present_value"
    capital_allocation_rule: str = "negotiated_npv"
    renovation_relet_prior_months: int = 1
    renovation_tenancy: str = "displace"
    buyouts_enabled: bool = True
    buyout_no_deal: str = "stay"
    tenant_aging_enabled: bool = False
    lifecycle_enabled: bool = False  # Historical retirement and household dissolution experiment.
    retirement_age: float = 65.
    retirement_income_ratio: float = 0.7
    stabilized_cap_mode: str = "fixed"
    income_preference_sensitivity: float = 1.0
    spending_utility_multiplier: float = 2.0
    monthly_nonhousing_expenses: float = 300.0
    surplus_utility_reference: str = "suburbs"
    buyout_surplus_accounting: str = "lump_sum_at_completion"
    reservation_profit_rule: str = "opening_margin"
    original_profit_share: tuple[float, float] = (.10, .40)
    reserve_profit_share: tuple[float, float] | None = None  # Historical rentable reserve supply only.
    reserve_initial_quality: float | None = 0.  # None reproduces historical reserve copies of original units.
    reserve_premium_p10: float = .15
    reserve_premium_median: float = .40
    initialize_missing_tenant_ages: bool = True
    attachment_max_bonus: float = 0.2
    neighborhood_attachment_max_bonus: float | None = None
    neighborhood_attachment_tenure_scale_months: float = 60.0
    attachment_tenure_scale_months: float = 60.0
    attachment_age_min: float = 18.0
    attachment_age_max: float = 80.0
    attachment_young_age_factor: float = 0.5
    tenant_moving_cost_income_share: float = 0.0
    tenant_moving_cost_months: int = 24
    preference_noise_std: float = 0.1  # Log-space spread of multiplicative taste perturbations.
    suburbs_affinity_mean: float = 0.0
    suburbs_affinity_std: float = 0.35
    suburbs_pricing_mode: str = "median_ratio"
    suburbs_occupancy_base: str = "all_units"
    suburbs_ratio_min: float = 0.5
    suburbs_ratio_max: float = 5.0
    suburbs_ratio_occupancy_low: float = 0.70
    suburbs_ratio_occupancy_high: float = 0.95
    suburbs_ratio_at_low: float = 1.0
    suburbs_ratio_at_high: float = 0.7
    suburbs_target_occupancy: float = 0.85
    suburbs_rent_adjustment_speed: float = 1.0 # Annual log rent response per occupancy gap.
    suburbs_maintenance_floor_enabled: bool = False
    suburbs_initial_maintenance_cost: float | None = None

    renovation_enabled: bool = True
    renovation_valuation_mode: str = "incremental"
    renovation_horizon_months: int | None = 120  # Shared rule counts from commitment. None replays the historical perpetuity.
    renovation_cooldown_months: int = 120
    randomize_initial_renovation_timing: bool = True
    renovation_lookback_months: int = 3
    renovation_quality_gains: tuple[float, ...] = (1.0, 2.0)
    renovation_cost_rule: str = "rent_multiple"
    renovation_fixed_costs: tuple[float, ...] = (15000., 40000.)
    full_renovation_min_quality: int = 4
    full_renovation_max_quality: int = 10
    full_renovation_base_cost: float = 100000.
    full_renovation_increment: float = 10000.
    full_renovation_increment_step: float = 5000.
    full_renovation_duration: int = 8
    full_renovation_horizon_months: int = 240
    renovation_rent_multipliers: tuple[float, ...] = (4.0, 10.0)
    renovation_durations: tuple[int, ...] = (1, 3)
    degradation_enabled: bool = True
    randomize_initial_degradation_timing: bool = True
    degradation_interval_months: int = 120
    degradation_quality_loss: float = 1.0
    minimum_quality: float = 1.0
    maximum_quality: float | None = 10.0
    commuting_enabled: bool = True
    core_neighborhood_id: str | None = None
    core_workplace_share: float = 0.75
    core_commute_min: float = 20.0
    core_commute_max: float = 40.0
    adjacent_commute_min: float = 25.0
    adjacent_commute_max: float = 35.0
    commute_diagonal_adjacency: bool = False
    same_neighborhood_commute: float = 10.0
    suburbs_peripheral_commute: float = 60.0
    suburbs_core_commute: float = 90.0
    commute_utility_strength: float = 1.5
    commute_income_sensitivity: float = 1.0

    tenant_information_rule: str = "legacy"
    tenant_information_min: float = 0.25
    tenant_information_max: float = 0.75
    landlord_information_rule: str = "legacy"
    landlord_information_min: float = 0.25
    landlord_information_max: float = 0.75
    buyout_landlord_years: float | None = None
    buyout_tenant_forecast: str = "standard"
    housing_forecast_rule: str = "lease_term"
    renewal_timing: str = "notice_and_expiry"
    notice_search_rule: str = "rent_margin_recall"
    notice_rent_margin: float = 50.0
    require_full_renovation_below_minimum: bool = True
    renovation_operating_cost_rule: str = DEFAULT_RENOVATION_OPERATING_COST_RULE

    @property
    def rental_quality_floor(self):
        return self.minimum_quality if self.require_full_renovation_below_minimum else 0.

    @property
    def conversion_only_reserves(self):
        """An initially unlettable reserve is supplied through full renovation."""
        q = self.reserve_initial_quality
        return q is not None and (q == 0 or q < self.rental_quality_floor)

    def reservation_share_for(self, unit):
        if self.conversion_only_reserves and unit.is_reserve:
            return 0.
        return unit.reservation_profit_share

    def __post_init__(self):
        # Opening snapshots and older TOMLs can still contain the superseded range.
        if self.reserve_profit_share is not None and self.conversion_only_reserves:
            object.__setattr__(self, "reserve_profit_share", None)
        if self.neighborhood_attachment_max_bonus is None:
            object.__setattr__(self, "neighborhood_attachment_max_bonus", self.attachment_max_bonus)

    def __setstate__(self, state):
        # Local experiment checkpoints also contain pickled resolved configurations.
        normalize_tax_rate(state)
        restore_reserve_settings(state)
        state.setdefault("renovation_operating_cost_rule", "full" if state.get("renovation_cost_rule") == "fixed" else "none")
        self.__dict__.update({"neighborhood_attachment_max_bonus": 0., "notice_search_rule": "best_visible",
                              "quality_weight_rule": "archived_bound",
                              "renovation_npv_screening": False,
                              "tenant_aging_enabled": True,
                              "reserve_appraisal_interval_months": 1, "investment_priority": "equivalent_monthly_gain",
                              "capital_allocation_rule": "projects_first",
                              "housing_forecast_rule": "fixed_horizon", "suburbs_rent_index": "occupied_contracts",
                              "quality_utility_rule": "log_premium", "maintenance_cost_model": "affine",
                              "withdrawn_monthly_cost": 0., **state})
        self.__post_init__()


    @property
    def monthly_inflation_rate(self) -> float:
        return math.expm1(math.log1p(self.inflation_rate) / 12)

    @property
    def maintenance_rent_review_months(self) -> int:
        return round(12 * self.maintenance_rent_review_years)


    @property
    def buyout_payout_months(self) -> int:
        return round(12 * self.buyout_payout_years)

    @property
    def buyout_landlord_months(self) -> int:
        return self.horizon if self.buyout_landlord_years is None else round(12 * self.buyout_landlord_years)

    @property
    def monthly_discount_rate(self) -> float:
        return math.expm1(math.log1p(self.annual_discount_rate) / 12)

    @property
    def monthly_discount_factor(self) -> float:
        return 1 / (1 + self.monthly_discount_rate)


@dataclass(frozen=True)
class PricingConfig:
    lookback_months: int
    minimum_observations: int
    acceptance_intercept: float
    acceptance_slope: float
    grid_min_multiplier: float
    grid_max_multiplier: float
    grid_points: int
    vacancy_discount_rate: float = 0.02
    withdrawal_rule: str = "market_support"
    vacancy_floor_multiple: float = 1.2
    vacancy_floor_months: int = 6  # Legacy floor-clock rule only.
    withdrawal_use_current_unregulated_leases: bool = True
    comparable_quality_band: float = 1.0
    comparable_quality_adjustment: float = 0.10
    comparable_markup: float = 0.0  # Only archived signed-contract pricing uses this setting.
    comparable_evidence: str = "posted_listings"
    risk_discount: float = 0.02
    renewal_pricing_rule: str = "acceptance_model"  # Historical shared-profit configurations.
    vacancy_wait_weights: tuple[float, ...] = ()
    vacancy_rent_intercept: float = 0.
    vacancy_rent_wait_discount: float = 0.
    opening_listing_markup: float = 0.
    vacancy_markdown_after_months: int = 1
    vacancy_markdown_rule: str = "expected_wait"  # Shared-profit listings in older configurations.
    vacancy_second_markdown_after_months: int = 12
    vacancy_second_discount_rate: float = .05
    opening_rent_rule: str = "comparable"
    opening_hazard_weights: tuple[float, ...] = ()
    opening_horizon_months: int = 36
    cash_flow_rule: str = "tenancy_calendar"
    renewal_retention_prior: float = .75
    renewal_retention_prior_weight: float = 4.
    rental_horizon_rule: str = "fixed"
    vacancy_forecast_limit_months: int = 36
    occupied_rent_cap_multiple: float | None = None
    quote_reference_rule: str = "occupied_contracts"  # Default for earlier saved configurations.
    opening_decision_rule: str = "reference"
    renovation_quote_rule: str = "target_only"  # Historical configurations used just the upgraded unit's menu.
    vacancy_forecast_rule: str = "unit_history"
    own_listing_memory_months: int = 36
    outcome_quote_spread: float = .10
    condition_quote_spread: float = .05
    condition_upside_weight: float = 2.  # Zero disables the quick-deal safeguard.
    condition_min_effective_rounds: float = 1.
    successor_vacancy_rule: str = "constant_quote"  # Historical calendar without a vacancy-age clock.
    outcome_price_width: float = .08
    outcome_quality_width: float = 1.
    outcome_prior_rounds: float = 8.
    outcome_min_quick_comps_for_increase: int = 0
    outcome_quick_match_rounds: int = 3
    listing_history_months: int = 12
    listing_price_buckets: int = 10
    listing_band_expansion: float = 1.
    listing_age_reference_months: float = 3.
    listing_age_price_slope: float = .01
    listing_age_max_adjustment: float = .05
    reserve_horizon_months: int = 240
    vacancy_deadline_months: int = 24
    withdrawal_max_wait_months: float = 6.
    withdrawal_cooldown_months: int | tuple[int, int] = (6, 18)
    profit_model: ProfitModel = field(default_factory=standard_profit_model)
    vacancy_belief_rule: str = "fitted"
    belief_intercept: float = 0.
    belief_price_weight: float = 4.
    belief_vacancy_weight: float = 4.
    belief_reference_vacancy: float = .10
    belief_learning_rate: float = .20
    belief_batch_damping: float = 10.
    stabilized_withdrawal_rule: str = "operating_loss"
    opening_listing_error_rate: float = .05

    @property
    def uses_tenancy_calendar(self):
        return (self.cash_flow_rule == "tenancy_calendar" and self.rental_horizon_rule == "fixed"
                and self.renewal_pricing_rule == "vacancy_parity")

    @property
    def uses_listing_reference(self):
        return self.quote_reference_rule in ("vacant_listings", "listing_price_buckets", "condition_buckets")

    @property
    def uses_listing_outcomes(self):
        return self.quote_reference_rule == "condition_buckets" or self.opening_decision_rule != "reference" or (
            self.vacancy_belief_rule != "fitted" and self.vacancy_forecast_rule != "market_prior")

    @property
    def markdown_milestones(self):
        if self.vacancy_markdown_rule == "milestones":
            return ((self.vacancy_markdown_after_months, self.vacancy_discount_rate),
                    (self.vacancy_second_markdown_after_months, self.vacancy_second_discount_rate))
        return ()

    def __post_init__(self):
        for key in ("opening_hazard_weights", "vacancy_wait_weights"):
            object.__setattr__(self, key, tuple(getattr(self,key)))
        if isinstance(self.withdrawal_cooldown_months, list):
            object.__setattr__(self, "withdrawal_cooldown_months", tuple(self.withdrawal_cooldown_months))
        if isinstance(self.profit_model, dict):
            object.__setattr__(self, "profit_model", ProfitModel(**self.profit_model))

    def __setstate__(self, state):
        self.__dict__.update({"cash_flow_rule": "legacy", "opening_listing_error_rate": 0., **state})


@dataclass(frozen=True)
class ComponentConfig:
    utility: str
    consumption: str
    search: str
    pricing: str
    valuation: str
    landlord_valuation: str
    bargaining: str


@dataclass(frozen=True)
class IncomeChange:
    month: int
    multiplier: float
    tenant_id: str = "*"


@dataclass(frozen=True)
class Config:
    run: RunConfig
    economy: EconomyConfig
    pricing: PricingConfig
    components: ComponentConfig
    income_changes: tuple[IncomeChange, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        r, e, p = self.run, self.economy, self.pricing
        if type(r.report_burn_in_months) is not int or r.report_burn_in_months < 0:
            raise ValueError("report_burn_in_months must be a nonnegative integer")
        if type(r.reserve_units_per_initial_unit) is not int or r.reserve_units_per_initial_unit < 0:
            raise ValueError("reserve_units_per_initial_unit must be a nonnegative integer")
        if e.reservation_profit_rule == "opening_margin" and not (0 < e.reserve_premium_p10 < e.reserve_premium_median < math.inf):
            raise ValueError("Reserve premiums must satisfy 0 < p10 < median and be finite")
        share = r.initial_stabilized_share
        if share != "input" and (isinstance(share, bool) or not isinstance(share, (int, float))
                                 or not 0 <= share <= 1):
            raise ValueError("initial_stabilized_share must be a fraction between 0 and 1 or 'input'")
        from .information import SCORE_RULES
        for role in ("tenant", "landlord"):
            rule = getattr(e, f"{role}_information_rule")
            lower = getattr(e, f"{role}_information_min")
            upper = getattr(e, f"{role}_information_max")
            if rule != "legacy" and rule not in SCORE_RULES:
                raise ValueError(f"Unknown {role} information rule: {rule}")
            if not 0 <= lower <= upper <= 1:
                raise ValueError(f"{role} information bounds must satisfy 0 <= min <= max <= 1")
        if e.notice_search_rule not in ("rent_margin_recall", "best_visible"):
            raise ValueError("unknown notice_search_rule")
        if not math.isfinite(e.notice_rent_margin) or e.notice_rent_margin < 0:
            raise ValueError("notice_rent_margin must be finite and nonnegative")
        if e.housing_forecast_rule not in ("lease_term", "fixed_horizon"):
            raise ValueError("Unknown household housing forecast rule")
        if e.housing_forecast_rule == "lease_term" and e.buyout_tenant_forecast == "payout":
            raise ValueError("Lease-term housing comparisons require the standard buyout tenant forecast")
        if e.buyout_tenant_forecast not in ("standard", "payout") or e.renewal_timing not in ("advance", "expiry", "notice_and_expiry"):
            raise ValueError("Invalid buyout tenant forecast or renewal timing")
        if any(not math.isfinite(value) or value < 0 for value in
               (p.comparable_quality_band, p.comparable_quality_adjustment, p.comparable_markup)):
            raise ValueError("Comparable pricing parameters must be finite and nonnegative")
        if p.withdrawal_rule not in ("market_support", "legacy_quote", "vacancy_clock", "vacancy_duration", "vacancy_wait_review"):
            raise ValueError("unknown withdrawal_rule")
        if not math.isfinite(p.withdrawal_max_wait_months) or p.withdrawal_max_wait_months < 0:
            raise ValueError("withdrawal_max_wait_months must be finite and nonnegative")
        cooldown = p.withdrawal_cooldown_months
        bounds = cooldown if isinstance(cooldown, tuple) else (cooldown, cooldown)
        if (len(bounds) != 2 or any(type(n) is not int or n < 0 for n in bounds)
                or bounds[0] > bounds[1]):
            raise ValueError("withdrawal_cooldown_months must be a nonnegative integer or an ordered [min, max] pair of nonnegative integers")
        if (not math.isfinite(p.vacancy_floor_multiple) or p.vacancy_floor_multiple < 1
                or type(p.vacancy_floor_months) is not int or p.vacancy_floor_months < 1):
            raise ValueError("invalid vacancy floor or duration")
        if (e.utility_quality_reference is not None and
                (not math.isfinite(e.utility_quality_reference) or e.utility_quality_reference <= 0)):
            raise ValueError("utility quality reference must be positive")
        if (not math.isfinite(e.utility_attribute_reference) or
                e.suburbs_rent_index not in ("vacancy_listings", "active_market_rents", "occupied_contracts", "market_signings")
                or type(e.suburbs_index_months) is not int or e.suburbs_index_months < 1
                or not math.isfinite(e.suburbs_index_quality) or e.suburbs_index_quality <= 0
                or not math.isfinite(e.suburbs_quality_elasticity) or e.suburbs_quality_elasticity < 0
                or e.renovation_evidence not in ("owner_comparables", "rent_per_quality", "shared_profit")
                or type(e.renovation_relet_prior_months) is not int or e.renovation_relet_prior_months < 0
                or e.renovation_tenancy not in ("displace", "vacant_only")
                or e.buyout_no_deal not in ("stay", "ordinary_choice")
                or type(e.buyouts_enabled) is not bool or type(e.lifecycle_enabled) is not bool
                or type(e.tenant_aging_enabled) is not bool
                or not math.isfinite(e.retirement_age) or e.retirement_age < 18
                or not 0 < e.retirement_income_ratio <= 1):
            raise ValueError("invalid economic review settings")
        if e.renovation_evidence == "owner_comparables" and e.renovation_valuation_mode != "incremental":
            raise ValueError("Owner-comparable renovation appraisal requires incremental valuation")
        if not isinstance(p.withdrawal_use_current_unregulated_leases,bool):
            raise ValueError("withdrawal_use_current_unregulated_leases must be boolean")
        if not isinstance(r.initial_matching_reconsideration,bool) or not isinstance(r.comparison_shared_initialization,bool):
            raise ValueError("initial_matching_reconsideration and comparison_shared_initialization must be boolean")
        if r.initial_listing_limit is not None and (type(r.initial_listing_limit) is not int or r.initial_listing_limit < 1):
            raise ValueError("initial_listing_limit must be a positive integer")
        if r.initial_population_mode not in ("fixed","city_choice"):
            raise ValueError("initial_population_mode must be fixed or city_choice")
        if e.income_reference_mode not in ("initial", "current"):
            raise ValueError("income_reference_mode must be initial or current")
        if e.surplus_utility_reference not in ("suburbs", "zero"):
            raise ValueError("surplus_utility_reference must be suburbs or zero")
        if e.buyout_surplus_accounting not in ("lump_sum_at_completion", "housing_only"):
            raise ValueError("Unknown buyout_surplus_accounting")
        if not isinstance(r.initial_selection_max_rounds,int) or isinstance(r.initial_selection_max_rounds,bool) or r.initial_selection_max_rounds<1:
            raise ValueError("initial_selection_max_rounds must be a positive integer")
        if r.initial_population_mode=="city_choice" and r.initial_price_discovery:
            raise ValueError("city_choice initialization holds opening quotes fixed; disable initial_price_discovery")
        if not isinstance(e.income_inflation_enabled, bool):
            raise ValueError("income_inflation_enabled must be boolean")
        if e.maintenance_cost_model not in ("condition", "banded", "affine", "input_linear"):
            raise ValueError("invalid maintenance_cost_model")
        validate_bands(e)
        if type(e.withdrawn_monthly_cost) not in (int, float) or not math.isfinite(e.withdrawn_monthly_cost) or e.withdrawn_monthly_cost < 0:
            raise ValueError("withdrawn_monthly_cost must be a finite nonnegative amount")
        if (e.quality_utility_rule not in ("centered", "log_premium")
                or e.quality_weight_rule not in ("preference", "archived_bound")
                or not 1 <= e.quality_center_base <= e.quality_center_p95 <= e.quality_center_p99 <= 10 or not 0 < e.quality_utility_softness < math.inf
                or any(not math.isfinite(v) or v < 0 for v in
                       (e.quality_center_std, e.quality_utility_strength))):
            raise ValueError("Invalid tenant quality preference parameters")
        if (type(e.tax_rate) not in (int, float)
                or not math.isfinite(e.tax_rate) or not 0 <= e.tax_rate <= 1):
            raise ValueError("tax_rate must be a fraction between 0 and 1")
        if type(e.maintenance_rent_review_years) not in (int, float):
            raise ValueError("maintenance_rent_review_years must specify a positive whole number of months")
        review_months = 12 * e.maintenance_rent_review_years
        if (not math.isfinite(review_months) or review_months < 1
                or not math.isclose(review_months, round(review_months), abs_tol=1e-9, rel_tol=0)):
            raise ValueError("maintenance_rent_review_years must specify a positive whole number of months")
        if r.units_per_landlord is not None and (type(r.units_per_landlord) is not int or r.units_per_landlord < 1):
            raise ValueError("units_per_landlord must be a positive integer")
        if not 0 <= e.coethnic_target_share <= 1:
            raise ValueError("coethnic_target_share must be between zero and one")
        if any(not math.isfinite(v) or v < 0 for v in (e.maintenance_quality_sensitivity, e.coethnic_preference_strength)):
            raise ValueError("maintenance sensitivity and coethnic strength must be finite and nonnegative")
        if e.immigration_sampling_mode not in ("census", "bootstrap"):
            raise ValueError("invalid immigration_sampling_mode")
        from .demographics import census_spec
        spec = census_spec(**e.demographics)
        spec.validate()
        if e.immigration_sampling_mode == "census" and (spec.age_model != "census" or any(spec.age_income_rho)):
            raise ValueError("Census candidate sampling requires census ages and zero copula correlation")
        if r.scenario not in ALL_SCENARIOS:
            raise ValueError(f"scenario must be one of {ALL_SCENARIOS}")
        if r.initial_rent_maintenance_multiplier is not None and (not math.isfinite(r.initial_rent_maintenance_multiplier) or r.initial_rent_maintenance_multiplier < 1):
            raise ValueError("initial_rent_maintenance_multiplier must be finite and >= 1, or None for pricing-rule initialization")
        if r.initial_rent_mode not in INITIAL_RENT_MODES:
            raise ValueError(f"initial_rent_mode must be one of {INITIAL_RENT_MODES}")
        premium = r.initial_rent_condition_premium
        if type(premium) not in (int, float) or not math.isfinite(premium) or premium < 0:
            raise ValueError("initial_rent_condition_premium must be finite and nonnegative")
        if not isinstance(r.initial_price_discovery,bool) or not isinstance(r.initial_price_discovery_max_rounds,int) or r.initial_price_discovery_max_rounds < 1:
            raise ValueError("invalid initial price discovery settings")
        if e.stabilized_cap_mode not in ("fixed","inflation"):
            raise ValueError("stabilized_cap_mode must be fixed or inflation")
        if not isinstance(e.neighborhood_income_feedback_start_month,int) or e.neighborhood_income_feedback_start_month < 0:
            raise ValueError("neighborhood income feedback start month must be nonnegative")
        if not isinstance(e.neighborhood_income_feedback_after_matching, bool):
            raise ValueError("neighborhood_income_feedback_after_matching must be a boolean")
        if r.initialization not in ("matching", "assigned"):
            raise ValueError("initialization must be 'matching' or 'assigned'")
        if e.outside_option_mode not in ("initial_average", "fixed"):
            raise ValueError("outside_option_mode must be 'initial_average' or 'fixed'")
        if any(not math.isfinite(rate) or rate < 0 for rate in (e.inflation_rate, e.immigration_rate)):
            raise ValueError("inflation_rate and immigration_rate must be finite and nonnegative")
        for name in ("neighborhood_income_effect", "neighborhood_condition_effect",
                     "neighborhood_condition_reference", "income_preference_sensitivity"):
            value = getattr(e, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if any(not math.isfinite(v) or v < 0 for v in (e.preference_noise_std, e.suburbs_affinity_std)):
            raise ValueError("preference_noise_std and suburbs_affinity_std must be finite and nonnegative")
        if e.suburbs_pricing_mode not in ("median_ratio","feedback"):
            raise ValueError("invalid suburbs_pricing_mode")
        if e.suburbs_occupancy_base not in ("all_units", "on_market"):
            raise ValueError("suburbs_occupancy_base must be all_units or on_market")
        values=(e.suburbs_ratio_min,e.suburbs_ratio_max,e.suburbs_ratio_occupancy_low,
                e.suburbs_ratio_occupancy_high,e.suburbs_ratio_at_low,e.suburbs_ratio_at_high)
        if not all(math.isfinite(v) for v in values):
            raise ValueError("suburban ratio parameters must be finite")
        if not 0 < e.suburbs_ratio_occupancy_low < e.suburbs_ratio_occupancy_high < 1:
            raise ValueError("occupancy anchors must be ordered strictly inside (0,1)")
        if not 0 < e.suburbs_ratio_min < e.suburbs_ratio_at_high < e.suburbs_ratio_at_low < e.suburbs_ratio_max:
            raise ValueError("ratio bounds and anchor ratios must be strictly ordered")
        if not math.isfinite(e.suburbs_target_occupancy) or not 0 < e.suburbs_target_occupancy < 1:
            raise ValueError("suburbs_target_occupancy must be strictly between zero and one")
        if not math.isfinite(e.suburbs_rent_adjustment_speed) or e.suburbs_rent_adjustment_speed < 0:
            raise ValueError("suburbs_rent_adjustment_speed must be finite and nonnegative")
        if not isinstance(e.suburbs_maintenance_floor_enabled,bool):
            raise ValueError("suburbs_maintenance_floor_enabled must be boolean")
        if e.suburbs_initial_maintenance_cost is not None and (not math.isfinite(e.suburbs_initial_maintenance_cost) or e.suburbs_initial_maintenance_cost < 0):
            raise ValueError("suburbs_initial_maintenance_cost must be finite and nonnegative")
        if not isinstance(e.initialize_missing_tenant_ages,bool):
            raise ValueError("initialize_missing_tenant_ages must be boolean")
        if (not math.isfinite(e.neighborhood_attachment_max_bonus) or e.neighborhood_attachment_max_bonus < 0
                or not math.isfinite(e.neighborhood_attachment_tenure_scale_months) or e.neighborhood_attachment_tenure_scale_months <= 0):
            raise ValueError("invalid neighborhood attachment strength or tenure scale")
        attachment_values=(e.attachment_max_bonus,e.attachment_tenure_scale_months,e.attachment_age_min,e.attachment_age_max,e.attachment_young_age_factor)
        if not all(math.isfinite(v) for v in attachment_values) or e.attachment_max_bonus<0 or e.attachment_tenure_scale_months<=0:
            raise ValueError("invalid attachment strength or tenure scale")
        if not 0<=e.attachment_young_age_factor<=1 or not 0<=e.attachment_age_min<e.attachment_age_max:
            raise ValueError("invalid attachment age settings")
        if not math.isfinite(e.tenant_moving_cost_income_share) or e.tenant_moving_cost_income_share < 0:
            raise ValueError("tenant_moving_cost_income_share must be finite and nonnegative")
        if type(e.tenant_moving_cost_months) is not int or e.tenant_moving_cost_months < 1:
            raise ValueError("tenant_moving_cost_months must be a positive integer")
        if not math.isfinite(e.spending_utility_multiplier) or e.spending_utility_multiplier <= 0:
            raise ValueError("spending_utility_multiplier must be positive and finite")
        if (type(e.monthly_nonhousing_expenses) not in (int, float)
                or not math.isfinite(e.monthly_nonhousing_expenses) or e.monthly_nonhousing_expenses < 0):
            raise ValueError("monthly_nonhousing_expenses must be finite and nonnegative")
        if not math.isfinite(e.suburbs_affinity_mean):
            raise ValueError("suburbs_affinity_mean must be finite")
        if not isinstance(e.commuting_enabled,bool) or not isinstance(e.commute_diagonal_adjacency,bool):
            raise ValueError("commuting_enabled and commute_diagonal_adjacency must be boolean")
        if not math.isfinite(e.core_workplace_share) or not 0 <= e.core_workplace_share <= 1:
            raise ValueError("core_workplace_share must be between zero and one")
        commute_values = (e.core_commute_min,e.core_commute_max,e.adjacent_commute_min,e.adjacent_commute_max,
                          e.same_neighborhood_commute,e.suburbs_peripheral_commute,e.suburbs_core_commute,
                          e.commute_utility_strength,e.commute_income_sensitivity)
        if any(not math.isfinite(v) or v < 0 for v in commute_values):
            raise ValueError("commute times and multiplier must be finite and nonnegative")
        if e.core_commute_max < e.core_commute_min or e.adjacent_commute_max < e.adjacent_commute_min:
            raise ValueError("commute draw bounds are reversed")
        if any(not isinstance(value, bool) for value in
               (e.renovation_enabled, e.renovation_npv_screening, e.degradation_enabled, e.randomize_initial_renovation_timing,
                e.randomize_initial_degradation_timing)):
            raise ValueError("renovation, degradation, and initial timing flags must be boolean")
        if e.renovation_valuation_mode not in ("incremental", "total"):
            raise ValueError("renovation_valuation_mode must be incremental or total")
        if e.renovation_horizon_months is not None and (
                type(e.renovation_horizon_months) is not int or e.renovation_horizon_months < 1):
            raise ValueError("renovation_horizon_months must be a positive integer")
        if e.renovation_cost_rule not in ("fixed", "rent_multiple") or e.reservation_profit_rule not in ("maintenance_share", "opening_margin"):
            raise ValueError("Unknown investment rule")
        if e.investment_priority not in ("net_present_value", "equivalent_monthly_gain"):
            raise ValueError("Unknown investment_priority")
        if e.capital_allocation_rule not in ("negotiated_npv", "projects_first"):
            raise ValueError("Unknown capital_allocation_rule")
        if e.renovation_operating_cost_rule not in ("tax_only", "none", "full"):
            raise ValueError("renovation_operating_cost_rule must be tax_only, none or full")
        if (e.renovation_cost_rule == "fixed" or e.reservation_profit_rule == "maintenance_share") and e.renovation_evidence != "shared_profit":
            raise ValueError("Fixed projects and reservation-profit decisions require shared_profit appraisal")
        share_bounds = [e.original_profit_share]
        if e.reserve_profit_share is not None:
            share_bounds.append(e.reserve_profit_share)
        if any(bounds is None or len(bounds) != 2 or not 0 <= bounds[0] <= bounds[1] < math.inf
               for bounds in share_bounds):
            raise ValueError("Invalid reservation-profit share bounds")
        if e.reserve_initial_quality is not None and (type(e.reserve_initial_quality) not in (int, float)
                or not 0 <= e.reserve_initial_quality < math.inf):
            raise ValueError("reserve_initial_quality must be finite and nonnegative")
        if type(e.require_full_renovation_below_minimum) is not bool:
            raise ValueError("require_full_renovation_below_minimum must be a boolean")
        if (any(type(x) is not int or x < 1 for x in (e.full_renovation_min_quality, e.full_renovation_max_quality,
                e.full_renovation_duration, e.full_renovation_horizon_months))
                or e.full_renovation_min_quality > e.full_renovation_max_quality
                or e.full_renovation_duration >= e.full_renovation_horizon_months
                or any(not math.isfinite(x) or x < 0 for x in (e.full_renovation_base_cost,
                       e.full_renovation_increment, e.full_renovation_increment_step))):
            raise ValueError("Invalid full renovation schedule")
        prices = e.renovation_fixed_costs if e.renovation_cost_rule == "fixed" else e.renovation_rent_multipliers
        options = (e.renovation_quality_gains, prices, e.renovation_durations)
        if not options[0] or len({len(v) for v in options}) != 1:
            raise ValueError("renovation options must have matching nonempty lengths")
        if any(not math.isfinite(v) or v <= 0 for v in (*options[0], *options[1], e.degradation_quality_loss, e.minimum_quality)):
            raise ValueError("renovation gains, cost multipliers, quality loss and floor must be positive and finite")
        if e.maximum_quality is not None and (not math.isfinite(e.maximum_quality) or e.maximum_quality < e.minimum_quality):
            raise ValueError("maximum_quality must be finite and at least minimum_quality, or None")
        for value in (*options[2], e.renovation_cooldown_months, e.renovation_lookback_months, e.degradation_interval_months):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError("renovation and degradation month counts must be positive integers")
        for name, value in (("months", r.months), ("horizon", e.horizon),
                            ("reserve_appraisal_interval_months", e.reserve_appraisal_interval_months),
                            ("review_interval", e.review_interval),
                            ("lookback_months", p.lookback_months),
                            ("listing_history_months", p.listing_history_months),
                            ("listing_price_buckets", p.listing_price_buckets),
                            ("opening_horizon_months", p.opening_horizon_months),
                            ("reserve_horizon_months", p.reserve_horizon_months),
                            ("vacancy_deadline_months", p.vacancy_deadline_months),
                            ("minimum_observations", p.minimum_observations),
                            ("grid_points", p.grid_points)):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if not isinstance(r.seed, int) or r.seed < 0:
            raise ValueError("seed must be a nonnegative integer")
        if e.review_interval != 12:
            raise ValueError("annual caps currently require review_interval = 12")
        if not math.isfinite(e.annual_discount_rate) or e.annual_discount_rate < 0:
            raise ValueError("annual_discount_rate must be finite and >= 0")
        for name, years in (("buyout_payout_years", e.buyout_payout_years),
                            ("buyout_landlord_years", e.buyout_landlord_years)):
            if years is None and name == "buyout_landlord_years":
                continue
            months = 12 * years
            if not math.isfinite(months) or months < 1 or not math.isclose(months, round(months), abs_tol=1e-9, rel_tol=0):
                raise ValueError(f"{name} must specify a positive whole number of months")
        if not 0 <= e.bargaining_share <= 1:
            raise ValueError("invalid discount or bargaining share")
        values = (e.annual_cap,
                  e.turnover_cost, e.utility_tolerance, e.outside_rent)
        if any(not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("caps, costs, rates and tolerance must be finite and nonnegative")
        if not (e.outside_quality > 0 and e.root_tolerance > 0):
            raise ValueError("outside quality and root tolerance must be positive")
        if e.search_limit != "all" and (not isinstance(e.search_limit, int)
                                       or isinstance(e.search_limit, bool) or e.search_limit < 0):
            raise ValueError("search_limit must be 'all' or a nonnegative integer")
        if not (0 < p.grid_min_multiplier <= p.grid_max_multiplier and p.acceptance_slope > 0):
            raise ValueError("invalid pricing grid or acceptance slope")
        if not math.isfinite(p.vacancy_discount_rate) or not 0 <= p.vacancy_discount_rate <= 1:
            raise ValueError("vacancy_discount_rate must be between 0 and 1")
        spread = p.opening_listing_error_rate
        if isinstance(spread, bool) or not isinstance(spread, (int, float)) or not 0 <= spread <= 1:
            raise ValueError("opening_listing_error_rate must be between 0 and 1")
        if p.comparable_evidence not in ("posted_listings", "signed_contracts", "transactions_and_inventory"):
            raise ValueError("Unknown comparable_evidence")
        if (type(p.vacancy_markdown_after_months) is not int or p.vacancy_markdown_after_months < 1
                or not math.isfinite(p.opening_listing_markup) or p.opening_listing_markup < 0
                or not math.isfinite(p.vacancy_rent_intercept)
                or not math.isfinite(p.vacancy_rent_wait_discount) or p.vacancy_rent_wait_discount < 0):
            raise ValueError("Invalid opening rent or vacancy markdown schedule")
        if p.opening_rent_rule not in ("comparable", "discounted_net_income", "shared_profit"):
            raise ValueError("unknown opening_rent_rule")
        if p.cash_flow_rule not in ("tenancy_calendar","legacy"):
            raise ValueError("Unknown landlord cash_flow_rule")
        if not 0 <= p.renewal_retention_prior <= 1 or not 0 < p.renewal_retention_prior_weight < math.inf:
            raise ValueError("Invalid lease renewal probability prior or weight")
        shared = p.opening_rent_rule == "shared_profit"
        if p.quote_reference_rule not in ("occupied_contracts", "vacant_listings", "listing_price_buckets", "condition_buckets"):
            raise ValueError("Unknown quote_reference_rule")
        if p.successor_vacancy_rule not in ("constant_quote", "listing_calendar"):
            raise ValueError("Unknown successor vacancy rule")
        if p.successor_vacancy_rule == "listing_calendar" and not (
                p.uses_tenancy_calendar and p.vacancy_markdown_rule == "milestones" and
                p.withdrawal_rule == "vacancy_wait_review" and p.vacancy_belief_rule != "fitted"):
            raise ValueError("Successor listing calendars require milestone cuts, wait-based withdrawal, adaptive or heuristic demand and a tenancy calendar")
        if p.opening_decision_rule not in ("reference", "copy_signed_comparable", "three_quote_outcomes", "condition_profit"):
            raise ValueError("Unknown opening decision rule")
        if p.renovation_quote_rule not in ("target_only", "compare_as_is"):
            raise ValueError("Unknown renovation quote rule")
        from .listing_outcomes import VACANCY_FORECASTS
        from .investment import INVESTMENT_DECISIONS, INVESTMENT_VALUATIONS
        if p.vacancy_forecast_rule not in VACANCY_FORECASTS:
            raise ValueError("Unknown vacancy_forecast_rule")
        if e.renovation_decision_rule not in INVESTMENT_DECISIONS or e.renovation_valuation_rule not in INVESTMENT_VALUATIONS:
            raise ValueError("Unknown renovation decision or valuation rule")
        if type(p.own_listing_memory_months) is not int or p.own_listing_memory_months < 1:
            raise ValueError("own_listing_memory_months must be a positive integer")
        uses_legacy_outcomes = (p.quote_reference_rule != "condition_buckets" and
                                p.opening_decision_rule in ("copy_signed_comparable", "three_quote_outcomes"))
        if uses_legacy_outcomes and (p.quote_reference_rule != "listing_price_buckets"
                or p.vacancy_belief_rule == "fitted" or p.vacancy_markdown_rule != "milestones"):
            raise ValueError("Outcome-based openings require listing buckets, heuristic vacancy beliefs and milestone cuts")
        if p.opening_decision_rule == "condition_profit" and p.quote_reference_rule != "condition_buckets":
            raise ValueError("condition_profit requires physical-condition reference curves")
        if p.quote_reference_rule == "condition_buckets" and p.opening_decision_rule == "three_quote_outcomes":
            raise ValueError("three_quote_outcomes uses price quantiles; use condition_profit for the condition-based menu")
        if p.quote_reference_rule == "condition_buckets" and not (
                shared and p.uses_tenancy_calendar and p.vacancy_belief_rule != "fitted"
                and p.vacancy_markdown_rule == "milestones" and r.initial_rent_maintenance_multiplier is not None):
            raise ValueError("Condition pricing requires an opening cost multiplier, shared tenancy calendar, heuristic beliefs and milestone cuts")
        if not 0 < p.condition_quote_spread < 1 or not all(math.isfinite(x) and x >= 0 for x in
                (p.condition_upside_weight, p.condition_min_effective_rounds)):
            raise ValueError("Invalid condition pricing spread or evidence weights")
        if (not 0 < p.outcome_quote_spread < 1 or not all(math.isfinite(x) and x > 0 for x in
                (p.outcome_price_width, p.outcome_quality_width, p.outcome_prior_rounds))):
            raise ValueError("Invalid listing outcome decision parameters")
        if (type(p.outcome_min_quick_comps_for_increase) is not int or p.outcome_min_quick_comps_for_increase < 0
                or type(p.outcome_quick_match_rounds) is not int or p.outcome_quick_match_rounds < 1):
            raise ValueError("Invalid comparable evidence thresholds for a higher asking rent")
        if p.uses_listing_reference and p.renewal_pricing_rule != "vacancy_parity":
            raise ValueError("Vacant listing references require vacancy-parity renewals")
        if not all(math.isfinite(x) and x >= 0 for x in (
                p.listing_band_expansion, p.listing_age_reference_months, p.listing_age_price_slope,
                p.listing_age_max_adjustment)) or p.listing_age_max_adjustment >= 1:
            raise ValueError("Invalid comparable listing band or age adjustment")
        if p.vacancy_markdown_rule == "milestones" and (
                type(p.vacancy_second_markdown_after_months) is not int
                or p.vacancy_second_markdown_after_months <= p.vacancy_markdown_after_months
                or not 0 <= p.vacancy_second_discount_rate <= 1):
            raise ValueError("The second vacancy markdown must be later than the first and between 0 and 100%")
        if p.vacancy_markdown_rule not in ("expected_wait", "fixed", "milestones") or (p.vacancy_markdown_rule != "expected_wait" and not shared):
            raise ValueError("Unknown vacancy_markdown_rule or incompatible opening rent rule")
        if p.renewal_pricing_rule not in ("acceptance_model", "vacancy_parity"):
            raise ValueError("Unknown renewal_pricing_rule")
        if p.renewal_pricing_rule == "vacancy_parity" and (not shared or p.rental_horizon_rule != "fixed"):
            raise ValueError("Vacancy-parity renewal pricing requires shared profit and a fixed rental horizon")
        if p.stabilized_withdrawal_rule not in ("operating_loss", "exempt"):
            raise ValueError("Unknown stabilized withdrawal rule")
        from .vacancy_beliefs import RULES as vacancy_belief_rules
        if p.vacancy_belief_rule not in vacancy_belief_rules or (p.vacancy_belief_rule != "fitted" and not shared):
            raise ValueError("Unknown vacancy belief rule or incompatible opening rent rule")
        if (not all(map(math.isfinite, (p.belief_intercept, p.belief_price_weight, p.belief_vacancy_weight,
                                        p.belief_reference_vacancy, p.belief_learning_rate, p.belief_batch_damping)))
                or min(p.belief_price_weight, p.belief_vacancy_weight, p.belief_batch_damping) < 0
                or p.belief_learning_rate <= 0 or not 0 <= p.belief_reference_vacancy <= 1):
            raise ValueError("Invalid landlord vacancy belief parameters")
        if (p.rental_horizon_rule not in ("fixed", "term_plus_vacancy")
                or type(p.vacancy_forecast_limit_months) is not int or p.vacancy_forecast_limit_months < 1
                or (p.occupied_rent_cap_multiple is not None and
                    (not math.isfinite(p.occupied_rent_cap_multiple) or p.occupied_rent_cap_multiple <= 0))
                or (p.rental_horizon_rule == "term_plus_vacancy" and
                    (not shared or p.occupied_rent_cap_multiple is None))):
            raise ValueError("Invalid rental horizon or occupied-rent ceiling")
        if shared != (p.comparable_evidence == "transactions_and_inventory"):
            raise ValueError("Shared profit uses signed transactions and current inventory")
        if self.components.landlord_valuation == "funded_profit" and not shared:
            raise ValueError("Funded profit bids require shared discounted landlord valuations")
        if e.capital_allocation_rule == "negotiated_npv" and (
                self.components.landlord_valuation != "funded_profit" or e.investment_priority != "net_present_value"):
            raise ValueError("negotiated_npv compares funded_profit buyouts and renovations ranked by net_present_value")
        if shared != (p.withdrawal_rule in ("vacancy_duration", "vacancy_wait_review")) or shared != (e.renovation_evidence == "shared_profit"):
            raise ValueError("Shared valuations require shared renovation appraisal and a vacancy-duration withdrawal rule")
        if shared and (e.renewal_timing not in ("expiry", "notice_and_expiry") or e.renovation_horizon_months is None
                       or e.renovation_valuation_mode != "incremental"
                       or (p.renewal_pricing_rule == "acceptance_model" and p.risk_discount != 0)
                       or p.vacancy_wait_weights or p.opening_listing_markup or p.comparable_markup
                       or not isinstance(p.profit_model, ProfitModel)
                       or self.components.pricing != "neighborhood_comparables"):
            raise ValueError("Shared profit uses expiry offers, incremental finite projects, and its own price forecast")
        if p.opening_rent_rule == "discounted_net_income":
            from .listing_pressure import FEATURES
            if (len(p.opening_hazard_weights) != len(FEATURES)
                    or not all(map(math.isfinite, p.opening_hazard_weights))
                    or p.opening_hazard_weights[1] <= 0
                    or p.comparable_evidence != "posted_listings"
                    or self.components.pricing != "neighborhood_comparables"
                    or p.vacancy_wait_weights or p.opening_listing_markup or p.vacancy_markdown_after_months != 1):
                raise ValueError("Discounted opening quotes require a price-sensitive lease hazard, posted comparables and a forecast-based markdown schedule")
        if p.vacancy_wait_weights:
            from .listing_pressure import FEATURES
            if (len(p.vacancy_wait_weights) != len(FEATURES) or not all(map(math.isfinite, p.vacancy_wait_weights))
                    or p.comparable_evidence != "posted_listings" or p.withdrawal_rule != "vacancy_clock"
                    or self.components.pricing != "neighborhood_comparables"):
                raise ValueError("Vacancy forecasts require valid weights, posted comparables and the vacancy clock")
        if p.comparable_evidence == "posted_listings" and p.comparable_markup != 0:
            raise ValueError("Posted-listing pricing requires a zero comparable_markup")
        if not 0 <= p.risk_discount <= 1:
            raise ValueError("risk_discount must be between 0 and 1")
        numeric = [p.acceptance_intercept, p.acceptance_slope, p.grid_min_multiplier,
                   p.grid_max_multiplier, e.annual_discount_rate, e.bargaining_share,
                   e.outside_quality, e.root_tolerance, *e.outside_attributes.values()]
        if not all(math.isfinite(v) for v in numeric):
            raise ValueError("all numeric parameters must be finite")
        for change in self.income_changes:
            if not isinstance(change.month, int) or change.month < 1 or not math.isfinite(change.multiplier) or change.multiplier <= 0:
                raise ValueError("invalid income change")


def load_config(path: str | Path) -> Config:
    path = Path(path).resolve()
    with path.open("rb") as f:
        raw = tomllib.load(f)
    normalize_risk_discount(raw["pricing"])
    run = dict(raw["run"])
    run.pop("renovation_audit", None)  # Retired experimental reserve-profit screen.
    # Relative paths are relative to the TOML file, never the shell's working directory.
    for key in ("data_dir", "save_dir"):
        run[key] = str((path.parent / run[key]).resolve())
    if run.get("initial_state_path"):
        run["initial_state_path"] = str((path.parent / run["initial_state_path"]).resolve())
    economy = raw["economy"]
    if raw["components"]["landlord_valuation"] != "funded_profit":
        economy.setdefault("capital_allocation_rule", "projects_first")
    normalize_tax_rate(economy)
    if economy.get("renovation_evidence") == "shared_profit":
        economy.setdefault("reservation_profit_rule", "maintenance_share")
        economy.setdefault("renovation_cost_rule", "rent_multiple" if "renovation_rent_multipliers" in economy else "fixed")
    cfg = Config(RunConfig(**run), EconomyConfig(**raw["economy"]),
                 PricingConfig(**raw["pricing"]), ComponentConfig(**raw["components"]),
                 tuple(IncomeChange(**x) for x in raw.get("income_changes", [])))
    cfg.validate()
    return cfg


def load_saved_config(run_dir: str | Path) -> Config:
    """Load archived inputs and seed under the current implementation and its compatibility rules."""
    run_dir = Path(run_dir).resolve()
    raw = json.loads((run_dir / "config_resolved.json").read_text())
    normalize_tax_rate(raw["economy"])
    restore_reserve_settings(raw["economy"])
    normalize_risk_discount(raw["pricing"])
    run = dict(raw["run"])
    run.pop("renovation_audit", None)
    run["data_dir"] = str(run_dir / "inputs")
    run.setdefault("initialization", "assigned")  # Preserve pre-matching archives.
    run.setdefault("initial_rent_mode", "maintenance_multiple")  # Earlier synthetic asks used each unit's upkeep.
    run.setdefault("initial_matching_reconsideration", False)
    run.setdefault("comparison_shared_initialization", False)
    run.setdefault("initial_population_mode", "fixed")
    run.setdefault("initial_stabilized_share", "input")
    raw["pricing"].setdefault("withdrawal_rule","legacy_quote")
    raw["pricing"].setdefault("cash_flow_rule","legacy")
    raw["pricing"].setdefault("opening_listing_error_rate", 0.)  # Older archives posted the calculated ask exactly.
    raw["economy"].setdefault("withdrawn_monthly_cost", 0.)
    raw["pricing"].setdefault("vacancy_forecast_rule", "peer_history"
                              if raw["pricing"].get("opening_decision_rule") == "three_quote_outcomes" else "market_prior")
    raw["economy"].setdefault("renovation_decision_rule", "reservation_hurdle")
    raw["economy"].setdefault("renovation_npv_screening", False)
    raw["economy"].setdefault("reserve_appraisal_interval_months", 1)
    raw["economy"].setdefault("investment_priority", "equivalent_monthly_gain")
    raw["economy"].setdefault("capital_allocation_rule", "projects_first")
    raw["pricing"].setdefault("withdrawal_cooldown_months", 0)  # Historical archives had no multi-month hold.
    raw["pricing"].setdefault("stabilized_withdrawal_rule", "exempt")
    if "comparable_evidence" not in raw["pricing"]:
        raw["pricing"]["comparable_evidence"] = "signed_contracts"
        raw["pricing"].setdefault("comparable_markup", 0.05)
    raw["pricing"].setdefault("withdrawal_use_current_unregulated_leases",False)
    raw["pricing"].setdefault("vacancy_discount_rate",0.05)
    run["save_dir"] = str(run_dir.parent)
    snapshot = run_dir / "initial_state.json"
    run["initial_state_path"] = str(snapshot) if snapshot.is_file() else None
    # Missing fields in old archives describe the pre-inflation/migration model.
    raw["economy"].setdefault("inflation_rate", 0.0)
    raw["economy"].setdefault("renewal_timing", "advance")
    raw["economy"].setdefault("income_inflation_enabled", False)
    raw["economy"].setdefault("quality_utility_rule", "log_premium")
    raw["economy"].setdefault("quality_weight_rule", "archived_bound")
    raw["economy"].setdefault("maintenance_cost_model", "input_linear")
    raw["economy"].setdefault("immigration_sampling_mode", "bootstrap")
    raw["economy"].setdefault("coethnic_preference_strength", 0.0)
    raw["economy"].setdefault("coethnic_target_share", 1.0)  # Historical linear preference.
    raw["economy"].setdefault("immigration_rate", 0.0)
    raw["economy"].setdefault("outside_option_mode", "fixed")
    raw["economy"].setdefault("neighborhood_income_effect", 0.0)
    raw["economy"].setdefault("neighborhood_condition_effect", 0.0)  # Income-only archived neighborhoods.
    raw["economy"].setdefault("income_reference_mode", "current")
    raw["economy"].setdefault("income_preference_sensitivity", 0.0)
    raw["economy"].setdefault("preference_noise_std", 0.0)
    raw["economy"].setdefault("suburbs_pricing_mode", "feedback")
    raw["economy"].setdefault("suburbs_rent_index", "occupied_contracts")
    raw["economy"].setdefault("housing_forecast_rule", "fixed_horizon")
    raw["economy"].setdefault("tenant_aging_enabled", True)  # Historical calendars advanced age unconditionally.
    raw["economy"].setdefault("suburbs_occupancy_base", "on_market")
    raw["economy"].setdefault("attachment_max_bonus", 0.0)
    raw["economy"].setdefault("neighborhood_attachment_max_bonus", 0.0)
    raw["economy"].setdefault("notice_search_rule", "best_visible")
    raw["economy"].setdefault("initialize_missing_tenant_ages", False)
    raw["economy"].setdefault("spending_utility_multiplier", 1.0)
    raw["economy"].setdefault("monthly_nonhousing_expenses", 0.0)
    raw["economy"].setdefault("surplus_utility_reference", "zero")
    raw["economy"].setdefault("buyout_surplus_accounting", "housing_only")
    raw["economy"].setdefault("suburbs_affinity_mean", 0.0)
    raw["economy"].setdefault("suburbs_affinity_std", 0.0)
    raw["economy"].pop("annual_work_hours", None)
    raw["economy"].pop("commute_cost_multiplier", None)
    raw["economy"].setdefault("commuting_enabled", False)
    raw["economy"].setdefault("minimum_quality", 0.5)
    raw["economy"].setdefault("maximum_quality", None)
    raw["economy"].setdefault("reservation_profit_rule", "opening_margin")
    raw["economy"].setdefault("renovation_cost_rule", "rent_multiple")
    raw["economy"].setdefault("renovation_operating_cost_rule", "full" if raw["economy"]["renovation_cost_rule"] == "fixed" else "none")
    if raw["economy"]["renovation_cost_rule"] == "rent_multiple":
        raw["economy"].setdefault("renovation_quality_gains", [1., 2., 3.])
        raw["economy"].setdefault("renovation_rent_multipliers", [4., 10., 20.])
        raw["economy"].setdefault("renovation_durations", [2, 4, 6])
    else:
        raw["economy"].setdefault("renovation_durations", [2, 4])
    raw["economy"].setdefault("full_renovation_duration", 6)
    raw["economy"].setdefault("renovation_enabled", False)
    raw["economy"].setdefault("renovation_valuation_mode", "total")
    raw["economy"].setdefault("renovation_horizon_months", None)
    raw["economy"].setdefault("randomize_initial_renovation_timing", False)
    raw["economy"].setdefault("degradation_enabled", False)
    raw["economy"].setdefault("randomize_initial_degradation_timing", False)
    raw["economy"].setdefault("suburbs_maintenance_floor_enabled", False)
    raw["economy"].setdefault("suburbs_target_occupancy", 0.8)
    raw["economy"].setdefault("suburbs_rent_adjustment_speed", 0.0)
    economy = EconomyConfig(**raw["economy"])
    if raw["pricing"].get("opening_rent_rule") == "discounted_net_income":
        # Before opening quotes had their own horizon they used the buyout horizon.
        raw["pricing"].setdefault("opening_horizon_months", economy.buyout_landlord_months)
    elif raw["pricing"].get("opening_rent_rule")=="shared_profit" and "profit_model" not in raw["pricing"]:
        raw["pricing"]["profit_model"]=ProfitModel()
    cfg = Config(RunConfig(**run), economy,
                 PricingConfig(**raw["pricing"]), ComponentConfig(**raw["components"]),
                 tuple(IncomeChange(**x) for x in raw.get("income_changes", [])))
    cfg.validate()
    return cfg
