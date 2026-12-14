"""Monthly orchestration. Economics are injected via DecisionRules and RentPolicy."""
from dataclasses import asdict, replace
from collections import Counter
from heapq import merge, nsmallest
from statistics import fmean, mean, median
import math
import hashlib
import traceback
import numpy as np
from .entities import PendingBuyout, PendingMove, Tenant, OutsideBenchmark, RentalRecord
from .landlord_calendar import expiring_tenants, record_expiries
from .capital_allocation import CapitalProject, ConditionalSearch, fund_portfolios
from .decisions import make_rules
from .decisions.interfaces import DecisionContext
from .decisions.valuation import annuity_factor
from .decisions.bargaining import negotiate
from .decisions.utility import QualityCurve, IncomeSensitiveUtility, opening_income_ratios, evaluate_utility, is_income_budget, supports_log_rent_inverse
from .decisions.valuation import FrozenForecast
from .initialization import apply_rental_quality_floor, apply_stabilization_to_opening_city, load_city
from .initial_rents import initial_unit_rents, opening_stock_basis
from .investment import buyout_uses, monthly_outside_use, portfolio_investments
from .reserve_appraisal import investment_rank, reserve_schedule
from .demographics import age_band, draw_tenants, census_spec, GROUPS
from .listing_outcomes import settle_listing_round
from .maintenance import clear_tax_assessments, quality_factor, cost_at_quality, cost_with_inflated_base, review_rent_surcharges
from .social_preferences import coethnic_share, coethnic_bonus
from .attachment import attachment_bonus, neighborhood_attachment_bonus
from .market import market_snapshot, apartment_market_rent, withdrawal_market_support
from .renovations import (renovation_options, renovation_reference_rents,
                          initialize_renovation_timing, renovation_eligible_month,
                          initialize_degradation_timing, wear_clock_origin, worn_quality)
from .lifecycle import initialize_lifecycle
from .metrics import monthly_metrics
from .reporting import property_report_inputs
from .information import information_rng, initialize_score, sample_size, score_summary
from .decisions.pricing import NeighborhoodPricing
from .reserve import admit_reserve, assign_reservation_profit, initialize_reserve, opening_price_diagnostics, prepare_conversion_reserves
from .landlord_appraisal import LandlordAppraisal
from .landlord_profit import Value, annuity
from .decisions.valuation import funded_annuity_bid, funded_profit_bid
from .decisions.search import recalled_listings, reserve_at_notice, uniform_search
from .suburbs_pricing import active_market_reference, listing_reference, rent_ratio, restore_market_price_flags
from .listing_pressure import LocalInventory, discounted_months, predicted_wait
from .opening_rent import exceeds_wait_limit, opening_hold_months, opening_quote, posted_opening_rent
from .policies import make_policy
from .storage import RunStore, write_json
from .transactions import Transactions, TransactionError
from .commuting import initialize_commuting, assign_entrant_workplace, commute_minutes, commute_penalty


class Simulation:
    def __init__(self, config, *, city=None, rules=None, policy=None):
        config.validate()
        self.config = config
        self.demographic_spec = census_spec(**config.economy.demographics)
        self.standard_rules = rules is None
        self._opening_terms = {}
        self._opening_forecasts = {}
        self._reuse_construction_forecasts = self.standard_rules and policy is None
        self.rules = rules if rules is not None else make_rules(config)
        self.city = city if city is not None else load_city(config, consumption=self.rules.consumption)
        if city is not None:
            apply_rental_quality_floor(city, config.economy.rental_quality_floor)
        if city is not None or config.run.initial_state_path:
            for unit in self.city.apartments.values():
                if unit.renovation_end_month is not None:
                    unit.construction_cost_rule = config.economy.renovation_operating_cost_rule
        if config.economy.tax_rate == 0 and (city is not None or config.run.initial_state_path):
            clear_tax_assessments(self.city)
        if self.city.month == 0:
            opening_stock_basis(self.city, config.run)
        if config.run.scenario == "stabilized_full" and any(not a.stabilized for a in self.city.physical_units()):
            apply_stabilization_to_opening_city(self.city,1.,config.run.seed)
        elif (config.run.scenario == "buyout_reset_half" and self.city.month == 0
              and (city is not None or config.run.initial_state_path)):
            # A supplied opening city can have the designations of a different policy.
            apply_stabilization_to_opening_city(self.city, config.run.initial_stabilized_share, config.run.seed)
        self.policy = policy if policy is not None else make_policy(config.run.scenario,
                            (config.economy.inflation_rate if config.economy.stabilized_cap_mode == "inflation" else config.economy.annual_cap), config.economy.review_interval)
        if config.economy.suburbs_rent_index == "active_market_rents":
            restore_market_price_flags(self.city, self.policy)
        streams = np.random.SeedSequence(config.run.seed).spawn(4)
        self.initialization_rng, self.search_rng, self.order_rng, self.immigration_rng = [np.random.default_rng(s) for s in streams]
        self.events = []
        self.appraisal = (LandlordAppraisal(config,self.city,self.policy)
                          if config.pricing.opening_rent_rule == "shared_profit" else None)
        if self.appraisal is None:
            prepare_conversion_reserves(self.city, config)
        self.project_pricing = None
        if config.economy.renovation_evidence == "owner_comparables":
            signed_waits = replace(config.pricing, comparable_evidence="signed_contracts",
                                   lookback_months=config.economy.renovation_lookback_months)
            rent_pricing = self.rules.pricing if (isinstance(self.rules.pricing, NeighborhoodPricing)
                                                  and config.pricing.comparable_evidence == "posted_listings") else None
            self.project_pricing = NeighborhoodPricing(signed_waits, config.run.seed,
                                                       new_leases_only=True, rent_pricing=rent_pricing)
        self.store = None
        self.transactions = Transactions(self.city, self.policy, self.emit, config.economy.monthly_discount_rate, config.economy.buyout_payout_months,
                                         check_lease_term=config.economy.housing_forecast_rule == "lease_term",
                                         full_renovation_targets=(config.economy.full_renovation_min_quality, config.economy.full_renovation_max_quality),
                                         renovation_operating_cost_rule=config.economy.renovation_operating_cost_rule,
                                         withdrawal_rule=config.pricing.withdrawal_rule, consumption=self.rules.consumption,
                                         stabilized_withdrawal_rule=config.pricing.stabilized_withdrawal_rule,
                                         vacancy_floor_months=config.pricing.vacancy_floor_months,
                                         vacancy_deadline_months=config.pricing.vacancy_deadline_months,
                                         withdrawal_max_wait_months=config.pricing.withdrawal_max_wait_months,
                                         withdrawal_cooldown_months=config.pricing.withdrawal_cooldown_months,
                                         seed=config.run.seed,
                                         renovation_tenancy=config.economy.renovation_tenancy,
                                         renovation_notice_required=config.economy.renewal_timing == "notice_and_expiry")
        for lease in self.city.leases.values():
            tenant = self.city.tenants[lease.tenant_id]
            if tenant.neighborhood_start_month is None:
                tenant.neighborhood_start_month = lease.start_month
        self._initialize_tenant_ages()
        self._initialize_demography()
        templates = self.city.immigration_templates
        self._source_mean_income = (mean(t.income for t in templates) if templates else
                                    float(np.dot(self.demographic_spec.probabilities(), self.demographic_spec.income_means)))
        self._initialize_suburbs_maintenance()
        initialize_commuting(self.city, config.economy, config.run.seed)
        initialize_renovation_timing(self.city, config.economy, config.run.seed)
        initialize_degradation_timing(self.city, config.economy, config.run.seed)
        for unit in self.city.physical_units():
            assign_reservation_profit(unit, config)
        for landlord in self.city.landlords.values():
            initialize_score(landlord, "landlord", config.economy, config.run.seed,
                             reassign="landlord" in config.run.reassign_information_roles)
        for tenant in self.city.tenants.values():
            initialize_score(tenant, "tenant", config.economy, config.run.seed,
                             reassign="tenant" in config.run.reassign_information_roles)
            self._initialize_preferences(tenant)
            initialize_lifecycle(tenant, config.economy, config.run.seed)
        self._refresh_neighborhoods(emit=False)
        if not self.city.initialization_complete:
            if city is None and config.run.initialization == "matching":
                self._initialize_market()
            self.city.initialization_complete = True
            if self.city.leases:
                self.city.quality_income_ratios = None
        if self.city.month == 0:
            for unit in self.city.available():
                if unit.last_listing_month == 0 and unit.id not in self.city.posted_rents.get(0, {}):
                    self.city.post_listing(unit, unit.asking_rent, legal_ceiling=self.policy.maximum_legal_rent(unit,0,new_lease=True))
            self._review_rent_maintenance()
            if config.run.reserve_units_per_initial_unit and not self.city.reserve_apartments:
                initialize_reserve(self.city, config)
                initialize_renovation_timing(self.city, config.economy, config.run.seed)
                initialize_degradation_timing(self.city, config.economy, config.run.seed)
            if config.pricing.opening_rent_rule == "discounted_net_income":
                # Matching has finished. Freeze the wait at the actual opening
                # ask for leftover listings, including in shared initial cities.
                available = self.city.available()
                inventory = LocalInventory(available, 0)
                for unit in available:
                    if unit.last_listing_month == 0 and unit.opening_expected_wait is None:
                        market = self._market_estimate(unit, {})
                        ceiling = self.policy.maximum_legal_rent(unit, 0, new_lease=True)
                        decision = self._opening_quote(unit, market, inventory, ceiling, fixed_rent=unit.asking_rent)
                        unit.listing_start_month = 0
                        unit.opening_expected_wait = decision.wait
        if isinstance(self.rules.pricing, NeighborhoodPricing) and not self.city.initial_market_rents and self.city.month == 0:
            self.city.initial_market_rents = [
                RentalRecord(0, lease.tenant_id, unit_id, self.city.apartments[unit_id].neighborhood_id,
                             lease.rent, self.city.apartments[unit_id].quality,
                             self.policy.regulated(self.city.apartments[unit_id]), market_priced=lease.market_priced,
                             uncapped_agreement=lease.uncapped_at_signing)
                for unit_id, lease in self.city.leases.items()
            ]
        if self.appraisal and self.city.month == 0:
            # All month-zero contracts are signed. Use the information available
            # for the first real rental month to set the clock on the existing ask.
            self.appraisal.begin_month(evidence_month=1)
            for unit in self.city.available():
                if unit.last_listing_month == 0:
                    unit.listing_start_month = 0
                    forecast = self.appraisal.forecast(unit)
                    if forecast.quote_ceiling < forecast.floor:
                        self._withhold_quote(unit,forecast)
                        continue
                    if unit.asking_rent > forecast.quote_ceiling and config.pricing.occupied_rent_cap_multiple is not None:
                        self.city.post_listing(unit,forecast.quote_ceiling,legal_ceiling=forecast.ceiling,cost_floor=forecast.floor)
                    unit.opening_expected_wait = self.appraisal.opening(unit,rent=unit.asking_rent).wait
        self._refresh_neighborhoods(emit=False)
        # Old/custom states may contain outside agents; retain them only as terminal records.
        for t in self.city.tenants.values():
            if t.status == "outside":
                t.status = "entry_rejected"
                t.departure_month = self.city.month
        self._archive_departures()
        if (config.economy.suburbs_pricing_mode == "median_ratio"
                and (self.city.suburbs_median_source in (None, "unavailable_hold")
                     or (config.economy.suburbs_rent_index in ("active_market_rents", "vacancy_listings")
                         and self.city.month == 0))):
            self._update_suburbs_rent(force=True,emit=False)
        for t in self.city.tenants.values():
            if t.status == "resident":
                t.initial_value = self.current_value(t)

    def _initialize_tenant_ages(self):
        if not self.config.economy.initialize_missing_tenant_ages:return
        missing=[self.city.tenants[tid] for tid in sorted(self.city.tenants) if self.city.tenants[tid].head_age is None or (self.config.economy.immigration_sampling_mode == "census" and self.city.tenants[tid].demographic_group is None)]
        if not missing:return
        seed=int.from_bytes(hashlib.sha256(f"ages:{self.config.run.seed}".encode()).digest()[:8],"big")
        samples=draw_tenants(len(missing),spec=self.demographic_spec if self.config.economy.immigration_sampling_mode == "census" else None,seed=seed)
        for tenant,person in zip(missing,samples):
            if tenant.head_age is None:
                tenant.head_age=person['head_age']
                tenant.age_reference_month=tenant.arrival_month
            if self.config.economy.immigration_sampling_mode == "census" and tenant.demographic_group is None:
                tenant.demographic_group=person['demographic_group']

    def _initialize_preferences(self, tenant):
        """Draw once per identity, independently of search and replay RNG consumption."""
        e = self.config.economy
        if (tenant.quality_center_offset is None and e.quality_utility_rule == "centered"
                and self.config.components.utility == "income_sensitive"):
            # Also covers an imported household whose other tastes were already set.
            key = f"quality-center:{self.config.run.seed}:{tenant.id}".encode()
            seed = int.from_bytes(hashlib.sha256(key).digest()[:16], "big")
            tenant.quality_center_offset = float(np.random.default_rng(seed).normal(0., e.quality_center_std))
        if tenant.preferences_initialized:
            return
        digest = hashlib.sha256(f"preferences:{self.config.run.seed}:{tenant.id}".encode()).digest()
        rng = np.random.default_rng(int.from_bytes(digest[:16], "big"))
        sigma = e.preference_noise_std
        # Perturb the odds so alpha always remains strictly between zero and one.
        if sigma:
            odds = tenant.alpha / (1-tenant.alpha) * rng.lognormal(-sigma*sigma/2, sigma)
            tenant.alpha = odds / (1+odds)
            tenant.theta = {key: weight*rng.lognormal(-sigma*sigma/2, sigma)
                            for key, weight in sorted(tenant.theta.items())}
        tenant.suburbs_affinity += float(rng.normal(e.suburbs_affinity_mean, e.suburbs_affinity_std))
        tenant.coethnic_preference += e.coethnic_preference_strength * float(rng.lognormal(-sigma*sigma/2, sigma))
        tenant.preferences_initialized = True

    def _initialize_demography(self):
        city, e = self.city, self.config.economy
        if city.demography_initialized and (e.outside_option_mode == "fixed" or city.outside_benchmark is not None):
            return
        if not city.demography_initialized:
            city.immigration_templates = [Tenant(
                id=t.id, income=t.income, alpha=t.alpha, theta=dict(t.theta),
                demographic_group=t.demographic_group, head_age=t.age_at(0))
                for t in city.tenants.values() if t.arrival_month == 0]
        if e.outside_option_mode == "initial_average" and city.outside_benchmark is None:
            apartments = [a for a in city.apartments.values() if not a.requires_full_renovation]
            reference_rent = mean(a.last_rent for a in apartments) if apartments else e.outside_rent
            reference_quality = mean(a.quality for a in apartments) if apartments else e.outside_quality
            names = {name for n in city.neighborhoods.values() for name in n.attributes}
            attributes = {name: mean(city.neighborhoods[a.neighborhood_id].attributes.get(name, 0)
                                     for a in apartments) for name in sorted(names)} if apartments else dict(e.outside_attributes)
            city.outside_benchmark = OutsideBenchmark(reference_rent, reference_quality, attributes)
        city.demography_initialized = True

    def _initialize_suburbs_maintenance(self):
        city,e = self.city,self.config.economy
        if not e.suburbs_maintenance_floor_enabled:
            return
        if city.suburbs_maintenance_cost is None:
            if e.suburbs_initial_maintenance_cost is not None:
                cost = e.suburbs_initial_maintenance_cost
            else:
                apartments=[a for a in city.apartments.values() if not a.requires_full_renovation]
                quality=city.outside_benchmark.quality if e.outside_option_mode == "initial_average" else e.outside_quality
                total_factor=sum(quality_factor(a.quality,e) for a in apartments)
                base_cost = sum(a.operating_cost - a.maintenance_rent_surcharge for a in apartments)
                cost = base_cost/total_factor*quality_factor(quality,e) if total_factor else 0.0
            city.suburbs_maintenance_cost=cost
        city.suburbs_rent=max(self.outside_rent,city.suburbs_maintenance_cost)

    @property
    def outside_rent(self):
        if self.city.suburbs_rent is not None:
            return self.city.suburbs_rent
        if self.config.economy.outside_option_mode == "initial_average":
            return self.city.outside_benchmark.rent
        return self.config.economy.outside_rent

    def _update_suburbs_rent(self, *, force=False, emit=True):
        """Set the suburban quote before the month's shared search."""
        city, e = self.city, self.config.economy
        if not force and city.month <= city.suburbs_last_update_month:
            return
        stock = len(city.apartments)
        if e.suburbs_occupancy_base == "on_market":
            stock = sum(a.on_market for a in city.apartments.values())
        occupancy = len(city.leases)/stock if stock else None
        old = self.outside_rent
        if e.suburbs_pricing_mode == "median_ratio":
            if e.suburbs_rent_index == "vacancy_listings":
                opening_rent = city.outside_benchmark.rent if city.outside_benchmark else e.outside_rent
                (city.suburbs_pricing_median, city.suburbs_median_source, city.suburbs_reference_count,
                 city.suburbs_last_listing_month) = listing_reference(city, e.suburbs_index_months, opening_rent)
            elif e.suburbs_rent_index == "active_market_rents":
                opening_rent = city.outside_benchmark.rent if e.outside_option_mode == "initial_average" else e.outside_rent
                city.suburbs_pricing_median, city.suburbs_median_source = active_market_reference(city, opening_rent)
            elif e.suburbs_rent_index == "market_signings":
                if city.month == 0:
                    observations = [(lease.rent, city.apartments[aid].quality) for aid, lease in city.leases.items()]
                else:
                    observations = [(r.rent, r.quality) for r in (*city.rental_history, *city.renewal_history)
                                    if city.month-e.suburbs_index_months <= r.month < city.month
                                    and (r.market_priced if r.market_priced is not None else not r.regulated)]
                    if city.month <= e.suburbs_index_months:
                        observations.extend((r.rent, r.quality) for r in city.initial_market_rents
                                            if r.market_priced or not r.regulated)
                if observations:
                    city.suburbs_pricing_median = median(rent * (e.suburbs_index_quality/q)**e.suburbs_quality_elasticity
                                                        for rent, q in observations)
                    city.suburbs_median_source = "market_priced_signings" if city.month else "opening_signings"
                elif city.suburbs_pricing_median is None:
                    city.suburbs_pricing_median = old
                    city.suburbs_median_source = "opening_reference_rent"
                else:
                    city.suburbs_median_source = "last_signing_index"
            elif rents := [lease.rent for aid, lease in city.leases.items() if not self.policy.regulated(city.apartments[aid])]:
                city.suburbs_pricing_median=median(rents)
                city.suburbs_median_source="occupied_unregulated_leases"
            elif city.suburbs_median_source in ("occupied_unregulated_leases", "last_observed_unregulated_median"):
                city.suburbs_median_source="last_observed_unregulated_median"
            elif city.leases:
                city.suburbs_pricing_median=median(lease.rent for lease in city.leases.values())
                city.suburbs_median_source="occupied_city_leases"
            elif city.suburbs_pricing_median is not None:
                city.suburbs_median_source="last_city_rent_reference"
            else:
                city.suburbs_pricing_median=(city.outside_benchmark.rent if e.outside_option_mode == "initial_average"
                                            else e.outside_rent)
                city.suburbs_median_source="opening_reference_rent"
            city.suburbs_pricing_ratio=rent_ratio(occupancy,e) if occupancy is not None else None
            proposed=city.suburbs_pricing_median*city.suburbs_pricing_ratio if occupancy is not None else old
        else:
            exponent=e.suburbs_rent_adjustment_speed*(occupancy-e.suburbs_target_occupancy)/12 if occupancy is not None else 0.0
            proposed=old*math.exp(exponent)
        floor = city.suburbs_maintenance_cost if e.suburbs_maintenance_floor_enabled else 0.0
        new = max(proposed,floor)
        if not math.isfinite(new) or new < 0:
            raise ValueError("Suburban rent must be finite and nonnegative")
        city.suburbs_rent = new
        city.suburbs_last_update_month = city.month
        city.suburbs_pricing_occupancy = occupancy
        if emit:
            self.emit("suburbs_rent_updated", old_rent=old, rent=new,
                      pricing_mode=e.suburbs_pricing_mode, pricing_occupancy=occupancy,
                      occupancy_base=e.suburbs_occupancy_base, pricing_stock_count=stock,
                      target_occupancy=e.suburbs_target_occupancy,
                      adjustment_speed=e.suburbs_rent_adjustment_speed, proposed_rent=proposed,
                      city_reference_rent=city.suburbs_pricing_median, rent_ratio=city.suburbs_pricing_ratio,
                      reference_count=city.suburbs_reference_count, last_listing_month=city.suburbs_last_listing_month,
                      reference_source=city.suburbs_median_source, median_source=city.suburbs_median_source,
                      maintenance_floor=floor, floor_binding=proposed<floor)

    def _refresh_neighborhoods(self, emit=True, *, final_opening=False):
        city = self.city
        economy = self.config.economy
        income_feedback = (city.month >= economy.neighborhood_income_feedback_start_month
                           and (final_opening or city.initialization_complete or not economy.neighborhood_income_feedback_after_matching))
        resident_incomes = []
        incomes_by_neighborhood = {nid: [] for nid in city.neighborhoods}
        conditions_by_neighborhood = {nid: [] for nid in city.neighborhoods}
        # Admitted apartments stay part of the physical neighborhood through vacancies,
        # withdrawal and construction. A project's target becomes visible at handover.
        for unit in city.apartments.values():
            conditions_by_neighborhood[unit.neighborhood_id].append(unit.quality)
        groups_by_neighborhood = {nid: dict.fromkeys(GROUPS, 0) for nid in city.neighborhoods}
        locations = {}
        for apartment_id, lease in city.leases.items():
            resident = city.tenants[lease.tenant_id]
            neighborhood_id = city.apartments[apartment_id].neighborhood_id
            income = resident.income_at(city.month)
            locations[resident.id] = neighborhood_id
            resident_incomes.append(income)
            incomes_by_neighborhood[neighborhood_id].append(income)
            counts = groups_by_neighborhood[neighborhood_id]
            if resident.demographic_group in counts:
                counts[resident.demographic_group] += 1
        city.coethnic_reference_locations = locations
        if not resident_incomes and city.month == 0 and not city.initialization_complete and self.config.run.initialization == "matching":
            resident_incomes = [tenant.income_at(0) for tenant in city.tenants.values() if tenant.arrival_month == 0]
        city.current_mean_income = mean(resident_incomes) if resident_incomes else None
        reference_income = city.current_mean_income
        if economy.income_reference_mode == "initial":
            if city.initialization_complete and city.initial_mean_income is None:
                city.initial_mean_income = city.current_mean_income or self._source_mean_income
            opening_income = (city.current_mean_income if final_opening else city.initial_mean_income) or self._source_mean_income
            reference_income = opening_income * (1 + economy.monthly_inflation_rate)**city.month
        city.utility_income_reference = reference_income
        if isinstance(self.rules.utility, IncomeSensitiveUtility) and self.rules.utility.quality_curve:
            if city.quality_income_ratios is None or (final_opening and not city.initialization_complete):
                sample = resident_incomes if (final_opening or city.initialization_complete) else [
                    t.income for t in city.immigration_templates]
                city.quality_income_ratios = opening_income_ratios(sample)
            if self.rules.utility.income_ratios != city.quality_income_ratios:
                self.rules.utility.quality_curve = QualityCurve.from_settings(
                    vars(economy), city.quality_income_ratios, city.commute_times)
                self.rules.utility.income_ratios = city.quality_income_ratios
        for n in city.neighborhoods.values():
            incomes = incomes_by_neighborhood[n.id]
            n.mean_income = mean(incomes) if incomes else None
            conditions = conditions_by_neighborhood[n.id]
            n.mean_condition = fmean(conditions) if conditions else None
            n.resident_count = len(incomes)
            n.group_counts = groups_by_neighborhood[n.id]
            n.income_adjustment = 0.0
            n.condition_adjustment = 0.0
            if n.base_desirability is not None:
                if income_feedback and n.mean_income and reference_income and n.mean_income > 0 and reference_income > 0:
                    n.income_adjustment = economy.neighborhood_income_effect * math.log(n.mean_income/reference_income)
                if n.mean_condition is not None:
                    n.condition_adjustment = economy.neighborhood_condition_effect * (
                        n.mean_condition - economy.neighborhood_condition_reference)
                n.attributes["desirability"] = n.base_desirability + n.income_adjustment + n.condition_adjustment
                if emit:
                    self.emit("neighborhood_updated", neighborhood_id=n.id, mean_income=n.mean_income,
                              mean_condition=n.mean_condition, condition_adjustment=n.condition_adjustment,
                              income_adjustment=n.income_adjustment,
                              city_mean_income=city.current_mean_income, desirability=n.attributes["desirability"])
        if hasattr(self.rules.utility, "set_reference"):
            if economy.utility_quality_reference is not None:
                names = {key for n in city.neighborhoods.values() for key in n.attributes}
                names.update(self.bundle(None)[1])
                self.rules.utility.set_reference(reference_income, economy.utility_quality_reference,
                                                 dict.fromkeys(names, economy.utility_attribute_reference))
                return
            bundles = [n.attributes for n in city.neighborhoods.values()]
            qualities = [a.quality for a in city.apartments.values() if not a.requires_full_renovation]
            if city.outside_benchmark:
                bundles.append(city.outside_benchmark.attributes)
                qualities.append(city.outside_benchmark.quality)
            names = sorted({name for attrs in bundles for name in attrs})
            floors = {name: min(attrs.get(name, 0.0) for attrs in bundles) for name in names}
            self.rules.utility.set_reference(reference_income, min(qualities) if qualities else 1.0, floors)

    def _inflate_maintenance(self):
        rate = self.config.economy.monthly_inflation_rate
        if rate == 0:
            return
        if self.config.economy.suburbs_maintenance_floor_enabled:
            self.city.suburbs_maintenance_cost *= 1+rate
        before = sum(a.operating_cost for a in self.city.physical_units())
        for apartment in self.city.physical_units():
            if (self.config.economy.maintenance_cost_model == "input_linear" and apartment.quality == 0
                    and apartment.maintenance_base_cost is not None):
                apartment.maintenance_base_cost *= 1 + rate
            apartment.operating_cost = cost_with_inflated_base(
                apartment.operating_cost, apartment.maintenance_rent_surcharge, 1 + rate)
        self.emit("maintenance_inflated", annual_rate=self.config.economy.inflation_rate,
                  monthly_rate=rate, previous_total=before,
                  total=sum(a.operating_cost for a in self.city.physical_units()))

    def _review_rent_maintenance(self):
        review = review_rent_surcharges(self.city, self.config.economy)
        if review is not None:
            if self.city.month == 0:
                self.city.initialization_events.append(dict(month=0, event="maintenance_rent_reviewed", **review))
            else:
                self.emit("maintenance_rent_reviewed", **review)

    def _inflate_incomes(self):
        e = self.config.economy
        if not e.income_inflation_enabled:
            return
        factor = 1 + e.monthly_inflation_rate
        self.city.income_price_index *= factor
        for tenant in self.city.tenants.values():
            tenant.income *= factor
        # Archives and buyout annuities are nominal contracts/terminal records.
        if factor != 1:
            self.emit("incomes_inflated", annual_rate=e.inflation_rate,
                      price_index=self.city.income_price_index)

    def _degrade_quality(self):
        e = self.config.economy
        if not e.degradation_enabled:
            return
        for a in self.city.physical_units():
            origin = wear_clock_origin(a)
            periods = (self.city.month-origin)//e.degradation_interval_months
            if periods <= 0:
                continue
            old = a.quality
            quality = worn_quality(old, periods, e)
            a.operating_cost = cost_at_quality(a, quality, e)
            a.quality = quality
            a.last_degradation_month = origin + periods*e.degradation_interval_months
            self.emit("quality_degraded", apartment_id=a.id, old_quality=old, quality=a.quality,
                      operating_cost=a.operating_cost, periods=periods)

    def _complete_renovations(self):
        for a in self.city.apartments.values():
            if a.renovation_end_month is None or a.renovation_end_month > self.city.month:
                continue
            old = a.quality
            quality = a.renovation_target if a.renovation_target is not None else a.quality+a.renovation_quality_gain
            a.renovation_target = None
            a.operating_cost = cost_at_quality(a, quality, self.config.economy)
            a.quality = quality
            a.renovation_end_month = None
            a.renovation_quality_gain = 0.0
            a.available_from = self.city.month
            a.asking_rent = 0.0
            a.last_listing_month = None
            a.next_review_month = max(a.next_review_month, self.city.month)
            # Let ordinary legal review/pricing apply on return; renovation alone
            # never overrides a stabilized rent cap.
            self.emit("renovation_completed", apartment_id=a.id, old_quality=old,
                      quality=a.quality, operating_cost=a.operating_cost)

    def _start_due_renovations(self):
        if not self.config.economy.renovation_enabled:
            return
        economy = self.config.economy
        fixed = economy.renovation_cost_rule == "fixed"
        # Pending moves settle before work starts. Count a forced move once, even
        # if the occupant has already handed back the keys when construction starts.
        relocated = {ev["source_id"]: ev["tenant_id"] for ev in self.events
                     if ev["event"] == "move_completed" and ev["month"] == self.city.month
                     and ev["reason"] in ("nonrenewal_move", "nonrenewal_exit")}
        for aid, notice in list(self.city.renovation_notices.items()):
            if notice.start_month == self.city.month:
                self.transactions.start_renovation(aid, notice.gain, notice.cost, notice.duration, economy.renovation_cooldown_months,
                                                   full_target=notice.full_target, fixed_project=fixed,
                                                   advance_move_tenant_id=relocated.get(aid))

    def _renovation_menu(self, *, opening_notices_only=False):
        if not self.config.economy.renovation_enabled:
            return (), None, None
        economy = self.config.economy
        fixed = economy.renovation_cost_rule == "fixed"
        advance = economy.renewal_timing == "notice_and_expiry"
        owner_evidence = economy.renovation_evidence == "owner_comparables"
        references = self.project_pricing if owner_evidence else None
        if not (self.appraisal or owner_evidence):
            references = renovation_reference_rents(self.city, economy)
        snapshot = market_snapshot(self.city, self.config.pricing) if owner_evidence else None
        scheduled_reserves = fixed and self.appraisal is not None and economy.conversion_only_reserves
        stock = self.city.physical_units() if fixed and not scheduled_reserves else self.city.apartments.values()
        committed_units = self.city.committed_unit_ids()
        audit = {} if self.store is not None and self.appraisal is not None else None
        portfolio = [] if self.appraisal and self.config.pricing.quote_reference_rule == "condition_buckets" else None
        candidates = [(option, a.id) for a in stock
                      if not opening_notices_only or a.id in self.city.leases
                      if not self.transactions.in_withdrawal_cooldown(a)
                      for option in renovation_options(self.city, a, economy, self.policy, references, appraisal=self.appraisal,
                          committed_units=committed_units, audit=audit, portfolio=portfolio,
                          stays_withdrawn=owner_evidence and a.withdrawn and self._reentry_evidence(a, snapshot)[1] <= self._reentry_threshold(a),
                          renewal_quote=self._renewal_quote(a, snapshot, at_expiry=not advance) if owner_evidence and
                          a.id in self.city.leases and a.next_review_month <= self.city.month + int(advance) else None)]
        if portfolio:
            candidates.extend(portfolio_investments(self.appraisal, portfolio, audit))
        priority = economy.investment_priority
        def rank(item):
            return investment_rank(item, priority)
        candidates.sort(key=rank)
        schedule = None
        if scheduled_reserves and not opening_notices_only:
            schedule = reserve_schedule(self.appraisal, audit)
        # Disjoint owner budgets allow one ordered pass over both inventories. A
        # cheaper target for the same unit stays in play if the preferred one is unaffordable.
        reserves = ()
        if schedule:
            dormant = set(self.city.reserve_apartments)
            reserves = ((option, uid) for option, uid in schedule.ranked if uid in dormant)
        return merge(candidates, reserves, key=rank), audit, schedule

    def _fund_renovation(self, option, aid, audit, schedule):
        economy = self.config.economy
        advance = economy.renewal_timing == "notice_and_expiry"
        fixed = economy.renovation_cost_rule == "fixed"
        a = self.city.apartments.get(aid) or self.city.reserve_apartments[aid]
        key = aid, option.gain, option.full_target
        record = audit.get(key) if audit is not None else None
        dormant = aid in self.city.reserve_apartments
        cached = schedule is not None and dormant
        appraisal_month = schedule.month if cached else self.city.month
        cash = self.city.landlords[a.owner_id].cash
        if record is not None:
            record["cash_at_allocation"] = cash
        if self.transactions.in_withdrawal_cooldown(a):
            if record is not None:
                record["result"] = "withdrawal_cooldown"
            return False
        if a.renovation_end_month is not None or aid in self.city.renovation_notices:
            if record is not None:
                record["result"] = "another_project_selected"
            return False
        if cash < option.cost:
            if record is not None:
                record["result"] = "insufficient_cash" if record["available_cash"] < option.cost else "cash_committed_elsewhere"
            return False
        if cached and audit is not None and record is None:
            # The complete target-by-target ledger was written at the annual review.
            # Record the funding decision and its source valuation without reappraising.
            record = audit[key] = dict(month=self.city.month, apartment_id=aid, landlord_id=a.owner_id,
                state=a.state, current_quality=a.quality, quality_gain=option.gain, full_target=option.full_target,
                target_quality=option.full_target, duration=option.duration, horizon=option.valuation_months,
                cost=option.cost, cash_at_allocation=cash, incremental_pv=option.net_present_value,
                appraisal_month=appraisal_month, landlord_information_score=schedule.information_scores[a.owner_id],
                valuation_result="eligible")
        if advance and aid in self.city.leases:
            self.transactions.announce_renovation(aid, option.gain, option.cost, option.duration,
                                                  economy.renovation_cooldown_months, full_target=option.full_target,
                                                  pre_renovation_ask=option.pre_renovation_ask)
            self.emit("renovation_valued", apartment_id=aid, start_month=self.city.month+1,
                      appraisal_month=appraisal_month, **asdict(option))
        else:
            self.transactions.start_renovation(aid, option.gain, option.cost, option.duration,
                                               economy.renovation_cooldown_months, full_target=option.full_target, fixed_project=fixed,
                                               pre_renovation_ask=option.pre_renovation_ask)
            self.emit("renovation_valued", apartment_id=aid, appraisal_month=appraisal_month, **asdict(option))
        if record is not None:
            record["result"] = "selected"
        if economy.capital_allocation_rule == "negotiated_npv":
            self.emit("capital_project_funded", landlord_id=a.owner_id, apartment_id=aid,
                      project="reserve_conversion" if dormant else "renovation", incremental_npv=option.net_present_value,
                      cash_required=option.cost, cash_before=cash, cash_after=self.city.landlords[a.owner_id].cash)
        return True

    def _start_renovations(self, *, opening_notices_only=False):
        self._start_due_renovations()
        self._fund_construction_menu(self._renovation_menu(opening_notices_only=opening_notices_only))

    def _fund_construction_menu(self, menu):
        candidates, audit, schedule = menu
        for option, aid in candidates:
            self._fund_renovation(option, aid, audit, schedule)
        if audit:
            self.store.write_renovation_decisions(audit.values())

    def _fund_capital(self, menu, uses, deals):
        if not deals:
            # The direct-work menu is already ranked, including the stored reserve
            # targets. No conditional agreement needs a second portfolio sort.
            self._fund_construction_menu(menu)
            return set()
        city, economy = self.city, self.config.economy
        construction, audit, schedule = menu
        projects = []
        for option, uid in construction:
            unit = city.apartments.get(uid) or city.reserve_apartments[uid]
            if self.transactions.in_withdrawal_cooldown(unit):
                if audit is not None and (uid, option.gain, option.full_target) in audit:
                    audit[uid, option.gain, option.full_target]["result"] = "withdrawal_cooldown"
                continue
            projects.append(CapitalProject(unit.owner_id, uid, option.net_present_value, option.cost, renovation=option))
        for tid, deal in deals.items():
            owner = city.apartments[deal.source_id].owner_id
            buyout_cost = deal.payment + deal.turnover_cost
            for use in uses[tid]:
                projects.append(CapitalProject(owner, deal.source_id, use.gain - buyout_cost,
                                               buyout_cost + use.invoice, deal=deal, use=use))
        decisions = fund_portfolios(projects, {oid: owner.cash for oid, owner in city.landlords.items()})
        funded = set()
        for p, funds, result in decisions:
            if p.deal:
                use, deal = p.use, p.deal
                self.emit("buyout_project_reviewed", landlord_id=p.owner, source_id=p.unit,
                          tenant_id=deal.tenant_id, destination_id=p.destination, project=p.kind,
                          quality_gain=use.project.gain if use.project else 0, full_target=use.project.full_target if use.project else None,
                          gain_before_buyout=use.gain, negotiated_payment=deal.payment, turnover_cost=deal.turnover_cost,
                          invoice=use.invoice, incremental_npv=p.gain, cash_required=p.outlay, cash_at_review=funds, result=result)
                if result != "funded":
                    continue
                self.transactions.complete_expiry_buyout(deal, project=use.project,
                    cooldown=economy.renovation_cooldown_months, fixed_project=economy.renovation_cost_rule == "fixed",
                    pre_renovation_ask=use.pre_renovation_ask)
                self.emit("capital_project_funded", landlord_id=p.owner, apartment_id=p.unit, project=p.kind,
                          incremental_npv=p.gain, cash_required=p.outlay, cash_before=funds, cash_after=city.landlords[p.owner].cash)
                funded.add(deal.tenant_id)
                if use.project and use.improved:
                    target, path = use.improved.forecast, use.improved.rent
                    _, signed, wait = target.lease_outcomes(path)
                    reserved = target.vacancy_demand.reserved_share if target.vacancy_demand else 0.
                    self.emit("renovation_valued", apartment_id=p.unit, cause="buyout", duration=use.project.duration,
                              cost=use.invoice, gain=use.project.gain, full_target=use.project.full_target,
                              valuation_months=use.project.horizon, expected_rent=signed, expected_relet_months=wait,
                              expected_move_in_months=None if wait is None else wait + reserved,
                              relet_forecast_rounds=target.wait_limit, project_opening_quote=path.rent)
            elif result == "funded":
                if not self._fund_renovation(p.renovation, p.unit, audit, schedule):
                    raise RuntimeError("funded renovation no longer executable")
            elif audit is not None:
                record = audit.get((p.unit, p.renovation.gain, p.renovation.full_target))
                if record is not None:
                    record.update(result=result, cash_at_allocation=funds)
        for tid in sorted(deals.keys() - funded):
            self.emit("buyout_unfunded", tenant_id=tid, source_id=deals[tid].source_id, payment=deals[tid].payment)
        if audit:
            self.store.write_renovation_decisions(audit.values())
        return funded

    def _immigration(self):
        city = self.city
        templates = city.immigration_templates
        monthly_amount = len(templates) * self.config.economy.immigration_rate / 12
        city.immigration_carry += monthly_amount
        count = math.floor(city.immigration_carry + 1e-12)
        city.immigration_carry = max(0.0, city.immigration_carry - count)
        for _ in range(count):
            while True:
                city.immigration_serial += 1
                tid = f"IM{city.immigration_serial:09d}"
                if tid not in city.tenants and tid not in city.archived_tenants:
                    break
            tenant=self._draw_population_candidate(tid,self.immigration_rng)
            city.tenants[tid] = tenant
            self.emit("immigrant_spawned", tenant_id=tid, source_id=tenant.immigration_source_id,
                      demographic_group=tenant.demographic_group,
                      base_income=tenant.income, arrival_age=tenant.head_age)

    def _draw_population_candidate(self,tid,rng):
        """The same unconditional source distribution for initial and later entry."""
        city=self.city
        source=city.immigration_templates[int(rng.integers(len(city.immigration_templates)))]
        tenant=Tenant(id=tid,income=source.income,alpha=source.alpha,theta=dict(source.theta),
                      arrival_month=city.month,status="prospect",demographic_group=source.demographic_group,
                      head_age=source.head_age,age_reference_month=city.month,immigration_source_id=source.id)
        if self.config.economy.immigration_sampling_mode=="census":
            sample=draw_tenants(1,self.demographic_spec,rng,match_means=False)[0]
            tenant.income=sample['income'];tenant.head_age=sample['head_age'];tenant.demographic_group=sample['demographic_group']
            tenant.immigration_source_id=f"distribution:{tenant.demographic_group}"
        tenant.income*=city.income_price_index
        initialize_score(tenant, "tenant", self.config.economy, self.config.run.seed)
        self._initialize_preferences(tenant)
        initialize_lifecycle(tenant, self.config.economy, self.config.run.seed)
        assign_entrant_workplace(city,tenant,self.config.economy,self.config.run.seed)
        return tenant

    def _initialize_market(self):
        """Match month-zero entrants without advancing time or consuming monthly RNGs."""
        if self.city.month != 0 or self.city.leases or self.city.pending or self.city.pending_moves:
            raise ValueError("Initial matching requires an empty, unstarted rental market")
        search_rng, order_rng = self.search_rng, self.order_rng
        self.search_rng = self.order_rng = self.initialization_rng
        try:
            self.emit("initial_matching_started", apartment_count=len(self.city.apartments),
                      tenant_count=sum(t.arrival_month == 0 for t in self.city.tenants.values()),
                      occupied_count=0)
            snapshot = market_snapshot(self.city, self.config.pricing)
            self._price_vacancies(snapshot)
            initial_count = sum(t.arrival_month == 0 for t in self.city.tenants.values())
            if self.config.run.initial_population_mode=="city_choice":
                round_number=self._select_initial_city_residents(initial_count)-1
            else:
                round_number = 0
                while True:
                    self._refresh_neighborhoods()
                    before = len(self.city.leases)
                    self._ordinary_choices(set(), snapshot=snapshot)
                    remaining = [t for t in self.city.tenants.values()
                                 if t.arrival_month == 0 and t.status == "prospect"]
                    if not remaining:
                        break
                    round_number += 1
                    vacancies = self.city.available()
                    changed = False
                    for apartment in vacancies:
                        ceiling = self.policy.maximum_legal_rent(apartment, 0, new_lease=True)
                        floor = min(apartment.operating_cost, ceiling) if self.policy.regulated(apartment) else apartment.operating_cost
                        previous = apartment.asking_rent
                        self.city.post_listing(apartment, max(floor, previous * (1-self.config.pricing.vacancy_discount_rate)),
                                               legal_ceiling=ceiling, cost_floor=floor)
                        changed |= apartment.asking_rent < previous
                        self.emit("initial_listing_discount", apartment_id=apartment.id, round=round_number,
                                  previous_asking_rent=previous, asking_rent=apartment.asking_rent, maintenance_floor=floor)
                    self.emit("initial_matching_round", round=round_number, housed=len(self.city.leases),
                              remaining=len(remaining))
                    if not changed and len(self.city.leases) == before:
                        raise ValueError(f"Cannot house all initial households: {len(remaining)} have no feasible remaining unit at the cost/legal floors")
            if self.config.run.initial_price_discovery:
                self._discover_initial_prices()
            else:
                if self.config.run.initial_matching_reconsideration and self.config.run.initial_population_mode=="fixed":
                    self._reconsider_initial_matches()
                if self.config.run.initial_rent_maintenance_multiplier is not None or self.config.run.initial_matching_reconsideration:
                    self._record_initial_market()
            self.city.assert_invariants()
            self._refresh_neighborhoods()
            if len(self.city.leases) != initial_count:
                raise RuntimeError("Initial matching must house every initial household")
            self.emit("initial_matching_completed", occupied_count=len(self.city.leases),
                      initial_households=initial_count, clearing_rounds=round_number+1,
                      future_entrant_count=sum(t.status == "prospect" for t in self.city.tenants.values()))
            self.city.initialization_events = list(self.events)
        finally:
            self.search_rng, self.order_rng = search_rng, order_rng
        self.events = []

    def _select_initial_city_residents(self,target):
        """Fill the target with willing residents at fixed opening quotes.

        Outside prices, income references and neighborhood composition are
        re-evaluated before completion. Initial candidates who prefer suburbs
        are frozen as rejected entries; the source population remains unbounded.
        """
        city,e=self.city,self.config.economy
        if target > len(city.leases) + len(city.available()):
            raise ValueError("Initial resident target exceeds available habitable apartment count")
        serial=0
        for round_number in range(1,self.config.run.initial_selection_max_rounds+1):
            prospects=[t for t in city.tenants.values() if t.arrival_month==0 and t.status=="prospect"]
            for _ in range(max(0,target-len(city.leases)-len(prospects))):
                while True:
                    serial+=1;tid=f"INIT{serial:09d}"
                    if tid not in city.tenants and tid not in city.archived_tenants:break
                tenant=self._draw_population_candidate(tid,self.initialization_rng)
                source_id=tenant.immigration_source_id
                tenant.immigration_source_id=None  # An initial draw, not a later immigrant.
                city.tenants[tid]=tenant;prospects.append(tenant)
                self.emit("initial_candidate_spawned",tenant_id=tid,source_id=source_id,
                          demographic_group=tenant.demographic_group,base_income=tenant.income,arrival_age=tenant.head_age)
            self._refresh_neighborhoods(emit=False)
            self._update_suburbs_rent(force=True,emit=False)
            available = None
            for index in self.initialization_rng.permutation(len(prospects)):
                tenant=prospects[int(index)]
                available=city.available(available if self.rules.search is uniform_search else None)
                visible = self._visible_units(tenant, available, self.initialization_rng, opening_match=True)
                options=[(a.id,a.asking_rent) for a in visible]
                outside=self.value(tenant,None,self.outside_rent)
                accepted=False
                if options:
                    scores=self._initial_city_scores(tenant,options)
                    best=int(np.argmax(scores))
                    if math.isfinite(scores[best]) and scores[best]>outside+e.utility_tolerance:
                        aid,rent=options[best]
                        self.transactions.start_initial_lease(tenant.id,aid,rent,self._initial_term(tenant))
                        accepted=True
                self.emit("initial_candidate_considered",tenant_id=tenant.id,accepted=accepted,
                          visible_listings=len(visible), available_listings=len(available),
                          demographic_group=tenant.demographic_group,base_income=tenant.income)
                if not accepted:
                    self.transactions.decline_initial_lease(tenant.id)
            self._archive_departures()
            if self.config.run.initial_matching_reconsideration:
                self._reconsider_initial_matches()
            self._refresh_neighborhoods(emit=False, final_opening=True)
            self._update_suburbs_rent(force=True,emit=False)
            declined=[lease.tenant_id for lease in city.leases.values()
                      if self.value(city.tenants[lease.tenant_id],None,self.outside_rent)>
                      self.current_value(city.tenants[lease.tenant_id])+e.utility_tolerance]
            for tid in declined:
                self.transactions.decline_initial_lease(tid)
            self._archive_departures()
            self.emit("initial_population_selection_round",round=round_number,resident_count=len(city.leases),
                      declined_after_reconsideration=len(declined),suburbs_rent=self.outside_rent,
                      city_mean_income=city.current_mean_income,target=target)
            if len(city.leases)==target and not declined:
                return round_number
        raise ValueError(f"Could not initialize {target} willing city households in initial_selection_max_rounds; revise opening quotes or source-population preferences")

    def _initial_term(self, tenant):
        if self.config.economy.housing_forecast_rule != "lease_term":
            return int(self.initialization_rng.integers(1, 13))
        lease = self.city.leases.get(tenant.apartment_id)
        if lease is not None:
            return lease.next_review_month
        if tenant.id not in self._opening_terms:
            rng = information_rng(self.config.run.seed, "initial-lease-term", tenant.id)
            self._opening_terms[tenant.id] = int(rng.integers(1, 13))
        return self._opening_terms[tenant.id]

    def _housing_valuation(self, tenant, start):
        rule = self.rules.valuation
        if start == 0 and self.config.economy.housing_forecast_rule == "lease_term" and type(rule) is FrozenForecast:
            term = max(1, self._initial_term(tenant))
            if term not in self._opening_forecasts:
                self._opening_forecasts[term] = replace(rule, economy=replace(rule.economy, horizon=term))
            return self._opening_forecasts[term]
        return rule

    def _initial_city_scores(self, tenant, options):
        """Use the selected valuation for both opening matching and later search."""
        valuation = self._housing_valuation(tenant, self.city.month)
        if self.city.month == 0 and type(valuation) is FrozenForecast and valuation.can_prepare(tenant):
            return valuation.prepare(tenant, self.city, 0).opening_city_values(options)
        return np.array([self.value(tenant, uid, rent) for uid, rent in options])

    def _search_limit(self, tenant, available, opening_match=False, complete_legacy_search=False):
        economy = self.config.economy
        limit = economy.search_limit
        if opening_match and self.config.run.initial_listing_limit is not None:
            limit = min(len(available), self.config.run.initial_listing_limit)
        elif economy.tenant_information_rule != "legacy":
            limit = sample_size(len(available), tenant.information_score)
        elif complete_legacy_search:
            limit = "all"
        return limit

    def _visible_units(self, tenant, available, rng, *, opening_match=False, complete_legacy_search=False):
        limit = self._search_limit(tenant, available, opening_match, complete_legacy_search)
        return self.rules.search(available, limit, rng, context=DecisionContext(self.city, tenant.id, tenant.apartment_id))

    def _discover_initial_prices(self):
        """Continue competitive vacancy discounts after all requested people are housed."""
        city,e=self.city,self.config.economy
        for round_number in range(1,self.config.run.initial_price_discovery_max_rounds+1):
            changed=False
            for a in city.available():
                ceiling=self.policy.maximum_legal_rent(a,0,new_lease=True)
                floor=min(a.operating_cost,ceiling) if self.policy.regulated(a) else a.operating_cost
                old=a.asking_rent
                city.post_listing(a, max(floor, old*(1-self.config.pricing.vacancy_discount_rate)),
                                  legal_ceiling=ceiling, cost_floor=floor)
                if a.asking_rent<old:
                    changed=True
                    self.emit('initial_competitive_discount',apartment_id=a.id,previous_rent=old,asking_rent=a.asking_rent,round=round_number)
            self._refresh_neighborhoods(emit=False)
            moved=0
            residents=sorted(l.tenant_id for l in city.leases.values())
            for tid in self.initialization_rng.permutation(residents):
                t=city.tenants[str(tid)];home=t.apartment_id
                visible = self._visible_units(t, city.available(), self.initialization_rng, opening_match=True,
                                              complete_legacy_search=True)
                options=[(home,city.leases[home].rent)]+[(a.id,a.asking_rent) for a in visible]
                scores=self._initial_city_scores(t,options)
                best=int(np.argmax(scores))
                if best and scores[best]>scores[0]+e.utility_tolerance:
                    aid,rent=options[best]
                    self.transactions.reassign_initial_lease(t.id,aid,rent)
                    moved+=1
            self.emit('initial_price_discovery_round',round=round_number,moves=moved,quotes_changed=changed,
                      occupied_count=len(city.leases),mean_rent=mean(l.rent for l in city.leases.values()) if city.leases else None)
            if not changed and not moved:
                break
        else:
            raise ValueError('Initial competitive price discovery did not converge; increase its maximum rounds')
        self._record_initial_market()
        self.emit('initial_price_discovery_completed',rounds=round_number,
                  occupied_count=len(city.leases),final_mean_rent=mean(l.rent for l in city.leases.values()) if city.leases else None)

    def _reconsider_initial_matches(self):
        """Finish household choices at current quotes, without new discounts.

        Earlier matches must be able to consider prices discovered while later
        households were still searching. No rent is paid, no time passes, and
        the original 1-12 month review dates remain attached to each household.
        """
        city, e = self.city, self.config.economy
        fixed_base = (e.neighborhood_income_feedback_after_matching or e.neighborhood_income_feedback_start_month > 0)
        incremental_composition = (
            fixed_base and self.rules.search is uniform_search
            and type(self.rules.valuation) is FrozenForecast
            and is_income_budget(self.rules.consumption)
            and self.rules.utility is self.rules.valuation.utility
            and self.rules.valuation.can_prepare(next(iter(city.tenants.values()), None))
        )
        for round_number in range(1,self.config.run.initial_price_discovery_max_rounds+1):
            self._refresh_neighborhoods(emit=False)
            moves=0
            residents=sorted(lease.tenant_id for lease in city.leases.values())
            for tid in self.initialization_rng.permutation(residents):
                tenant=city.tenants[str(tid)]
                options=[(tenant.apartment_id,self.current_rent(tenant))]
                visible = self._visible_units(tenant, city.available(), self.initialization_rng, opening_match=True,
                                              complete_legacy_search=True)
                options.extend((a.id,a.asking_rent) for a in visible)
                values=self._initial_city_scores(tenant,options)
                best=int(np.argmax(values))
                if best and values[best]>values[0]+e.utility_tolerance:
                    aid,rent=options[best]
                    origin = city.apartments[tenant.apartment_id].neighborhood_id
                    self.transactions.reassign_initial_lease(tenant.id,aid,rent,reason="initial_matching_reconsideration")
                    # Initial equilibrium is a sequence of best responses.
                    # Refresh after a move so later households do not chase a
                    # stale coethnic/income composition and move back next pass.
                    if incremental_composition:
                        destination = city.apartments[aid].neighborhood_id
                        if origin != destination:
                            city.coethnic_reference_locations[tenant.id] = destination
                            for key, change in ((origin, -1), (destination, 1)):
                                neighborhood = city.neighborhoods[key]
                                neighborhood.resident_count += change
                                if tenant.demographic_group in neighborhood.group_counts:
                                    neighborhood.group_counts[tenant.demographic_group] += change
                    else:
                        self._refresh_neighborhoods(emit=False)
                    moves+=1
            self.emit("initial_reconsideration_round",round=round_number,moves=moves,
                      occupied_count=len(city.leases),mean_rent=mean(l.rent for l in city.leases.values()) if city.leases else None)
            if not moves:
                return
        raise ValueError("Initial household reconsideration did not converge; increase initial_price_discovery_max_rounds")

    def initialization_diagnostics(self):
        """Expose unresolved city choices and suburban preferences before month 1."""
        city,e=self.city,self.config.economy
        if city.month!=0:
            raise ValueError("Initialization diagnostics require month zero")
        vacancies=[(a.id,a.asking_rent) for a in sorted(city.available(),key=lambda a:a.id)]
        better_city=0;suburbs_preferred=0;max_gain=0.0
        rents=[];costs=[]
        for lease in city.leases.values():
            tenant=city.tenants[lease.tenant_id]
            options=[(lease.apartment_id,lease.rent),*vacancies]
            scores=self._initial_city_scores(tenant,options)
            best=float(np.max(scores));home=float(scores[0])
            gain=best-home if math.isfinite(home) else (math.inf if math.isfinite(best) else 0.0)
            if gain>e.utility_tolerance:
                better_city+=1
                max_gain=max(max_gain,gain)
            if self.value(tenant,None,self.outside_rent)>scores[0]+e.utility_tolerance:
                suburbs_preferred+=1
            rents.append(lease.rent);costs.append(city.apartments[lease.apartment_id].operating_cost)
        return dict(month=0,resident_count=len(rents),vacancy_count=len(vacancies),
                    realized_tenant_information=score_summary(city.tenants.values()),
                    realized_landlord_information=score_summary(city.landlords.values()),
                    price_discovery=opening_price_diagnostics(city,self.policy,self.config.pricing.vacancy_floor_multiple),
                    initial_landlord_count=len(city.landlords),
                    initial_rental_stock=len(city.apartments), initial_reserve_count=len(city.reserve_apartments),
                    initial_physical_stock=len(city.apartments)+len(city.reserve_apartments),
                    initial_regulated_reserve_count=sum(self.policy.regulated(a) for a in city.reserve_apartments.values()),
                    units_per_landlord=self.config.run.units_per_landlord,
                    initial_eligible_unit_count=sum(unit.stabilized for unit in city.apartments.values()),
                    initial_regulated_unit_count=sum(self.policy.regulated(unit) for unit in city.apartments.values()),
                    initial_population_mode=self.config.run.initial_population_mode,
                    initial_candidate_rejection_count=sum(v['tenant']['status']=='entry_rejected' and v['tenant'].get('departure_month')==0 for v in city.archived_tenants.values()),
                    source_population_mean_income=(float(np.dot(self.demographic_spec.probabilities(), self.demographic_spec.income_means))
                                                   if self.config.economy.immigration_sampling_mode == "census"
                                                   else self._source_mean_income),
                    initial_rent_maintenance_multiplier=self.config.run.initial_rent_maintenance_multiplier,
                    initial_rent_mode=self.config.run.initial_rent_mode,
                    initial_rent_condition_premium=self.config.run.initial_rent_condition_premium,
                    matching_reconsideration=self.config.run.initial_matching_reconsideration,
                    mean_occupied_rent=mean(rents) if rents else None,
                    mean_occupied_maintenance=mean(costs) if costs else None,
                    better_vacant_city_option_count=better_city,max_city_continuation_value_gain=max_gain,
                    suburbs_preferred_count=suburbs_preferred,
                    note=("Initial residents are selected using city-versus-suburbs utility; candidate rejections are terminal records, not an active outside population."
                          if self.config.run.initial_population_mode=="city_choice" else
                          "Initial households are housed in the city as configured; suburb preferences diagnose subsequent migration rather than vetoing initialization."))

    def _record_initial_market(self):
        city = self.city
        city.initial_market_rents = []
        for aid, lease in city.leases.items():
            unit = city.apartments[aid]
            market_priced = lease.market_priced
            if self.config.economy.suburbs_rent_index != "active_market_rents":
                # The historical signing index treated the common city-choice opening as freely priced.
                market_priced = lease.market_priced or self.config.run.initial_population_mode == "city_choice" or math.isinf(
                    self.policy.maximum_legal_rent(unit, 0, new_lease=True))
            city.initial_market_rents.append(RentalRecord(0, lease.tenant_id, aid, unit.neighborhood_id,
                lease.rent, unit.quality, self.policy.regulated(unit), market_priced=market_priced,
                uncapped_agreement=lease.uncapped_at_signing))
        for n in city.neighborhoods.values():
            samples=[r.rent/r.quality for r in city.initial_market_rents if r.neighborhood_id==n.id]
            if not samples:
                samples=[a.asking_rent/a.quality for a in city.available() if a.neighborhood_id==n.id]
            if samples:
                from statistics import median
                n.reference_rent=median(samples)

    def emit(self, event, **fields):
        entry = dict(month=self.city.month, event=event, **{k: v for k, v in fields.items() if k != "month"})
        self.events.append(entry)
        if self.store:
            self.store.emit(entry)

    def bundle(self, apartment_id):
        e = self.config.economy
        if apartment_id is None:
            if e.outside_option_mode == "initial_average":
                b = self.city.outside_benchmark
                return b.quality, b.attributes
            return e.outside_quality, e.outside_attributes
        a = self.city.apartments[apartment_id]
        return a.quality, self.city.neighborhoods[a.neighborhood_id].attributes

    def current_rent(self, tenant):
        return self.city.leases[tenant.apartment_id].rent if tenant.apartment_id else self.outside_rent

    def value(self, tenant, apartment_id, rent, *, _prepared=None, _valuation=None, **kwargs):
        valuation = self._housing_valuation(tenant, kwargs.get("start_month", self.city.month)) if _valuation is None else _valuation
        prepare = (_prepared is not None and type(valuation) is FrozenForecast
                   and valuation.can_prepare(tenant))
        outside = apartment_id is None
        prepared = _prepared.get(outside) if prepare else None
        if outside and self.config.economy.outside_option_mode == "initial_average":
            rent = self.outside_rent
        quality, attributes = self.bundle(apartment_id)
        if prepare:
            if prepared is None:
                start = kwargs.get("start_month")
                start = self.city.month if start is None else start
                prepared = _prepared[outside] = valuation.prepare(tenant, self.city, start)
            value = prepared(rent, quality, attributes, apartment_id, kwargs.get("transfer", 0.0))
        else:
            value = valuation(tenant, rent, quality, attributes,
                              context=DecisionContext(self.city, tenant.id, apartment_id), **kwargs)
        if outside:
            e = valuation.economy if isinstance(valuation, FrozenForecast) else self.config.economy
            value += tenant.suburbs_affinity * annuity_factor(e.horizon, e.monthly_discount_rate)
        return value

    def budget_consumption(self, tenant, rent):
        income = tenant.income_at(self.city.month)
        return self.rules.consumption(income, rent)

    def current_value(self, tenant):
        return self.value(tenant, tenant.apartment_id, self.current_rent(tenant))

    def _income_stream_expirations(self):
        for tenant in self.city.tenants.values():
            if tenant.departed:
                continue
            for stream in tenant.buyout_income_streams:
                if stream.end_month == self.city.month:
                    self.emit("buyout_income_expired", tenant_id=tenant.id,
                              monthly_income_removed=stream.monthly_amount,
                              start_month=stream.start_month, end_month=stream.end_month)

    def _income_changes(self):
        for change in self.config.income_changes:
            if change.month == self.city.month:
                for tenant in self.city.tenants.values():
                    if not tenant.departed and change.tenant_id in ("*", tenant.id):
                        previous = tenant.income
                        tenant.income *= change.multiplier
                        self.emit("income_changed", tenant_id=tenant.id, previous=previous, income=tenant.income)

    def _execute_pending(self):
        moved = set()
        for deal in list(self.city.pending):
            if deal.execute_month != self.city.month:
                continue
            tenant = self.city.tenants[deal.tenant_id]
            v = self.value(tenant, deal.destination_id, deal.destination_rent,
                           transfer=deal.payment)
            if not math.isfinite(v):
                self.transactions.cancel_buyout(deal, "destination became unaffordable")
                continue
            try:
                self.transactions.execute_buyout(deal)
                moved.add(tenant.id)
            except TransactionError as exc:
                self.transactions.cancel_buyout(deal, str(exc))
        for move in list(self.city.pending_moves):
            if move.execute_month != self.city.month:
                continue
            tenant = self.city.tenants[move.tenant_id]
            if not math.isfinite(self.value(tenant, move.destination_id, move.destination_rent)):
                self.transactions.cancel_move(move, "destination became unaffordable")
                continue
            try:
                self.transactions.execute_move(move)
                moved.add(tenant.id)
            except TransactionError as exc:
                self.transactions.cancel_move(move, str(exc))
        return moved

    def _cost_covering_quote(self, apartment, proposed_rent, ceiling, cost=None, *, market_estimate=None):
        """A markdown alone does not establish that a unit is uneconomic."""
        if not math.isfinite(proposed_rent) or proposed_rent < 0:
            raise ValueError("Pricing rule must propose a finite nonnegative rent")
        cost = apartment.operating_cost if cost is None else cost
        if self.config.pricing.withdrawal_rule == "vacancy_clock" and not self.policy.regulated(apartment):
            return max(cost, proposed_rent)
        if not self.policy.regulated(apartment) and proposed_rent < cost:
            if self.config.pricing.withdrawal_rule=="legacy_quote":
                return None
            if market_estimate is None:
                raise ValueError("Cost-covering quotes require a unit-specific market estimate")
            if not math.isfinite(market_estimate) or market_estimate<0:
                raise ValueError("Market estimate must be finite and nonnegative")
            lease=self.city.leases.get(apartment.id)
            profitable_tenancy=lease is not None and lease.rent+1e-8>=cost
            if profitable_tenancy:
                # An existing tenant may still accept a profitable renewal even
                # when local comparables have fallen. Let the tenant decide.
                proposed_rent=max(proposed_rent,lease.rent)
            elif market_estimate+1e-8<cost:
                return None
        # A lawful renewal can be below cost. Vacant supply has its own loss decision.
        floor = min(cost, ceiling) if self.policy.regulated(apartment) else cost
        return min(ceiling, max(proposed_rent, floor))

    def _market_estimate(self, apartment, snapshot):
        if self.appraisal:
            return self.appraisal.evidence(apartment, apartment.quality).quote_anchor
        if isinstance(self.rules.pricing, NeighborhoodPricing):
            return self.rules.pricing.estimate(self.city, apartment)
        return apartment_market_rent(apartment, snapshot)

    def _reviews(self):
        city = self.city
        snapshot = market_snapshot(city, self.config.pricing)
        for apartment in city.apartments.values():
            if not apartment.on_market:
                continue
            if apartment.next_review_month > city.month:
                continue
            old = apartment.last_rent
            market = self._market_estimate(apartment, snapshot)
            support=withdrawal_market_support(city,apartment,self.policy,self.config.pricing,market)
            ceiling = self.policy.maximum_legal_rent(apartment, city.month, new_lease=False)
            lease = city.leases.get(apartment.id)
            proposed = self.rules.pricing(market, apartment.operating_cost, ceiling,
                                          context=DecisionContext(city, lease.tenant_id if lease else None, apartment.id))
            rent = self._cost_covering_quote(apartment, proposed, ceiling, market_estimate=support)
            if rent is None:
                if apartment.id not in city.reserved_ids():
                    self.transactions.withdraw_apartment(
                        apartment.id, proposed, "landlord declines below-cost renewal" if apartment.id in city.leases
                        else "vacant unit has no cost-covering quote at review",
                        market_estimate=support if self.config.pricing.withdrawal_rule=="market_support" else None,
                        pricing_market_estimate=market)
                continue
            apartment.last_rent = rent
            apartment.next_review_month += self.policy.review_interval
            if lease:
                lease.rent = rent
                lease.market_priced = math.isinf(ceiling)
                lease.next_review_month = apartment.next_review_month
                city.renewal_history.append(RentalRecord(
                    city.month, lease.tenant_id, apartment.id, apartment.neighborhood_id, rent,
                    apartment.quality, self.policy.regulated(apartment), market_priced=lease.market_priced))
            self.emit("rent_review", apartment_id=apartment.id, old_rent=old, rent=rent,
                      occupied=lease is not None, regulated=self.policy.regulated(apartment),
                      operating_cost=apartment.operating_cost, legal_ceiling=ceiling,
                      cost_floor_exception=ceiling < apartment.operating_cost)

    def _opening_quote(self, unit, market, inventory, ceiling, *, fixed_rent=None):
        pricing = self.config.pricing
        floor = min(unit.operating_cost, ceiling)
        if pricing.withdrawal_rule == "vacancy_clock" and not self.policy.regulated(unit):
            floor = self._vacancy_floor(unit)
        return opening_quote(pricing, self.config.economy, market, unit.quality,
                             inventory.signals(unit, market), unit.operating_cost, floor, ceiling,
                             fixed_rent=fixed_rent)

    def _posted_opening_rent(self, unit, target, floor, ceiling, audit):
        """Draw once per vacancy spell, after the landlord has chosen a feasible target."""
        spread = self.config.pricing.opening_listing_error_rate
        if spread == 0:
            return target
        audit["opening_quote_before_error"] = target
        start = self.city.month if unit.listing_start_month is None else unit.listing_start_month
        return posted_opening_rent(self.config.run.seed, unit.id, start, target, floor, ceiling, spread)

    def _record_discounted_opening(self, unit, decision, audit):
        unit.opening_expected_wait = decision.wait
        audit.update(opening_quote=decision.rent, optimized_opening=unit.last_listing_month is None,
                     valuation_months=self.config.pricing.opening_horizon_months,
                     opening_rent_receipts_pv=decision.receipts_pv,
                     opening_operating_expenses_pv=decision.expenses_pv,
                     opening_net_income_pv=decision.net_pv)

    def _vacancy_proposal(self, unit, market, inventory, ceiling, optimize, audit):
        month, pricing = self.city.month, self.config.pricing
        fresh = unit.last_listing_month is None
        if optimize and (fresh or unit.opening_expected_wait is None):
            # A custom starting city may contain an active offer without its forecast.
            decision = self._opening_quote(unit, market, inventory, ceiling,
                                           fixed_rent=None if fresh else unit.asking_rent)
            self._record_discounted_opening(unit, decision, audit)
            if fresh:
                unit.listing_start_month = month
                return decision.rent
        if not fresh:
            grace = opening_hold_months(unit.opening_expected_wait) if optimize else pricing.vacancy_markdown_after_months
            elapsed = discounted_months(month, unit.last_listing_month, unit.listing_start_month, grace)
            return unit.asking_rent * (1 - pricing.vacancy_discount_rate)**elapsed
        proposal = self.rules.pricing(market, unit.operating_cost, ceiling,
                                      context=DecisionContext(self.city, apartment_id=unit.id))
        if inventory is not None and market > 0:
            signals = inventory.signals(unit, market)
            wait = predicted_wait(pricing.vacancy_wait_weights, market, market, signals, unit.quality)
            proposal = market * math.exp(pricing.vacancy_rent_intercept - pricing.vacancy_rent_wait_discount*wait)
            audit.update(expected_wait_at_reference=wait, achievable_rent_estimate=proposal)
        return proposal * (1 + pricing.opening_listing_markup) if month else proposal

    def _withdraw_long_vacancies(self):
        if self.config.pricing.withdrawal_rule == "vacancy_wait_review":
            return  # The scheduled ask and expected remaining wait are reviewed when pricing.
        for unit in self.city.available():
            if self.policy.regulated(unit):
                continue
            if unit.listing_start_month is None:
                unit.listing_start_month = unit.last_listing_month
            start = unit.listing_start_month
            if start is None or self.city.month-max(1,start) < self.config.pricing.vacancy_deadline_months:
                continue
            assessment = self.appraisal.entry(unit)
            self.transactions.withdraw_apartment(unit.id,unit.asking_rent,"uninterrupted vacancy deadline",
                            pricing_market_estimate=self.appraisal.forecast(unit).evidence.quote_anchor)
            unit.withdrawn_profit_pv = assessment.gain if unit.reservation_profit_share is None else None
            self.emit("withdrawal_valued",apartment_id=unit.id,vacant_months=self.city.month-max(1,start),
                      rental_operating_pv=assessment.rental.net,alternative_pv=assessment.alternative_pv,
                      reentry_reference_pv=unit.withdrawn_profit_pv)

    def _uses_vacant_loss_rule(self, unit):
        return (unit.reservation_profit_share is not None or (self.config.pricing.stabilized_withdrawal_rule == "operating_loss"
                and self.policy.regulated(unit)))

    def _vacant_operation(self, unit, snapshot, *, release_in=0):
        if self.appraisal:
            return self.appraisal.vacant_operation(unit, release_in=release_in)
        # Simple pricing configurations value their local rent estimate up to the legal cap.
        market = self._market_estimate(unit, snapshot)
        ceiling = self.policy.maximum_legal_rent(unit, self.city.month+release_in, new_lease=True)
        horizon = self.config.pricing.opening_horizon_months
        v = self.config.economy.monthly_discount_factor
        if self.config.pricing.opening_rent_rule == "discounted_net_income":
            inventory = LocalInventory(self.city.available(), self.city.month)
            decision = self._opening_quote(unit, market, inventory, ceiling)
            rent, receipts, expenses = decision.rent, decision.receipts_pv, decision.expenses_pv
        else:
            rent = min(market, ceiling)
            receipts, expenses = rent*annuity(horizon,v), unit.operating_cost*annuity(horizon,v)
        return Value(rent, v**release_in*receipts,
                     v**release_in*expenses+unit.operating_cost*annuity(release_in,v),
                     annuity(horizon+release_in,v), release_in, 0., 0.)

    def _withdraw_if_operating_loss(self, unit, snapshot, *, release_in=0):
        if not self.city.month or not self._uses_vacant_loss_rule(unit):
            return False
        if self.config.pricing.withdrawal_rule == "vacancy_wait_review":
            return False
        forecast = self._vacant_operation(unit, snapshot, release_in=release_in)
        hurdle = self.appraisal.required_profit(unit, forecast) if unit.reservation_profit_share is not None else None
        if forecast.net >= (hurdle or 0.):
            return False
        market = self._market_estimate(unit, snapshot)
        reference = self.appraisal.entry(unit).gain if self.appraisal and hurdle is None else None
        reason = "vacant rental below reservation profit" if hurdle is not None else "expected operating loss on vacant rental"
        self.transactions.withdraw_apartment(unit.id, forecast.rent, reason, required_profit_pv=hurdle,
                                            market_estimate=market, pricing_market_estimate=market, expected_receipts_pv=forecast.receipts,
                                            expected_expenses_pv=forecast.expenses)
        unit.withdrawn_profit_pv = reference
        return True

    def _review_vacancy_wait(self, unit, pending_withdrawals=None):
        p = self.config.pricing
        age = unit.completed_vacant_months(self.city.month)
        if age < p.vacancy_deadline_months:
            return False
        quote, wait = self.appraisal.withdrawal_wait(unit)
        withdraw = exceeds_wait_limit(wait,p.withdrawal_max_wait_months)
        if withdraw and pending_withdrawals is not None:
            # Take no new commitments during portfolio clearing. Keep the existing
            # clock and bids intact until we know whether construction is funded.
            pending_withdrawals.append((unit, age, quote, wait))
            unit.available_from = self.city.month + 1
            return True
        self._resolve_vacancy_review(unit, age, quote, wait)
        return withdraw

    def _resolve_vacancy_review(self, unit, age, quote, wait):
        p = self.config.pricing
        funded = unit.renovation_end_month is not None
        withdraw = not funded and exceeds_wait_limit(wait, p.withdrawal_max_wait_months)
        self.emit("vacancy_reviewed",apartment_id=unit.id,vacant_months=age,review_quote=quote,
                  expected_additional_unpaid_months=wait if math.isfinite(wait) else None,
                  unbounded_wait=not math.isfinite(wait),max_wait_months=p.withdrawal_max_wait_months,
                  renovation_funded=funded,withdraw=withdraw)
        if withdraw:
            self.transactions.withdraw_apartment(unit.id,quote,"expected remaining vacancy exceeds limit",
                                                 expected_wait=wait)

    def _review_released_units(self, opening_leases, snapshot):
        """An exit at expiry can release a home after listings close but before upkeep is paid."""
        if self.config.pricing.withdrawal_rule == "vacancy_wait_review":
            return  # A newly vacated home must complete the initial listing period.
        city = self.city
        reserved = city.reserved_ids()
        released = []
        for uid in sorted(opening_leases - city.leases.keys() - reserved - city.renovation_notices.keys()):
            unit = city.apartments[uid]
            if (unit.on_market and unit.listing_start_month is None and unit.last_listing_month != city.month
                    and self._uses_vacant_loss_rule(unit)):
                released.append(unit)
        if released and self.appraisal:
            self.appraisal.refresh_occupied()
        for unit in released:
            self._withdraw_if_operating_loss(unit, snapshot, release_in=max(1,unit.available_from-city.month))

    def _withhold_quote(self,unit,forecast):
        month = self.city.month
        if unit.listing_start_month is None:
            unit.listing_start_month = month if unit.last_listing_month is None else unit.last_listing_month
        unit.asking_rent = 0.
        unit.last_listing_month = unit.opening_expected_wait = None
        unit.available_from = month+1
        self.city.posted_rents.get(month,{}).pop(unit.id,None)
        audit = forecast.comparable_audit() if forecast.pricing.uses_listing_reference else {}
        self.emit("listing_withheld",apartment_id=unit.id,quote_ceiling=forecast.quote_ceiling,
                  required_floor=forecast.floor, **audit)

    def _price_with_appraisal(self, available, pending_withdrawals=None):
        month,p = self.city.month,self.config.pricing
        initial_targets = initial_unit_rents(self.city.apartments, self.config.run) if month == 0 else {}
        for unit in available:
            withdraw = (self._review_vacancy_wait(unit, pending_withdrawals) if p.withdrawal_rule == "vacancy_wait_review"
                        else self._withdraw_if_operating_loss(unit,None))
            if withdraw:
                continue
            f = self.appraisal.forecast(unit)
            if f.quote_ceiling < f.floor:
                self._withhold_quote(unit,f)
                continue
            previous = unit.asking_rent
            fresh = unit.last_listing_month is None
            audit = {}
            if fresh and unit.id in initial_targets:
                floor = min(unit.operating_cost, f.quote_ceiling)
                target = min(f.quote_ceiling, max(floor, initial_targets[unit.id]))
                quote = self._posted_opening_rent(unit, target, floor, f.quote_ceiling, audit)
            elif fresh:
                age = max(0,month-max(1,unit.listing_start_month)) if unit.listing_start_month is not None else 0
                # A one-price menu supplies its target without a second cash-flow valuation.
                target = f.fresh_asking_rent if age == 0 else self.appraisal.opening(unit, age=age).rent
                quote = self._posted_opening_rent(unit, target, f.floor, f.quote_ceiling, audit)
                decision = self.appraisal.opening(unit, rent=quote if quote != target else None, age=age)
                if f.pre_renovation_ask is not None:
                    audit.update(pre_renovation_ask=f.pre_renovation_ask, renovation_quote_rule=p.renovation_quote_rule)
                unit.opening_expected_wait = (age+max(1.,decision.wait) if age and p.vacancy_markdown_rule == "expected_wait"
                                              else decision.wait)
                failure,signed_rent,conditional_wait,unpaid = f.lease_outcomes(decision,age,unpaid_window=12)
                audit["expected_unpaid_to_first_rent_capped_12"] = unpaid
                if p.quote_reference_rule == "listing_price_buckets":
                    audit["opening_quote_rule"] = "listing_price_buckets" if f.has_bucket_target else "profit_grid_fallback"
                optimized = not f.has_bucket_target
                if p.opening_decision_rule != "reference":
                    audit.update(opening_quote_rule=p.opening_decision_rule, outcome_candidates=f.opening_candidates,
                                 observed_listing_rounds=f.observed_rounds, signed_comparables=f.signed_comps)
                    optimized = p.opening_decision_rule in ("three_quote_outcomes", "condition_profit") and len(f.opening_candidates) > 1
                if p.opening_decision_rule == "condition_profit":
                    menu = f.grid(f.floor, f.quote_ceiling)
                    gross, expenses, *_ = f.cash(menu, p.opening_horizon_months, age=age, pricing_window=True)
                    audit.update(candidate_net_income_pv=(gross-expenses).tolist(),
                                 candidate_match_probability=f.vacancy_demand.probability(menu).tolist(),
                                 opening_quote_before_error=target)
                if f.pre_renovation_ask is not None:
                    menu = f.grid(f.floor, f.quote_ceiling)
                    audit.update(opening_quote_rule=p.renovation_quote_rule, outcome_candidates=menu.tolist())
                    optimized = len(menu) > 1
                audit.update(optimized_opening=optimized,opening_quote=quote,
                             probability_unlet_at_pricing_cutoff=failure,expected_signed_rent=signed_rent,
                             expected_wait_among_signings=conditional_wait,
                             opening_rent_receipts_pv=decision.receipts,opening_operating_expenses_pv=decision.expenses,
                             opening_net_income_pv=decision.net,first_month_lease_probability=decision.first,
                             later_lease_probability=decision.later,valuation_months=decision.valuation_months or p.opening_horizon_months)
                if p.uses_tenancy_calendar:
                    audit.update(cash_flow_rule=p.cash_flow_rule, forecast_renewal_probability=f.retention)
                if decision.planning_wait is not None:
                    audit["expected_vacant_months"]=decision.planning_wait
            else:
                if unit.opening_expected_wait is None:
                    unit.opening_expected_wait = self.appraisal.opening(unit,rent=previous).wait
                quote,_,_ = self.appraisal.continuing_quote(unit)
            if unit.listing_start_month is None:
                unit.listing_start_month = month if fresh else unit.last_listing_month
            if unit.opening_expected_wait is not None:
                audit.update(opening_expected_wait=unit.opening_expected_wait,
                             first_markdown_month=max(1,unit.listing_start_month)+self.appraisal.opening_hold(unit))
            if p.markdown_milestones:
                audit.update(vacancy_markdown_rule=p.vacancy_markdown_rule, markdown_steps=p.markdown_milestones)
            if f.vacancy_demand is not None:
                d = f.vacancy_demand
                audit.update(belief_reference_rent=d.anchor, belief_vacancy_gap=d.vacancy_gap,
                             belief_lease_probability=float(d.probability(quote)))
                if p.renewal_pricing_rule == "vacancy_parity":
                    audit["belief_reserved_share"] = d.reserved_share
                if p.vacancy_forecast_rule == "unit_history":
                    audit.update(vacancy_forecast_rule=p.vacancy_forecast_rule, peer_listing_rounds=f.observed_rounds,
                                 own_listing_rounds=f.own_rounds, own_unsuccessful_floor_rounds=f.own_floor_failures)
            if f.model.tenancy:
                audit["comparable_move_in_rent"]=f.evidence.new_lease_rent
            if p.occupied_rent_cap_multiple is not None or p.uses_listing_reference:
                audit.update(f.comparable_audit(), quote_ceiling=f.quote_ceiling)
            self.city.post_listing(unit,quote,legal_ceiling=f.ceiling, cost_floor=f.floor)
            self.emit("listing_priced",apartment_id=unit.id,asking_rent=quote,previous_asking_rent=previous,
                      vacancy_discount_rate=p.vacancy_discount_rate,market_estimate=f.evidence.quote_anchor,
                      legal_ceiling=f.ceiling,operating_cost=unit.operating_cost,regulated=f.regulated,
                      cost_floor_exception=f.ceiling<unit.operating_cost,rival_count=f.evidence.vacant_count,
                      signed_sample_size=f.evidence.signed_count,priced_rivals=f.evidence.priced_count,
                      rival_mean_age=f.evidence.mean_age,comparable_listed_rent=f.evidence.listed,
                      listing_age=month-unit.listing_start_month,**audit)

    def _price_vacancies(self, snapshot, *, pending_withdrawals=None):
        pricing = self.config.pricing
        retention = pricing.lookback_months
        if self.config.economy.suburbs_rent_index == "vacancy_listings":
            retention = max(retention, self.config.economy.suburbs_index_months)
        if pricing.quote_reference_rule == "listing_price_buckets":
            retention = max(retention, pricing.listing_history_months)
        if pricing.uses_listing_outcomes:
            retention = max(retention, pricing.listing_history_months, pricing.own_listing_memory_months)
        for month in tuple(self.city.posted_rents):
            if month < self.city.month - retention:
                del self.city.posted_rents[month]
        available = self.city.available()
        if self.appraisal:
            self._price_with_appraisal(available, pending_withdrawals)
            return
        pricing = self.config.pricing
        month = self.city.month
        inventory = None
        initial_targets = initial_unit_rents(self.city.apartments, self.config.run) if month == 0 else {}
        optimize = month > 0 and pricing.opening_rent_rule == "discounted_net_income"
        if month and (optimize or pricing.vacancy_wait_weights or pricing.vacancy_markdown_after_months > 1):
            for unit in available:
                # Opening-state price discovery can leave a posted quote with
                # no spell start. Its opening month counts toward the grace.
                if unit.listing_start_month is None and unit.last_listing_month is not None and (optimize or unit.asking_rent > 0):
                    unit.listing_start_month = unit.last_listing_month
        due_for_withdrawal = {u.id for u in available if pricing.withdrawal_rule == "vacancy_clock"
                              and not self.policy.regulated(u) and u.floor_since_month is not None
                              and month - u.floor_since_month >= pricing.vacancy_floor_months}
        if optimize or (month and pricing.vacancy_wait_weights):
            inventory = LocalInventory((u for u in available if u.id not in due_for_withdrawal), month)
        for apartment in available:
            audit = {}
            if self._withdraw_if_operating_loss(apartment, snapshot):
                continue
            ceiling = self.policy.maximum_legal_rent(apartment, self.city.month, new_lease=True)
            previous = apartment.asking_rent
            market = self._market_estimate(apartment, snapshot)
            support=withdrawal_market_support(self.city,apartment,self.policy,self.config.pricing,market)
            if apartment.id in due_for_withdrawal:
                self.transactions.withdraw_apartment(apartment.id, self._vacancy_floor(apartment),
                                                     "vacant at listing floor", pricing_market_estimate=market)
                continue
            if apartment.last_listing_month is None and apartment.id in initial_targets:
                proposal = initial_targets[apartment.id]
            else:
                proposal = self._vacancy_proposal(apartment, market, inventory, ceiling, optimize, audit)
            proposal = self.policy.rent_after_turnover(apartment, proposal, self.city.month)
            regulated = self.policy.regulated(apartment)
            floor = min(apartment.operating_cost, ceiling) if regulated else apartment.operating_cost
            if self.city.month == 0:
                quote = min(ceiling, max(proposal, floor))
            else:
                quote = self._cost_covering_quote(apartment, proposal, ceiling, market_estimate=support)
            floor_clock = pricing.withdrawal_rule == "vacancy_clock" and not regulated
            if floor_clock:
                floor = self._vacancy_floor(apartment)
                quote = max(floor, quote)
            if apartment.listing_start_month is None:
                apartment.listing_start_month = self.city.month
            if quote is None:
                self.transactions.withdraw_apartment(apartment.id, proposal,
                                                     "vacant unregulated quote below maintenance cost",
                                                     market_estimate=support if self.config.pricing.withdrawal_rule=="market_support" else None,
                                                     pricing_market_estimate=market)
                continue
            if apartment.last_listing_month is None:
                posted = self._posted_opening_rent(apartment, quote, floor, ceiling, audit)
                if optimize and posted != quote:
                    decision = self._opening_quote(apartment, market, inventory, ceiling, fixed_rent=posted)
                    self._record_discounted_opening(apartment, decision, audit)
                quote = posted
            if floor_clock:
                if month and quote <= floor + 1e-8:
                    if apartment.floor_since_month is None:
                        apartment.floor_since_month = month
                else:
                    apartment.floor_since_month = None
            self.city.post_listing(apartment, quote, legal_ceiling=ceiling)
            if inventory is not None:
                signals = inventory.signals(apartment, market)
                audit.update(rival_count=signals[2], rival_mean_age=signals[1], rival_mean_prior_ask=signals[3],
                             listing_age=signals[0])
                if optimize:
                    grace = opening_hold_months(apartment.opening_expected_wait)
                    audit.update(opening_expected_wait=apartment.opening_expected_wait,
                                 first_markdown_month=apartment.listing_start_month + grace)
                else:
                    audit["expected_wait_at_quote"] = predicted_wait(
                        pricing.vacancy_wait_weights, quote, market, signals, apartment.quality)
            self.emit("listing_priced", apartment_id=apartment.id, asking_rent=apartment.asking_rent,
                      previous_asking_rent=previous,
                      vacancy_discount_rate=self.config.pricing.vacancy_discount_rate,
                      market_estimate=market, legal_ceiling=ceiling,
                      operating_cost=apartment.operating_cost, regulated=self.policy.regulated(apartment),
                      cost_floor_exception=ceiling < apartment.operating_cost, **audit)

    def _renewal_quote(self, apartment, snapshot, *, at_expiry=False, audit=None):
        lease = self.city.leases.get(apartment.id)
        if at_expiry and lease is not None and lease.renewal_notice_month is not None:
            return float("inf") if lease.offered_renewal_rent is None else lease.offered_renewal_rent
        month = self.city.month if at_expiry else self.city.month + 1
        ceiling = self.policy.maximum_legal_rent(apartment, month, new_lease=False)
        if self.appraisal:
            decision = self.appraisal.renewal(apartment,effective_month=month)
            if audit is not None:
                f = self.appraisal.forecast(apartment,rent_month=month)
                ev = f.evidence
                audit.update(current_rent=lease.rent,legal_ceiling=ceiling,operating_cost=apartment.operating_cost,
                             market_estimate=ev.quote_anchor,signed_sample_size=ev.signed_count,rival_count=ev.vacant_count,
                             valuation_months=decision.valuation_months or self.config.pricing.opening_horizon_months)
                if decision.parity_rent is not None:
                    if f.pricing.uses_tenancy_calendar:
                        audit.update(cash_flow_rule=f.pricing.cash_flow_rule, forecast_renewal_probability=f.retention)
                    audit.update(renewal_pricing_rule="vacancy_parity",parity_rent=decision.parity_rent,
                                 risk_discount=f.pricing.risk_discount,replacement_quote=decision.replacement_quote,
                                 replacement_profit_pv=decision.replacement_profit,
                                 renewal_if_accepted_receipts_pv=decision.receipts,
                                 renewal_if_accepted_expenses_pv=decision.expenses,
                                 renewal_if_accepted_profit_pv=decision.net)
                    if f.vacancy_demand is not None:
                        audit["belief_reserved_share"] = f.vacancy_demand.reserved_share
                else:
                    audit.update(renewal_probability=decision.first,expected_receipts_pv=decision.receipts,
                                 expected_expenses_pv=decision.expenses,expected_profit_pv=decision.net)
                if decision.planning_wait is not None:
                    audit["expected_vacant_months"]=decision.planning_wait
                if decision.planning_wait is not None or decision.parity_rent is not None:
                    limit = f.renewal_ceiling(lease.rent,ceiling)
                    if f.pricing.uses_listing_reference:
                        discounted_ask = (1-f.pricing.risk_discount)*(decision.replacement_quote or 0.)
                        limit = min(limit, max(lease.rent, discounted_ask))
                        audit["replacement_quote_ceiling"] = f.quote_ceiling
                    audit.update(f.comparable_audit(), quote_ceiling=limit)
            return decision.rent
        cost = apartment.operating_cost if at_expiry else cost_with_inflated_base(
            apartment.operating_cost, apartment.maintenance_rent_surcharge,
            1 + self.config.economy.monthly_inflation_rate)
        market = self._market_estimate(apartment, snapshot)
        if audit is not None and isinstance(self.rules.pricing, NeighborhoodPricing) and self.config.pricing.comparable_evidence == "posted_listings":
            audit.update(current_rent=lease.rent, market_estimate=market, legal_ceiling=ceiling, operating_cost=cost)
        proposed = self.rules.pricing(
            market, cost, ceiling,
            context=DecisionContext(self.city, lease.tenant_id if lease else None, apartment.id))
        support=withdrawal_market_support(self.city,apartment,self.policy,self.config.pricing,market)
        quote = self._cost_covering_quote(apartment, proposed, ceiling, cost, market_estimate=support)
        return float("inf") if quote is None else quote

    def _renewal_notices(self, snapshot, moved, *, provisional=False, prepared=None):
        city = self.city
        notices = {}
        committed = city.committed_tenants()
        for uid, lease in city.leases.items():
            if (lease.next_review_month != city.month + 1 or lease.renewal_notice_month is not None
                    or lease.tenant_id in moved or lease.tenant_id in committed):
                continue
            if uid in city.renovation_notices:
                notices[lease.tenant_id] = float("inf")
                continue
            if prepared is not None and uid in prepared:
                rent, audit = prepared[uid]
            else:
                audit = {}
                rent = self._renewal_quote(city.apartments[uid], snapshot, audit=audit)
                if prepared is not None:
                    prepared[uid] = rent, audit
            notices[lease.tenant_id] = rent
            if provisional:
                continue
            lease.renewal_notice_month = city.month
            lease.offered_renewal_rent = rent if math.isfinite(rent) else None
            self.emit("renewal_offered", tenant_id=lease.tenant_id, apartment_id=uid, rent=rent,
                      effective_month=lease.next_review_month, **audit)
        return notices

    def _expiry_offers(self, snapshot, moved):
        city = self.city
        quotes = {}
        for unit_id, lease in city.leases.items():
            if lease.next_review_month <= city.month and lease.tenant_id not in moved:
                if lease.renewal_notice_month is not None:
                    rent = lease.offered_renewal_rent
                    quotes[lease.tenant_id] = float("inf") if rent is None else rent
                    continue
                audit = {}
                rent = self._renewal_quote(city.apartments[unit_id], snapshot, at_expiry=True, audit=audit)
                quotes[lease.tenant_id] = rent
                self.emit("renewal_offered", tenant_id=lease.tenant_id, apartment_id=unit_id, rent=rent, **audit)
        return quotes

    def _buyouts(self, snapshot, moved, renewal_quotes=None, *, uses=None):
        """Issue full-Bid offers without searching or reserving any destinations."""
        city, e = self.city, self.config.economy
        if not e.buyouts_enabled:
            return {}
        unavailable = moved | city.committed_tenants()
        eligible = sorted(a.id for a in city.apartments.values() if a.id in city.leases
                          and self.policy.buyout_allowed(a)
                          and (a.next_review_month == city.month + 1 if renewal_quotes is None
                               else city.leases[a.id].tenant_id in renewal_quotes)
                          and city.leases[a.id].tenant_id not in unavailable)
        offers = {}
        for aid in eligible:
            apartment = city.apartments[aid]
            lease = city.leases[aid]
            tenant = city.tenants[lease.tenant_id]
            if renewal_quotes is None and self.budget_consumption(tenant, lease.rent) <= 0:
                continue  # Immediate inability to pay takes priority over next-month offers.
            renewal = self._renewal_quote(apartment, snapshot) if renewal_quotes is None else renewal_quotes[tenant.id]
            cash = city.landlords[apartment.owner_id].cash
            if uses is not None and (cash <= e.turnover_cost or not math.isfinite(renewal)):
                continue
            market = self._market_estimate(apartment, snapshot)
            audit = {}
            replacement_value, stay_value = market, renewal
            context = DecisionContext(city, tenant.id, apartment.id)
            if uses is not None:
                options, replacement_value, stay_value = buyout_uses(self.appraisal, apartment, renewal)
                uses[tenant.id] = options
                def maximum_payment(option):
                    release = replacement_value if option.project is None else stay_value + option.gain
                    economic_bid = self.rules.landlord_valuation(release, stay_value, e.buyout_landlord_months,
                        e.monthly_discount_rate, e.turnover_cost, context=context)
                    return max(0., min(economic_bid, cash - option.invoice - e.turnover_cost))
                bid = max(map(maximum_payment, options), default=0.)
                audit.update(replacement_pv=replacement_value, no_deal_pv=stay_value,
                             maximum_project_gain=max((option.gain for option in options), default=None))
            elif self.rules.landlord_valuation is funded_profit_bid:
                replacement,stay = self.appraisal.buyout_alternatives(apartment,renewal)
                replacement_value,stay_value = replacement.net,stay.net
                audit.update(replacement_operating_pv=replacement_value,no_deal_operating_pv=stay_value)
            if uses is None:
                bid = self.rules.landlord_valuation(
                    replacement_value, stay_value, e.buyout_landlord_months,
                    e.monthly_discount_rate, e.turnover_cost,
                    context=context)
            if bid <= 0:
                self.emit("buyout_declined", tenant_id=tenant.id, source_id=aid,
                          bid=bid, reason="no landlord gain", **audit)
                continue
            offers[tenant.id] = (bid, renewal)
            self.emit("buyout_offered", tenant_id=tenant.id, source_id=aid,
                      bid=bid, offered_payment=bid, execute_month=city.month + (renewal_quotes is None),
                      market_rent_estimate=market, renewal_rent=renewal,
                      valuation_months=e.buyout_landlord_months, payout_months=e.buyout_payout_months, **audit)
        return offers

    def _ordinary_choices(self, moved, offers=None, snapshot=None, renewal_quotes=None, *, notices=None,
                          search_round=None, provisional=False):
        """One randomized queue for buyout recipients, reviews, entrants and distress."""
        city, e = self.city, self.config.economy
        offers = offers or {}
        notices = notices or {}
        snapshot = market_snapshot(city, self.config.pricing) if snapshot is None else snapshot
        committed = city.committed_tenants()
        eligible = []
        for tenant in city.tenants.values():
            if city.month == 0 and tenant.status != "prospect" and tenant.id not in notices:
                continue  # Initial matches do not search a second time during clearing.
            if tenant.id in committed or tenant.id in moved:
                continue
            entrant = tenant.status == "prospect" and tenant.arrival_month == city.month
            resident = tenant.status == "resident"
            cannot_pay = resident and self.budget_consumption(
                tenant, self.current_rent(tenant)) <= 0
            review = resident and (city.apartments[tenant.apartment_id].next_review_month == city.month + 1
                                   if renewal_quotes is None else tenant.id in renewal_quotes)
            if entrant or cannot_pay or review or tenant.id in notices or tenant.id in offers or tenant.id in city.displaced_sources:
                eligible.append(tenant.id)
        if search_round is None or provisional:
            order = [str(tid) for tid in self.order_rng.permutation(sorted(eligible))]
            if provisional:
                search_round.order = order
                search_round.stock = tuple(sorted(a.id for a in city.available()))
        else:
            eligible = set(eligible)
            order = [tid for tid in search_round.order if tid in eligible]
            # A same-month nonrenewal for works can add a displaced searcher.
            extra = sorted(eligible.difference(order))
            if extra:
                order.extend(map(str, self.order_rng.permutation(extra)))
        stages = {}
        if e.renewal_timing == "notice_and_expiry":
            stages = dict(notice_tenant_ids=[tid for tid in order if tid in notices],
                          expiry_tenant_ids=[tid for tid in order if tid in (renewal_quotes or {}) or tid in city.displaced_sources])
        if search_round is None or provisional:
            self.emit("search_pool", tenant_ids=order, buyout_tenant_ids=sorted(offers), **stages)
        # During this queue an accepted destination disappears immediately.
        # Vacated sources become available next month. Start the next queue
        # from all stock again, after pending moves and listings have changed.
        available = None
        for tid in order:
            tenant = city.tenants[tid]
            displaced = tid in city.displaced_sources
            displacement_kind = ("renovation" if displaced and city.apartments[
                city.displaced_sources[tid]].state == "renovating" else "withdrawal")
            entrant = tenant.status == "prospect" and not displaced
            cannot_pay = tenant.status == "resident" and self.budget_consumption(
                tenant, self.current_rent(tenant)) <= 0
            expiring = renewal_quotes is not None and tid in renewal_quotes
            immediate = entrant or cannot_pay or displaced or expiring
            start = city.month if immediate else city.month + 1
            prepared_forecasts = {}
            buyout_forecast = None
            bid = offers[tid][0] if tid in offers else 0
            if bid > 0 and self.rules.landlord_valuation in (funded_annuity_bid,funded_profit_bid):
                source = city.apartments[tenant.apartment_id]
                bid = max(0.0, min(bid, city.landlords[source.owner_id].cash - e.turnover_cost))
            if bid > 0 and e.buyout_tenant_forecast == "payout" and type(self.rules.valuation) is FrozenForecast:
                buyout_forecast = replace(self.rules.valuation, economy=replace(e, horizon=e.buyout_payout_months))

            def choice_value(apartment_id, rent, transfer=0.0):
                return self.value(tenant, apartment_id, rent, transfer=transfer,
                                  start_month=start, _prepared=prepared_forecasts, _valuation=buyout_forecast)

            if entrant and not provisional:
                tenant.initial_value = self.current_value(tenant)
            if tid in offers:
                renewal = offers[tid][1]
            elif expiring:
                renewal = renewal_quotes[tid]
            elif immediate:
                renewal = self.current_rent(tenant)
            elif tid in notices:
                renewal = notices[tid]
            else:
                renewal = self._renewal_quote(city.apartments[tenant.apartment_id], snapshot)
            stay = (float("-inf") if displaced or not math.isfinite(renewal) or (city.month == 0 and entrant)
                    else choice_value(tenant.apartment_id, renewal))
            nonrenewal = (expiring or not immediate) and not math.isfinite(renewal)
            context = DecisionContext(city, tenant.id, tenant.apartment_id)
            available = city.available(available if self.rules.search is uniform_search else None)
            if provisional and search_round.claims:
                available = [a for a in available if a.id not in search_round.claims]
            at_initial_floor = city.month == 0 and all(
                a.asking_rent <= min(a.operating_cost, self.policy.maximum_legal_rent(a, 0, new_lease=True)) + 1e-10
                for a in available)
            if search_round is not None and self.rules.search is uniform_search:
                visible = search_round.sample(tid, available, self._search_limit(tenant, available), self.search_rng)
            elif search_round is not None and tid in search_round.custom_samples:
                visible = [a for a in available if a.id in search_round.custom_samples[tid]]
            else:
                visible = self._visible_units(tenant, available, self.search_rng,
                                              opening_match=city.month == 0 and entrant,
                                              complete_legacy_search=at_initial_floor)
                if provisional:
                    search_round.custom_samples[tid] = {a.id for a in visible}
            notice_search = e.notice_search_rule == "rent_margin_recall" and tid in notices and not immediate
            recalled = []
            if notice_search and not provisional:
                tenant.notice_listings = {unit.id: unit.listing_start_month for unit in visible}
            elif tenant.notice_listings is not None and (expiring or displaced):
                recalled = recalled_listings(available, visible, tenant.notice_listings, city.month)
                visible = [*visible, *recalled]
                if not provisional:
                    tenant.notice_listings = None
            options = []
            for a in visible:
                rent = a.asking_rent
                if not immediate:
                    # A next-month offer must cover the already-known cost increase.
                    cost = cost_with_inflated_base(a.operating_cost, a.maintenance_rent_surcharge,
                                                  1 + e.monthly_inflation_rate)
                    ceiling = self.policy.maximum_legal_rent(a, city.month, new_lease=True)
                    floor = min(cost, ceiling) if self.policy.regulated(a) else cost
                    rent = max(rent, floor)
                options.append((a.id, rent))
            if not entrant:
                options.append((None, self.outside_rent))

            def scored_choices(transfer):
                valuation = self._housing_valuation(tenant, start) if buyout_forecast is None else buyout_forecast
                if len(visible) >= 64 and type(valuation) is FrozenForecast and valuation.can_prepare(tenant):
                    prepared = prepared_forecasts.get(False)
                    if prepared is None:
                        prepared = prepared_forecasts[False] = valuation.prepare(tenant, city, start)
                    city_values = prepared.vacant_unit_values(options[:len(visible)], transfer)
                    values = [*city_values, *(choice_value(aid, rent, transfer) for aid, rent in options[len(visible):])]
                else:
                    values = [choice_value(aid, rent, transfer) for aid, rent in options]
                choices = [(float(value),
                            aid if aid is not None else "\uffff", aid, rent)
                           for value, (aid, rent) in zip(values, options)]
                return [choice for choice in choices if math.isfinite(choice[0])]

            def choice_order(choice):
                return -choice[0], choice[1]

            def best_choice(transfer):
                return min(scored_choices(transfer), key=choice_order, default=None)

            def payment_points(aid, rent):
                prepared = prepared_forecasts.get(aid is None)
                if prepared is None:
                    return ()
                return prepared.payment_breakpoints(rent, *self.bundle(aid), aid, bid)

            would_renew_without_buyout = None
            if bid > 0 and e.buyout_no_deal == "ordinary_choice":
                negotiation_forecast = buyout_forecast
                buyout_forecast = None
                prepared_forecasts.clear()
                ordinary_stay = choice_value(tenant.apartment_id, renewal)
                alternative = best_choice(0)
                leaves = alternative is not None and alternative[0] > ordinary_stay + e.utility_tolerance
                would_renew_without_buyout = math.isfinite(ordinary_stay) and not leaves
                self.emit("buyout_no_deal_choice", tenant_id=tid, would_move=leaves,
                          destination_id=alternative[2] if leaves else tenant.apartment_id)
                if leaves:
                    bid = 0.
                    stay = ordinary_stay
                else:
                    buyout_forecast = negotiation_forecast
                    prepared_forecasts.clear()
                    other = best_choice(0)
                    stay = max(stay, other[0]) if other else stay
            points = ()
            evaluated_at = bid
            if notice_search:
                ranked = nsmallest(2, scored_choices(0), key=choice_order)
                best = ranked[0] if ranked else None
            elif bid > 0:
                # Retain the full-offer ranking whenever it produces a viable
                # destination. A rejected maximum can conceal a smaller deal.
                choices = scored_choices(bid)
                best = min(choices, key=choice_order, default=None)
                if best and best[0] > stay + e.utility_tolerance:
                    points = payment_points(best[2], best[3])
                else:
                    for _, key, aid, rent in choices:
                        cuts = payment_points(aid, rent)
                        for amount in cuts:
                            candidate = (choice_value(aid, rent, amount), key, aid, rent)
                            if candidate[0] > stay + e.utility_tolerance and choice_order(candidate) < choice_order(best):
                                best, evaluated_at, points = candidate, amount, cuts
            else:
                best = best_choice(0)
            if not provisional or tid in offers:
                self.emit("tenant_choice", tenant_id=tenant.id, stay_value=stay,
                          visible_apartments=[a.id for a in visible], offered_payment=bid,
                          decision_start_month=start, **({"conditional": True} if provisional else {}),
                          best_destination_id=best[2] if best else None,
                          best_value=best[0] if best else None,
                          **({"best_value_at_payment": evaluated_at} if evaluated_at != bid else {}),
                          **({"added_from_recall": [a.id for a in recalled]} if recalled else {}))
            if notice_search:
                # Compare the favorite under a hypothetical higher rent with
                # every alternative at its actual price, including the renewal.
                runner_up = max(stay, ranked[1][0] if len(ranked) > 1 else -math.inf)
                can_book, margin_value = (reserve_at_notice(best[2], best[3], best[0], runner_up,
                                          e.notice_rent_margin, e.utility_tolerance, choice_value)
                                          if best else (False, None))
                if not provisional:
                    self.emit("notice_search_decided", tenant_id=tid, reserve=can_book,
                              favorite_id=best[2] if best else None, runner_up_value=runner_up,
                              rent_margin=e.notice_rent_margin, value_at_margin=margin_value)
                if not can_book:
                    continue
            if bid > 0 and best and best[0] > stay + e.utility_tolerance:
                _, _, destination, rent = best
                value_of_payment = lambda payment: choice_value(destination, rent, payment)
                ask, payment, interval = negotiate(value_of_payment, stay, bid, points,
                                                   self.rules.bargaining, e, context)
                self.emit("buyout_evaluated", tenant_id=tenant.id, source_id=tenant.apartment_id,
                          destination_id=destination, bid=bid, ask=ask, stay_value=stay,
                          offered_move_value=best[0] if evaluated_at == bid else value_of_payment(bid),
                          payment=payment, **({"interior_offer": evaluated_at} if evaluated_at != bid else {}),
                          **({"bargaining_interval": interval} if interval else {}))
                if payment is not None and value_of_payment(payment) > stay + e.utility_tolerance:
                    deal = PendingBuyout(tenant.id, tenant.apartment_id, destination, rent,
                                         payment, ask, bid, start,
                                         e.turnover_cost, payment + e.turnover_cost, would_renew_without_buyout)
                    try:
                        if provisional:
                            self.transactions.check_expiry_buyout(deal)
                            search_round.deals[tid] = deal
                            if destination is not None:
                                search_round.claims.add(destination)
                        elif expiring:
                            self.transactions.complete_expiry_buyout(deal)
                        else:
                            self.transactions.schedule_buyout(deal)
                        continue
                    except TransactionError as exc:
                        self.emit("buyout_declined", tenant_id=tenant.id, bid=bid, ask=ask, payment=payment, reason=str(exc))
                else:
                    self.emit("buyout_declined", tenant_id=tenant.id, bid=bid,
                              reason="negotiated payment does not improve utility")
                # A liquidity failure must not prevent an uncompensated voluntary move.
            elif bid > 0:
                self.emit("buyout_declined", tenant_id=tenant.id, bid=bid,
                          reason="no utility-improving destination within bid")
            if bid > 0:
                if buyout_forecast is not None:
                    buyout_forecast = None
                    prepared_forecasts.clear()
                    stay = choice_value(tenant.apartment_id, renewal)
                best = best_choice(0)
            if provisional:
                if best and best[2] is not None and best[0] > stay + e.utility_tolerance:
                    search_round.claims.add(best[2])
                continue
            if best and best[0] > stay + e.utility_tolerance:
                _, _, destination, rent = best
                if tid in notices and not immediate and destination is None:
                    # The suburban option is available again at expiry. Keep the second search.
                    continue
                if immediate:
                    reason = (f"{displacement_kind}_exit" if destination is None else f"{displacement_kind}_move") if displaced else (
                        "entry" if entrant else
                        ("nonrenewal_exit" if destination is None else "nonrenewal_move") if nonrenewal else
                        ("forced_exit" if destination is None else "forced_move") if cannot_pay else "voluntary")
                    if city.month == 0 and entrant:
                        self.transactions.start_initial_lease(
                            tenant.id, destination, rent, self._initial_term(tenant))
                    else:
                        self.transactions.move(tenant.id, destination, rent, reason)
                else:
                    reason = ("nonrenewal_exit" if destination is None else "nonrenewal_move") if nonrenewal else "voluntary"
                    self.transactions.schedule_move(PendingMove(
                        tenant.id, tenant.apartment_id, destination, rent, city.month + 1, reason))
            elif entrant:
                if city.month == 0:
                    self.emit("initial_match_pending", tenant_id=tenant.id)
                else:
                    financially_excluded = (not self.transactions.affordable(tenant, self.outside_rent, start)
                                            and not any(self.transactions.affordable(tenant, a.asking_rent, start)
                                                        for a in visible))
                    tenant.status = "priced_out" if financially_excluded else "entry_rejected"
                    if financially_excluded:
                        tenant.priced_out_cause = "no_affordable_visible_city_or_suburbs"
                    tenant.departure_month = city.month
                    self.emit("entry_declined", tenant_id=tenant.id, status=tenant.status,
                              cause=tenant.priced_out_cause or "chose_suburbs",
                              immigration_source_id=tenant.immigration_source_id)
            elif expiring and self.budget_consumption(tenant, renewal) > 0 and (
                    e.housing_forecast_rule != "lease_term" or math.isfinite(choice_value(tenant.apartment_id, renewal))):
                self.transactions.renew(tenant.apartment_id, renewal)
            elif cannot_pay or displaced or expiring:
                reason = f"{displacement_kind}_exit" if displaced else "forced_exit"
                if self.budget_consumption(tenant, self.outside_rent) > 0 and (
                        e.housing_forecast_rule != "lease_term" or math.isfinite(choice_value(None, self.outside_rent))):
                    self.transactions.move(tenant.id, None, self.outside_rent, reason)
                else:
                    visible_ids = {unit.id for unit in visible}
                    missed = any(unit.id not in visible_ids and self.budget_consumption(tenant, unit.asking_rent) > 0
                                 for unit in available)
                    if any(self.budget_consumption(tenant, unit.asking_rent) > 0 for unit in visible):
                        tenant.priced_out_cause = "affordable_visible_forecast_infeasible"
                    elif missed:
                        tenant.priced_out_cause = "affordable_listing_unseen"
                    else:
                        tenant.priced_out_cause = "no_affordable_listing"
                    self.emit("price_out_diagnosed", tenant_id=tid, cause=tenant.priced_out_cause)
                    self.transactions.price_out(tenant.id, reason)

    def _monthly_suburbs_utility(self, tenant, *, unit_spending=False):
        """One month's suburban option for a household arriving with zero tenure."""
        city, economy = self.city, self.config.economy
        income = tenant.income_at(city.month)
        spending = self.budget_consumption(tenant, self.outside_rent)
        if unit_spending:
            spending = 1.
        if spending <= 0:
            return float("-inf"), spending
        quality, attributes = self.bundle(None)
        utility = evaluate_utility(self.rules.utility, tenant, spending, quality, attributes, income)
        utility += tenant.suburbs_affinity + coethnic_bonus(city, tenant, None, economy)
        utility -= commute_penalty(city, tenant, None, income, economy)
        return utility, spending

    def _settle(self):
        city, e = self.city, self.config.economy
        flows = {}
        for tenant in city.tenants.values():
            if tenant.status == "prospect" or tenant.departed:
                continue
            if tenant.apartment_id is None and e.outside_option_mode == "initial_average":
                utility, _ = self._monthly_suburbs_utility(tenant)
                flows[tenant.id] = dict(consumption=None, utility=utility)
                continue
            rent = self.current_rent(tenant)
            consumption = self.rules.consumption(tenant.income_at(city.month), rent)
            quality, attributes = self.bundle(tenant.apartment_id)
            penalty = commute_penalty(city, tenant, tenant.apartment_id, tenant.income_at(city.month), e)
            lease=city.leases.get(tenant.apartment_id)
            tenure=city.month-lease.start_month if lease is not None else 0
            attachment=attachment_bonus(tenant,tenure,city.month,e)
            neighborhood_tenure = city.month-tenant.neighborhood_start_month if tenant.neighborhood_start_month is not None else 0
            neighborhood_attachment = neighborhood_attachment_bonus(tenant, neighborhood_tenure, city.month, e)
            social = coethnic_bonus(city,tenant,tenant.apartment_id,e)
            utility = evaluate_utility(self.rules.utility, tenant, consumption, quality, attributes, tenant.income_at(city.month))-penalty+attachment+neighborhood_attachment+social
            if consumption <= 0 or not math.isfinite(utility):
                raise RuntimeError(f"Infeasible realized consumption for {tenant.id}")
            flows[tenant.id] = dict(consumption=consumption, utility=utility, utility_consumption=consumption, commute_utility_penalty=penalty, attachment_utility_bonus=attachment,
                                    neighborhood_attachment_utility_bonus=neighborhood_attachment, coethnic_utility_bonus=social)
            if tenant.apartment_id:
                if self.store and e.surplus_utility_reference == "suburbs":
                    suburbs_utility, suburbs_spending = self._monthly_suburbs_utility(tenant)
                    flows[tenant.id].update(suburbs_utility=suburbs_utility, suburbs_spending=suburbs_spending)
                a = city.apartments[tenant.apartment_id]
                city.landlords[a.owner_id].cash += rent
                a.last_charged_rent = rent
                self.emit("rent_paid", tenant_id=tenant.id, apartment_id=a.id, landlord_id=a.owner_id, amount=rent)
        for apartment in city.apartments.values():
            charge = apartment.rental_operating_bill(e.tax_rate)
            if charge or apartment.upkeep_due:
                kind = "upkeep" if apartment.upkeep_due else "rent_tax"
            elif apartment.state == "withdrawn" and e.withdrawn_monthly_cost:
                charge, kind = e.withdrawn_monthly_cost, "withdrawn"
            else:
                continue
            city.landlords[apartment.owner_id].cash -= charge
            self.emit("operating_cost_paid", apartment_id=apartment.id,
                      landlord_id=apartment.owner_id, amount=charge, **({"cost_type": kind} if kind != "upkeep" else {}))
        return flows

    def _reentry_evidence(self, unit, snapshot):
        estimate = self._market_estimate(unit, snapshot)
        if self.config.pricing.withdrawal_rule == "market_support":
            return estimate, withdrawal_market_support(self.city, unit, self.policy, self.config.pricing, estimate)
        return estimate, estimate

    def _alternative_use_value(self, unit):
        return monthly_outside_use(unit, self.config.economy, self.city.month)

    def _vacancy_floor(self, unit):
        floor = self.config.pricing.vacancy_floor_multiple * unit.operating_cost
        if unit.reserve_value is not None and not self.appraisal:
            floor = max(floor, unit.operating_cost + self._alternative_use_value(unit))
        return floor

    def _supports_operation(self, unit, snapshot):
        operating = self._vacant_operation(unit, snapshot)
        hurdle = self.appraisal.required_profit(unit, operating) if self.appraisal else 0.
        return operating.net >= hurdle

    def _activate_reserve(self, snapshot):
        if self.config.economy.conversion_only_reserves:
            return  # The funded full renovation admits the unit through start_renovation.
        city = self.city
        for unit in list(city.reserve_apartments.values()):
            if unit.requires_full_renovation:
                continue  # Funded construction starts are handled by _start_renovations.
            value = self._alternative_use_value(unit)
            audit = {}
            if self.appraisal:
                decision = self.appraisal.entry(unit)
                if not decision.observed or not decision.feasible or (decision.gain < 0. if unit.reservation_profit_share is not None else decision.gain <= 0.):
                    continue
                attainable = decision.rental.rent
                audit.update(rental_operating_pv=decision.rental.net, rental_outside_use_pv=decision.rental_outside_pv, alternative_pv=decision.alternative_pv,
                             incremental_profit_pv=decision.gain,valuation_months=decision.rental.valuation_months or (
                                 self.config.pricing.opening_horizon_months if unit.reservation_profit_share is not None
                                 else self.config.pricing.reserve_horizon_months))
            else:
                pricing = self.rules.pricing
                if isinstance(pricing, NeighborhoodPricing) and not pricing.observations(city, unit):
                    continue  # There is no past contract or observed market quote for this potential rental.
                estimate = self._market_estimate(unit, snapshot)
                ceiling = self.policy.maximum_legal_rent(unit, city.month, new_lease=True)
                attainable = min(estimate, ceiling)
                if attainable - unit.operating_cost <= value:
                    continue
            if unit.reservation_profit_share is None and self._uses_vacant_loss_rule(unit) and not self._supports_operation(unit, snapshot):
                continue  # Admission would immediately produce an operating-loss withdrawal.
            if unit.reservation_profit_share is None:
                audit["alternative_use_value"] = value
            else:
                audit.update(reservation_profit=value, required_profit_pv=decision.alternative_pv)
            admit_reserve(city, unit, self.policy.review_interval)
            self.emit("reserve_activated", apartment_id=unit.id, landlord_id=unit.owner_id,
                      neighborhood_id=unit.neighborhood_id, attainable_rent=attainable,
                      operating_cost=unit.operating_cost, **audit)

    def _reentry_threshold(self, unit):
        if self.config.pricing.withdrawal_rule != "vacancy_clock":
            return unit.operating_cost
        return max(self._vacancy_floor(unit),
                   unit.withdrawn_market_estimate or 0.)

    def _reactivate_withdrawn(self, snapshot):
        for apartment in self.city.apartments.values():
            if not apartment.withdrawn or apartment.requires_full_renovation or self.transactions.in_withdrawal_cooldown(apartment):
                continue
            if apartment.withdrawn_month == self.city.month and (self.appraisal or self._uses_vacant_loss_rule(apartment)):
                continue
            if self.appraisal:
                decision = self.appraisal.entry(apartment)
                if not decision.observed or not decision.feasible:
                    continue
                reference = apartment.withdrawn_profit_pv
                if apartment.reservation_profit_share is not None:
                    reenter = decision.gain >= 0.
                else:
                    reenter = decision.gain > max(0., reference or 0.)
                    apartment.withdrawn_profit_pv = decision.gain if reference is None else min(reference,decision.gain)
                market = transaction_market = self.appraisal.forecast(apartment).evidence.quote_anchor
                audit = dict(rental_operating_pv=decision.rental.net, rental_outside_use_pv=decision.rental_outside_pv, alternative_pv=decision.alternative_pv,
                             incremental_profit_pv=decision.gain, prior_reference_pv=reference)
                if apartment.reservation_profit_share is not None:
                    audit.update(reservation_profit=apartment.reservation_profit, required_profit_pv=decision.alternative_pv)
            else:
                transaction_market, market = self._reentry_evidence(apartment, snapshot)
                threshold = self._reentry_threshold(apartment)
                if self.config.pricing.withdrawal_rule == "vacancy_clock" and apartment.withdrawn_market_estimate is not None:
                    apartment.withdrawn_market_estimate = min(market, apartment.withdrawn_market_estimate)
                reenter = market > threshold
                audit = {}
            if reenter and apartment.reservation_profit_share is None and self._uses_vacant_loss_rule(apartment):
                reenter = self._supports_operation(apartment, snapshot)
            if reenter:
                apartment.withdrawn_profit_pv = apartment.withdrawn_month = None
                apartment.earliest_reentry_month = None
                apartment.withdrawn_market_estimate = None
                apartment.withdrawn = False
                apartment.available_from = self.city.month
                apartment.asking_rent = 0.0
                apartment.last_listing_month = None
                if not (self.policy.regulated(apartment) and self._uses_vacant_loss_rule(apartment)):
                    apartment.next_review_month = self.city.month + self.policy.review_interval
                self.emit("apartment_reentered", apartment_id=apartment.id,
                          market_estimate=market, pricing_market_estimate=transaction_market,
                          operating_cost=apartment.operating_cost, **audit)

    def _tenant_record(self, tenant, flow=None):
        city = self.city
        flow = flow or {}
        prospect = tenant.status == "prospect"
        departed = tenant.departed
        excluded_at_entry = tenant.priced_out_cause == "no_affordable_visible_city_or_suburbs"
        month = tenant.departure_month if departed and tenant.departure_month is not None else city.month
        value = (None if prospect or tenant.status in ("priced_out", "demographic_exit") else
                 self.value(tenant, tenant.apartment_id, self.current_rent(tenant), start_month=month))
        initial = tenant.initial_value
        change = value-initial if value is not None and initial is not None and math.isfinite(value) and math.isfinite(initial) else None
        return dict(month=month, tenant_id=tenant.id, status=tenant.status,
                    arrival_month=tenant.arrival_month,
                    entry_month=tenant.arrival_month if not excluded_at_entry and tenant.status in ("resident", "migrated_out", "priced_out", "demographic_exit") else None,
                    exit_month=tenant.departure_month if not excluded_at_entry and tenant.status in ("migrated_out", "priced_out", "demographic_exit") else None,
                    regulated=self.policy.regulated(city.apartments[tenant.apartment_id]) if tenant.apartment_id else None,
                    retirement_month=tenant.retirement_month, demographic_exit_month=tenant.demographic_exit_month,
                    priced_out_cause=tenant.priced_out_cause, information_score=tenant.information_score,
                    demographic_group=tenant.demographic_group, head_age=tenant.age_at(month),
                    age_band=None if tenant.head_age is None else age_band(tenant.age_at(month)),
                    immigration_source_id=tenant.immigration_source_id,
                    apartment_id=tenant.apartment_id, income=tenant.income_at(month),
                    apartment_quality=city.apartments[tenant.apartment_id].quality if tenant.apartment_id else None,
                    quality_center_offset=tenant.quality_center_offset, suburbs_affinity=tenant.suburbs_affinity,
                    coethnic_preference=tenant.coethnic_preference,
                    coethnic_share=coethnic_share(city,tenant,tenant.apartment_id,self.config.economy),
                    coethnic_utility_bonus=flow.get("coethnic_utility_bonus",0.0),
                    alpha=tenant.alpha, theta=dict(tenant.theta),
                    work_neighborhood_id=tenant.work_neighborhood_id,
                    tenure_months=month-city.leases[tenant.apartment_id].start_month if tenant.apartment_id in city.leases else None,
                    attachment_utility_bonus=flow.get("attachment_utility_bonus",0.0),
                    neighborhood_tenure_months=month-tenant.neighborhood_start_month if tenant.neighborhood_start_month is not None else None,
                    neighborhood_attachment_utility_bonus=flow.get("neighborhood_attachment_utility_bonus",0.0),
                    commute_minutes=commute_minutes(city,tenant,tenant.apartment_id),
                    commute_utility_penalty=commute_penalty(city,tenant,tenant.apartment_id,tenant.income_at(month),self.config.economy),
                    utility_consumption=flow.get("utility_consumption"),
                    base_income=tenant.base_income_at(month), annuity_income=tenant.annuity_income_at(month),
                    rent=None if prospect or departed else self.current_rent(tenant),
                    consumption=flow.get("consumption"), utility=flow.get("utility"),
                    suburbs_nonspending_utility=self._monthly_suburbs_utility(tenant, unit_spending=True)[0],
                    suburbs_utility=flow.get("suburbs_utility"), suburbs_spending=flow.get("suburbs_spending"),
                    continuation_value=value, value_change_from_initial=change)

    def _archive_departures(self):
        for tid, tenant in list(self.city.tenants.items()):
            if not tenant.departed:
                continue
            tenant.departure_month = self.city.month if tenant.departure_month is None else tenant.departure_month
            record = self._tenant_record(tenant)
            self.city.archived_tenants[tid] = dict(tenant=asdict(tenant), last_record=record)
            del self.city.tenants[tid]

    def _clear_capital_and_housing(self, moved, notice_mode):
        """Clear this month's offers, project funding and housing choices on the same decision date."""
        city = self.city
        joint = self.config.economy.capital_allocation_rule == "negotiated_npv"
        if joint:
            self._start_due_renovations()
            capital_menu = self._renovation_menu()
        else:
            self._start_renovations()
        if self.appraisal:
            self.appraisal.refresh_occupied(after_projects=self._reuse_construction_forecasts)
        at_expiry = notice_mode or self.config.economy.renewal_timing == "expiry"
        if not at_expiry:
            self._reviews()
        snapshot = market_snapshot(city, self.config.pricing)
        self._reactivate_withdrawn(snapshot)
        self._activate_reserve(snapshot)
        pending_withdrawals = [] if joint else None
        self._price_vacancies(snapshot, pending_withdrawals=pending_withdrawals)
        renewals = self._expiry_offers(snapshot, moved) if at_expiry else None
        uses = {} if joint else None
        notices = self._renewal_notices(snapshot, moved) if notice_mode and not joint else None
        self._update_suburbs_rent()
        offers = self._buyouts(snapshot, moved, renewals, uses=uses)
        beliefs = self.appraisal.beliefs if self.appraisal else None
        observations = beliefs.observe() if beliefs else None
        search_round = None
        if joint:
            prepared_notices = {}
            if offers:
                notices = self._renewal_notices(snapshot, moved, provisional=True, prepared=prepared_notices) if notice_mode else None
                search_round = ConditionalSearch()
                self._ordinary_choices(moved, offers, snapshot, renewals, notices=notices,
                                       search_round=search_round, provisional=True)
            moved.update(self._fund_capital(capital_menu, uses, search_round.deals if search_round else {}))
            for review in pending_withdrawals:
                self._resolve_vacancy_review(*review)
            if notice_mode:
                notices = self._renewal_notices(snapshot, moved, prepared=prepared_notices)
            offers = {}
        self._ordinary_choices(moved, offers, snapshot, renewals, notices=notices, search_round=search_round)
        return snapshot, beliefs, observations

    def step(self):
        city = self.city
        notice_mode = self.config.economy.renewal_timing == "notice_and_expiry"
        if notice_mode and city.month == 0:
            # Shared initialization has finalized households and policy coverage.
            self._start_renovations(opening_notices_only=True)
            opening = market_snapshot(city, self.config.pricing)
            notices = self._renewal_notices(opening, set())
            if notices:
                self._ordinary_choices(set(city.tenants) - notices.keys(), snapshot=opening,
                                       renewal_quotes={}, notices=notices)
        city.month += 1
        opening_leases = set(city.leases)
        calendar_forecasts = self.config.pricing.uses_tenancy_calendar
        if calendar_forecasts:
            expiries = expiring_tenants(city)
        if self.appraisal:
            self.appraisal.begin_month()
        self.events = []
        self._income_stream_expirations()
        self._inflate_maintenance()
        self._inflate_incomes()
        for tenant in list(city.tenants.values()):
            if tenant.status == "resident" and tenant.demographic_exit_month == city.month:
                self.transactions.demographic_exit(tenant.id)
        self._degrade_quality()
        self._complete_renovations()
        self._review_rent_maintenance()
        self._immigration()
        self._income_changes()
        if self.config.economy.income_reference_mode == "initial" and (city.pending or city.pending_moves):
            self._refresh_neighborhoods(emit=False)
        moved = self._execute_pending()
        self._refresh_neighborhoods()
        if self.appraisal:
            self.appraisal.refresh_occupied()
            self._withdraw_long_vacancies()
        snapshot, beliefs, observations = self._clear_capital_and_housing(moved, notice_mode)
        if calendar_forecasts:
            record_expiries(city, expiries, self.policy, self.config.pricing.lookback_months, self.events)
        if self.config.pricing.uses_listing_outcomes:
            settle_listing_round(city)
        if beliefs:
            for row in beliefs.settle(observations):
                if self.store:
                    self.store.append("landlord_learning.csv", row)
        self._review_released_units(opening_leases, snapshot)
        if city.displaced_sources:
            raise RuntimeError("Households displaced by withdrawal must be processed in the same month")
        self._archive_departures()
        self._refresh_neighborhoods()
        flows = self._settle()
        city.assert_invariants()
        metrics = monthly_metrics(city, self.policy, self.config.run.scenario, self.events, flows,
                                  withdrawn_monthly_cost=self.config.economy.withdrawn_monthly_cost,
                                  tax_rate=self.config.economy.tax_rate)
        metrics.update(income_price_index=city.income_price_index, utility_income_reference=city.utility_income_reference,
                       stabilized_annual_cap=self.policy.annual_cap, suburbs_rent=self.outside_rent, suburbs_pricing_occupancy=city.suburbs_pricing_occupancy,
                       suburbs_target_occupancy=(self.config.economy.suburbs_target_occupancy
                                                 if self.config.economy.suburbs_pricing_mode == "feedback" else None),
                       suburbs_pricing_mode=self.config.economy.suburbs_pricing_mode,
                       suburbs_occupancy_base=self.config.economy.suburbs_occupancy_base,
                       suburbs_city_rent_reference=city.suburbs_pricing_median,
                       suburbs_reference_count=city.suburbs_reference_count,
                       suburbs_reference_age_months=(None if city.suburbs_last_listing_month is None else city.month-city.suburbs_last_listing_month),
                       suburbs_city_median_rent_reference=(city.suburbs_pricing_median if self.config.economy.suburbs_rent_index != "vacancy_listings" else None),
                       suburbs_target_rent_ratio=city.suburbs_pricing_ratio,
                       suburbs_actual_rent_ratio=self.outside_rent/city.suburbs_pricing_median if city.suburbs_pricing_median else None,
                       suburbs_reference_source=city.suburbs_median_source, suburbs_median_source=city.suburbs_median_source,
                       suburbs_maintenance_cost=city.suburbs_maintenance_cost,
                       suburbs_floor_binding=any(ev["event"]=="suburbs_rent_updated" and ev["floor_binding"] for ev in self.events))
        if self.store:
            self.store.append("monthly.csv", metrics)
            self._save_agents(flows, snapshot)
            self.store.checkpoint(city.month, metrics)
        return metrics

    def _save_agents(self, flows, snapshot):
        city = self.city
        initial = city.month == 0
        (units_by_neighborhood, rents_by_owner, renovation_costs, buyout_payments,
         turnover_costs, escrow) = property_report_inputs(city, () if initial else self.events)
        for n in city.neighborhoods.values():
            apartments = units_by_neighborhood[n.id]
            leases = [city.leases[a.id] for a in apartments if a.id in city.leases]
            self.store.append("neighborhoods.csv", dict(
                month=city.month, neighborhood_id=n.id, grid_x=n.grid_x, grid_y=n.grid_y,
                base_desirability=n.base_desirability, desirability=n.attributes.get("desirability"),
                income_adjustment=n.income_adjustment, mean_income=n.mean_income,
                condition_adjustment=n.condition_adjustment, mean_condition=n.mean_condition,
                city_mean_income=city.current_mean_income, resident_count=len(leases),
                **{f"group_{g}_count": n.group_counts[g] for g in GROUPS},
                **{f"group_{g}_share": n.group_counts[g]/n.resident_count if n.resident_count else None for g in GROUPS},
                apartment_count=len(apartments), avg_rent=mean(l.rent for l in leases) if leases else None))
        for tenant in city.tenants.values():
            if tenant.status == "resident":
                self.store.append("tenants.csv", self._tenant_record(tenant, flows.get(tenant.id)))
        for archive in city.archived_tenants.values():
            if archive["last_record"]["month"] == city.month:
                self.store.append("tenants.csv", archive["last_record"])
        reserved = city.reserved_ids()
        remaining_rights = Counter(a.owner_id for a in city.reserve_apartments.values())
        tax_rate = self.config.economy.tax_rate
        for a in city.physical_units():
            lease = city.leases.get(a.id)
            bill = 0. if initial else a.rental_operating_bill(tax_rate)
            tax = 0. if initial else a.rent_tax_paid(tax_rate)
            self.store.append("apartments.csv", dict(month=city.month, apartment_id=a.id,
                              owner_id=a.owner_id, neighborhood_id=a.neighborhood_id,
                              quality=a.quality, operating_cost=a.operating_cost,
                              maintenance_rent_surcharge=a.maintenance_rent_surcharge,
                              eligible_for_stabilization=a.stabilized, regulated=self.policy.regulated(a),
                              occupied=lease is not None,
                              tenant_id=lease.tenant_id if lease else None,
                              contract_rent=lease.rent if lease else None, last_rent=a.last_rent, last_charged_rent=a.last_charged_rent,
                              awaiting_first_lease=a.awaiting_first_lease,
                              asking_rent=a.asking_rent if not lease and a.on_market and a.available_from <= city.month and a.id not in reserved and a.last_listing_month is not None else None,
                              estimated_market_rent=self._market_estimate(a, snapshot),
                              next_review_month=a.next_review_month, available_from=a.available_from,
                              reserved=a.id in reserved, withdrawn=a.withdrawn, state=a.state,
                              reserve_value=a.reserve_value, reservation_profit=a.reservation_profit, reservation_profit_share=a.reservation_profit_share,
                              reserve_stock=a.is_reserve, renovation_target=a.renovation_target, reserve_first_entry_month=a.reserve_first_entry_month,
                              reserve_first_lease_month=a.reserve_first_lease_month,
                              renovation_end_month=a.renovation_end_month,
                              last_renovation_month=a.last_renovation_month,
                              initial_renovation_eligible_month=a.initial_renovation_eligible_month,
                              next_renovation_eligible_month=renovation_eligible_month(
                                  a, self.config.economy.renovation_cooldown_months),
                              renovation_quality_gain=a.renovation_quality_gain,
                              last_degradation_month=a.last_degradation_month,
                              initial_wear_age_months=a.initial_wear_age_months,
                              next_degradation_month=(wear_clock_origin(a) + self.config.economy.degradation_interval_months
                                                      if self.config.economy.degradation_enabled else None),
                              maintenance_paid=bill, fixed_upkeep_paid=bill-tax, rent_tax_paid=tax,
                              withdrawn_cost_paid=self.config.economy.withdrawn_monthly_cost if a.state == "withdrawn" and not initial else 0.))
        for landlord in city.landlords.values():
            aid = landlord.apartment_ids
            rental = sum(rents_by_owner[landlord.id]) if not initial else 0.0
            costs = sum(city.apartments[a].rental_operating_bill(tax_rate) for a in aid) if not initial else 0.0
            withdrawn_costs = (0. if initial else self.config.economy.withdrawn_monthly_cost *
                               sum(city.apartments[a].state == "withdrawn" for a in aid))
            costs += withdrawn_costs
            construction = sum(renovation_costs[landlord.id])
            buyouts = sum(buyout_payments[landlord.id])
            turnover = sum(turnover_costs[landlord.id])
            expenses = costs + construction + buyouts + turnover
            self.store.append("landlords.csv", dict(month=city.month, landlord_id=landlord.id,
                              unactivated_reserve_rights=remaining_rights[landlord.id],
                              information_score=landlord.information_score,
                              cash=landlord.cash, owned_count=len(aid), work_neighborhood_id=landlord.work_neighborhood_id, gross_rental_income=rental,
                              rent_assessment=sum(city.apartments[a].rent_tax_paid(tax_rate) for a in aid) if not initial else 0.,
                              operating_costs=costs, withdrawn_costs=withdrawn_costs, operating_profit=rental-costs,
                              renovation_costs=construction, buyout_payments=buyouts, turnover_costs=turnover,
                              total_expenses=expenses, net_income_after_expenses=rental-expenses,
                              escrow=sum(escrow[landlord.id])))

    def run(self, *, source_config=None, output_dir=None):
        """Save each run in a fresh timestamped child of output_dir or run.save_dir."""
        if self.city.month != 0:
            raise ValueError("run() requires an unstarted simulation; use step() for manual execution")
        for tenant in self.city.tenants.values():
            if tenant.status == "resident":
                tenant.initial_value = self.current_value(tenant)
        self._archive_departures()
        diagnostics = self.initialization_diagnostics()
        self.store = RunStore(self.config, source_config, output_dir)
        write_json(self.store.path / "initialization_diagnostics.json",diagnostics)
        self.store.manifest["initialization_diagnostics"]="initialization_diagnostics.json"
        self.store.ensure_table("initial_tenants.csv",["tenant_id","demographic_group","head_age","base_income",
                                "suburbs_affinity","quality_center_offset","apartment_id","neighborhood_id","quality","rent","maintenance",
                                "initial_term_months","city_continuation_value","suburbs_continuation_value",
                                "information_score"])
        for aid,lease in self.city.leases.items():
            t=self.city.tenants[lease.tenant_id];a=self.city.apartments[aid]
            self.store.append("initial_tenants.csv",dict(tenant_id=t.id,demographic_group=t.demographic_group,
                head_age=t.age_at(0),base_income=t.income,suburbs_affinity=t.suburbs_affinity,apartment_id=aid,
                quality_center_offset=t.quality_center_offset,
                neighborhood_id=a.neighborhood_id,quality=a.quality,rent=lease.rent,maintenance=a.operating_cost,
                initial_term_months=lease.next_review_month,city_continuation_value=self.current_value(t),
                suburbs_continuation_value=self.value(t,None,self.outside_rent),
                information_score=t.information_score))
        for origin, destinations in self.city.commute_times.items():
            for destination, minutes in destinations.items():
                self.store.append("commute_times.csv", dict(home_neighborhood_id=origin,
                                  work_neighborhood_id=destination, minutes=minutes))
        self.store.manifest["decision_implementations"] = {
            name: getattr(getattr(self.rules, name), "__qualname__", type(getattr(self.rules, name)).__qualname__)
            for name in self.rules.__dataclass_fields__}
        self.store.manifest["population_dynamics"] = dict(
            inflation_rate=self.config.economy.inflation_rate,
            monthly_inflation_rate=self.config.economy.monthly_inflation_rate,
            immigration_rate=self.config.economy.immigration_rate,
            immigration_base_population=len(self.city.immigration_templates),
            outside_benchmark=asdict(self.city.outside_benchmark) if self.city.outside_benchmark else None)
        # Iteration order can affect sequential choices and event ordering.
        write_json(self.store.path / "initial_state.json", asdict(self.city), sort_keys=False)
        try:
            for event in self.city.initialization_events:
                self.store.emit(event)
            self._save_agents({}, market_snapshot(self.city, self.config.pricing))
            for _ in range(self.config.run.months):
                self.step()
        except BaseException:
            self.store.finish(self.city, "failed", traceback.format_exc())
            raise
        else:
            self.store.manifest.update(simulation_status="completed", visualization_status="running")
            # Closing/flushing the data files makes them safe for the plot reader.
            self.store.finish(self.city, "rendering")
            try:
                scored_in_calibration = False
                if self.standard_rules and supports_log_rent_inverse(self.config.components):
                    from .welfare import save_welfare
                    write_json(self.store.path / "welfare_totals.json", save_welfare(self.store.path, self.config))
                    if self.config.economy.utility_quality_reference is not None:
                        from .calibration import save_calibration
                        save_calibration(self.store.path)
                        scored_in_calibration = True
                if self.appraisal and not scored_in_calibration:
                    from .forecast_diagnostics import logged_profit_offers, save_profit_scores
                    save_profit_scores(self.store.path,logged_profit_offers(self.store.path),
                                      self.config.pricing.opening_horizon_months,
                                      self.config.economy.annual_discount_rate,self.city.month)
                from .plotting import plot_run
                plot_run(self.store.path)
            except BaseException:
                self.store.finish_visualization(traceback.format_exc())
                raise
            else:
                self.store.finish_visualization()
                # Policy workers share the parent directory. Publish only a complete pointer.
                pointer = self.store.path / "latest_run.tmp"
                write_json(pointer,dict(
                    run_directory=str(self.store.path.resolve()),package_version=self.store.manifest['package_version'],
                    scenario=self.config.run.scenario,plots=self.store.manifest['plots']))
                pointer.replace(self.store.path.parent / "latest_run.json")
        return self.store.path
