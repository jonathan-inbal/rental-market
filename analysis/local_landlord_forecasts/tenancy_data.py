"""Summarize realized unit-months following actual signatures, within the training cutoff."""
from itertools import product
import numpy as np
import pandas as pd

from rental_abm.tenancy_cash import TenancyHistory, cohort_key

AGES=(0,1,3,6,12,18,24,36,60,120)
VACANCY_CUTS=tuple(np.log(np.array([9.,23.])/11.))  # 8% and 22% observed available stock
RENT_CUTS=(.85,1.4)
GROUP=["incumbent","regime","core","vacancy","tier","established"]
STATS=["months","same","other","active","own_paid","own_base","other_paid","other_base"]


def cohort_totals(frame, ids, gross, people, active, cutoff):
    signed=frame[(frame.incumbent & frame.renewed) |
                 (~frame.incumbent & (frame.lag < np.where(frame.regulated,36,24)))].copy()
    t=(signed.month+np.where(signed.incumbent,0,signed.lag)).to_numpy(dtype=int)
    u=signed.unit.map(ids).to_numpy()
    keep=(t<=cutoff)
    t,u,signed=t[keep],u[keep],signed.loc[keep].copy()
    first_rent=gross[t,u]
    keep=(people[t,u]>=0)&(first_rent>0)
    t,u,first_rent,signed=t[keep],u[keep],first_rent[keep],signed.loc[keep].copy()
    market=signed.new_reference.clip(lower=.01).to_numpy()
    signed["regime"]=np.where(signed.regulated,np.where(signed.regulated_reset,1,2),0)
    group=[cohort_key(i,r,c,p,o,m,VACANCY_CUTS,RENT_CUTS,t) for i,r,c,p,o,m,t in
           zip(signed.incumbent,signed.regime,signed.core,signed.vacancy_pressure,signed.old,market,signed.tenure,strict=True)]
    codes,names=pd.factorize(np.asarray(group))
    sums=np.zeros((len(AGES),len(names),len(STATS)))
    original=people[t,u]
    continuous=np.ones(len(t),dtype=bool)
    for d in range(cutoff-int(t.min())+1):
        valid=t+d<=cutoff
        when,unit=t[valid]+d,u[valid]
        current=people[when,unit]
        continuous[valid]&=current==original[valid]
        same=continuous[valid]
        other=(current>=0)&~same
        price=gross[when,unit]
        stats=(np.ones(len(current)),same,other,active[when,unit],same*price,
               same*first_rent[valid],other*price,other*market[valid])
        band=np.searchsorted(AGES,d,side="right")-1
        for j,x in enumerate(stats):
            sums[band,:,j]+=np.bincount(codes[valid],weights=x,minlength=len(names))
    rows=[]
    for b,age in enumerate(AGES):
        for i,key in enumerate(names):
            rows.append((*map(int,key.split(":")),age,*sums[b,i]))
    return pd.DataFrame(rows,columns=[*GROUP,"age",*STATS])


def fit_profiles(totals):
    # Shrink sparse cells toward their parent. Tenancies contribute repeated months
    # within each band, so give a longer band proportionally more prior months.
    groups=totals.groupby([*GROUP,"age"])[STATS].sum()
    levels=[groups.groupby(GROUP[:depth]+["age"]).sum() for depth in range(len(GROUP)+1)]
    widths=np.diff([*AGES,180])
    profiles={}
    keys=product(range(2),range(3),range(2),range(len(VACANCY_CUTS)+1),range(len(RENT_CUTS)+1),range(2))
    for key in keys:
        if key[-1] and not key[0]:
            continue
        rows=[]
        for age,width in zip(AGES,widths,strict=True):
            summary=None
            for depth,level in enumerate(levels):
                ix=(*key[:depth],age) if depth else age
                if ix not in level.index:
                    continue
                raw=level.loc[ix].to_numpy(dtype=float)
                if raw[0]<=0:
                    continue
                # Combine normalized sufficient statistics, keeping the numerator
                # and denominator of each rent multiplier in dollars.
                if summary is not None:
                    raw=raw+30.*width*summary
                summary=raw/raw[0]
            if summary is None:
                raise ValueError(f"No training histories at age {age}")
            _,same,other,active,sp,sb,op,ob=summary
            row=[same,other,active,sp/sb if sb else 1.,op/ob if ob else 1.]
            rows.append([1.,0.,1.,1.,1.] if age==0 else [round(float(x),10) for x in row])
        profiles[":".join(map(str,key))]=rows
    return TenancyHistory(AGES,VACANCY_CUTS,RENT_CUTS,profiles)
