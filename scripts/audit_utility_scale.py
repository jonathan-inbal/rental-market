"""Audit monthly utility scales and snapshot rankings without changing model settings.

Snapshot rankings use incumbent homes, currently available listings and suburbs.
They are diagnostic counterfactuals, not a replay of observed search decisions.
"""
from pathlib import Path
import argparse
import ast
import sys
import json
import math
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from rental_abm.social_preferences import composition_score

TERMS=['spending','quality','neighborhood','commute','affinity','attachment','neighborhood_attachment','coethnic']


def audit(run, output=None, sample_size=200):
    run=Path(run);out=Path(output) if output else run/'analysis'/'utility_scale'
    out.mkdir(parents=True,exist_ok=True)
    settings=json.loads((run/'config_resolved.json').read_text())['economy']
    fixed_expenses = settings.get('monthly_nonhousing_expenses', 0.0)
    initial=json.loads((run/'initial_state.json').read_text())
    benchmark=initial['outside_benchmark']
    monthly=pd.read_csv(run/'monthly.csv').set_index('month')
    benchmark_income=benchmark.get('income')  # Present only in older runs.
    reference_income=monthly.get('suburbs_reference_income')
    if reference_income is None and benchmark_income is not None:
        reference_income=pd.Series(benchmark_income,index=monthly.index)
    income_reference = monthly.get('utility_income_reference', monthly.city_mean_income)
    apartments=pd.read_csv(run/'apartments.csv')
    neighborhoods=pd.read_csv(run/'neighborhoods.csv')
    tenants=pd.read_csv(run/'tenants.csv')
    residents=tenants[tenants.status=='resident'].copy()
    theta={tid:ast.literal_eval(text).get('desirability',0) for tid,text in
           tenants[['tenant_id','theta']].drop_duplicates('tenant_id').itertuples(index=False,name=None)}
    residents['theta_d']=residents.tenant_id.map(theta)
    qfloor=apartments.groupby('month').quality.min().clip(upper=benchmark['quality'])
    dfloor=neighborhoods.groupby('month').desirability.min().clip(upper=benchmark['attributes']['desirability'])
    resident=residents.merge(apartments[['month','apartment_id','neighborhood_id','quality']],on=['month','apartment_id'])
    resident=resident.merge(neighborhoods[['month','neighborhood_id','desirability']],on=['month','neighborhood_id'])
    ratio=resident.income/resident.month.map(income_reference)
    scale=ratio**settings['income_preference_sensitivity']
    resident['spending']=settings.get('spending_utility_multiplier',1.0)*(1-resident.alpha)*np.log(resident.consumption)
    resident['quality_term']=resident.alpha*scale*np.maximum(0,np.log(resident.quality/resident.month.map(qfloor)))
    resident['neighborhood'] = resident.theta_d*scale*np.maximum(0,resident.desirability-resident.month.map(dfloor))
    resident['commute']=-resident.commute_utility_penalty
    resident['attachment']=resident['attachment_utility_bonus'].fillna(0) if 'attachment_utility_bonus' in resident else 0.0
    resident['neighborhood_attachment'] = resident.get('neighborhood_attachment_utility_bonus', 0.)
    resident['coethnic']=resident['coethnic_utility_bonus'].fillna(0) if 'coethnic_utility_bonus' in resident else 0.0
    error=np.abs(resident.spending+resident.quality_term+resident.neighborhood+resident.commute+resident.attachment+resident.neighborhood_attachment+resident.coethnic-resident.utility).max()
    if error>1e-9:raise AssertionError(f'Utility reconstruction mismatch: {error}')
    levels=[]
    for term,column in [('spending','spending'),('quality','quality_term'),('neighborhood','neighborhood'),('commute','commute'),('affinity','suburbs_affinity'),('attachment','attachment'),('neighborhood_attachment','neighborhood_attachment'),('coethnic','coethnic')]:
        values=resident[column].to_numpy()
        levels.append(dict(term=term,p10=float(np.quantile(values,.1)),median=float(np.median(values)),p90=float(np.quantile(values,.9)),median_absolute=float(np.median(np.abs(values)))))
    pd.DataFrame(levels).to_csv(out/'monthly_component_levels.csv',index=False)
    commute=initial['commute_times'];rng=np.random.default_rng(753)
    spans=[];city_suburb=[];flips=[];profiles=[]
    months=[month for month in (1,12,60,120,240,360) if month in monthly.index]
    for month in months:
        a=apartments[apartments.month==month].set_index('apartment_id')
        n=neighborhoods[neighborhoods.month==month].set_index('neighborhood_id')
        pool=a[(a.state=='on_market')&a.tenant_id.isna()&(~a.reserved)&(a.available_from<=month)&a.asking_rent.notna()].sort_index()
        people=residents[residents.month==month]
        if len(people)>sample_size:people=people.sample(sample_size,random_state=753+month)
        for t in people.itertuples():
            home=a.loc[t.apartment_id]
            ids=[t.apartment_id,*pool.index.tolist(),'suburbs']
            qualities=np.array([home.quality,*pool.quality.tolist(),benchmark['quality']])
            nids=[home.neighborhood_id,*pool.neighborhood_id.tolist(),'suburbs']
            rents=np.array([t.rent,*pool.asking_rent.tolist(),monthly.loc[month,'suburbs_rent']])
            incomes=np.full(len(ids),t.income)
            if reference_income is not None:
                incomes[-1]=reference_income.loc[month]+t.annuity_income
            consumption=incomes-rents-fixed_expenses
            feasible=consumption>0
            if not feasible[0]:raise AssertionError('Incumbent unexpectedly infeasible')
            desirability=np.array([n.loc[nid,'desirability'] if nid!='suburbs' else benchmark['attributes']['desirability'] for nid in nids])
            times=np.array([commute[nid][t.work_neighborhood_id] for nid in nids])/60
            relative=t.income/income_reference.loc[month]
            income_scale=relative**settings['income_preference_sensitivity']
            x=settings['commute_utility_strength']*times
            group=getattr(t,'demographic_group',None)
            weights=settings.get('demographics',{}).get('pop_dist',[.25]*4)
            prior=weights['ABCD'.index(group)]/sum(weights) if group in ('A','B','C','D') else 0.0
            shares=[]
            for nid in nids:
                share=prior
                if nid!='suburbs' and group in ('A','B','C','D') and f'group_{group}_count' in n:
                    same=nid==home.neighborhood_id
                    total=n.loc[nid,'resident_count']-int(same)
                    count=n.loc[nid,f'group_{group}_count']-int(same)
                    if total>0:share=count/total
                shares.append(share)
            components=np.column_stack([
                settings.get('spending_utility_multiplier',1.0)*(1-t.alpha)*np.log(np.maximum(consumption,np.finfo(float).tiny)),
                t.alpha*income_scale*np.maximum(0,np.log(qualities/qfloor.loc[month])),
                theta[t.tenant_id]*income_scale*np.maximum(0,desirability-dfloor.loc[month]),
                -(1-t.alpha)*x/(1+x)*np.log1p(settings['commute_income_sensitivity']*relative),
                np.array([0.]*(len(ids)-1)+[t.suburbs_affinity]),
                np.array([getattr(t,'attachment_utility_bonus',0.)]+[0.]*(len(ids)-1)),
                np.array([getattr(t, 'neighborhood_attachment_utility_bonus', 0.) if nid == home.neighborhood_id else 0. for nid in nids]),
                getattr(t,'coethnic_preference',0.)*composition_score(np.array(shares), settings.get('coethnic_target_share', 1.0))])
            components=components[feasible];valid_ids=np.array(ids)[feasible]
            scores=components.sum(axis=1);best=int(np.argmax(scores))
            is_suburb=valid_ids=='suburbs';city=~is_suburb
            full_range=np.ptp(components,axis=0)
            for k,term in enumerate(TERMS):
                reduced=scores-components[:,k];alternative=int(np.argmax(reduced))
                changed=(alternative!=best and scores[best]>scores[alternative]+1e-9)
                flips.append(dict(month=month,tenant_id=t.tenant_id,term=term,changed_best_option=bool(changed),changed_city_suburbs=bool(changed and is_suburb[best]!=is_suburb[alternative])))
                spans.append(dict(month=month,tenant_id=t.tenant_id,term=term,range=float(full_range[k])))
            if city.any() and is_suburb.any():
                city_best=np.flatnonzero(city)[np.argmax(scores[city])]
                suburb=np.flatnonzero(is_suburb)[0]
                for k,term in enumerate(TERMS):
                    city_suburb.append(dict(month=month,tenant_id=t.tenant_id,term=term,absolute_difference=float(abs(components[city_best,k]-components[suburb,k]))))
            profiles.append(dict(month=month,tenant_id=t.tenant_id,options=len(valid_ids),best_location='suburbs' if is_suburb[best] else 'city',suburbs_feasible=bool(is_suburb.any())))
    span=pd.DataFrame(spans);differences=pd.DataFrame(city_suburb);flip=pd.DataFrame(flips)
    summary=[]
    for term in TERMS:
        d=span[span.term==term]['range'];cs=differences[differences.term==term].absolute_difference;f=flip[flip.term==term]
        summary.append(dict(term=term,median_option_range=float(d.median()),p90_option_range=float(d.quantile(.9)),median_city_suburb_difference=float(cs.median()),best_option_flip_percent=float(f.changed_best_option.mean()*100),city_suburbs_flip_percent=float(f.changed_city_suburbs.mean()*100)))
    profile_frame=pd.DataFrame(profiles)
    available_profiles=profile_frame[profile_frame.suburbs_feasible][['month','tenant_id']]
    conditional_flips=flip.merge(available_profiles,on=['month','tenant_id'])
    for entry in summary:
        selected=conditional_flips[conditional_flips.term==entry['term']]
        entry['city_suburbs_flip_percent_when_suburbs_feasible']=float(selected.changed_city_suburbs.mean()*100) if len(selected) else None
    summary=pd.DataFrame(summary);summary.to_csv(out/'choice_sensitivity_summary.csv',index=False)
    flip.to_csv(out/'snapshot_component_removal.csv',index=False)
    pd.DataFrame(profiles).to_csv(out/'snapshot_profiles.csv',index=False)
    # Controlled examples: these compare genuine utility changes at fixed income.
    alpha=.35;weight=.45;income=6000;rent=3000;consumption=income-rent-fixed_expenses
    penalty=lambda minutes:(1-alpha)*(1.5*minutes/60)/(1+1.5*minutes/60)*math.log(2)
    scenarios=[('Rent rises by 1,000',settings.get('spending_utility_multiplier',1.0)*(1-alpha)*math.log((consumption-1000)/consumption)),
               ('Quality rises from 5 to 6',alpha*math.log(6/5)),
               ('Quality rises from 5 to 8',alpha*math.log(8/5)),
               ('Desirability rises from 5 to 7',weight*2),
               ('Commute rises from 30 to 60 minutes',-(penalty(60)-penalty(30))),
               ('Commute rises from 10 to 90 minutes',-(penalty(90)-penalty(10))),
               ('Suburbs affinity of +1 versus neutral',1.)]
    examples=[dict(change=name,monthly_utility_change=value,extra_rent_equivalent=consumption*(1-math.exp(-abs(value)/(settings.get('spending_utility_multiplier',1.0)*(1-alpha))))) for name,value in scenarios]
    pd.DataFrame(examples).to_csv(out/'controlled_examples.csv',index=False)
    fig,axes=plt.subplots(1,2,figsize=(13,5),layout='constrained')
    axes[0].bar(TERMS,[entry['median_absolute'] for entry in levels],color='#277DA8')
    axes[0].set_title('Median absolute monthly component')
    axes[0].set_ylabel('Utility units');axes[0].tick_params(axis='x',rotation=25)
    axes[1].bar(summary.term,summary.median_city_suburb_difference,color='#7759A5')
    axes[1].set_title('Median difference: best city home vs suburbs')
    axes[1].set_ylabel('Absolute utility difference');axes[1].tick_params(axis='x',rotation=25)
    for ax in axes:ax.grid(axis='y',alpha=.2)
    fig.suptitle('Utility scale audit: levels versus decision differences')
    for suffix in ('png','pdf'):fig.savefig(out/f'utility_scale.{suffix}',dpi=170)
    plt.close(fig)
    feasibility=residents.loc[residents.month.isin(monthly.index),['month','tenant_id','income','annuity_income']].copy()
    feasibility['suburbs_rent']=feasibility.month.map(monthly.suburbs_rent)
    income=feasibility.income if reference_income is None else feasibility.month.map(reference_income)+feasibility.annuity_income
    feasibility['suburbs_feasible']=income-feasibility.suburbs_rent-fixed_expenses > 0
    per_month=feasibility.groupby('month').agg(residents=('tenant_id','count'),
        suburbs_feasible_share=('suburbs_feasible','mean'),suburbs_rent=('suburbs_rent','first')).reset_index()
    per_month.to_csv(out/'outside_feasibility_by_month.csv',index=False)
    none_feasible=per_month[per_month.suburbs_feasible_share==0]
    outside_diagnostic=dict(
        first_month_no_resident_has_feasible_suburbs=int(none_feasible.month.iloc[0]) if len(none_feasible) else None,
        resident_month_share_with_feasible_suburbs=float(feasibility.suburbs_feasible.mean()),
        final_suburbs_rent=float(monthly.suburbs_rent.iloc[-1]),
        snapshot_profiles_with_feasible_suburbs=int(profile_frame.suburbs_feasible.sum()))
    if reference_income is not None:
        rent_above_income=monthly[monthly.suburbs_rent>=reference_income]
        unaffordable_base=monthly[monthly.suburbs_rent+fixed_expenses>=reference_income]
        outside_diagnostic.update(benchmark_income=benchmark_income,
            first_month_rent_exceeds_benchmark=int(rent_above_income.index[0]) if len(rent_above_income) else None,
            first_month_rent_and_expenses_exceed_benchmark=int(unaffordable_base.index[0]) if len(unaffordable_base) else None)
    results=dict(run=str(run),resident_months_verified=len(resident),max_reconstruction_error=float(error),snapshot_months=months,snapshot_profiles=len(profiles),
      method='Monthly closing-state rankings of incumbent home, all available vacancies, and suburbs. Not observed decisions or a 36-month forecast replay.',
      affinity_level_note='Affinity levels show personal potential suburbs adjustment; no affinity is added to occupied-city monthly utility.',
      component_levels=levels,choice_sensitivity=summary.to_dict('records'),controlled_examples=examples,
      outside_option_diagnostic=outside_diagnostic)
    (out/'summary.json').write_text(json.dumps(results,indent=2))
    print(json.dumps(results,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--sample-size',type=int,default=200)
    args=parser.parse_args()
    if args.sample_size<1:parser.error('--sample-size must be positive')
    audit(args.run,args.output,args.sample_size)
