"""Monthly owner budgets and conditional housing agreements, all valued in dollars."""
from dataclasses import dataclass, field
from itertools import islice

from .entities import PendingBuyout
from .investment import BuyoutUse
from .renovations import RenovationOption


@dataclass(frozen=True)
class CapitalProject:
    owner: str
    unit: str
    gain: float
    outlay: float
    renovation: RenovationOption | None = None
    deal: PendingBuyout | None = None
    use: BuyoutUse | None = None

    @property
    def destination(self):
        return self.deal.destination_id if self.deal else None

    @property
    def kind(self):
        if self.deal:
            return "buyout_and_renovate" if self.use.project else "buyout_and_relet"
        return "renovation"


def fund_portfolios(projects, cash):
    """Return (project, cash at review, outcome), without mutating any owner or lease."""
    ranked = sorted(projects, key=lambda p: (-p.gain, p.outlay, p.unit, p.kind))
    lost_destinations = set()
    committed_work = set()
    while True:
        remaining = cash.copy()
        busy = {owner: set() for owner in cash}
        decisions = []
        works = {}
        for i in sorted(committed_work):
            p = ranked[i]
            remaining[p.owner] -= p.outlay
            busy[p.owner].add(p.unit)
        for i, p in enumerate(ranked):
            funds, used = remaining[p.owner], busy[p.owner]
            if i in committed_work:
                result = "funded"
            elif p.deal and p.deal.tenant_id in lost_destinations:
                result = "destination_taken_for_work"
            elif p.gain <= 0:
                result = "nonpositive_npv"
            elif p.unit in used or p.destination in used:
                result = "conflicting_commitment"
            elif p.outlay > funds:
                result = "insufficient_cash"
            else:
                result = "funded"
                remaining[p.owner] -= p.outlay
                used.add(p.unit)
                if p.destination is not None:
                    used.add(p.destination)
            if result == "funded" and p.renovation is not None:
                works[p.unit] = i
            decisions.append((p, funds, result))
        # Tenant search gives at most one provisional agreement per destination.
        # An owner can choose work on their own vacancy before signing a lease
        # proposed by another owner. Release the failed deal's budget and rerank.
        conflicts = [(p.deal.tenant_id, works[p.destination]) for p, _, result in decisions if result == "funded"
                     and p.deal and p.destination in works and ranked[works[p.destination]].owner != p.owner]
        if not conflicts:
            break
        for tid, i in conflicts:
            lost_destinations.add(tid)
            committed_work.add(i)
    balances = cash.copy()
    result_rows = []
    for p, funds, result in decisions:
        result_rows.append((p, balances[p.owner] if result == "funded" else funds, result))
        if result == "funded":
            balances[p.owner] -= p.outlay
    return result_rows


@dataclass
class ConditionalSearch:
    order: list = field(default_factory=list)
    priorities: dict = field(default_factory=dict)
    claims: set = field(default_factory=set)
    deals: dict = field(default_factory=dict)
    custom_samples: dict = field(default_factory=dict)
    stock: tuple = ()

    def sample(self, tenant_id, available, limit, rng):
        """One uniform listing order per household across negotiation and final clearing."""
        if limit == "all" or limit >= len(available):
            return sorted(available, key=lambda unit: unit.id)
        if tenant_id not in self.priorities:
            self.priorities[tenant_id] = tuple(self.stock[i] for i in rng.permutation(len(self.stock)))
        by_id = {a.id: a for a in available}
        visible = islice((aid for aid in self.priorities[tenant_id] if aid in by_id), limit)
        return [by_id[aid] for aid in sorted(visible)]
