"""Coefficients for the point-in-time owner forecast; persisted in each resolved run."""
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
import json
import math

from .tenancy_cash import TenancyHistory
from .landlord_market import TENANCY_FEATURES


@dataclass(frozen=True)
class ProfitModel:
    first: tuple = (
        -1.6821726748934953, -5.287023742541224, 1.7893471347409302, -1.1503267349419712,
        -0.15472205372956227, 2.6273003037354217, 0.7027326446812541, 0.2745993062110608
    )
    later: tuple = (
        -0.5462950204204418, -2.3667077678603565, 0.46368904381306253, -0.6991211772086695,
        -0.7343091190613104, 0.8129386804830345, 0.7882640360687213, 0.1304459244886951,
        -0.13084489923119322
    )
    renewal: tuple = (
        0.11294101819760231, -2.2886054352374074, 1.8577844107490407, -2.353604679253208,
        1.1374228564623992, 2.3324778821659407, -1.47598928360728, 0.009924282930368032,
        -2.549459856345106
    )
    mature: tuple = (
        0.06116730662995577, 0.6620545717875322
    )
    incumbent_mature: tuple = (
        0.7456650606866309, 0.20014941119700777
    )
    tenancy: TenancyHistory | None = None
    price_knots: tuple = ()

    def __post_init__(self):
        if isinstance(self.tenancy,dict):
            object.__setattr__(self,"tenancy",TenancyHistory(**self.tenancy))
        knots=tuple(self.price_knots)
        if any(not math.isfinite(x) or x<=0 for x in knots) or any(b<=a for a,b in zip(knots,knots[1:])):
            raise ValueError("Invalid real-rent breakpoints")
        object.__setattr__(self,"price_knots",knots)
        k=len(TENANCY_FEATURES)+len(knots) if self.tenancy is not None else 8
        for name,count in (("first",k),("later",k+1),("renewal",k+(2 if self.tenancy else 1)),
                           ("mature",0 if self.tenancy else 2),("incumbent_mature",0 if self.tenancy else 2)):
            values = tuple(getattr(self,name))
            if len(values) != count or not all(map(math.isfinite, values)):
                raise ValueError(f"Invalid landlord forecast coefficients for {name}")
            object.__setattr__(self,name,values)
        if max(self.first[1], self.later[1], self.renewal[1], self.renewal[-1]) > 0 or any(x<0 for x in (*self.mature,*self.incumbent_mature)):
            raise ValueError("Lease probabilities must be nonincreasing in price and projected receipts nonnegative")
        if self.renewal[1] + self.renewal[-1] >= -1.:
            raise ValueError("An uncapped renewal requires an elastic high-price tail")
        if any(w[j]>0 for w in (self.first,self.later,self.renewal) for j in range(len(TENANCY_FEATURES),k)):
            raise ValueError("High asking prices cannot increase marginal log demand")


@lru_cache(maxsize=1)
def standard_profit_model():
    return ProfitModel(**json.loads(files(__package__).joinpath("tenancy_forecast.json").read_text()))
