"""Check the first-signing forecast at actual archived asks without advancing the city."""
import argparse
import json
from pathlib import Path

import numpy as np

from fit_landlord_profit import forecast_for_offer
from profit_data import decisions
from validate_tenancy_forecast import BASELINE
from rental_abm.config import DEFAULT_CONFIG_PATH, load_config


def audit(archive, first, last):
    cfg = load_config(DEFAULT_CONFIG_PATH)
    saved = json.loads((archive/"config_resolved.json").read_text())
    run = saved["run"]
    maximum = cfg.pricing.vacancy_forecast_limit_months
    frame,_ = decisions(archive,run["seed"],run["scenario"],first,last,horizon=maximum,tenancy=True)
    openings = frame.loc[~frame.incumbent]
    if openings.empty:
        return {"openings":0}
    rows = []
    for r in openings.itertuples(index=False):
        f,_ = forecast_for_offer(r,cfg)
        k = maximum if f.regulated else min(maximum,cfg.pricing.vacancy_deadline_months)
        path,_,_ = f.path(np.array([r.rent]),k,0,None)
        survival = (1.-np.cumsum(path.mass[:,0])).clip(0.,1.)
        rows.append((sum(survival),min(r.lag,k),min(r.lag,k,r.observed_rounds),
                     path.first[0],r.lag==0,survival[-1],r.lag>=k))
    names = ("predicted_wait","restricted_time_to_signing","observed_vacant_listing_months",
             "predicted_immediate_share","actual_immediate_share","predicted_unsigned_share","actual_unsigned_share")
    return {"openings":len(openings),"first_month":int(openings.month.min()),"last_month":int(openings.month.max()),
            **dict(zip(names,np.asarray(rows).mean(axis=0).tolist(),strict=True))}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,default=BASELINE)
    parser.add_argument("--first",type=int,default=205)
    parser.add_argument("--last",type=int,default=325)
    args=parser.parse_args()
    print(json.dumps(audit(args.archive,args.first,args.last),indent=2))
