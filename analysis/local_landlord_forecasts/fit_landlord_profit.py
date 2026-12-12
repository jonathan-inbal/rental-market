"""Fitting and cash-flow helpers used to validate the shipped landlord forecast."""
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

from rental_abm.config import PERPETUAL_STABILIZATION
from rental_abm.landlord_market import Evidence
from rental_abm.landlord_profit import Costs, RentForecast

H = 36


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
