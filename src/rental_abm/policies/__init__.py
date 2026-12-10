from .free_market import FreeMarket
from .stabilized import Stabilized
from .buyout_reset import BuyoutReset


class VacancyReset(BuyoutReset):
    def buyout_allowed(self, apartment):
        return False


def make_policy(scenario, annual_cap, review_interval=12):
    return {"free_market": FreeMarket, "stabilized": Stabilized, "stabilized_full": Stabilized,
            "buyout_reset": BuyoutReset, "buyout_reset_half": BuyoutReset,
            "vacancy_reset": VacancyReset}[scenario](annual_cap, review_interval)
