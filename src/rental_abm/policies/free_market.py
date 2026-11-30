from .base import PolicyBase


class FreeMarket(PolicyBase):
    def regulated(self, apartment):
        return False

    def maximum_legal_rent(self, apartment, month, *, new_lease):
        return float("inf")
