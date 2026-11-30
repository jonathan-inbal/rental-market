"""Fit landlord decisions from existing unit histories. This command never runs the ABM."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize, least_squares
from scipy.special import expit

from profit_data import ROOT, decisions
from rental_abm.config import DEFAULT_CONFIG_PATH, PERPETUAL_STABILIZATION, load_config
from rental_abm.landlord_market import Evidence, FEATURES
from rental_abm.landlord_profit import Costs, RentForecast, annuity, active_pv, frozen_wait, hold_rounds, lease_path
from rental_abm.profit_coefficients import ProfitModel

ARCHIVE = ROOT / "save/joint_calibration_20261123T152352_376950Z"
RESULT = Path(__file__).with_name("profit_backtest.json")
H = 36


def extract(job):
    path, seed, policy, first, last = job
    return decisions(path, seed, policy, first, last)


def read_archives(archive, workers):
    runs = json.loads((archive / "experiment.json").read_text())["runs"]
    jobs = [(archive/r["path"], r["seed"], r["policy"], *( (25,204) if r["seed"]==125 else (240,325) ))
            for r in runs if r["stage"] == "validation" and r["seed"] in (125,126)]
    # A separate city at the standard spending parameter, kept out of specification
    # and coefficient fitting. The earlier calibration experiment called its stage "training".
    jobs.extend((archive/r["path"],124,r["policy"],240,325) for r in runs if
                r["stage"]=="training" and r["seed"]==124 and r["spending"]==2. and r["markdown"]==.02)
    with ProcessPoolExecutor(workers) as pool:
        return pd.concat(pool.map(extract, jobs), ignore_index=True)


def logistic(x, successes, trials, *, renewal=False, price_terms=()):
    scale = trials.sum()
    def objective(w):
        z = x @ w
        error = trials*expit(z)-successes
        penalty = .0001*np.r_[0., w[1:]]
        return ((trials*np.logaddexp(0,z)-successes*z).sum()/scale + .5*w@penalty,
                x.T@error/scale+penalty)
    bounds = [(None,None)]*x.shape[1]
    bounds[1] = (None,0.)
    for i in price_terms:
        bounds[i]=(None,0.)
    if renewal:
        # Demand must eventually be elastic for a finite optimum on an uncapped rent.
        bounds[-1] = (None,-1.01)
    fit = minimize(objective,np.zeros(x.shape[1]),jac=True,bounds=bounds,method="L-BFGS-B",
                   options={"ftol":1e-13,"maxiter":1000})
    if not fit.success:
        raise RuntimeError(fit.message)
    return fit.x


def train(frame,cfg):
    op = frame[~frame.incumbent]
    re = frame[frame.incumbent]
    x = op[list(FEATURES)].to_numpy()
    lag = op.lag.to_numpy()
    deadline = np.where(op.regulated, H, cfg.pricing.vacancy_deadline_months)
    first = logistic(x,lag==0,np.ones(len(op)))
    # A later success belongs to the actual markdown price in that round.
    # Stop at signing or removal. Each row uses the owner's original local snapshot.
    repeated, outcomes = [], []
    for i,(row,periods) in enumerate(zip(op.itertuples(),deadline,strict=True)):
        prices = np.asarray(row.ask_path[1:min(int(periods),int(lag[i])+1)])
        if not len(prices):
            continue
        ages = np.arange(1,len(prices)+1)
        design = np.repeat(x[i:i+1],len(prices),axis=0)
        design[:,1] = np.log(np.maximum(.01,prices)/row.base)
        repeated.append(np.column_stack((design,np.log1p(ages))))
        outcomes.append(ages==lag[i])
    observations = np.concatenate(outcomes)
    later = logistic(np.concatenate(repeated),observations,np.ones(len(observations)))
    z = np.c_[re[list(FEATURES)],np.log(re.rent/re.old.clip(lower=.01))]
    renew = logistic(z,re.renewed.to_numpy(),np.ones(len(re)),renewal=True)
    v = cfg.economy.monthly_discount_factor
    # Fit continuation receipts to actual 36-month operating profit. Each row
    # uses the posted rent, the lease-up weights, and the contemporaneous cost forecast.
    provisional = ProfitModel(tuple(first),tuple(later),tuple(renew))
    parts = []
    for reg,grp in op.groupby("regulated"):
        z = grp[list(FEATURES)].to_numpy()
        z[:,1] = 0.  # Candidate price enters each monthly hazard exactly once.
        first_index,later_index = z@first,z@later[:-1]
        k = H if reg else cfg.pricing.vacancy_deadline_months
        r,b = grp.rent.to_numpy(),grp.base.to_numpy()
        cap = grp.legal_cap.fillna(np.inf).to_numpy()
        floor = np.minimum(cap,grp.cost.to_numpy()*(1 if reg else cfg.pricing.vacancy_floor_multiple))
        wait = frozen_wait(r,b,first_index,later_index,provisional,0,k)
        path = lease_path(r,b,floor,first_index,later_index,provisional,horizon=H,deadline=k,age=0,
                          term=cfg.economy.review_interval,v=v,markdown=cfg.pricing.vacancy_discount_rate,
                          hold=hold_rounds(wait))
        active = active_pv(H,v,k,path.unlet)
        expenses = (grp.cost-grp.surcharge+grp.reassessed).to_numpy()*active
        for m in grp.review_in.unique():
            ix = grp.review_in.to_numpy()==m
            expenses[ix] += (grp.surcharge-grp.reassessed).to_numpy()[ix]*active_pv(int(m),v,k,path.unlet[ix])
        parts.append((path,grp.profit.to_numpy()+expenses,r,b,cap,grp.policy.isin(PERPETUAL_STABILIZATION).to_numpy() & bool(reg)))
    def residual(ab):
        return np.concatenate([path.receipts(np.minimum(cap,ab[0]*r+ab[1]*b),permanent)-target
                               for path,target,r,b,cap,permanent in parts])
    ab = least_squares(residual,[.5,.5],bounds=(0.,np.inf)).x
    # Once the incumbent has accepted, the observed first-year contract is much
    # more secure than a vacancy. Fit its continuation to training acceptances.
    established = re[re.renewed]
    r,b = established.rent.to_numpy(), established.base.to_numpy()
    cap = np.where(established.regulated,r,np.inf)
    term = cfg.economy.review_interval
    expenses = (established.cost-established.surcharge+established.reassessed)*annuity(H,v)
    remaining = np.array([annuity(int(n),v) for n in established.review_in])
    expenses += (established.surcharge-established.reassessed)*remaining
    fixed = annuity(term,v)*r-expenses.to_numpy()-established.profit.to_numpy()
    def incumbent_error(ab):
        return fixed+v**term*annuity(H-term,v)*np.minimum(cap,ab[0]*r+ab[1]*b)
    held = least_squares(incumbent_error,[.5,.5],bounds=(0.,np.inf)).x
    return ProfitModel(*[tuple(float(a) for a in w) for w in (first,later,renew,ab,held)])


def forecast_for_offer(r, cfg):
    econ, pricing = cfg.economy,cfg.pricing
    ev = Evidence(r.base, r.base*np.exp(r.log_listed_to_signed),0,0,0,
                  np.expm1(r.log1p_listing_age),r.vacancy_pressure,
                  new_lease_rent=getattr(r,"new_reference",None),
                  log_signings_to_vacancies=getattr(r,"log_signings_to_vacancies",0.),
                  core=bool(getattr(r,"core",False)),last_contract=r.old,
                  fast_lease_odds=getattr(r,"log_fast_lease_odds",0.),low_ask_ratio=getattr(r,"log_low_ask_to_signed",0.),
                  price_index=getattr(r,"price_index",1.))
    cap = np.inf if pd.isna(r.legal_cap) else r.legal_cap
    vacancy_cap = np.inf if r.regulated_reset else cap
    floor = min(vacancy_cap,r.cost*(1 if r.regulated else pricing.vacancy_floor_multiple))
    f = RentForecast(ev,5*np.exp(r.log_quality_to_5),r.regulated,pricing,econ,vacancy_cap,
                     Costs(r.cost-r.surcharge,r.surcharge,r.reassessed,r.review_in),floor,
                     perpetual=bool(r.regulated and r.policy in PERPETUAL_STABILIZATION),tenure=getattr(r,"tenure",0))
    return f,cap


def score_chunk(frame, cfg, *, flows=False):
    out = []
    for r in frame.itertuples(index=False):
        f,cap = forecast_for_offer(r,cfg)
        floor = f.floor
        val = (f.renewal(r.old,cap,floor,H,offered=r.rent) if r.incumbent else f.opening(floor,H,rent=r.rent))
        out.append((val.net,val.first,val.receipts,val.expenses,val.unlet) if flows else (val.net,val.first))
    return out


def metrics(g):
    y = g.profit
    def errors(x):
        d = x-y
        return dict(mae=round(abs(d).mean(),2), rmse=round(np.sqrt((d*d).mean()),2),
                    bias=round(d.mean(),2),r2=round(1-(d*d).sum()/((y-y.mean())**2).sum(),4))
    return dict(n=len(g),mean_realized=round(y.mean(),2),model=errors(g.predicted),
                full_collection=errors(g.full),fitted_collection=errors(g.simple),
                predicted_first=round(g.chance.mean(),4),observed_first=round(g.observed.mean(),4),
                brier=round(((g.chance-g.observed)**2).mean(),4),
                brier_training_mean=round(((g.base_chance-g.observed)**2).mean(),4),
                mae_after_unplanned_investments=round(abs(g.predicted-(y-g.investment)).mean(),2))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive",type=Path,default=ARCHIVE)
    ap.add_argument("--cache",type=Path,help="Optional local intermediate file from these same archives")
    ap.add_argument("--output",type=Path,default=RESULT)
    ap.add_argument("--workers",type=int,default=3)
    args=ap.parse_args()
    if args.cache and args.cache.exists():
        frame=pd.read_pickle(args.cache)
    else:
        frame=read_archives(args.archive,args.workers)
        if args.cache:
            frame.to_pickle(args.cache)
    cfg=load_config(DEFAULT_CONFIG_PATH)
    cfg=replace(cfg,pricing=replace(cfg.pricing,rental_horizon_rule="fixed",occupied_rent_cap_multiple=None,
                                    opening_horizon_months=H,vacancy_deadline_months=24,
                                    vacancy_discount_rate=.02,vacancy_floor_multiple=1.2,
                                    grid_min_multiplier=.5,grid_max_multiplier=1.5,grid_points=41),
                economy=replace(cfg.economy,review_interval=12,annual_discount_rate=.07,annual_cap=0.,
                                stabilized_cap_mode="fixed",inflation_rate=0.))
    if not np.allclose(frame.horizon_rate, cfg.economy.annual_discount_rate):
        raise ValueError("Use the archive discount rate for this backtest")
    training=frame[frame.seed==125]
    test=frame[frame.seed!=125].copy()
    model=train(training,cfg)
    cfg=replace(cfg,pricing=replace(cfg.pricing,profit_model=model))
    with ProcessPoolExecutor(args.workers) as pool:
        chunks=np.array_split(np.arange(len(test)), args.workers*4)
        predictions=list(pool.map(score_chunk,[test.iloc[i] for i in chunks],[cfg]*len(chunks)))
    test[["predicted","chance"]]=np.concatenate(predictions)
    test["observed"]=np.where(test.incumbent,test.renewed,test.lag==0).astype(float)
    a=annuity(H,cfg.economy.monthly_discount_factor)
    test["full"]=a*(test.rent-test.cost)
    for incumbent,tr in training.groupby("incumbent"):
        mask=test.incumbent==incumbent
        unit=a*tr.rent
        fraction=np.dot(unit,tr.profit+a*tr.cost)/(unit@unit)
        test.loc[mask,"simple"]=a*(fraction*test.loc[mask,"rent"]-test.loc[mask,"cost"])
        test.loc[mask,"base_chance"]=(tr.renewed if incumbent else tr.lag==0).mean()
    independent=test[test.seed==124]
    test=test[test.seed==126]
    result=dict(additional_stock_test=dict(seed=124,policy="stabilized",spending=2.,origins=[240,325],
                  opening=metrics(independent[~independent.incumbent]),renewal=metrics(independent[independent.incumbent])),
                archive=args.archive.name,features=list(FEATURES),coefficients=asdict(model),
                later_features=[*FEATURES,"log1p_own_vacancy_months"],
                renewal_features=[*FEATURES,"log_offer_to_current_contract"],
                training_seed=125,training_origins=[25,204],last_training_outcome_month=239,
                test_seed=126,test_origins=[240,325],last_test_outcome_month=360,
                training_offers=len(training),holdout_offers=len(test),
                fit={k:metrics(g) for k,g in [("all",test),("opening",test[~test.incumbent]),("renewal",test[test.incumbent])]},
                by_policy_and_decision={f"{p}_{'renewal' if inc else 'opening'}":metrics(g)
                                       for (p,inc),g in test.groupby(["policy","incumbent"])})
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result["fit"],indent=2))


if __name__=="__main__":
    main()
