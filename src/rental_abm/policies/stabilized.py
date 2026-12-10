from .base import PolicyBase


class Stabilized(PolicyBase):
    cap_survives_turnover = True

    def regulated(self, apartment):
        return apartment.stabilized

    def maximum_legal_rent(self, apartment, month, *, new_lease):
        if not self.regulated(apartment):
            return float("inf")
        if new_lease and apartment.is_reserve and apartment.reserve_first_lease_month is None:
            return float("inf")
        if month >= apartment.next_review_month:
            return apartment.last_rent * (1 + self.annual_cap)
        return apartment.last_rent
