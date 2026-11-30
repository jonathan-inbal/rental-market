"""Fit landlord forecasts and evaluate controlled quote schedules in the shared simulation."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from itertools import product
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from scipy.optimize import minimize, lsq_linear
from scipy.special import expit, logit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from rental_abm.config import load_saved_config
from rental_abm.listing_pressure import FEATURES, vacancy_features
from rental_abm.simulation import Simulation

H = 12
TERMS = {"constant": [0], "price_quality": [0, 1, 5, 6, 7],
         "price_own_age": [0, 1, 2, 5, 6, 7], "all_monotone": list(range(8)),
         "all_unrestricted": list(range(8))}
KEYS = ["apartment_id", "month"]


def exposures(path):
    initial = json.loads((path/"initial_state.json").read_text())
    pricing = json.loads((path/"config_resolved.json").read_text())["pricing"]
    units = {**initial["apartments"], **initial["reserve_apartments"]}
    lines = []
    with (path/"events.jsonl").open("rb") as stream:
        for line in stream:
            if b'"listing_priced"' in line:
                e = json.loads(line)
                if e["month"] > 0:
                    lines.append((e["apartment_id"], e["month"], e["asking_rent"], e["previous_asking_rent"],
                                  e["market_estimate"], e["legal_ceiling"] is None, e.get("expected_wait_at_quote")))
    a = pd.DataFrame(lines, columns=KEYS+["ask","previous","base","free_price","logged_wait"])
    stock = pd.read_csv(path/"apartments.csv", usecols=KEYS+["quality","contract_rent"])
    leases = pd.read_csv(path/"new_leases.csv", usecols=KEYS+["rent","market_priced"])
    a = a.merge(stock[KEYS+["quality"]], on=KEYS, validate="one_to_one").merge(leases,on=KEYS,
        how="left", validate="one_to_one").sort_values(KEYS)
    a["area"] = a.apartment_id.map({k:u["neighborhood_id"] for k,u in units.items()})
    by_unit = a.groupby("apartment_id",sort=False)
    opening = by_unit.month.diff().ne(1) | by_unit.rent.shift().notna()
    a["spell"] = opening.cumsum()
    spells = a.groupby("spell",sort=False)
    a["age"] = spells.cumcount()
    count_opening_quote = pricing.get("vacancy_wait_weights") or pricing.get("vacancy_markdown_after_months",1)>1
    initial_age = {k:1-(u.get("listing_start_month") or 0) for k,u in units.items() if u.get("last_listing_month")==0
                   and (u.get("listing_start_month") is not None or count_opening_quote)
                   and k not in initial["leases"]}
    carry = a.apartment_id.map(initial_age).where(a.month.eq(1)).fillna(0)
    a["age"] += carry.groupby(a.spell).transform("max").astype(int)
    a["prior"] = a.previous.where(a.age.gt(0) & a.previous.gt(0))
    groups = a.groupby(["area","month"],sort=False)
    n = groups.age.transform("size") - 1
    a["n"] = n
    a["mean_age"] = (groups.age.transform("sum") - a.age).div(n.where(n>0)).fillna(0.)
    priced = groups.prior.transform("count") - a.prior.notna().astype(int)
    a["peer"] = (groups.prior.transform("sum")-a.prior.fillna(0)).div(priced.where(priced>0)).fillna(a.base)
    # Look ahead only to build outcomes. Rival inputs above use the current
    # roster and last advertised prices, before anyone chooses among listings.
    success = a.loc[a.market_priced.eq(True)].set_index("spell")
    if not success.index.is_unique:
        raise ValueError("A posting spell has multiple market leases")
    offset = a.spell.map(success.month) - a.month
    a["wait"] = offset.clip(upper=H).fillna(H)
    a["signed_rent"] = a.spell.map(success.rent).where(offset.lt(H))
    a = a[a.free_price & a.base.gt(0) & a.peer.gt(0) & a.ask.gt(0) & a.month.between(120,349)].copy()
    values = vacancy_features(a.ask,a.base,a.age,a.mean_age,a.n,a.peer,a.quality,log=np.log,log1p=np.log1p)
    for name, value in zip(FEATURES, values):
        a[name] = value
    # Under monthly settlement the occupied contract rent equals actual cash.
    monthly = pd.read_csv(path/"monthly.csv").set_index("month")
    cash = stock.pivot(index="month",columns="apartment_id",values="contract_rent").fillna(0.)
    np.testing.assert_allclose(cash.sum(axis=1).reindex(monthly.index), monthly.gross_rental_income)
    forward = cash.iloc[::-1].rolling(H,min_periods=H).sum().iloc[::-1]
    a["cash"] = forward.to_numpy()[forward.index.get_indexer(a.month),forward.columns.get_indexer(a.apartment_id)]
    return a


def dataset(task):
    policy, seed, path = task
    frame = exposures(path)
    frame["policy"], frame["seed"] = policy, seed
    return frame


def wait_fit(x, y, terms, constrained, offset=0., min_mean_age=0.):
    use = x[:,terms]
    bounds = [(0,None) if constrained and k in (1,2,3,4,5) else (None,None) for k in terms]
    if min_mean_age:
        bounds[terms.index(3)] = (min_mean_age,None)
    def objective(b):
        z = offset + use @ b
        penalty = 1e-5
        norm = (np.logaddexp(0.,z)-y*z).mean() + .5*penalty*(b[1:]@b[1:])
        gradient = (use.T @ (expit(z)-y))/len(y)
        gradient[1:] += penalty*b[1:]
        return norm, gradient
    fit = minimize(objective, np.zeros(len(terms)), jac=True, method="L-BFGS-B", bounds=bounds,
                   options={"ftol":1e-12, "gtol":1e-8, "maxiter":1500})
    if not fit.success:
        raise ValueError(fit.message)
    weights = np.zeros(x.shape[1])
    weights[terms] = fit.x
    return weights


def predict(f, w, rent_params):
    x = f[list(FEATURES)].to_numpy()
    linear = x @ w
    wait = H*expit(linear)
    at_base = H*expit(linear - x[:,1]*w[1])
    rent = f.base.to_numpy()*np.exp(rent_params[0]-rent_params[1]*at_base)
    return wait, rent


def compare_exposure_forecast(frame, weights, previous, root, archive):
    source=json.loads((previous/"experiment.json").read_text())
    if Path(source["source"]).resolve()!=archive.resolve() or source["status"]!="completed":
        raise ValueError("The duration backtest must cover the same archived cities")
    keys=["seed","policy","month","apartment_id"]
    old=pd.read_csv(previous/"listing_forecasts.csv.gz")
    old=old[old.lookback.eq(12)&old.forecast_paid_months.notna()]
    f=frame[frame.age.eq(0)&frame.month.between(240,349)].copy()
    w=[weights[k] for k in FEATURES]
    wait,rent=predict(f,w,[weights["rent_intercept"],weights["rent_discount_per_wait_month"]])
    f["reg_wait"],f["reg_cash"]=wait,rent*(12-wait)
    joined=f.merge(old[keys+["vacancy_cash","cash_12","forecast_paid_months","signed_forecast"]],on=keys,validate="one_to_one")
    np.testing.assert_allclose(joined.cash,joined.cash_12)
    rows=[]
    for share in np.linspace(0,1,21):
        for seed,group in joined.groupby("seed"):
            cash=share*group.reg_cash+(1-share)*group.vacancy_cash
            wait=share*group.reg_wait+(1-share)*(12-group.forecast_paid_months)
            rows.append(dict(regression_share=share,seed=seed,openings=len(group),
                cash_mae=np.abs(cash-group.cash).mean(), wait_mae=np.abs(wait-group.wait).mean(),
                wait_rmse=np.sqrt(np.square(wait-group.wait).mean())))
    table=pd.DataFrame(rows)
    best=table[table.seed.eq(125)].sort_values(["cash_mae","regression_share"]).iloc[0].regression_share
    table["selected_on_city_125"]=table.regression_share.eq(best)
    table.to_csv(root/"matched_forecast_comparison.csv",index=False)
    # A correction to a history-based forecast can carry information even if
    # a weighted average of the two complete forecasts does not. Learn only
    # on openings; a very long vacancy then has one vote in the fit.
    train=joined.seed.eq(125)&joined.month.le(289)
    tune=joined.seed.eq(125)&joined.month.ge(302)
    test=joined.seed.eq(126)
    paid=joined.forecast_paid_months.to_numpy()
    historical_wait=H-paid
    offset=logit((historical_wait+.1)/(H+.2))
    x=joined[list(FEATURES)].to_numpy()
    pressure_rent=predict(joined,w,[weights["rent_intercept"],weights["rent_discount_per_wait_month"]])[1]
    forecasts={"historical":historical_wait, "stock_regression":joined.reg_wait}
    corrections=[]
    for label, prior in [("opening_regression",np.zeros(len(joined))),("history_plus_local_signals",offset)]:
        # All observations are listings at first posting, so elapsed age is zero.
        terms=[0,1,3,4,5,6,7]
        coef=wait_fit(x[train],joined.wait[train].to_numpy()/H,terms,True,prior[train])
        forecasts[label]=H*expit(prior+x@coef)
        corrections.append(dict(method=label,**dict(zip(FEATURES,coef))))
    pd.DataFrame(corrections).to_csv(root/"opening_wait_weights.csv",index=False)
    alternatives=[]
    for method,duration in forecasts.items():
        for rent_method, level in [("historical_signings",joined.signed_forecast),("pressure_rent",pressure_rent)]:
            cash=(H-duration)*level
            for name,mask in [("selection_city_125_months_302_349",tune),("held_out_city_126",test)]:
                alternatives.append(dict(wait_method=method,rent_method=rent_method,split=name,openings=int(mask.sum()),
                    wait_mae=np.abs(duration[mask]-joined.wait[mask]).mean(),
                    wait_rmse=np.sqrt(np.square(duration[mask]-joined.wait[mask]).mean()),
                    cash_mae=np.abs(cash[mask]-joined.cash[mask]).mean()))
    a=pd.DataFrame(alternatives)
    selected=a[a.split.str.startswith("selection")].sort_values("cash_mae").iloc[0]
    a["selected"]=a.wait_method.eq(selected.wait_method)&a.rent_method.eq(selected.rent_method)
    a.to_csv(root/"opening_forecast_comparison.csv",index=False)


def fit_models(frame):
    train = frame[(frame.seed==125)&frame.month.between(120,227)]
    tune = frame[(frame.seed==125)&frame.month.between(240,349)]
    test = frame[(frame.seed==126)&frame.month.between(240,349)]
    arrays = train[list(FEATURES)].to_numpy()
    signed = train[train.age.eq(0)&train.signed_rent.notna()]
    scores, params = [], {}
    for model,terms in TERMS.items():
        w = wait_fit(arrays,train.wait.to_numpy()/H,terms,model!="all_unrestricted")
        if len(terms)==1:
            rp = [np.log(signed.signed_rent/signed.base).mean(),0.]
        else:
            rp = rent_fit(signed,w)
        params[model] = dict(zip(FEATURES,w)) | {"rent_intercept":rp[0], "rent_discount_per_wait_month":rp[1]}
        for split,data in [("tune",tune),("test",test)]:
            for label,d in [("all",data),*list(data.groupby("policy"))]:
                wait,rent = predict(d,w,rp)
                new = d.age.eq(0).to_numpy()
                settled = new & d.signed_rent.notna().to_numpy()
                scores.append(dict(model=model,split=split,policy=label,exposures=len(d),openings=new.sum(),
                    mean_actual_wait=d.wait.mean(),mean_pred_wait=wait.mean(),wait_mae=np.abs(wait-d.wait).mean(),
                    wait_rmse=np.sqrt(np.square(wait-d.wait).mean()),opening_wait_mae=np.abs(wait[new]-d.wait[new]).mean(),
                    achieved_rent_mae=np.abs(rent[settled]-d.signed_rent[settled]).mean(),
                    base_rent_mae=np.abs(d.base[settled]-d.signed_rent[settled]).mean(),
                    actual_cash=d.cash[new].mean(), forecast_cash=((H-wait[new])*rent[new]).mean(),
                    cash_mae=np.abs((H-wait[new])*rent[new]-d.cash[new]).mean()))
    return pd.DataFrame(scores), params


def rent_fit(signed,weights):
    sx=signed[list(FEATURES)].to_numpy(copy=True)
    sx[:,1]=0
    design=np.stack([np.ones(len(signed)), -H*expit(sx@weights)],axis=1)
    return lsq_linear(design,np.log(signed.signed_rent/signed.base),bounds=([-np.inf,0.],[np.inf,np.inf])).x


def positive_age_sensitivity(f,folder):
    """Test the explicit hypothesis that stale competing listings must add a penalty."""
    terms=TERMS["all_monotone"]
    train=f[f.seed.eq(125)&f.month.between(120,227)]
    x=train[list(FEATURES)].to_numpy()
    rows=[]; weight_sets={}
    for minimum in (0.,.20,.50):
        w=wait_fit(x,train.wait.to_numpy()/H,terms,True,min_mean_age=minimum)
        rp=rent_fit(train[train.age.eq(0)&train.signed_rent.notna()],w)
        weight_sets[minimum]=dict(zip(FEATURES,w))|{"rent_intercept":rp[0],"rent_discount_per_wait_month":rp[1]}
        for seed in (125,126):
            target=f[f.seed.eq(seed)&f.month.between(240,349)]
            error=H*expit(target[list(FEATURES)].to_numpy()@w)-target.wait
            rows.append(dict(minimum_mean_age_weight=minimum,fitted_mean_age_weight=w[3],seed=seed,
                             wait_mae=error.abs().mean(),wait_rmse=np.sqrt(np.square(error).mean())))
    pd.DataFrame(rows).to_csv(folder/"positive_age_sensitivity.csv",index=False)
    pd.DataFrame(weight_sets).T.to_csv(folder/"positive_age_weights.csv",index_label="minimum_mean_age_weight")
    return weight_sets


def run_policy(task):
    path, folder, weights, markup, delay, markdown = task
    cfg = load_saved_config(path)
    cfg = replace(cfg, pricing=replace(cfg.pricing,
        vacancy_wait_weights=tuple(weights[k] for k in FEATURES),
        vacancy_rent_intercept=weights["rent_intercept"],vacancy_rent_wait_discount=weights["rent_discount_per_wait_month"],
        opening_listing_markup=markup, vacancy_markdown_after_months=delay, vacancy_discount_rate=markdown))
    result = Simulation(cfg).run(output_dir=folder)
    print(f"seed {cfg.run.seed}: markup {markup}, grace {delay}, markdown {markdown}", flush=True)
    return result


def trial_metrics(path, weights):
    f = exposures(path)
    f = f[f.month.between(240,349)]
    w = np.array([weights[k] for k in FEATURES])
    rp = [weights["rent_intercept"],weights["rent_discount_per_wait_month"]]
    wait, rent = predict(f,w,rp)
    logged = f.logged_wait.notna()
    if logged.any():
        np.testing.assert_allclose(f.logged_wait[logged],wait[logged],atol=1e-7)
    opens = f.age.eq(0).to_numpy()
    settled = opens & f.signed_rent.notna().to_numpy()
    monthly = pd.read_csv(path/"monthly.csv").query("240 <= month <= 360")
    owners = pd.read_csv(path/"landlords.csv").query("240 <= month <= 360")
    return dict(openings=int(opens.sum()),wait_mae=np.abs(wait-f.wait).mean(),
        open_wait_rmse=np.sqrt(np.square(wait[opens]-f.wait[opens]).mean()),
        cash_mae=np.abs(rent[opens]*(H-wait[opens])-f.cash[opens]).mean(),
        achieved_rent_mae=np.abs(rent[settled]-f.signed_rent[settled]).mean(),
        first_year_cash=f.cash[opens].mean(),leased_in_year=(f.wait[opens]<H).mean(),
        owner_cash_profit=owners.net_income_after_expenses.sum(),gross_rent=monthly.gross_rental_income.sum(),
        occupancy=monthly.occupied_count.mean())


def plot_schedules(table, folder):
    from rental_abm.plotting import plt, save_figure
    fig, axes=plt.subplots(1,2,sharey=True,figsize=(10,5),layout="constrained")
    labels=[]
    for row,(rule,g) in enumerate(table.groupby(["rule","markup","grace","markdown"],sort=True)):
        name,markup,grace,cut=rule
        labels.append("Original asking rule" if name=="historical_control" else
                      f"+{markup:.0%}  /  {grace} mo  /  −{cut:.0%}")
        for ax,key,scale in zip(axes,["cash_mae","owner_cash_profit"],[1.,1e6]):
            v=g.set_index("seed")[key]/scale
            ax.plot([v.min(),v.max()],[row,row],color=".7",linewidth=1)
            for seed,marker,color in [(125,"o","#227589"),(126,"d","#b15b34")]:
                ax.scatter(v.loc[seed],row,marker=marker,color=color,s=32,label=f"City {seed}" if row==0 else None)
    axes[0].set_yticks(range(len(labels)),labels)
    axes[0].invert_yaxis()
    axes[0].set_ylabel("Opening markup / months held / monthly cut")
    axes[0].set_xlabel("First-year rent forecast error per opening ($)")
    axes[1].set_xlabel("Owner cash profit, months 240–360 ($ millions)")
    axes[1].legend()
    save_figure(fig,folder/"quote_schedules")


def fixed_schedule_age_trials(paths,weights,folder,workers):
    # Hold the 0% markup, one month of grace and 2% cut fixed to isolate the
    # alternative fitted pressure weights from the choice of markdown schedule.
    rows=[]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        jobs=[(seed,minimum,pool.submit(run_policy,(paths["buyout_reset",seed],folder/f"mean_age_{minimum}"/str(seed),
                                                   weights[minimum],0.,1,.02)))
              for minimum,seed in product((.2,.5),(125,126))]
        results=[(seed,minimum,future.result()) for seed,minimum,future in jobs]
        metrics=list(pool.map(trial_metrics,[p for _,_,p in results],[weights[v] for _,v,_ in results]))
    for (seed,minimum,path),m in zip(results,metrics):
        rows.append(dict(seed=seed,minimum_mean_age_weight=minimum,path=str(path),**m))
    pd.DataFrame(rows).to_csv(folder/"positive_age_schedule_by_city.csv",index=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--workers",type=int,default=4)
    parser.add_argument("--fit-only",action="store_true")
    parser.add_argument("--past-forecasts",type=Path,help="Optional prior same-neighborhood duration backtest")
    args = parser.parse_args()
    manifest=json.loads((args.archive/"experiment.json").read_text())
    paths={(r["policy"],r["seed"]):args.archive.resolve()/r["path"] for r in manifest["runs"] if r["stage"]=="validation"}
    if manifest["status"]!="completed" or set(s for _,s in paths)!={125,126} or manifest["months"]!=360:
        parser.error("Use the 360-month matched validation archive with cities 125 and 126")
    root=ROOT/"save"/("listing_pressure_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    root.mkdir()
    print(root,flush=True)
    meta=dict(archive=str(args.archive.resolve()),status="running",train=[125,120,227],tune=[125,240,349],
              test=[126,240,349],horizon=12,policy="buyout_reset",trials=[])
    if args.past_forecasts:
        meta["past_forecasts"]=str(args.past_forecasts.resolve())
    def save():
        (root/"experiment.json").write_text(json.dumps(meta,indent=2))
    save()
    try:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            frame=pd.concat(pool.map(dataset,[(p,s,path) for (p,s),path in paths.items()]),ignore_index=True)
        scores,params=fit_models(frame)
        age_weights=positive_age_sensitivity(frame,root)
        scores.to_csv(root/"forecast_scores.csv",index=False)
        pd.DataFrame(params).T.to_csv(root/"forecast_weights.csv",index_label="model")
        # Fix the full sign-constrained model for the behavioral experiment.
        # Reduced and unrestricted regressions diagnose the information added by each signal.
        model="all_monotone"
        weights=params[model]
        if args.past_forecasts:
            compare_exposure_forecast(frame,weights,args.past_forecasts,root,args.archive)
        meta.update(model=model,weights=weights)
        save()
        print(scores.query("policy=='all'").to_string(index=False),flush=True)
        test=frame[(frame.seed==126)&frame.month.between(240,349)]
        test[list(FEATURES)+["wait","base","ask","quality","mean_age","n","peer","age","policy"]].median(numeric_only=True).to_csv(root/"test_medians.csv")
        if not args.fit_only:
            with ProcessPoolExecutor(max_workers=args.workers) as pool:
                jobs=[]
                for seed,markup,delay,cut in product((125,126),(0.,.05),(1,3),(.02,.04)):
                    label=f"markup_{markup}_wait_{delay}_cut_{cut}"
                    task=paths["buyout_reset",seed],root/label/str(seed),weights,markup,delay,cut
                    jobs.append((seed,markup,delay,cut,pool.submit(run_policy,task)))
                completed=[(s,m,d,c,f.result()) for s,m,d,c,f in jobs]
                trials=[(s,0.,1,.02,paths["buyout_reset",s],"historical_control") for s in (125,126)]
                trials += [(*item,"pressure_rule") for item in completed]
                meta["trials"]=[dict(seed=s,markup=m,grace=d,markdown=c,path=str(p),rule=rule)
                                for s,m,d,c,p,rule in trials]
                save()
                metrics=list(pool.map(trial_metrics,[p for _,_,_,_,p,_ in trials],[weights]*len(trials)))
            table=pd.DataFrame([{**t,**m} for t,m in zip(meta["trials"],metrics)])
            table.to_csv(root/"schedule_by_city.csv",index=False)
            table.drop(columns=["path","seed"]).groupby(["rule","markup","grace","markdown"]).mean().to_csv(root/"schedule_means.csv")
            plot_schedules(table,root)
            fixed_schedule_age_trials(paths,age_weights,root,args.workers)
            meta["additional_age_trials"]="positive_age_schedule_by_city.csv"
        meta["status"]="completed"
    except BaseException as exc:
        meta.update(status="failed",error=repr(exc))
        raise
    finally:
        save()


if __name__=="__main__":
    main()
