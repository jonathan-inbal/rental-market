"""State only. Lease registry is authoritative; tenant apartment_id is a checked index."""
from dataclasses import InitVar, dataclass, field
from itertools import chain
from typing import TYPE_CHECKING
from math import isclose
from .maintenance import DEFAULT_RENOVATION_OPERATING_COST_RULE, construction_bill, last_rent_tax

if TYPE_CHECKING:
    from .reserve_appraisal import ReserveSchedule


@dataclass(frozen=True)
class BuyoutIncomeStream:
    monthly_amount: float
    start_month: int  # inclusive; first payment at the end of execution month
    end_month: int  # exclusive


@dataclass
class Tenant:
    id: str
    income: float
    alpha: float
    theta: dict[str, float]
    apartment_id: str | None = None
    arrival_month: int = 0
    status: str = "prospect"  # prospect, resident, displaced, migrated_out, priced_out, entry_rejected, demographic_exit
    initial_value: float | None = None
    demographic_group: str | None = None
    head_age: float | None = None  # age in years at age_reference_month
    buyout_income_streams: list[BuyoutIncomeStream] = field(default_factory=list)
    age_reference_month: int = 0
    immigration_source_id: str | None = None
    departure_month: int | None = None

    suburbs_affinity: float = 0.0  # Additive monthly utility of the suburbs; negative favors the city.
    preferences_initialized: bool = False
    work_neighborhood_id: str | None = None

    coethnic_preference: float = 0.0  # Monthly utility weight on neighborhood composition.
    information_score: float | None = None

    retirement_month: int | None = None
    retirement_ratio: float = 1.
    demographic_exit_month: int | None = None
    priced_out_cause: str | None = None
    neighborhood_start_month: int | None = None
    notice_listings: dict[str, int | None] | None = None  # One notice-to-expiry search episode.

    quality_center_offset: float | None = None  # Persistent taste in apartment-quality points.
    age_advances: bool = False

    @property
    def departed(self):
        return self.status in ("migrated_out", "priced_out", "entry_rejected", "demographic_exit")

    def age_at(self, month: int):
        if not self.age_advances:
            return self.head_age
        return None if self.head_age is None else self.head_age + (month-self.age_reference_month)/12

    def annuity_income_at(self, month: int) -> float:
        return sum(s.monthly_amount for s in self.buyout_income_streams
                   if s.start_month <= month < s.end_month)

    def income_at(self, month: int) -> float:
        return self.base_income_at(month) + self.annuity_income_at(month)

    def base_income_at(self, month):
        return self.income * (self.retirement_ratio if self.retirement_month is not None and month >= self.retirement_month else 1.)


@dataclass
class Landlord:
    id: str
    cash: float
    apartment_ids: list[str] = field(default_factory=list)
    work_neighborhood_id: str | None = None
    information_score: float | None = None
    vacancy_belief_weights: tuple[float, float, float] | None = None
    observed_listing_matches: int = 0
    observed_reserved_matches: int = 0


@dataclass
class Apartment:
    id: str
    owner_id: str
    neighborhood_id: str
    quality: float
    operating_cost: float
    stabilized: bool
    last_rent: float
    next_review_month: int
    asking_rent: float = 0.0
    available_from: int = 1
    last_listing_month: int | None = None
    withdrawn: bool = False
    renovation_end_month: int | None = None
    renovation_quality_gain: float = 0.0
    last_renovation_month: int | None = None
    last_degradation_month: int = 0
    maintenance_base_cost: float | None = None  # Initial-price base supplied by city generator.
    initial_renovation_eligible_month: int | None = None  # Drawn once; separate from actual renovation history.
    initial_wear_age_months: int | None = None
    maintenance_rent_surcharge: float = 0.0
    floor_since_month: int | None = None
    listing_start_month: int | None = None
    withdrawn_market_estimate: float | None = None
    withdrawn_profit_pv: float | None = None
    withdrawn_month: int | None = None
    reserve_value: float | None = None  # Monthly alternative-use value in opening dollars.
    reserve_opening_margin: float | None = None
    reserve_premium: float | None = None
    reserve_first_entry_month: int | None = None
    reserve_first_lease_month: int | None = None
    opening_expected_wait: float | None = None  # Frozen for this vacancy spell.

    reserve_stock: bool = False
    reservation_profit_share: float | None = None
    renovation_target: float | None = None  # Absolute completion quality of a full renovation.
    construction_upkeep: InitVar[bool | None] = None  # Pre-rule snapshots stored a full-bill flag.
    has_fixed_renovation_history: bool = False
    last_ordinary_renovation_month: int | None = None
    earliest_reentry_month: int | None = None  # Set once per withdrawal, retained in snapshots.
    pre_renovation_ask: float | None = None  # An alternative for the first feasible post-construction quote.
    minimum_rental_quality: float = 1.  # Stored with the city so replay uses the same eligibility rule.
    construction_cost_rule: str = DEFAULT_RENOVATION_OPERATING_COST_RULE
    last_charged_rent: float | None = None  # Recorded at paid settlement. An opening quote is not a charge.
    # Assigned inputs and legacy checkpoints can contain an actual prior contract.
    # In a newly matched city last_rent starts as a price estimate instead.
    original_awaiting_first_lease: bool = False

    def __post_init__(self, construction_upkeep):
        if construction_upkeep is not None:
            self.construction_cost_rule = "full" if construction_upkeep else "none"

    def __setstate__(self, state):
        previous = "full" if state.pop("construction_upkeep", False) else "none"
        self.__dict__.update({"minimum_rental_quality": 0., "construction_cost_rule": previous, **state})

    def rentable_at(self, quality):
        return quality > 0 and quality >= self.minimum_rental_quality

    @property
    def requires_full_renovation(self):
        return not self.rentable_at(self.quality)

    @property
    def is_reserve(self):
        return self.reserve_stock or self.reserve_value is not None

    @property
    def awaiting_first_lease(self):
        return self.reserve_first_lease_month is None if self.is_reserve else self.original_awaiting_first_lease

    @property
    def reservation_profit(self):
        if self.reservation_profit_share is None:
            return None
        return self.reservation_profit_share * (self.operating_cost - self.maintenance_rent_surcharge)

    @property
    def upkeep_due(self):
        return self.on_market or (self.renovation_end_month is not None and self.construction_cost_rule == "full")

    def rental_operating_bill(self, tax_rate):
        if self.renovation_end_month is not None:
            return construction_bill(self.construction_cost_rule, self.operating_cost, last_rent_tax(tax_rate, self.last_charged_rent))
        return self.operating_cost if self.on_market else 0.

    def rent_tax_paid(self, tax_rate):
        if self.renovation_end_month is not None:
            return construction_bill(self.construction_cost_rule, self.maintenance_rent_surcharge, last_rent_tax(tax_rate, self.last_charged_rent))
        return self.maintenance_rent_surcharge if self.on_market else 0.

    @property
    def state(self):
        if self.is_reserve and self.reserve_first_entry_month is None:
            return "reserve"
        if self.renovation_end_month is not None:
            return "renovating"
        return "withdrawn" if self.withdrawn or self.requires_full_renovation else "on_market"

    @property
    def on_market(self):
        return self.state == "on_market"

    def completed_vacant_months(self, month):
        """Completed calendar months in this vacancy spell. Month zero is initialization."""
        start = self.listing_start_month if self.listing_start_month is not None else self.last_listing_month
        return 0 if start is None else max(0, month - max(1, start))


@dataclass
class Neighborhood:
    id: str
    reference_rent: float  # monthly rent per quality unit
    attributes: dict[str, float]
    grid_x: int | None = None
    grid_y: int | None = None
    base_desirability: float | None = None
    mean_income: float | None = None
    income_adjustment: float = 0.0
    group_counts: dict[str, int] = field(default_factory=dict)
    resident_count: int = 0
    mean_condition: float | None = None
    condition_adjustment: float = 0.0


@dataclass
class Lease:
    tenant_id: str
    apartment_id: str
    rent: float
    start_month: int
    next_review_month: int
    renewal_notice_month: int | None = None
    offered_renewal_rent: float | None = None  # None with a notice means no feasible offer.
    market_priced: bool | None = None  # How the current rent was set at signing or last renewal.
    uncapped_at_signing: bool | None = None  # An actual agreement below a finite cap is informative too.


@dataclass
class PostedRent:
    month: int
    apartment_id: str
    neighborhood_id: str
    rent: float
    quality: float
    listing_start_month: int | None = None
    lowest_rent: float | None = None  # When several public prices were posted in the same month.
    matched: bool | None = None
    agreed_rent: float | None = None
    cap_bound: bool = False
    at_cost_floor: bool | None = None  # Private to the owner. Older postings did not record the floor.
    # Needed only when multiple price announcements share a search round.
    prior_uncapped_ask: tuple[float, float] | None = None  # (condition, price)



@dataclass
class RentalRecord:
    month: int
    tenant_id: str
    apartment_id: str
    neighborhood_id: str
    rent: float
    quality: float
    regulated: bool
    listing_wait: int | None = None
    market_priced: bool | None = None
    # Public agreement and execution can fall in different months. A slack
    # regulated ceiling still allows price discovery on an advertised offer.
    agreement_month: int | None = None
    agreement_quality: float | None = None
    listing_spell_start: int | None = None
    uncapped_agreement: bool | None = None
    exposed_rounds: int | None = None


@dataclass(frozen=True)
class ExpiryOutcome:
    month: int
    apartment_id: str
    regulated: bool
    renewed: bool
    cause: str = "ordinary"
    would_renew_without_buyout: bool | None = None


@dataclass
class PendingBuyout:
    tenant_id: str
    source_id: str
    destination_id: str | None  # None denotes outside-city option
    destination_rent: float
    payment: float
    ask: float
    bid: float
    execute_month: int
    turnover_cost: float
    escrow: float
    would_renew_without_buyout: bool | None = None


@dataclass(frozen=True)
class RenovationNotice:
    start_month: int
    gain: float
    duration: int
    cost: float
    full_target: float | None = None
    pre_renovation_ask: float | None = None


@dataclass
class PendingMove:
    tenant_id: str
    source_id: str
    destination_id: str | None
    destination_rent: float
    execute_month: int
    reason: str = "voluntary"


@dataclass
class OutsideBenchmark:
    rent: float
    quality: float
    attributes: dict[str, float]
    month: int = 0


@dataclass
class City:
    tenants: dict[str, Tenant]
    landlords: dict[str, Landlord]
    apartments: dict[str, Apartment]
    neighborhoods: dict[str, Neighborhood]
    leases: dict[str, Lease] = field(default_factory=dict)  # keyed by apartment
    pending: list[PendingBuyout] = field(default_factory=list)
    rental_history: list[RentalRecord] = field(default_factory=list)
    initial_market_rents: list[RentalRecord] = field(default_factory=list)
    month: int = 0
    pending_moves: list[PendingMove] = field(default_factory=list)
    initialization_complete: bool = False
    initialization_events: list[dict] = field(default_factory=list)
    outside_benchmark: OutsideBenchmark | None = None
    immigration_templates: list[Tenant] = field(default_factory=list)
    immigration_carry: float = 0.0
    immigration_serial: int = 0
    demography_initialized: bool = False
    displaced_sources: dict[str, str] = field(default_factory=dict)
    archived_tenants: dict[str, dict] = field(default_factory=dict)
    current_mean_income: float | None = None
    initial_mean_income: float | None = None
    quality_income_ratios: tuple[float, float] | None = None
    utility_income_reference: float | None = None
    commute_initialized: bool = False
    core_neighborhood_id: str | None = None
    commute_times: dict[str, dict[str, float]] = field(default_factory=dict)
    suburbs_rent: float | None = None
    suburbs_maintenance_cost: float | None = None
    suburbs_last_update_month: int = 0
    last_maintenance_rent_review_month: int | None = None
    suburbs_pricing_occupancy: float | None = None
    suburbs_pricing_median: float | None = None
    suburbs_pricing_ratio: float | None = None
    suburbs_median_source: str | None = None
    suburbs_reference_count: int = 0
    suburbs_last_listing_month: int | None = None
    income_price_index: float = 1.0
    coethnic_reference_locations: dict[str, str] = field(default_factory=dict)
    renewal_history: list[RentalRecord] = field(default_factory=list)
    posted_rents: dict[int, dict[str, PostedRent]] = field(default_factory=dict)
    reserve_apartments: dict[str, Apartment] = field(default_factory=dict)  # Never admitted to rental stock.
    reserve_appraisal: "ReserveSchedule | None" = None  # Decision-date estimates for the current model year.

    renovation_notices: dict[str, RenovationNotice] = field(default_factory=dict)
    expiry_history: list[ExpiryOutcome] = field(default_factory=list)
    opening_stock_basis: tuple[float, float] | None = None  # Opening mean condition and fixed upkeep.

    def __setstate__(self, state):
        self.__dict__.update({"expiry_history": [], **state})

    def physical_units(self):
        return chain(self.apartments.values(), self.reserve_apartments.values())

    def post_listing(self, apartment, rent, *, legal_ceiling=None, cost_floor=None):
        if apartment.requires_full_renovation:
            raise ValueError("A full renovation must finish before this apartment can be listed")
        posts = self.posted_rents.setdefault(self.month, {})
        previous = posts.get(apartment.id)
        start = apartment.listing_start_month
        if start is None and apartment.last_listing_month in (self.month-1, self.month):
            prior = self.posted_rents.get(apartment.last_listing_month, {}).get(apartment.id)
            if prior is not None:
                start = prior.listing_start_month
        if start is None:
            start = self.month
        low = rent
        prior_uncapped = None
        if previous is not None and previous.listing_start_month == start:
            low = min(rent, previous.rent, previous.lowest_rent if previous.lowest_rent is not None else rent)
            prior_uncapped = previous.prior_uncapped_ask
            if not previous.cap_bound and (prior_uncapped is None or previous.rent <= prior_uncapped[1]):
                prior_uncapped = previous.quality, previous.rent
        apartment.asking_rent = rent
        apartment.last_listing_month = self.month
        apartment.pre_renovation_ask = None
        posts[apartment.id] = PostedRent(self.month, apartment.id, apartment.neighborhood_id,
                                         rent, apartment.quality, start, low if low < rent else None,
                                         cap_bound=legal_ceiling is not None and isclose(rent, legal_ceiling, abs_tol=1e-8),
                                         at_cost_floor=None if cost_floor is None else isclose(rent, cost_floor, rel_tol=0., abs_tol=1e-7),
                                         prior_uncapped_ask=prior_uncapped)

    def committed_tenants(self) -> set[str]:
        return {p.tenant_id for p in [*self.pending, *self.pending_moves]}

    def reserved_ids(self) -> set[str]:
        return {p.destination_id for p in [*self.pending, *self.pending_moves]
                if p.destination_id is not None}

    def committed_unit_ids(self) -> set[str]:
        """Both ends of a signed future move are unavailable for renovation."""
        return {aid for move in chain(self.pending, self.pending_moves)
                for aid in (move.source_id, move.destination_id) if aid is not None}

    def available(self, candidates=None) -> list[Apartment]:
        """Filter against live leases, holds and dates in the supplied stock order."""
        reserved = self.reserved_ids()
        units = self.apartments.values() if candidates is None else candidates
        return [a for a in units if a.id not in self.leases
                and a.on_market and a.id not in reserved and a.id not in self.renovation_notices and a.available_from <= self.month]

    def assert_invariants(self) -> None:
        assert not (set(self.tenants) & set(self.archived_tenants))
        assert self.apartments.keys().isdisjoint(self.reserve_apartments)
        for unit in self.reserve_apartments.values():
            assert unit.state == "reserve" and unit.owner_id in self.landlords
            assert 0 <= unit.quality < float("inf")
            assert not unit.withdrawn and unit.renovation_end_month is None
        for a in self.apartments.values():
            assert 0 <= a.quality < float("inf") and 0 <= a.maintenance_rent_surcharge <= a.operating_cost
            assert not (a.withdrawn and a.renovation_end_month is not None)
            if a.renovation_end_month is not None:
                assert a.id not in self.leases and a.renovation_quality_gain > 0
                if a.requires_full_renovation:
                    assert a.renovation_target is not None and a.rentable_at(a.renovation_target)
        occupied_tenants = set()
        for aid, lease in self.leases.items():
            assert aid == lease.apartment_id and aid in self.apartments
            t = self.tenants[lease.tenant_id]
            a = self.apartments[aid]
            assert a.on_market
            assert t.id not in occupied_tenants
            occupied_tenants.add(t.id)
            assert t.apartment_id == aid and t.status == "resident"
            assert lease.rent >= 0 and lease.rent == a.last_rent
            assert lease.next_review_month == a.next_review_month
        for t in self.tenants.values():
            for stream in t.buyout_income_streams:
                assert stream.monthly_amount >= 0 and stream.start_month < stream.end_month
            assert (t.status == "resident") == (t.id in occupied_tenants)
            assert (t.apartment_id is not None) == (t.id in occupied_tenants)
        commitments = [*self.pending, *self.pending_moves]
        destinations = [p.destination_id for p in commitments if p.destination_id]
        assert len(destinations) == len(set(destinations))
        assert not (set(destinations) & set(self.leases))
        assert all(self.apartments[aid].on_market for aid in destinations)
        assert len(self.committed_tenants()) == len(commitments)
        for p in commitments:
            assert p.source_id in self.leases
            assert self.leases[p.source_id].tenant_id == p.tenant_id
        for aid, notice in self.renovation_notices.items():
            assert aid in self.apartments and self.apartments[aid].renovation_end_month is None
            assert notice.start_month > self.month and notice.cost >= 0
        for p in self.pending:
            assert p.escrow >= 0
        for tid, aid in self.displaced_sources.items():
            assert self.tenants[tid].apartment_id is None
            assert not self.apartments[aid].on_market and aid not in self.leases
