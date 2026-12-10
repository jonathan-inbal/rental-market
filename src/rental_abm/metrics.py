"""Rent means are arithmetic, lease-weighted means; vacant units never enter them."""
import math
from statistics import mean, median
from .commuting import commute_minutes


def average(values):
    values = list(values)
    return mean(values) if values else None


def monthly_metrics(city, policy, scenario, events, flows):
    leases = list(city.leases.values())
    regulated = [l for l in leases if policy.regulated(city.apartments[l.apartment_id])]
    unregulated = [l for l in leases if not policy.regulated(city.apartments[l.apartment_id])]
    new = [r for r in city.rental_history if r.month == city.month]
    completed = [ev for ev in events if ev["event"] == "buyout_completed"]
    relocations = [ev for ev in events if ev["event"] == "relocation"]
    income = sum(l.rent for l in leases)
    operating = sum(a.operating_cost for a in city.apartments.values() if a.upkeep_due)
    withdrawn = sum(a.withdrawn for a in city.apartments.values())
    renovating = sum(a.state == "renovating" for a in city.apartments.values())
    renovation_costs = sum(ev["cost"] for ev in events if ev["event"] == "renovation_started")
    active = len(city.apartments) - withdrawn - renovating
    market_vacancies = active - len(leases)
    quality_by_type = {True: [], False: []}
    for apartment in city.apartments.values():
        quality_by_type[policy.regulated(apartment)].append(apartment.quality)
    return dict(
        month=city.month, scenario=scenario, apartment_count=len(city.apartments),
        physical_apartment_count=len(city.apartments) + len(city.reserve_apartments),
        unactivated_reserve_count=len(city.reserve_apartments),
        reserve_activations=sum(ev["event"] == "reserve_activated" for ev in events),
        activated_reserve_count=sum(a.reserve_first_entry_month is not None for a in city.apartments.values()),
        occupied_count=len(leases), vacancy_count=len(city.apartments) - len(leases),
        vacancy_rate=1 - len(leases) / len(city.apartments) if city.apartments else None,
        withdrawn_count=withdrawn, renovating_count=renovating, active_apartment_count=active,
        renovation_costs=renovation_costs,
        renovation_displacements=sum(ev["event"] == "renovation_started" and ev.get("occupied", False) for ev in events),
        demographic_exits=sum(ev.get("exit_status") == "demographic_exit" for ev in relocations),
        no_deal_voluntary_moves=sum(ev["event"] == "buyout_no_deal_choice" and ev["would_move"] for ev in events),
        renovations_started=sum(ev["event"] == "renovation_started" for ev in events),
        renovations_completed=sum(ev["event"] == "renovation_completed" for ev in events),
        average_quality=average(a.quality for a in city.apartments.values()),
        average_quality_stabilized=average(quality_by_type[True]),
        average_quality_unregulated=average(quality_by_type[False]),
        market_vacancy_count=market_vacancies,
        market_vacancy_rate=market_vacancies/active if active else None,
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
        priced_out_unseen=sum(ev.get("cause") == "affordable_listing_unseen" for ev in events),
        priced_out_no_listing=sum(ev.get("cause") == "no_affordable_listing" for ev in events),
        priced_out_forecast=sum(ev.get("cause") == "affordable_visible_forecast_infeasible" for ev in events),
        forced_exits=sum(ev["reason"] in ("forced_exit", "withdrawal_exit", "nonrenewal_exit", "renovation_exit") for ev in relocations),
        forced_moves=sum(ev["reason"] in ("forced_move", "withdrawal_move", "nonrenewal_move", "renovation_move") for ev in relocations),
        occupied_withdrawals=sum(ev["event"] == "apartment_withdrawn" and ev.get("occupied", False) for ev in events),
        resident_count=sum(t.status == "resident" for t in city.tenants.values()),
        migrated_out_count=sum(a["tenant"]["status"] == "migrated_out" for a in city.archived_tenants.values()),
        priced_out_count=sum(a["tenant"]["status"] == "priced_out" for a in city.archived_tenants.values()),
        rejected_entrant_count=sum(a["tenant"]["status"] == "entry_rejected" for a in city.archived_tenants.values()),
        archived_household_count=len(city.archived_tenants),
        prospect_count=sum(t.status == "prospect" for t in city.tenants.values()),
        household_count=len(city.tenants),
        city_mean_income=city.current_mean_income,
        mean_attachment_utility_bonus=average(f.get("attachment_utility_bonus",0.0) for f in flows.values()),
        mean_neighborhood_attachment_utility_bonus=average(f.get("neighborhood_attachment_utility_bonus",0.0) for f in flows.values()),
        mean_coethnic_utility_bonus=average(f.get("coethnic_utility_bonus",0.0) for f in flows.values()),
        mean_commute_minutes=average(commute_minutes(city,city.tenants[l.tenant_id],l.apartment_id) for l in leases),
        mean_commute_utility_penalty=average(f.get("commute_utility_penalty",0.0) for f in flows.values()),
        immigration_candidates=sum(ev["event"] == "immigrant_spawned" for ev in events),
        immigrant_entries=sum(ev["reason"] == "entry" and ev.get("immigration_source_id") is not None for ev in relocations),
        immigrant_rejections=sum(ev["event"] == "entry_declined" and ev.get("immigration_source_id") is not None for ev in events),
        immigration_carry=city.immigration_carry,
        immigration_base_population=len(city.immigration_templates),
        buyouts_scheduled=sum(ev["event"] == "buyout_scheduled" for ev in events),
        buyouts_completed=len(completed),
        buyout_payments=sum(ev["payment"] for ev in completed),
        gross_rental_income=income, operating_costs=operating,
        operating_profit=income - operating,
        mean_base_income=average(city.tenants[l.tenant_id].base_income_at(city.month) for l in leases),
        mean_unit_maintenance=average(a.operating_cost for a in city.apartments.values()),
        occupied_below_maintenance_count=sum(l.rent < city.apartments[l.apartment_id].operating_cost for l in leases),
        potential_maintenance_cost=sum(a.operating_cost for a in city.apartments.values()),
        reentries=sum(ev["event"] == "apartment_reentered" for ev in events),
        turnover_costs=sum(ev["turnover_cost"] for ev in completed),
        profit_after_buyouts=income - operating - sum(ev["payment"] + ev["turnover_cost"] for ev in completed),
        profit_after_investment=income-operating-renovation_costs-sum(ev["payment"]+ev["turnover_cost"] for ev in completed),
        landlord_cash=sum(l.cash for l in city.landlords.values()),
        escrow_balance=sum(p.escrow for p in city.pending) + sum(n.cost for n in city.renovation_notices.values()),
        resident_annuity_income=sum(t.annuity_income_at(city.month) for t in city.tenants.values() if t.status == "resident"),
        total_annuity_income=sum(t.annuity_income_at(city.month) for t in city.tenants.values()),
        monthly_annuity_income_added=sum(ev["monthly_income_added"] for ev in completed),
        monthly_annuity_income_expired=sum(ev["monthly_income_removed"] for ev in events if ev["event"] == "buyout_income_expired"),
        mean_monthly_tenant_utility=average(f["utility"] for tid, f in flows.items()
                                          if city.tenants[tid].status == "resident"
                                          and math.isfinite(f["utility"])),
    )
