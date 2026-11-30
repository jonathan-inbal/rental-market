from dataclasses import dataclass
from typing import Protocol
from ..entities import Apartment


class RentPolicy(Protocol):
    review_interval: int
    def regulated(self, apartment: Apartment) -> bool: ...
    def maximum_legal_rent(self, apartment: Apartment, month: int, *, new_lease: bool) -> float: ...
    def rent_after_turnover(self, apartment: Apartment, proposal: float, month: int) -> float: ...
    def buyout_allowed(self, apartment: Apartment) -> bool: ...
    def next_review_after_turnover(self, apartment: Apartment, month: int) -> int: ...


@dataclass
class PolicyBase:
    annual_cap: float
    review_interval: int = 12

    def rent_after_turnover(self, apartment, proposal, month):
        return min(proposal, self.maximum_legal_rent(apartment, month, new_lease=True))

    def buyout_allowed(self, apartment):
        return False

    def next_review_after_turnover(self, apartment, month):
        return month + self.review_interval
