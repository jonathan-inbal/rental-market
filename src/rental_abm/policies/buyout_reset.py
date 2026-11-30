from .stabilized import Stabilized


class BuyoutReset(Stabilized):
    def maximum_legal_rent(self, apartment, month, *, new_lease):
        if new_lease:
            return float("inf")
        return super().maximum_legal_rent(apartment, month, new_lease=False)

    def next_review_after_turnover(self, apartment, month):
        return month + self.review_interval

    def buyout_allowed(self, apartment):
        return self.regulated(apartment)
