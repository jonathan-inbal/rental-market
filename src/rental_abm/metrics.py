"""Rent means are arithmetic, lease-weighted means; vacant units never enter them."""
import math
from collections import Counter, defaultdict
from statistics import mean, median
from .commuting import commute_minutes
from .config import DEFAULT_WITHDRAWN_MONTHLY_COST


def average(values):
    values = list(values)
    return mean(values) if values else None


def monthly_metrics(city, policy, scenario, events, flows, *, withdrawn_monthly_cost=DEFAULT_WITHDRAWN_MONTHLY_COST, tax_rate=0.):
    leases = list(city.leases.values())
    regulated = [l for l in leases if policy.regulated(city.apartments[l.apartment_id])]
    unregulated = [l for l in leases if not policy.regulated(city.apartments[l.apartment_id])]
    new = [r for r in city.rental_history if r.month == city.month]
    by_event = defaultdict(list)
    causes = Counter()
    for event in events:
        by_event[event["event"]].append(event)
        if isinstance(cause := event.get("cause"), str):
            causes[cause] += 1
    completed = by_event["buyout_completed"]
    relocations = by_event["relocation"]
    construction = by_event["renovation_started"]
    departed = Counter(a["tenant"]["status"] for a in city.archived_tenants.values())
    income = sum(l.rent for l in leases)
    withdrawn = sum(a.state == "withdrawn" for a in city.apartments.values())
    withdrawn_costs = withdrawn_monthly_cost * withdrawn
    operating = sum(a.rental_operating_bill(tax_rate) for a in city.apartments.values()) + withdrawn_costs
    renovating = sum(a.state == "renovating" for a in city.apartments.values())
    renovation_costs = sum(ev["cost"] for ev in construction)
    buyout_and_turnover_costs = sum(ev["payment"] + ev["turnover_cost"] for ev in completed)
    active = len(city.apartments) - withdrawn - renovating
    market_vacancies = active - len(leases)
    quality_by_type = {True: [], False: []}
    original_quality, reserve_quality = [], []
    active_by_type = {True: 0, False: 0}
    for apartment in city.apartments.values():
        kind = policy.regulated(apartment)
        quality_by_type[kind].append(apartment.quality)
        cohort = reserve_quality if apartment.is_reserve else original_quality
        cohort.append(apartment.quality)
        if apartment.on_market:
            active_by_type[kind] += 1
    listed = sum(unit.last_listing_month is not None for unit in city.available())
    vacancy_by_type = {}
    for kind, name, occupied in ((True, "stabilized", len(regulated)), (False, "unregulated", len(unregulated))):
        stock = active_by_type[kind]
        vacant = stock - occupied
        vacancy_by_type[f"active_apartment_count_{name}"] = stock
        vacancy_by_type[f"market_vacancy_count_{name}"] = vacant
        vacancy_by_type[f"market_vacancy_rate_{name}"] = vacant / stock if stock else None
        vacancy_by_type[f"physical_active_vacancy_rate_{name}"] = vacant / stock if stock else None
    return dict(
        month=city.month, scenario=scenario, apartment_count=len(city.apartments),
        physical_apartment_count=len(city.apartments) + len(city.reserve_apartments),
        unactivated_reserve_count=len(city.reserve_apartments),
        reserve_activations=len(by_event["reserve_activated"]),
        activated_reserve_count=len(reserve_quality), original_apartment_count=len(original_quality),
        occupied_count=len(leases), vacancy_count=len(city.apartments) - len(leases),
        vacancy_rate=1 - len(leases) / len(city.apartments) if city.apartments else None,
        withdrawn_count=withdrawn, renovating_count=renovating, active_apartment_count=active,
        renovation_costs=renovation_costs,
        renovation_displacements=sum(bool(ev.get("occupied") or ev.get("advance_move_tenant_id"))
                                     for ev in construction),
        demographic_exits=sum(ev.get("exit_status") == "demographic_exit" for ev in relocations),
        no_deal_voluntary_moves=sum(ev["would_move"] for ev in by_event["buyout_no_deal_choice"]),
        renovations_started=len(construction),
        renovations_completed=len(by_event["renovation_completed"]),
        average_quality=average(a.quality for a in city.apartments.values()),
        average_quality_stabilized=average(quality_by_type[True]),
        average_quality_unregulated=average(quality_by_type[False]),
        admitted_apartment_count_stabilized=len(quality_by_type[True]),
        admitted_apartment_count_unregulated=len(quality_by_type[False]),
        average_quality_original=average(original_quality),
        average_quality_occupied=average(city.apartments[l.apartment_id].quality for l in leases),
        average_quality_admitted_reserve=average(reserve_quality),
        listed_available_vacancy_rate=listed/(listed+len(leases)) if listed+len(leases) else None,
        physical_active_vacancy_rate=market_vacancies/active if active else None,
        admitted_stock_unoccupied_rate=1-len(leases)/len(city.apartments) if city.apartments else None,
        market_vacancy_count=market_vacancies,
        market_vacancy_rate=market_vacancies/active if active else None,
        **vacancy_by_type,
        reserved_vacancy_count=len(city.reserved_ids()),
        new_lease_count=len(new),
        market_rent=average(r.rent for r in new),
        new_lease_stabilized_rent=average(r.rent for r in new if r.regulated),
        new_lease_unregulated_rent=average(r.rent for r in new if not r.regulated),
        stabilized_lease_count=len(regulated), unregulated_lease_count=len(unregulated),
        avg_rent_stabilized=average(l.rent for l in regulated),
        avg_rent_unregulated=average(l.rent for l in unregulated),
        median_rent_unregulated=median(l.rent for l in unregulated) if unregulated else None,
        avg_rent_overall=average(l.rent for l in leases),
        avg_rent_burden=average(l.rent / city.tenants[l.tenant_id].income_at(city.month) for l in leases),
        moves_within_city=sum(bool(ev["source_id"] and ev["destination_id"]) for ev in relocations),
        entries=sum(not ev["source_id"] and bool(ev["destination_id"]) for ev in relocations),
        exits=sum(bool(ev["source_id"]) and not ev["destination_id"] and ev.get("exit_status") != "demographic_exit" for ev in relocations),
        suburbs_exits=sum(ev.get("exit_status") == "migrated_out" for ev in relocations),
        priced_out_exits=sum(ev.get("exit_status") == "priced_out" for ev in relocations),
        priced_out_applicants=sum(ev.get("status") == "priced_out" for ev in by_event["entry_declined"]),
        priced_out_unseen=causes["affordable_listing_unseen"],
        priced_out_no_listing=causes["no_affordable_listing"],
        priced_out_forecast=causes["affordable_visible_forecast_infeasible"],
        forced_exits=sum(ev["reason"] in ("forced_exit", "withdrawal_exit", "nonrenewal_exit", "renovation_exit") for ev in relocations),
        forced_moves=sum(ev["reason"] in ("forced_move", "withdrawal_move", "nonrenewal_move", "renovation_move") for ev in relocations),
        occupied_withdrawals=sum(ev.get("occupied", False) for ev in by_event["apartment_withdrawn"]),
        resident_count=sum(t.status == "resident" for t in city.tenants.values()),
        migrated_out_count=departed["migrated_out"],
        priced_out_count=departed["priced_out"],
        rejected_entrant_count=departed["entry_rejected"],
        archived_household_count=len(city.archived_tenants),
        prospect_count=sum(t.status == "prospect" for t in city.tenants.values()),
        household_count=len(city.tenants),
        city_mean_income=city.current_mean_income,
        mean_attachment_utility_bonus=average(f.get("attachment_utility_bonus",0.0) for f in flows.values()),
        mean_neighborhood_attachment_utility_bonus=average(f.get("neighborhood_attachment_utility_bonus",0.0) for f in flows.values()),
        mean_coethnic_utility_bonus=average(f.get("coethnic_utility_bonus",0.0) for f in flows.values()),
        mean_commute_minutes=average(commute_minutes(city,city.tenants[l.tenant_id],l.apartment_id) for l in leases),
        mean_commute_utility_penalty=average(f.get("commute_utility_penalty",0.0) for f in flows.values()),
        immigration_candidates=len(by_event["immigrant_spawned"]),
        immigrant_entries=sum(ev["reason"] == "entry" and ev.get("immigration_source_id") is not None for ev in relocations),
        immigrant_rejections=sum(ev.get("immigration_source_id") is not None for ev in by_event["entry_declined"]),
        immigration_carry=city.immigration_carry,
        immigration_base_population=len(city.immigration_templates),
        buyouts_scheduled=len(by_event["buyout_scheduled"]),
        buyouts_completed=len(completed),
        buyout_payments=sum(ev["payment"] for ev in completed),
        gross_rental_income=income, operating_costs=operating, withdrawn_costs=withdrawn_costs,
        operating_profit=income - operating,
        mean_base_income=average(city.tenants[l.tenant_id].base_income_at(city.month) for l in leases),
        mean_unit_maintenance=average(a.operating_cost for a in city.apartments.values()),
        occupied_below_maintenance_count=sum(l.rent < city.apartments[l.apartment_id].operating_cost for l in leases),
        potential_maintenance_cost=sum(a.operating_cost for a in city.apartments.values()),
        reentries=len(by_event["apartment_reentered"]),
        turnover_costs=sum(ev["turnover_cost"] for ev in completed),
        profit_after_buyouts=income - operating - buyout_and_turnover_costs,
        profit_after_investment=income-operating-renovation_costs-buyout_and_turnover_costs,
        landlord_cash=sum(l.cash for l in city.landlords.values()),
        escrow_balance=sum(p.escrow for p in city.pending) + sum(n.cost for n in city.renovation_notices.values()),
        resident_annuity_income=sum(t.annuity_income_at(city.month) for t in city.tenants.values() if t.status == "resident"),
        total_annuity_income=sum(t.annuity_income_at(city.month) for t in city.tenants.values()),
        monthly_annuity_income_added=sum(ev["monthly_income_added"] for ev in completed),
        monthly_annuity_income_expired=sum(ev["monthly_income_removed"] for ev in by_event["buyout_income_expired"]),
        mean_monthly_tenant_utility=average(f["utility"] for tid, f in flows.items()
                                          if city.tenants[tid].status == "resident"
                                          and math.isfinite(f["utility"])),
    )
