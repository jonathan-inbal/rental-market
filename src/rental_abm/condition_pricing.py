"""Price discovery from distinct local listings, executed leases and exposed search rounds."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from math import floor
from statistics import median

import numpy as np

from .condition_curves import CurveRequest, Trials
from .information import sample_size
from .initial_rents import opening_stock_basis
from .listing_outcomes import decreasing_rates, spell_draw


@dataclass(frozen=True)
class GradeCurve:
    grades: tuple
    counts: tuple
    medians: tuple
    fitted: tuple

    @classmethod
    def fit(cls, points):
        groups = defaultdict(list)
        for quality, price in points:
            if quality >= 1 and price >= 0:
                groups[min(10, floor(quality + .5))].append(price)
        grades = tuple(sorted(groups))
        counts = tuple(len(groups[g]) for g in grades)
        medians = tuple(float(median(groups[g])) for g in grades)
        fitted = tuple(-v for v in decreasing_rates((-m for m in medians), counts))
        return cls(grades, counts, medians, fitted)

    def at(self, q, slope):
        if not self.grades:
            return None, "unobserved"
        if q in self.grades:
            i = self.grades.index(q)
            return self.fitted[i], "pooled" if self.fitted[i] != self.medians[i] else "observed"
        if self.grades[0] < q < self.grades[-1]:
            return float(np.interp(q, self.grades, self.fitted)), "interpolated"
        i = 0 if q < self.grades[0] else -1
        return max(0., self.fitted[i] + slope*(q-self.grades[i])), "extrapolated"

    def audit(self):
        return list(zip(self.grades, self.counts, self.medians, self.fitted))


@dataclass
class Spell:
    unit: str
    start: int
    owner: str
    protected: bool
    ask: tuple | None = None       # Actual condition and cheapest nonbinding public ask.
    deal: tuple | None = None      # Condition at agreement, executed rent, certified exposure.
    trials: list = field(default_factory=list)


@dataclass
class Comparables:
    asks: GradeCurve
    deals: GradeCurve
    agreements: tuple
    rounds: tuple
    # Fits belong to the frozen owner sample. Several units and renovation
    # alternatives can face precisely the same trials and feasible price menu.
    fits: dict = field(default_factory=dict, compare=False, repr=False)
    trials: dict = field(default_factory=dict, compare=False, repr=False)


class ConditionMarket:
    """A frozen monthly information set shared across alternatives and target qualities."""
    def __init__(self, city, config, month, vacant, regulated, *, cap_survives_turnover):
        self.pricing, self.seed, self.month = config.pricing, config.run.seed, month
        self.cap_survives_turnover = cap_survives_turnover
        self.slope = config.run.initial_rent_condition_premium
        self.multiplier = config.run.initial_rent_maintenance_multiplier
        self.units = {u.id: (u.owner_id, u.neighborhood_id, regulated(u)) for u in city.physical_units()}
        self.active = Counter((u.neighborhood_id, u.owner_id) for u in city.apartments.values() if u.on_market)
        self.active_total = Counter(u.neighborhood_id for u in city.apartments.values() if u.on_market)
        self.active_ids = {u.id for u in city.apartments.values() if u.on_market}
        self.live, self.areas, self.own_rounds = {}, defaultdict(dict), defaultdict(list)
        self.latest_deal = {}
        self.samples, self.comps = {}, {}
        self.successor_quotes = {}
        self.vacancies = {}
        self.markdown_factors = np.cumprod([1.] + [1-cut for _, cut in self.pricing.markdown_milestones])
        self.opening_quality, self.opening_cost = opening_stock_basis(city, config.run)
        first = month-self.pricing.listing_history_months
        first_own = month-self.pricing.own_listing_memory_months
        previous, keys = {}, {}
        for t in range(max(0, min(first, first_own)-1), month):
            for uid, row in city.posted_rents.get(t, {}).items():
                start = row.listing_start_month
                if start is None:
                    last = previous.get(uid)
                    start = last[1] if last and last[0] == t-1 else t
                previous[uid] = t, start
                keys[uid, t] = start
                if t >= max(1, first_own) and row.matched is not None:
                    self.own_rounds[uid].append(row)
                if t < first or uid not in self.units:
                    continue
                spell = self.spell(uid, start)
                for point in (row.prior_uncapped_ask, None if row.cap_bound else (row.quality, row.rent)):
                    if point is not None and (spell.ask is None or point[1] <= spell.ask[1]):
                        spell.ask = point
                if t and row.matched is not None:
                    spell.trials.append(row)
        # Initial contracts and new tenancies only. A reserved home enters this
        # index at execution. Its rent and condition refer to the agreement.
        for history in (city.initial_market_rents, city.rental_history):
            for r in history:
                uid = r.apartment_id
                if r.month >= month or uid not in self.units:
                    continue
                agreement = r.agreement_month
                post = None
                if agreement is None:
                    for t in (r.month, r.month-1):
                        row = city.posted_rents.get(t, {}).get(uid)
                        if row and row.matched and row.agreed_rent == r.rent:
                            agreement, post = t, row
                            break
                if agreement is None:
                    agreement = r.month
                unrestricted = r.uncapped_agreement
                if unrestricted is None:
                    unrestricted = not post.cap_bound if post else r.market_priced is True
                if not unrestricted:
                    continue
                q = r.agreement_quality if r.agreement_quality is not None else (post.quality if post else r.quality)
                self.latest_deal[uid] = q, r.rent
                if r.month < first:
                    continue
                start = r.listing_spell_start
                if start is None:
                    start = keys.get((uid, agreement), agreement if r.listing_wait is None else r.month-r.listing_wait)
                self.spell(uid, start).deal = q, r.rent, r.exposed_rounds
        for area, rows in vacant.items():
            for row in rows:
                if row.rent is None or row.unit not in previous:
                    continue
                uid = row.unit
                end, start = previous[uid]
                if end == month-1:
                    self.live[uid] = self.spell(uid, start)
        self.subjects = {s.unit for area in self.areas.values() for s in area.values()}
        self.unobserved_reserves = (city.reserve_apartments.keys() - self.subjects - self.latest_deal.keys()
                                   - self.own_rounds.keys() - city.leases.keys() - self.active_ids)

    def spell(self, uid, start):
        owner, area, protected = self.units[uid]
        key = uid, start
        records = self.areas[area]
        if key not in records:
            records[key] = Spell(uid, start, owner, protected)
        return records[key]

    def sample(self, owner, area, score):
        key = owner, area, score
        if key not in self.samples:
            spells = self.areas[area].values()
            own = [s for s in spells if s.owner == owner]
            rivals = [s for s in spells if s.owner != owner]
            k = sample_size(len(rivals), score)
            if 0 < k < len(rivals):
                rivals.sort(key=lambda s: (spell_draw(self.seed, owner, s.unit, s.start), s.unit, s.start))
            seen = own + rivals[:k]
            self.samples[key] = seen, k/len(rivals) if rivals else 0.
        return self.samples[key]

    def observed_now(self, owner, area, score, offers):
        # Add new spells after posting, before matching. Keep the same ranked
        # sampling universe including spells that have already left the market.
        keys = {(s.unit, s.start) for s in self.areas[area].values() if s.owner != owner}
        peers, own = {}, []
        for unit in offers:
            if unit.owner_id == owner:
                own.append(unit)
            else:
                start = unit.listing_start_month
                key = unit.id, self.month if start is None else start
                keys.add(key)
                peers[key] = unit
        k = sample_size(len(keys), score)
        ranked = sorted(keys, key=lambda key: (spell_draw(self.seed, owner, *key), key))
        return own + [peers[key] for key in ranked[:k] if key in peers]

    def peers(self, owner, area, score, subject):
        protected = self.units[subject][2]
        key = owner, area, score, protected, subject if subject in self.subjects else None
        if key not in self.comps:
            visible, _ = self.sample(owner, area, score)
            peers = [s for s in visible if s.unit != subject]
            same_protection = [s for s in peers if s.protected == protected]
            # A vacancy reset permits both unit types to discover the same market rent.
            # Match rates can still differ because protection matters to the incoming tenant.
            prices = same_protection if self.cap_survives_turnover else peers
            deals = tuple((s.unit, *s.deal) for s in prices if s.deal)
            self.comps[key] = Comparables(GradeCurve.fit(s.ask for s in prices if s.ask),
                GradeCurve.fit((q, rent) for _, q, rent, _ in deals), deals,
                tuple(r for s in same_protection for r in s.trials))
        return self.comps[key]

    def references(self, owner, area, score, subject, q):
        if q < 1:
            return 0., "unrentable", 0., "unrentable"
        comps = self.peers(owner, area, score, subject)
        deal, ds = comps.deals.at(q, self.slope)
        if deal is None:
            prior = self.latest_deal.get(subject) if self.units[subject][0] == owner else None
            q0, rent0 = prior or (self.opening_quality, self.multiplier*self.opening_cost)
            deal, ds = max(0., rent0+self.slope*(q-q0)), "own_agreement" if prior else "opening_stock"
        ask, src = comps.asks.at(q, self.slope)
        return (deal if ask is None else ask), src, deal, ds

    def vacancy(self, owner, area, score, subject):
        key = owner, area, score, subject if subject in self.active_ids or subject in self.live else None
        if key in self.vacancies:
            return self.vacancies[key]
        visible, inclusion = self.sample(owner, area, score)
        own_active = self.active[area, owner] - int(subject in self.active_ids and self.units[subject][0] == owner)
        all_active = self.active_total[area] - int(subject in self.active_ids)
        other_active = all_active-own_active
        own_listed = other_listed = 0
        for s in visible:
            if s.unit != subject and self.live.get(s.unit) is s:
                if s.owner == owner:
                    own_listed += 1
                else:
                    other_listed += 1
        neutral = self.pricing.belief_reference_vacancy
        others = min(other_active, other_listed/inclusion) if inclusion else neutral*other_active
        result = ((own_listed+others)/all_active if all_active else neutral), own_listed+other_listed
        self.vacancies[key] = result
        return result

    def configure(self, f, unit, q, owner, include_own, extra=None, batch=None):
        score = 1. if owner.information_score is None else owner.information_score
        args = owner.id, unit.neighborhood_id, score, unit.id
        comps = self.peers(*args)
        ask, ask_source, deal, deal_source = self.references(*args, q)
        f.condition_audit = dict(condition_ask=ask, condition_ask_source=ask_source,
            condition_deal=deal, condition_deal_source=deal_source,
            condition_grade_asks=comps.asks.audit(), condition_grade_deals=comps.deals.audit(),
            condition_vacancy=f.evidence.vacancy_pressure)
        if f.floor > f.quote_ceiling:
            return
        p = f.pricing
        candidates = condition_menu(ask, deal, q, f.floor, f.quote_ceiling, comps.agreements, p, extra)
        own = tuple(r for r in self.own_rounds.get(unit.id, ()) if include_own and r.quality == q)
        f.observed_rounds, f.signed_comps = len(comps.rounds), len(comps.agreements)
        f.own_rounds, f.own_floor_failures = len(own), sum(r.at_cost_floor is True and not r.matched for r in own)
        prior = f.vacancy_demand
        include_subject = bool(own) and p.vacancy_forecast_rule != "peer_history"
        subject = unit.id if include_subject else None
        key = subject, q, prior, candidates, f.floor, f.quote_ceiling

        def finish(model, support):
            f.vacancy_demand = prior if p.vacancy_forecast_rule == "market_prior" else model
            menu = candidates
            if p.opening_decision_rule in ("reference", "copy_signed_comparable"):
                reference = ask if p.opening_decision_rule == "reference" else deal
                menu = (min(f.quote_ceiling, max(f.floor, reference)),)
            elif support < p.condition_min_effective_rounds:
                menu = (min(f.quote_ceiling, max(f.floor, min(ask, deal))),)
            f.opening_candidates, f.pre_renovation_ask = menu, extra
            f.condition_audit["condition_max_effective_rounds"] = support

        def request():
            trial_key = (subject, q) if include_subject else None
            if trial_key not in comps.trials:
                rows = (*comps.rounds, *own) if include_subject else comps.rounds
                comps.trials[trial_key] = Trials(rows)
            return CurveRequest(prior, comps.trials[trial_key], q, candidates, f.floor,
                                f.quote_ceiling, self.markdown_factors)

        if not comps.rounds and not include_subject:
            finish(prior, 0.)
        elif key in comps.fits:
            finish(*comps.fits[key])
        elif batch is None:
            comps.fits[key] = request().fit(p)
            finish(*comps.fits[key])
        else:
            batch.queue(comps.fits, key, request, finish)


def condition_menu(ask, deal, quality, lower, upper, agreements, pricing, extra=None):
    clip = lambda v: min(upper, max(lower, v))
    d = clip(deal)
    spread, strength = pricing.condition_quote_spread, pricing.condition_upside_weight
    proposals = [ask, deal*(1-spread), deal, deal*(1+spread)]
    if extra is not None:
        proposals.append(extra)
    result = set()
    for p in map(clip, proposals):
        if p > d and strength > 0:
            threshold = (p+d)/2
            confirmations = {uid for uid, q, rent, rounds in agreements if abs(q-quality) <= 1
                             and rent >= threshold and rounds is not None and 1 <= rounds <= pricing.outcome_quick_match_rounds}
            m = len(confirmations)
            p = d + m/(m+strength)*(p-d)
        result.add(p)
    return tuple(sorted(result, key=lambda p: (abs(p-d), p)))
