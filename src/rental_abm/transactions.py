"""Validated, atomic economic state changes. No partial updates on rejected actions."""
from dataclasses import asdict
import math
from .decisions.valuation import annuity_payment
from .decisions.utility import income_budget
from .entities import Lease, RentalRecord, BuyoutIncomeStream, RenovationNotice
from .information import information_rng
from .maintenance import DEFAULT_RENOVATION_OPERATING_COST_RULE
from .opening_rent import exceeds_wait_limit
from .reserve import admit_reserve
from .renovations import renovation_eligible_month


class TransactionError(ValueError):
    pass


class Transactions:
    def __init__(self, city, policy, emit, monthly_discount_rate, payout_months, *,
                 withdrawal_rule="market_support", consumption=income_budget, vacancy_floor_months=6, vacancy_deadline_months=24,
                 renovation_tenancy="displace", renovation_notice_required=False, stabilized_withdrawal_rule="operating_loss",
                 withdrawal_cooldown_months=(6, 18), withdrawal_max_wait_months=6., seed=0,
                 full_renovation_targets=(4, 10), renovation_operating_cost_rule=DEFAULT_RENOVATION_OPERATING_COST_RULE,
                 check_lease_term=False):
        self.renovation_tenancy = renovation_tenancy
        self.renovation_notice_required = renovation_notice_required
        self.city, self.policy, self.emit = city, policy, emit
        self.monthly_discount_rate = monthly_discount_rate
        self.payout_months = payout_months
        self.vacancy_deadline_months = vacancy_deadline_months
        self.withdrawal_max_wait_months = withdrawal_max_wait_months
        self.withdrawal_cooldown_months = withdrawal_cooldown_months
        self.seed = seed
        self.full_renovation_targets = full_renovation_targets
        self.renovation_operating_cost_rule = renovation_operating_cost_rule
        self.vacancy_floor_months = vacancy_floor_months
        self.withdrawal_rule=withdrawal_rule
        self.stabilized_withdrawal_rule = stabilized_withdrawal_rule
        self.consumption = consumption
        self.check_lease_term = check_lease_term

    def affordable(self, tenant, rent, start, *, transfer=0., term=None):
        """Check each known income boundary strictly inside the binding contract."""
        if not math.isfinite(rent) or rent < 0:
            return False
        term = (self.policy.review_interval if term is None else term) if self.check_lease_term else 1
        end = start + term
        boundaries = {start}
        changes = [tenant.retirement_month]
        for stream in tenant.buyout_income_streams:
            changes.extend((stream.start_month, stream.end_month))
        if transfer:
            changes.append(start+self.payout_months)
        boundaries.update(t for t in changes if t is not None and start < t < end)
        extra = annuity_payment(transfer, self.payout_months, self.monthly_discount_rate) if transfer else 0.
        return all(self.consumption(tenant.income_at(t)+(extra if t < start+self.payout_months else 0.), rent)>0
                   for t in boundaries)

    def _check_move(self, tenant_id, destination_id, rent, transfer=0,
                    own_reservation=False, income_month=None, term=None):
        city = self.city
        if tenant_id not in city.tenants:
            raise TransactionError("tenant is not an active simulation agent")
        t = city.tenants[tenant_id]
        if not self.affordable(t, rent, city.month if income_month is None else income_month, transfer=transfer, term=term):
            raise TransactionError("destination rent must be nonnegative and leave a positive spending budget")
        if destination_id:
            if destination_id == t.apartment_id:
                raise TransactionError("destination is current apartment")
            a = city.apartments[destination_id]
            if not a.on_market or destination_id in city.leases or destination_id in city.renovation_notices or a.available_from > city.month:
                raise TransactionError("destination is unavailable")
            if destination_id in city.reserved_ids() and not own_reservation:
                raise TransactionError("destination is reserved")
            if not 0 <= rent <= self.policy.maximum_legal_rent(a, city.month, new_lease=True) + 1e-8:
                raise TransactionError("illegal destination rent")
            ceiling = self.policy.maximum_legal_rent(a, city.month, new_lease=True)
            floor = min(a.operating_cost, ceiling) if self.policy.regulated(a) else a.operating_cost
            if not own_reservation and rent + 1e-8 < floor:
                raise TransactionError("new rent is below maintenance cost without a binding legal cap")

    def _apply_move(self, tenant_id, destination_id, rent, *, transfer=0,
                    reason="move", immediate_source=False, initial_term=None, exit_status="migrated_out"):
        city = self.city
        t = city.tenants[tenant_id]
        source = t.apartment_id
        origin = source or city.displaced_sources.get(t.id)
        if destination_id is None:
            t.neighborhood_start_month = None
        elif origin is None or city.apartments[origin].neighborhood_id != city.apartments[destination_id].neighborhood_id:
            t.neighborhood_start_month = city.month
        elif t.neighborhood_start_month is None:
            t.neighborhood_start_month = city.leases[origin].start_month if origin in city.leases else city.month
        t.notice_listings = None
        if transfer > 0:
            t.buyout_income_streams.append(BuyoutIncomeStream(
                annuity_payment(transfer, self.payout_months, self.monthly_discount_rate),
                city.month, city.month + self.payout_months))
        if source:
            old = city.leases.pop(source)
            city.apartments[source].available_from = city.month if immediate_source else city.month + 1
            city.apartments[source].last_listing_month = None
            city.apartments[source].asking_rent = 0.0
            self.emit("lease_ended", tenant_id=t.id, apartment_id=source, rent=old.rent, reason=reason)
        t.apartment_id = destination_id
        t.status = "resident" if destination_id else exit_status
        if destination_id is None:
            t.departure_month = city.month
        if destination_id:
            a = city.apartments[destination_id]
            wait = None if a.listing_start_month is None else city.month - a.listing_start_month
            post = city.posted_rents.get(city.month, {}).get(a.id)
            if post is None:
                previous = city.posted_rents.get(city.month - 1, {}).get(a.id)
                if previous and previous.matched and previous.agreed_rent == rent:
                    post = previous
            legal = self.policy.maximum_legal_rent(a, city.month, new_lease=True)
            market_priced = reason != "renovation_return" and math.isinf(legal)
            a.opening_expected_wait = None
            a.floor_since_month = a.listing_start_month = a.last_listing_month = None
            review = city.month + initial_term if initial_term is not None else self.policy.next_review_after_turnover(a, city.month)
            # Honor a reserved quote if arrival coincides with the unit's review date.
            while review <= city.month:
                review += self.policy.review_interval
            a.last_rent = rent
            a.original_awaiting_first_lease = False
            if a.is_reserve and a.reserve_first_lease_month is None:
                a.reserve_first_lease_month = city.month
            a.next_review_month = review
            city.leases[a.id] = Lease(t.id, a.id, rent, city.month, review, market_priced=market_priced)
            record = RentalRecord(city.month, t.id, a.id, a.neighborhood_id, rent, a.quality,
                                  self.policy.regulated(a), wait, market_priced)
            if reason == "renovation_return":
                record.uncapped_agreement = False
            elif post is not None:
                record.agreement_month, record.agreement_quality = post.month, post.quality
                record.listing_spell_start = post.listing_start_month
                record.uncapped_agreement = not (post.cap_bound or (post.month == city.month and math.isclose(rent, legal)))
                start = post.listing_start_month
                if start is not None and start >= min(city.posted_rents):
                    record.exposed_rounds = sum(
                        previous.listing_start_month == start and (previous.matched is not None or month == post.month)
                        for month, posts in city.posted_rents.items() if max(1, start) <= month <= post.month
                        if (previous := posts.get(a.id)) is not None)
            city.leases[a.id].uncapped_at_signing = record.uncapped_agreement
            if initial_term is None:
                city.rental_history.append(record)
                self.emit("lease_started", **asdict(record), reason=reason)
            else:
                self.emit("initial_lease_started", **asdict(record), initial_term_months=initial_term,
                          next_review_month=review, reason=reason)
        displaced_source = city.displaced_sources.pop(t.id, None)
        self.emit("relocation", tenant_id=t.id, source_id=source or displaced_source, destination_id=destination_id,
                  reason=reason, immigration_source_id=t.immigration_source_id,
                  exit_status=exit_status if destination_id is None else None)

    def withdrawal_reentry_month(self, unit):
        """Use the same draw for a unit withdrawn in the same month across paired policies."""
        if unit.earliest_reentry_month is not None:
            return unit.earliest_reentry_month
        start = unit.withdrawn_month or 0  # Undated opening withdrawals start in month zero.
        bounds = self.withdrawal_cooldown_months
        if isinstance(bounds, int):  # Historical fixed-delay settings.
            return start + bounds
        lower, upper = bounds
        rng = information_rng(self.seed, "withdrawal-cooldown", unit.id, start)
        return start + int(rng.integers(lower, upper, endpoint=True))

    def in_withdrawal_cooldown(self, unit):
        return unit.withdrawn and self.city.month < self.withdrawal_reentry_month(unit)

    def withdraw_apartment(self, apartment_id, proposed_rent, reason, *, market_estimate=None, pricing_market_estimate=None,
                           expected_receipts_pv=None, expected_expenses_pv=None, required_profit_pv=None,
                           expected_wait=None):
        city = self.city
        a = city.apartments[apartment_id]
        regulated = self.policy.regulated(a)
        hurdle_test = required_profit_pv is not None
        wait_review = self.withdrawal_rule == "vacancy_wait_review"
        if a.id in city.reserved_ids():
            raise TransactionError("reserved quotes must be honored")
        if wait_review:
            if (a.id in city.leases or a.id in city.renovation_notices or
                    a.completed_vacant_months(city.month) < self.vacancy_deadline_months):
                raise TransactionError("withdrawal requires a complete uninterrupted vacancy spell")
            if expected_wait is None or not exceeds_wait_limit(expected_wait,self.withdrawal_max_wait_months):
                raise TransactionError("withdrawal requires an expected remaining wait above the limit")
        elif hurdle_test:
            if (a.reservation_profit_share is None or a.id in city.leases or a.id in city.renovation_notices
                    or not all(x is not None and math.isfinite(x) and x >= 0 for x in
                               (expected_receipts_pv, expected_expenses_pv, required_profit_pv))
                    or expected_receipts_pv - expected_expenses_pv >= required_profit_pv):
                raise TransactionError("reservation-profit withdrawal requires a vacant unit below its hurdle")
        elif regulated:
            if self.stabilized_withdrawal_rule == "exempt":
                raise TransactionError("stabilized apartment is exempt under this configuration")
            if a.id in city.leases or a.id in city.renovation_notices:
                raise TransactionError("stabilized withdrawal requires a vacant unit without a renovation commitment")
            if (not all(v is not None and math.isfinite(v) and v >= 0
                        for v in (expected_receipts_pv, expected_expenses_pv))
                    or expected_receipts_pv >= expected_expenses_pv):
                raise TransactionError("stabilized withdrawal requires a forecast operating loss")
        if not a.on_market:
            raise TransactionError("apartment is not on market")
        if not math.isfinite(proposed_rent) or proposed_rent < 0:
            raise TransactionError("withdrawal requires a finite nonnegative market quote")
        if a.id in city.leases and city.month < a.next_review_month:
            raise TransactionError("an occupied apartment can be withdrawn only at lease expiry")
        if not hurdle_test and not regulated and self.withdrawal_rule == "vacancy_duration" and (
                a.id in city.leases or a.listing_start_month is None or
                city.month - max(1,a.listing_start_month) < self.vacancy_deadline_months):
            raise TransactionError("withdrawal requires a complete uninterrupted vacancy spell")
        if not hurdle_test and not regulated and self.withdrawal_rule == "vacancy_clock" and (
                a.id in city.leases or a.floor_since_month is None or
                city.month - a.floor_since_month < self.vacancy_floor_months):
            raise TransactionError("withdrawal requires a completed vacant floor spell")
        if not hurdle_test and not regulated and self.withdrawal_rule=="market_support" and market_estimate is None:
            raise TransactionError("withdrawal requires a unit-specific market estimate")
        lease=city.leases.get(a.id)
        if market_estimate is not None and (not math.isfinite(market_estimate) or market_estimate < 0):
            raise TransactionError("withdrawal requires a finite nonnegative market estimate")
        if not wait_review and not hurdle_test and market_estimate is not None and not regulated:
            if market_estimate+1e-8>=a.operating_cost:
                raise TransactionError("withdrawal requires a below-cost unit-specific market estimate")
            if proposed_rent+1e-8>=a.operating_cost:
                raise TransactionError("withdrawal requires a below-cost proposed rent")
            if lease is not None and lease.rent+1e-8>=a.operating_cost:
                raise TransactionError("a cost-covering existing tenancy must receive a viable renewal offer")
        for deal in list(city.pending):
            if deal.source_id == a.id:
                self.cancel_buyout(deal, "source apartment withdrawn")
        for move in list(city.pending_moves):
            if move.source_id == a.id:
                self.cancel_move(move, "source apartment withdrawn")
        previous_asking_rent=a.asking_rent
        previous_contract_rent=lease.rent if lease else None
        lease = city.leases.pop(a.id, None)
        if lease:
            tenant = city.tenants[lease.tenant_id]
            if tenant.neighborhood_start_month is None:
                tenant.neighborhood_start_month = lease.start_month
            tenant.apartment_id = None
            tenant.status = "displaced"  # The registry requires a same-month search.
            city.displaced_sources[tenant.id] = a.id
            self.emit("lease_ended", tenant_id=tenant.id, apartment_id=a.id, rent=lease.rent,
                      reason="landlord_nonrenewal")
        a.opening_expected_wait = None
        a.floor_since_month = a.listing_start_month = None
        a.withdrawn_market_estimate = pricing_market_estimate
        a.withdrawn = True
        a.pre_renovation_ask = None
        a.withdrawn_month = city.month
        a.earliest_reentry_month = self.withdrawal_reentry_month(a)
        a.asking_rent = 0.0
        self.emit("apartment_withdrawn", apartment_id=a.id, landlord_id=a.owner_id,
                  occupied=lease is not None, tenant_id=lease.tenant_id if lease else None,
                  proposed_rent=proposed_rent, operating_cost=a.operating_cost,
                  market_estimate=market_estimate,
                  pricing_market_estimate=pricing_market_estimate,
                  market_minus_maintenance=market_estimate-a.operating_cost if market_estimate is not None else None,
                  previous_asking_rent=previous_asking_rent,previous_contract_rent=previous_contract_rent,
                  withdrawal_rule=self.withdrawal_rule if wait_review else (
                      "reservation_profit" if hurdle_test else ("stabilized_operating_loss" if regulated else self.withdrawal_rule)),
                  required_profit_pv=required_profit_pv, reservation_profit=a.reservation_profit,
                  **({"earliest_reentry_month": a.earliest_reentry_month}
                     if a.earliest_reentry_month > city.month else {}),
                  **(dict(expected_receipts_pv=expected_receipts_pv, expected_expenses_pv=expected_expenses_pv,
                          expected_operating_profit_pv=expected_receipts_pv-expected_expenses_pv) if not wait_review and (regulated or hurdle_test) else {}),
                  prospective_operating_profit=proposed_rent-a.operating_cost, reason=reason)

    def _check_renovation_target(self, apartment, target):
        if target is None:
            if apartment.requires_full_renovation:
                raise TransactionError("This apartment requires a full renovation")
        else:
            low, high = self.full_renovation_targets
            if not (math.isfinite(target) and low <= target <= high and target == int(target)
                    and target > apartment.quality and apartment.rentable_at(target)):
                raise TransactionError("invalid full renovation target")

    def _check_project_terms(self, unit, gain, cost, duration, cooldown, full_target, fixed_project):
        self._check_renovation_target(unit, full_target)
        if full_target is not None and not fixed_project:
            raise TransactionError("invalid full renovation target")
        eligible_from = renovation_eligible_month(unit, cooldown)
        if full_target is None and self.city.month < eligible_from:
            raise TransactionError("renovation eligibility date has not been reached")
        if not math.isfinite(cost) or cost < 0 or not math.isfinite(gain) or gain <= 0 or type(duration) is not int or duration < 1:
            raise TransactionError("invalid renovation invoice, gain or duration")
        return eligible_from

    def announce_renovation(self, apartment_id, gain, cost, duration, cooldown, *, full_target=None, pre_renovation_ask=None):
        city = self.city
        a = city.apartments[apartment_id]
        lease = city.leases[apartment_id]
        start = city.month + 1
        owner = city.landlords[a.owner_id]
        self._check_renovation_target(a, full_target)
        if (self.renovation_tenancy == "vacant_only" or lease.next_review_month != start
                or lease.renewal_notice_month is not None or apartment_id in city.renovation_notices
                or (full_target is None and start < renovation_eligible_month(a, cooldown)) or lease.tenant_id in city.committed_tenants()
                or not math.isfinite(cost) or not 0 <= cost <= owner.cash
                or not math.isfinite(gain) or gain <= 0 or type(duration) is not int or duration < 1):
            raise TransactionError("invalid occupied renovation commitment")
        owner.cash -= cost
        city.renovation_notices[apartment_id] = RenovationNotice(start, gain, duration, cost, full_target, pre_renovation_ask)
        self.emit("renovation_announced", apartment_id=a.id, landlord_id=owner.id, tenant_id=lease.tenant_id,
                  start_month=start, completion_month=start+duration, quality_gain=gain, escrow=cost,
                  cash_after=owner.cash)

    def start_renovation(self, apartment_id, gain, cost, duration, cooldown, *, full_target=None, fixed_project=False,
                         pre_renovation_ask=None, advance_move_tenant_id=None):
        city = self.city
        dormant = apartment_id in city.reserve_apartments
        a = city.reserve_apartments[apartment_id] if dormant else city.apartments[apartment_id]
        owner = city.landlords[a.owner_id]
        if self.in_withdrawal_cooldown(a):
            raise TransactionError("withdrawal cooldown must elapse before renovation can start")
        if a.is_reserve and not a.on_market and not fixed_project:
            raise TransactionError("Reserve unit must enter the rental market before renovation")
        if a.renovation_end_month is not None or a.id in city.reserved_ids():
            raise TransactionError("renovating or reserved units cannot start renovation")
        if a.id in city.leases and self.renovation_tenancy == "vacant_only":
            raise TransactionError("occupied units are protected from renovation")
        if a.id in city.leases and city.month < a.next_review_month:
            raise TransactionError("renovation cannot end an unexpired tenancy")
        eligible_from = self._check_project_terms(a, gain, cost, duration, cooldown, full_target, fixed_project)
        notice = city.renovation_notices.get(apartment_id)
        if self.renovation_notice_required and a.id in city.leases and notice is None:
            raise TransactionError("occupied renovation requires a funded notice before expiry")
        if notice is not None:
            pre_renovation_ask = notice.pre_renovation_ask
            if notice != RenovationNotice(city.month, gain, duration, cost, full_target, pre_renovation_ask):
                raise TransactionError("project differs from its funded renovation notice")
        if notice is None and owner.cash < cost:
            raise TransactionError("insufficient saved cash for renovation")
        if any(p.source_id == a.id for p in [*city.pending, *city.pending_moves]):
            raise TransactionError("pending commitments must be honored before renovation")
        # All validation precedes cash or lease mutation.
        a.renovation_target = full_target
        a.renovation_end_month = city.month + duration
        if dormant:
            admit_reserve(city, a, self.policy.review_interval)
            self.emit("reserve_activated", apartment_id=a.id, landlord_id=owner.id, neighborhood_id=a.neighborhood_id,
                      reason="renovation investment", reservation_profit=a.reservation_profit)
        elif a.withdrawn and fixed_project:
            self.emit("apartment_reentered", apartment_id=a.id, landlord_id=owner.id, reason="renovation investment")
        cash_before = owner.cash
        if notice is None:
            owner.cash -= cost
        else:
            del city.renovation_notices[apartment_id]
        lease = city.leases.pop(a.id, None)
        if lease:
            tenant = city.tenants[lease.tenant_id]
            if tenant.neighborhood_start_month is None:
                tenant.neighborhood_start_month = lease.start_month
            tenant.apartment_id = None
            tenant.status = "displaced"
            city.displaced_sources[tenant.id] = a.id
            self.emit("lease_ended", tenant_id=tenant.id, apartment_id=a.id,
                      rent=lease.rent, reason="renovation_nonrenewal")
        a.opening_expected_wait = None
        a.floor_since_month = a.listing_start_month = None
        a.withdrawn = False
        if fixed_project and not a.has_fixed_renovation_history:
            a.last_ordinary_renovation_month = a.last_renovation_month
            a.has_fixed_renovation_history = True
        if full_target is None:
            a.last_ordinary_renovation_month = city.month
        # Old pickled transactions predate this setting and billed only fixed-price projects.
        a.construction_cost_rule = getattr(self, "renovation_operating_cost_rule", "full" if fixed_project else "none")
        a.withdrawn_month = a.withdrawn_profit_pv = a.withdrawn_market_estimate = None
        a.earliest_reentry_month = None
        a.last_renovation_month = city.month
        a.pre_renovation_ask = pre_renovation_ask
        a.renovation_quality_gain = gain
        a.available_from = a.renovation_end_month
        a.asking_rent = 0.0
        a.last_listing_month = None
        self.emit("renovation_started", apartment_id=a.id, landlord_id=owner.id,
                  eligible_from_month=eligible_from,
                  cost=cost, cash_before=cash_before, cash_after=owner.cash,
                  paid_from_escrow=cost if notice is not None else 0.,
                  quality_gain=gain, current_quality=a.quality, full_target=full_target,
                  project_type="full" if full_target is not None else "incremental",
                  completion_month=a.renovation_end_month, occupied=lease is not None,
                  advance_move_tenant_id=advance_move_tenant_id,
                  tenant_id=lease.tenant_id if lease else None)

    def move(self, tenant_id, destination_id, rent, reason="voluntary"):
        if tenant_id in self.city.committed_tenants():
            raise TransactionError("tenant has a pending move")
        self._check_move(tenant_id, destination_id, rent)
        self._apply_move(tenant_id, destination_id, rent, reason=reason)

    def demographic_exit(self, tenant_id):
        for agreement in list(self.city.pending):
            if agreement.tenant_id == tenant_id:
                self.cancel_buyout(agreement, "demographic exit")
        for move in list(self.city.pending_moves):
            if move.tenant_id == tenant_id:
                self.cancel_move(move, "demographic exit")
        self._apply_move(tenant_id, None, None, reason="demographic_exit",
                         exit_status="demographic_exit", immediate_source=True)

    def price_out(self, tenant_id, reason):
        """End a tenancy without placing the household in suburban housing."""
        tenant = self.city.tenants[tenant_id]
        if tenant.status not in ("resident", "displaced") or tenant_id in self.city.committed_tenants():
            raise TransactionError("pricing out requires an uncommitted incumbent")
        self._apply_move(tenant_id, None, None, reason=reason, exit_status="priced_out")

    def renew(self, apartment_id, rent):
        city = self.city
        apartment = city.apartments[apartment_id]
        lease = city.leases[apartment_id]
        tenant = city.tenants[lease.tenant_id]
        if apartment.requires_full_renovation:
            raise TransactionError("A full renovation must finish before this apartment can be rented")
        ceiling = self.policy.maximum_legal_rent(apartment, city.month, new_lease=False)
        if (apartment_id in city.renovation_notices or
                (lease.renewal_notice_month is not None and rent != lease.offered_renewal_rent)):
            raise TransactionError("renewal conflicts with the notice given to this tenant")
        if not (lease.next_review_month <= city.month and 0 <= rent <= ceiling
                and self.affordable(tenant, rent, city.month)):
            raise TransactionError("renewal requires a due lease and a legal, affordable rent")
        old_rent = lease.rent
        tenant.notice_listings = None
        lease.rent = apartment.last_rent = rent
        lease.market_priced = math.isinf(ceiling)
        lease.renewal_notice_month = lease.offered_renewal_rent = None
        lease.next_review_month = apartment.next_review_month = city.month + self.policy.review_interval
        regulated = self.policy.regulated(apartment)
        city.renewal_history.append(RentalRecord(city.month, tenant.id, apartment_id,
                                                 apartment.neighborhood_id, rent, apartment.quality, regulated,
                                                 market_priced=lease.market_priced))
        self.emit("rent_review", apartment_id=apartment_id, tenant_id=tenant.id,
                  old_rent=old_rent, rent=rent, occupied=True, regulated=regulated,
                  operating_cost=apartment.operating_cost, legal_ceiling=ceiling,
                  cost_floor_exception=ceiling < apartment.operating_cost)

    def start_initial_lease(self, tenant_id, destination_id, rent, term):
        if self.city.month != 0 or self.city.tenants[tenant_id].apartment_id is not None:
            raise TransactionError("initial matching requires an unhoused tenant in month zero")
        if isinstance(term, bool) or not isinstance(term, int) or not 1 <= term <= 12:
            raise TransactionError("initial lease term must be an integer from 1 through 12")
        if destination_id is None or tenant_id in self.city.committed_tenants():
            raise TransactionError("initial lease requires an available city apartment")
        self._check_move(tenant_id, destination_id, rent, term=term)
        self._apply_move(tenant_id, destination_id, rent, reason="initial_matching", initial_term=term)

    def reassign_initial_lease(self, tenant_id, destination_id, rent, *, reason="initial_price_discovery"):
        city=self.city
        t=city.tenants[tenant_id]
        if city.month!=0 or t.apartment_id is None or city.initialization_complete:
            raise TransactionError("initial reassignment requires an unsettled month-zero lease")
        source=t.apartment_id
        previous=city.leases[source]
        self._check_move(tenant_id,destination_id,rent,term=previous.next_review_month)
        self._apply_move(tenant_id,destination_id,rent,reason=reason,
                         immediate_source=True,initial_term=previous.next_review_month)
        source_unit = city.apartments[source]
        # A tentative assignment abandoned before month zero clears never took effect.
        if source_unit.last_charged_rent is None:
            source_unit.original_awaiting_first_lease = True
        city.post_listing(source_unit, previous.rent, legal_ceiling=self.policy.maximum_legal_rent(source_unit,0,new_lease=True))

    def decline_initial_lease(self, tenant_id):
        """Release a tentative month-zero home before selecting another resident."""
        city=self.city
        if city.month!=0 or city.initialization_complete:
            raise TransactionError("only unsettled initial leases can be declined")
        tenant=city.tenants[tenant_id]
        source=tenant.apartment_id
        if source is not None:
            lease=city.leases.pop(source)
            apartment=city.apartments[source]
            if apartment.last_charged_rent is None:
                apartment.original_awaiting_first_lease = True
            city.post_listing(apartment, lease.rent, legal_ceiling=self.policy.maximum_legal_rent(apartment,0,new_lease=True))
            apartment.available_from=0
            self.emit("lease_ended",tenant_id=tenant_id,apartment_id=source,rent=lease.rent,reason="initial_city_choice_declined")
        tenant.apartment_id=None
        tenant.neighborhood_start_month = None
        tenant.notice_listings = None
        tenant.status="entry_rejected"
        tenant.departure_month=0
        self.emit("initial_candidate_declined",tenant_id=tenant_id,apartment_id=source,
                  demographic_group=tenant.demographic_group,base_income=tenant.income)

    def schedule_buyout(self, deal):
        city = self.city
        t = city.tenants[deal.tenant_id]
        a = city.apartments[deal.source_id]
        owner = city.landlords[a.owner_id]
        if t.apartment_id != a.id or not self.policy.buyout_allowed(a):
            raise TransactionError("source is not eligible")
        if deal.execute_month != city.month + 1 or a.next_review_month != deal.execute_month:
            raise TransactionError("buyout must execute at next month's review")
        if t.id in city.committed_tenants():
            raise TransactionError("tenant already committed")
        if not (0 <= deal.ask <= deal.payment <= deal.bid and deal.bid > deal.ask):
            raise TransactionError("invalid bargaining interval")
        if abs(deal.escrow - deal.payment - deal.turnover_cost) > 1e-7 or owner.cash < deal.escrow:
            raise TransactionError("insufficient landlord funds or incorrect escrow")
        self._check_move(t.id, deal.destination_id, deal.destination_rent,
                         transfer=deal.payment, income_month=deal.execute_month)
        # Commit only after every precondition has passed.
        owner.cash -= deal.escrow
        city.pending.append(deal)
        self.emit("buyout_scheduled", **asdict(deal), landlord_id=owner.id)

    def cancel_buyout(self, deal, reason):
        owner = self.city.landlords[self.city.apartments[deal.source_id].owner_id]
        owner.cash += deal.escrow
        self.city.pending.remove(deal)
        self.emit("buyout_cancelled", tenant_id=deal.tenant_id, source_id=deal.source_id,
                  escrow_refunded=deal.escrow, reason=reason)

    def execute_buyout(self, deal):
        city = self.city
        if deal not in city.pending or deal.execute_month != city.month:
            raise TransactionError("agreement is not due")
        if city.tenants[deal.tenant_id].apartment_id != deal.source_id:
            raise TransactionError("source tenancy changed")
        self._check_move(deal.tenant_id, deal.destination_id, deal.destination_rent,
                         transfer=deal.payment, own_reservation=True)
        self._apply_move(deal.tenant_id, deal.destination_id, deal.destination_rent,
                         transfer=deal.payment, reason="buyout",
                         immediate_source=True)
        city.pending.remove(deal)
        self._emit_buyout_completed(deal)

    def check_expiry_buyout(self, deal, *, project=None, cooldown=0, fixed_project=False):
        city = self.city
        tenant = city.tenants[deal.tenant_id]
        apartment = city.apartments[deal.source_id]
        owner = city.landlords[apartment.owner_id]
        if (tenant.apartment_id != apartment.id or not self.policy.buyout_allowed(apartment)
                or apartment.next_review_month != city.month or deal.execute_month != city.month
                or tenant.id in city.committed_tenants()):
            raise TransactionError("buyout requires an uncommitted tenant at lease expiry")
        if not (0 <= deal.ask <= deal.payment <= deal.bid and deal.bid > deal.ask):
            raise TransactionError("invalid bargaining interval")
        invoice = project.cost if project else 0.
        if abs(deal.escrow - deal.payment - deal.turnover_cost) > 1e-7 or owner.cash < deal.escrow + invoice:
            raise TransactionError("insufficient landlord funds or incorrect total cost")
        if project:
            # Validate both legs before releasing cash or terminating a protected lease.
            if (apartment.renovation_end_month is not None or apartment.id in city.renovation_notices
                    or apartment.id in city.committed_unit_ids() or self.in_withdrawal_cooldown(apartment)):
                raise TransactionError("buyout source is already committed")
            self._check_project_terms(apartment, project.gain, invoice, project.duration, cooldown,
                                      project.full_target, fixed_project)
        self._check_move(tenant.id, deal.destination_id, deal.destination_rent, transfer=deal.payment)
        return owner

    def complete_expiry_buyout(self, deal, *, project=None, cooldown=0, fixed_project=False, pre_renovation_ask=None):
        owner = self.check_expiry_buyout(deal, project=project, cooldown=cooldown, fixed_project=fixed_project)
        invoice = project.cost if project else 0.
        # Group the subtraction the same way as the affordability comparison so
        # a fully funded project can spend the owner's last fractional cent.
        remaining = owner.cash - (deal.escrow + invoice)
        owner.cash = remaining + invoice
        self._apply_move(deal.tenant_id, deal.destination_id, deal.destination_rent, transfer=deal.payment, reason="buyout")
        self._emit_buyout_completed(deal)
        if project:
            self.start_renovation(deal.source_id, project.gain, invoice, project.duration, cooldown,
                                  full_target=project.full_target, fixed_project=fixed_project,
                                  pre_renovation_ask=pre_renovation_ask)
            owner.cash = remaining

    def _emit_buyout_completed(self, deal):
        city = self.city
        self.emit("buyout_completed", **asdict(deal),
                  monthly_income_added=annuity_payment(deal.payment, self.payout_months, self.monthly_discount_rate),
                  annuity_income=city.tenants[deal.tenant_id].annuity_income_at(city.month),
                  income_stream_start_month=city.month, income_stream_end_month=city.month+self.payout_months,
                  landlord_id=city.apartments[deal.source_id].owner_id)

    def schedule_move(self, move):
        city = self.city
        tenant = city.tenants[move.tenant_id]
        if tenant.apartment_id != move.source_id or move.source_id not in city.leases:
            raise TransactionError("source tenancy changed")
        if move.execute_month != city.month + 1:
            raise TransactionError("move must execute next month")
        if tenant.id in city.committed_tenants():
            raise TransactionError("tenant already committed")
        self._check_move(tenant.id, move.destination_id, move.destination_rent,
                         income_month=move.execute_month)
        city.pending_moves.append(move)
        self.emit("move_scheduled", **asdict(move))

    def cancel_move(self, move, reason):
        self.city.pending_moves.remove(move)
        fields = asdict(move)
        fields["reason"] = reason
        self.emit("move_cancelled", **fields)

    def execute_move(self, move):
        city = self.city
        if move not in city.pending_moves or move.execute_month != city.month:
            raise TransactionError("move is not due")
        if city.tenants[move.tenant_id].apartment_id != move.source_id:
            raise TransactionError("source tenancy changed")
        self._check_move(move.tenant_id, move.destination_id, move.destination_rent,
                         own_reservation=True)
        self._apply_move(move.tenant_id, move.destination_id, move.destination_rent,
                         reason=move.reason)
        city.pending_moves.remove(move)
        self.emit("move_completed", **asdict(move))
