"""Pure economic components. Pass a custom DecisionRules instance to Simulation."""
from dataclasses import dataclass
from typing import Protocol
from numpy.random import Generator
from ..entities import Tenant, Apartment, City


@dataclass(frozen=True)
class DecisionContext:
    """Read-only by contract: components must not mutate the referenced city."""
    city: City
    tenant_id: str | None = None
    apartment_id: str | None = None


class UtilityRule(Protocol):
    def __call__(self, tenant: Tenant, consumption: float, quality: float,
                 attributes: dict[str, float]) -> float: ...


class ConsumptionRule(Protocol):
    def __call__(self, total_income: float, rent: float) -> float: ...


class SearchRule(Protocol):
    def __call__(self, apartments: list[Apartment], limit: int | str,
                 rng: Generator, *, context: DecisionContext | None = None) -> list[Apartment]: ...


class PricingRule(Protocol):
    def __call__(self, market_rent: float, operating_cost: float,
                 legal_ceiling: float, *, context: DecisionContext | None = None) -> float: ...


class TenantValuationRule(Protocol):
    def __call__(self, tenant: Tenant, rent: float, quality: float,
                 attributes: dict[str, float], *, transfer: float = 0, start_month: int | None = None,
                 context: DecisionContext | None = None) -> float: ...


class LandlordValuationRule(Protocol):
    def __call__(self, replacement_rent: float, renewal_rent: float,
                 horizon: int, monthly_discount: float, turnover_cost: float,
                 *, context: DecisionContext | None = None) -> float: ...


class BargainingRule(Protocol):
    def __call__(self, ask: float, bid: float, tenant_share: float,
                 *, context: DecisionContext | None = None) -> float | None: ...


@dataclass
class DecisionRules:
    utility: UtilityRule
    consumption: ConsumptionRule
    search: SearchRule
    pricing: PricingRule
    valuation: TenantValuationRule
    landlord_valuation: LandlordValuationRule
    bargaining: BargainingRule
