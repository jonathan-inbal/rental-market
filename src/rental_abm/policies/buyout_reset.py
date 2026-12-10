from .stabilized import Stabilized


class BuyoutReset(Stabilized):
    cap_survives_turnover = False

    def maximum_legal_rent(self, apartment, month, *, new_lease):
        if new_lease:
            return float("inf")
        return super().maximum_legal_rent(apartment, month, new_lease=False)

    def buyout_allowed(self, apartment):
        return self.regulated(apartment)
