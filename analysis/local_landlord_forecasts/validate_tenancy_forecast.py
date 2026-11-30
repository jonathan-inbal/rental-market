"""Fit and score the standard tenancy forecast from completed archives, without running the city."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict,replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from profit_data import ROOT, decisions
from fit_landlord_profit import ARCHIVE, H, logistic, score_chunk
from rental_abm.config import DEFAULT_CONFIG_PATH,load_config
from rental_abm.landlord_market import TENANCY_FEATURES
from rental_abm.landlord_profit import annuity
from rental_abm.profit_coefficients import ProfitModel
from tenancy_data import fit_profiles

BASELINE=ROOT/"save/20261130T105924_697032Z_buyout_reset_seed123"
MODEL_FILE=ROOT/"src/rental_abm/tenancy_forecast.json"
RESULT=Path(__file__).with_name("tenancy_backtest.json")
SCHEDULE_ARCHIVE=ROOT/"save/listing_pressure_20261123T190448_296040Z"


def datasets(archive,baseline,schedules):
    runs=json.loads((archive/"experiment.json").read_text())["runs"]
    for r in runs:
        p=archive/r["path"]
        if r["stage"]=="validation" and r["seed"]==125:
            yield "train",p,125,r["policy"],25,204,239
        elif r["stage"]=="validation" and r["seed"]==126:
            yield "independent",p,126,r["policy"],240,325,None
        elif r["stage"]=="training" and r["seed"]==124 and r["spending"]==2. and r["markdown"]==.02:
            yield "independent",p,124,r["policy"],240,325,None
    # All baseline training outcomes end by 159, before the first scored decision.
    yield "train",baseline,123,"buyout_reset",1,124,159
    yield "later_baseline",baseline,123,"buyout_reset",205,325,None
    # An additional price/markdown strategy reserved for the final specification.
    alternate=schedules/"markup_0.05_wait_3_cut_0.02"/"126"
    yield "alternate_pricing",next(alternate.glob("*/config_resolved.json")).parent,126,"buyout_reset",240,325,None
    final=schedules/"markup_0.0_wait_1_cut_0.04"/"126"
    yield "final_pricing_check",next(final.glob("*/config_resolved.json")).parent,126,"buyout_reset",240,325,None


def extract(job):
    role,path,seed,policy,first,last,cutoff=job
    frame,stats=decisions(path,seed,policy,first,last,tenancy=True,outcome_cutoff=cutoff)
    frame["split"]=role
    return frame,stats


def read_data(jobs,workers):
    with ProcessPoolExecutor(workers) as pool:
        batches=list(pool.map(extract,jobs))
    return (pd.concat([x for x,_ in batches],ignore_index=True),
            pd.concat([y for _,y in batches if y is not None],ignore_index=True))


def fit(train,stats):
    op=train[~train.incumbent]
    observed=[r.ask_path[r.lag]/r.price_index for r in op.itertuples() if r.lag<len(r.ask_path)]
    knots=np.quantile(observed,[.75,.95])
    def high_prices(real):
        return np.maximum(0.,np.log(np.asarray(real)[:,None]/knots))
    hinge=range(len(TENANCY_FEATURES),len(TENANCY_FEATURES)+len(knots))
    design=np.c_[op[list(TENANCY_FEATURES)],high_prices(op.rent/op.price_index)]
    first=logistic(design,op.lag.eq(0).to_numpy(),np.ones(len(op)),price_terms=hinge)
    repeated,targets=[],[]
    for i,row in enumerate(op.itertuples()):
        limit=min(36 if row.regulated else 24,row.lag+1)
        prices=np.asarray(row.ask_path[1:limit])
        if not len(prices):
            continue
        ages=np.arange(1,len(prices)+1)
        x=np.repeat(design[i:i+1],len(prices),axis=0)
        x[:,1]=np.log(np.maximum(.01,prices)/row.base)
        x[:,hinge]=high_prices(np.maximum(.01,prices)/row.price_index)
        repeated.append(np.column_stack((x,np.log1p(ages))))
        targets.append(ages==row.lag)
    y=np.concatenate(targets)
    later=logistic(np.concatenate(repeated),y,np.ones(len(y)),price_terms=hinge)
    re=train[train.incumbent]
    x=np.c_[re[list(TENANCY_FEATURES)],high_prices(re.rent/re.price_index),np.log1p(re.tenure/12),np.log(re.rent/re.old.clip(lower=.01))]
    renewal=logistic(x,re.renewed.to_numpy(),np.ones(len(re)),renewal=True,price_terms=hinge)
    return ProfitModel(first=tuple(first),later=tuple(later),renewal=tuple(renewal),mature=(),incumbent_mature=(),
                       tenancy=fit_profiles(stats),price_knots=tuple(knots))


def scores(frame):
    result={"offers":len(frame),"mean_realized":round(frame.profit.mean(),2)}
    for name in ("revised","previous","full_collection","fitted_collection"):
        error=frame[name]-frame.profit
        result[name]={"mae":round(error.abs().mean(),2),"rmse":round(np.sqrt(np.mean(error**2)),2),
                      "bias":round(error.mean(),2)}
    return result


def evaluate(frame,model,workers):
    cfg=load_config(DEFAULT_CONFIG_PATH)
    cfg=replace(cfg,pricing=replace(cfg.pricing,rental_horizon_rule="fixed",
                                    opening_horizon_months=H,occupied_rent_cap_multiple=None))
    train=frame[frame.split=="train"]
    held=frame[frame.split!="train"].reset_index(drop=True).copy()
    if not np.allclose(frame.horizon_rate,cfg.economy.annual_discount_rate):
        raise ValueError("Archive and forecast discount rates differ")
    with ProcessPoolExecutor(workers) as pool:
        for name,coefficients in (("previous",ProfitModel()),("revised",model)):
            c=replace(cfg,pricing=replace(cfg.pricing,profit_model=coefficients))
            chunks=[held.iloc[i] for i in np.array_split(np.arange(len(held)),workers*4)]
            forecast=np.concatenate(list(pool.map(score_chunk,chunks,[c]*len(chunks))))
            held[name]=forecast[:,0]
            if name=="previous":
                # The last standard run has exact point-in-time v0.48 forecasts.
                differences=(held[name]-held.logged_pv).abs().dropna()
                reconciliation={"offers":len(differences),"maximum_absolute_dollars":float(differences.max())}
                held[name]=held.logged_pv.fillna(held[name])
    a=annuity(H,cfg.economy.monthly_discount_factor)
    held["full_collection"]=a*(held.rent-held.cost)
    for inc,tr in train.groupby("incumbent"):
        dollars=a*tr.rent
        fraction=dollars@(tr.profit+a*tr.cost)/(dollars@dollars)
        mask=held.incumbent==inc
        held.loc[mask,"fitted_collection"]=a*(fraction*held.loc[mask,"rent"]-held.loc[mask,"cost"])
    def grouped(columns):
        return {"_".join(str(x) for x in key[:-1])+("_renewal" if key[-1] else "_opening"):scores(g)
                for key,g in held.groupby(columns)}
    return {"horizon_months":H,"discount_rate":cfg.economy.annual_discount_rate,
            "training_origins":{"seed125_four_policies":[25,204],"seed123_current_policy":[1,124]},
            "training_outcomes_through":{"seed125":239,"seed123":159},
            "test_origins":{"seeds124_126":[240,325],"seed123":[205,325]},
            "training_offers":len(train),"archived_forecast_reconciliation":reconciliation,
            "overall":grouped(["split","incumbent"]),
            "by_seed_and_policy":grouped(["split","seed","policy","incumbent"])}


def cache_key(jobs):
    h=hashlib.sha256()
    for source in (Path(__file__),Path(__file__).with_name("profit_data.py"),Path(__file__).with_name("tenancy_data.py"),
                   ROOT/"src/rental_abm/landlord_market.py",ROOT/"src/rental_abm/tenancy_cash.py"):
        h.update(source.read_bytes())
    for role,path,seed,policy,first,last,cutoff in jobs:
        h.update(str((role,path.resolve(),seed,policy,first,last,cutoff)).encode())
        for name in ("initial_state.json","config_resolved.json","apartments.csv","events.jsonl","new_leases.csv","monthly.csv"):
            st=(path/name).stat()
            h.update(str((st.st_size,st.st_mtime_ns)).encode())
    return h.hexdigest()


def publish(path,content):
    with TemporaryDirectory(dir=path.parent) as tmp:
        pending=Path(tmp)/path.name
        pending.write_text(content)
        pending.replace(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,default=ARCHIVE)
    parser.add_argument("--baseline",type=Path,default=BASELINE)
    parser.add_argument("--schedules",type=Path,default=SCHEDULE_ARCHIVE)
    parser.add_argument("--cache",type=Path,help="Private intermediate data from these exact inputs")
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--model",type=Path,default=MODEL_FILE)
    parser.add_argument("--output",type=Path,default=RESULT)
    args=parser.parse_args()
    jobs=list(datasets(args.archive,args.baseline,args.schedules))
    key=cache_key(jobs) if args.cache else None
    cached=pd.read_pickle(args.cache) if args.cache and args.cache.exists() else {}
    if isinstance(cached,dict) and cached.get("key")==key and "data" in cached:
        frame,stats=cached["data"]
    else:
        frame,stats=read_data(jobs,args.workers)
        if args.cache:
            pd.to_pickle({"key":key,"data":(frame,stats)},args.cache)
    train=frame[frame.split=="train"]
    model=fit(train,stats)
    report=evaluate(frame,model,args.workers)
    content=json.dumps(asdict(model),indent=2,allow_nan=False)+"\n"
    report["model_sha256"]=hashlib.sha256(content.encode()).hexdigest()
    report["archives"]=[{"split":role,"run":path.name,"seed":seed,"policy":policy,"origins":[first,last],
                         "training_outcome_cutoff":cutoff} for role,path,seed,policy,first,last,cutoff in jobs]
    publish(args.output,json.dumps(report,indent=2,allow_nan=False)+"\n")
    publish(args.model,content)
    print(json.dumps(report["overall"],indent=2))


if __name__=="__main__":
    main()
