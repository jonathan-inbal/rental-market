"""Paired price discovery with known demand, equal costs and no initial quality premium."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit
from scipy.stats import t as student

from condition_city import ROOT, condition_config
from run_experiments import worker_thread_defaults
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config
from rental_abm.entities import Apartment, City, ExpiryOutcome, Landlord, Lease, Neighborhood, RentalRecord, Tenant
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.landlord_profit import scheduled_asks
from rental_abm.listing_outcomes import settle_listing_round
from rental_abm.opening_rent import posted_opening_rent
from rental_abm.policies import make_policy
from rental_abm.storage import create_output_directory, write_json
from rental_abm.transactions import Transactions


def demand(price, grade, quality_sensitive):
    # $1,800 at grade 7 and $1,500 at grade 5 have the same success probability
    # in the sensitive arm. Neither price schedule is revealed to the owner.
    reference = 1800. if quality_sensitive and grade == 7 else 1500.
    return expit(-.65-14*np.log(price/reference))


def matched_waits(quote, lower, upper, grade, sensitive, shocks, pricing):
    # Paired interventions on this very opening. Competing demand and every
    # monthly shock are common. No match by the 12th opportunity counts as 12.
    waits = []
    for multiplier in (.95, 1.05):
        price = np.clip(quote*multiplier, lower, upper)
        path = scheduled_asks(price, lower, pricing.vacancy_discount_rate, 6, np.arange(12),
                              milestones=pricing.markdown_milestones)
        hits = np.flatnonzero(shocks < demand(path, grade, sensitive))
        waits.append(int(hits[0]) if len(hits) else 12)
    return waits


def market(seed, sensitive, guard, months):
    cfg = load_config(DEFAULT_CONFIG_PATH)
    cfg = condition_config(replace(cfg, run=replace(cfg.run, seed=seed, scenario="free_market",
        initial_rent_condition_premium=0.), economy=replace(cfg.economy, degradation_enabled=False)), guard)
    cfg.validate()
    n = 32
    streams = np.random.SeedSequence(seed).spawn(4)
    terms = np.random.default_rng(streams[0]).integers(1, 13, n//2)
    trials, renew = [np.random.default_rng(s).random((months+1,n)) for s in streams[1:3]]
    probes = np.random.default_rng(streams[3]).random((months+1,n,12))
    owners = {f"L{i}": Landlord(f"L{i}", 0., information_score=.5) for i in range(4)}
    city = City({}, owners, {}, {"N": Neighborhood("N", 1500., {})}, opening_stock_basis=(6.,750.))
    policy = make_policy("free_market", 0.)
    app = LandlordAppraisal(cfg, city, policy)
    tx = Transactions(city, policy, lambda *a, **kw: None, cfg.economy.monthly_discount_rate, 240)
    for i in range(n):
        uid, tid, owner, q = f"U{i:02}", f"T{i}", owners[f"L{(i//2)%4}"], 5+2*(i%2)
        owner.apartment_ids.append(uid)
        city.apartments[uid] = Apartment(uid, owner.id, "N", q, 750., False, 1500., int(terms[i//2]))
        city.leases[uid] = Lease(tid, uid, 1500., 0, int(terms[i//2]), market_priced=True)
        city.tenants[tid] = Tenant(tid, 15000., .5, {}, uid, status="resident")
        city.initial_market_rents.append(RentalRecord(0, tid, uid, "N", 1500., q, False, market_priced=True))
    listings = []
    for month in range(1, months+1):
        city.month = month
        for uid, lease in list(city.leases.items()):
            if lease.next_review_month != month:
                continue
            stays = bool(renew[month, int(uid[1:])] < .4)
            city.expiry_history.append(ExpiryOutcome(month, uid, False, stays))
            if stays:
                lease.next_review_month += 12  # The fixture holds incumbent rent fixed.
            else:
                tx.move(lease.tenant_id, None, 0.)
        app.begin_month()
        available = city.available()
        for unit in available:
            f = app.forecast(unit)
            if f.floor > f.quote_ceiling:
                continue
            fresh = unit.last_listing_month is None
            if fresh:
                target = f.fresh_asking_rent
                price = posted_opening_rent(seed, unit.id, month, target, f.floor, f.quote_ceiling,
                                            cfg.pricing.opening_listing_error_rate)
                unit.listing_start_month = month
            else:
                price, _, _ = app.continuing_quote(unit)
                target = None
            city.post_listing(unit, price)
            i = int(unit.id[1:])
            success = trials[month,i] < demand(price, unit.quality, sensitive)
            if month > 120:
                low, high = matched_waits(price, f.floor, f.quote_ceiling, unit.quality, sensitive,
                    probes[month,i], cfg.pricing) if fresh else (None, None)
                listings.append(dict(month=month, uid=unit.id, grade=unit.quality, fresh=fresh, ask=price,
                    planned=target, signed=bool(success), probability=float(f.vacancy_demand.probability(price)),
                    low_wait=low, high_wait=high, at_floor=bool(np.isclose(price,f.floor))))
        observations = app.beliefs.observe()
        for unit in available:
            if unit.last_listing_month != month:
                continue
            if trials[month, int(unit.id[1:])] < demand(unit.asking_rent, unit.quality, sensitive):
                tid = f"T{month}_{unit.id}"
                city.tenants[tid] = Tenant(tid, 15000., .5, {})
                tx.move(tid, unit.id, unit.asking_rent)
        settle_listing_round(city)
        list(app.beliefs.settle(observations))
        # Use the production history windows. Withdrawal and construction are
        # deliberately absent in this fixed-supply, fixed-condition fixture.
        city.posted_rents.pop(month-max(cfg.pricing.own_listing_memory_months, cfg.pricing.listing_history_months)-1, None)
    return pd.DataFrame(listings).assign(seed=seed, demand="quality-sensitive" if sensitive else "equal", guard=guard)


def estimates(series):
    avg, n = series.mean(), series.count()
    half = student.ppf(.975, n-1)*series.sem() if n > 1 else np.nan
    return avg, avg-half, avg+half


def report(folder, data):
    by = ["seed","demand","guard"]
    signed = data.loc[data.signed].groupby(by+["grade"]).ask.mean().unstack()
    seeds = signed.rename(columns={5:"rent_q5", 7:"rent_q7"}).assign(premium=signed[7]-signed[5])
    seeds["extra_wait_high_vs_low"] = (data.high_wait-data.low_wait).groupby([data[k] for k in by]).mean()
    seeds.to_csv(folder/"by_seed.csv")
    rows = []
    for (demand_rule,guard), group in seeds.groupby(["demand","guard"]):
        average, low, high = estimates(group.premium)
        rows.append(dict(demand=demand_rule, guard=guard, seeds=len(group), rent_q5=group.rent_q5.mean(),
            rent_q7=group.rent_q7.mean(), premium=average, low95=low, high95=high,
            extra_wait_high_vs_low=group.extra_wait_high_vs_low.mean()))
    summary = pd.DataFrame(rows)
    summary.to_csv(folder/"summary.csv",index=False)
    wide = seeds.premium.unstack(["demand","guard"])
    contrasts = {f"quality-sensitive minus equal, guard={guard}":
                 wide["quality-sensitive",guard]-wide["equal",guard] for guard in (False,True)}
    contrasts.update({f"guard minus unguarded, demand={d}": wide[d,True]-wide[d,False]
                      for d in ("equal","quality-sensitive")})
    pd.DataFrame([(name,*estimates(values)) for name,values in contrasts.items()],
                 columns=["paired_contrast","mean","low95","high95"]).to_csv(folder/"paired_contrasts.csv",index=False)
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.5,4.2),layout="constrained")
    for guarded, offset, label, color in ((False,-.09,"Safeguard off","#b04d28"),(True,.09,"Safeguard on","#296889")):
        g = summary[summary.guard.eq(guarded)].set_index("demand").loc[["equal","quality-sensitive"]]
        ax.errorbar(np.arange(2)+offset, g.premium, yerr=[g.premium-g.low95,g.high95-g.premium],
                    fmt="o",capsize=4,label=label,color=color)
    ax.axhline(0, color=".55",linewidth=1)
    ax.set(xticks=[0,1],xticklabels=["Equal demand","Quality-sensitive demand"],xlim=(-.45,1.45),
           ylabel="Grade 7 minus grade 5 signed rent ($/month)", title="Rent premium learned from equal starting rents")
    ax.legend(frameon=False)
    fig.savefig(folder/"price_discovery.png",dpi=180)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seeds",type=int,default=12)
    p.add_argument("--months",type=int,default=192)
    p.add_argument("--workers",type=int,default=6)
    args = p.parse_args()
    if args.months <= 120 or min(args.seeds,args.workers) < 1:
        p.error("Use a positive seed/worker count and more than 120 months")
    folder = create_output_directory(ROOT/"save"/"diagnostics",
        datetime.now().strftime("condition_price_discovery_%Y-%m-%d--%H-%M-%S"))
    seeds = [51731+139*i for i in range(args.seeds)]
    write_json(folder/"design.json", dict(seeds=seeds, months=args.months, burn_in=120,
        starting_rent=1500, fixed_cost=750, prior_quality_slope=0, units_per_grade=16,
        information=.5, retention=.4, demand_intercept=-.65, demand_elasticity_coefficient=14,
        sensitive_grade7_reference=1800, guard_weights=[0,2]))
    print(folder,flush=True)
    with worker_thread_defaults(), ProcessPoolExecutor(max_workers=args.workers) as pool:
        tasks = [pool.submit(market, seed, sensitive, guard, args.months)
                 for seed in seeds for sensitive in (False,True) for guard in (False,True)]
        data = pd.concat([task.result() for task in tasks],ignore_index=True)
    data.to_csv(folder/"trials.csv.gz",index=False)
    report(folder,data)
    print(folder/"summary.csv",flush=True)


if __name__ == "__main__":
    main()
