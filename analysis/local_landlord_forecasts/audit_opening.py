"""Price the alternatives in a saved opening city, with no matching, entry, or settlement."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from rental_abm.config import load_config, DEFAULT_CONFIG_PATH
from rental_abm.initialization import load_initial_state
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.policies import make_policy
from rental_abm.reserve import opening_price_diagnostics


def audit(state, cfg):
    city=load_initial_state(state)
    e=cfg.economy
    policy=make_policy(cfg.run.scenario,e.inflation_rate if e.stabilized_cap_mode=="inflation" else e.annual_cap,
                       e.review_interval)
    opening=opening_price_diagnostics(city,policy,cfg.pricing.vacancy_floor_multiple)
    city.month=1  # Make the saved month-zero leases public. Do not advance any agent.
    appraisal=LandlordAppraisal(cfg,city,policy)
    appraisal.begin_month()
    vacant=city.available()
    fixed=[appraisal.opening(u,rent=u.asking_rent) for u in vacant]
    fresh=[appraisal.opening(u) for u in vacant]
    reserves=[appraisal.entry(u) for u in city.reserve_apartments.values()]
    def summary(values):
        return dict(zip(("p10","median","p90"),map(float,np.quantile(values,[.1,.5,.9])))) if values else None
    price_probes = {r: [] for r in (1.,1.25,1.5,1.75,2.)}
    at_top=0
    observed=[]
    rival_counts=[]
    for u,r in zip(vacant,fresh,strict=True):
        f=appraisal.forecast(u)
        for multiplier,results in price_probes.items():
            if f.floor <= f.quote_ceiling:
                quote = min(f.quote_ceiling,max(f.floor,multiplier*f.evidence.base))
                results.append(f.opening(f.floor,None,rent=quote).net)
        observed.append(sum(s.unit!=u.id and abs(s.quality-u.quality)<=cfg.pricing.comparable_quality_band
                            for s in appraisal.market.sample("signed",u.owner_id,u.neighborhood_id,
                                                             city.landlords[u.owner_id].information_score)))
        rival_counts.append(f.evidence.vacant_count)
        if np.isclose(r.rent,cfg.pricing.grid_max_multiplier*f.evidence.base) and f.floor<r.rent<f.quote_ceiling:
            at_top+=1
    return dict(source=str(Path(state).resolve().relative_to(ROOT)) if Path(state).resolve().is_relative_to(ROOT)
                else str(Path(state).resolve()),scenario=cfg.run.scenario, opening=opening,
                fixed_opening_ask_expected_vacant_months=summary([x.planning_wait if x.planning_wait is not None else x.wait for x in fixed]),
                fixed_opening_ask_signing_probability=summary([x.first for x in fixed]),
                hypothetical_fresh_ask=summary([x.rent for x in fresh]),
                hypothetical_fresh_expected_vacant_months=summary([x.planning_wait if x.planning_wait is not None else x.wait for x in fresh]),
                hypothetical_fresh_quotes_at_upper_grid_edge=at_top,assessed_vacancies=len(vacant),
                median_predicted_pricing_window_profit_at_price_multiple={
                    str(r):float(np.median(v)) if v else None for r,v in price_probes.items()},
                visible_signed_quality_matches=summary(observed),visible_unlet_rivals=summary(rival_counts),
                assessed_dormant_units=len(reserves),observed_and_profitable_reserves=sum(
                    r.observed and r.gain>0 for r in reserves),reserve_incremental_pv=summary([r.gain for r in reserves]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state",type=Path)
    parser.add_argument("--config",type=Path,default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    result=json.dumps(audit(args.state,load_config(args.config)),indent=2,allow_nan=False)
    if args.output:
        args.output.write_text(result+"\n")
    else:
        print(result)
