from .base import PolicyBase


class Stabilized(PolicyBase):
    def regulated(self, apartment):
        return apartment.stabilized

    def maximum_legal_rent(self, apartment, month, *, new_lease):
        if not self.regulated(apartment):
            return float("inf")
        if new_lease and apartment.reserve_value is not None and apartment.reserve_first_lease_month is None:
            return float("inf")
        if month >= apartment.next_review_month:
            return apartment.last_rent * (1 + self.annual_cap)
        return apartment.last_rent

    def next_review_after_turnover(self, apartment, month):
        return super().next_review_after_turnover(apartment, month)
