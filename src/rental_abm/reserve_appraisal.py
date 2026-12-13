"""Common review dates, owner-specific reserve valuations, and monthly funding priorities."""
from dataclasses import dataclass
from functools import cached_property

from .investment import portfolio_investments
from .renovations import RenovationOption


def investment_rank(item, priority):
    option, unit_id = item
    if priority == "equivalent_monthly_gain":
        gain = option.equivalent_monthly_gain
        return (-(option.net_present_value if gain is None else gain), -option.monthly_gain, unit_id, option.cost)
    # Equal incremental NPVs leave the owner most cash if the cheaper project goes first.
    return (-option.net_present_value, option.cost, unit_id, option.gain)


@dataclass(frozen=True)
class ReserveTarget:
    target: int
    cost: float
    npv: float | None
    result: str
    offer: RenovationOption | None


@dataclass
class ReserveSchedule:
    month: int
    priority: str
    targets: dict[str, list[ReserveTarget]]
    information_scores: dict[str, float]

    @cached_property
    def ranked(self):
        offers = ((target.offer, uid) for uid, targets in self.targets.items()
                  for target in targets if target.offer is not None)
        return sorted(offers, key=lambda item: investment_rank(item, self.priority))

    @classmethod
    def from_snapshot(cls, data):
        targets = {}
        for uid, rows in data["targets"].items():
            targets[uid] = [ReserveTarget(**{**r, "offer": RenovationOption(**r["offer"]) if r["offer"] else None})
                            for r in rows]
        return cls(data["month"], data["priority"], targets, data["information_scores"])


def reserve_schedule(appraisal, audit):
    """Value each target once, before allocating cash. Months 1, 13, ... start a model year."""
    city, e = appraisal.city, appraisal.economy
    month = city.month
    if month < 1:
        return None
    start = month - (month - 1) % e.reserve_appraisal_interval_months
    previous = city.reserve_appraisal
    if previous is not None and previous.month == start:
        return previous
    if month != start:
        return None
    units = [(unit, 0) for unit in city.reserve_apartments.values()]
    owners = {unit.owner_id for unit, _ in units}
    scores = {oid: 1. if city.landlords[oid].information_score is None else city.landlords[oid].information_score
              for oid in sorted(owners)}
    records = {}
    # The existing batch evaluates each row with the unit owner's sampled evidence,
    # legal terms and learned demand. Cash will be known at the monthly funding date.
    options = portfolio_investments(appraisal, units, records, screen_cash=False) if units else []
    viable = {(uid, option.full_target): option for option, uid in options}
    targets = {}
    for key, row in records.items():
        uid, _, target = key
        outcome = row["result"]
        targets.setdefault(uid, []).append(ReserveTarget(target, row["cost"], row.get("incremental_pv"),
                                                          outcome, viable.get((uid, target))))
        if audit is not None:
            audit[key] = dict(row, appraisal_month=month, valuation_result=outcome,
                              landlord_information_score=scores[city.reserve_apartments[uid].owner_id])
    city.reserve_appraisal = ReserveSchedule(month, e.investment_priority, targets, scores)
    return city.reserve_appraisal
