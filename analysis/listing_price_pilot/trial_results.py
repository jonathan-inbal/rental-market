"""Ex ante landlord price comparisons and realized paired outcomes from fresh listings."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from copy import copy
from functools import lru_cache
import json
from pathlib import Path
import pickle

import numpy as np
import pandas as pd

from branches import event_digest
from diagnostic import HORIZON
from rental_abm.config import PricingConfig, load_saved_config
from rental_abm.landlord_appraisal import LandlordAppraisal
from rental_abm.listing_outcomes import copy_rent, local_match_rates, opening_menu, quick_comparable_count, spell_draw

ARMS = ("conservative", "typical", "ambitious", "signed_comparable")
CONFIRMATIONS, QUICK_ROUNDS = 2, 3


def exposure_sample(history, case, seed):
    recent = history.loc[(history.month >= case.month-12) & (history.month < case.month)
                         & (history.area == case.area) & (history.unit != case.unit)]
    visible = set()
    for row in recent[["owner", "unit", "start"]].drop_duplicates().itertuples():
        # A known advertisement stays known until its outcome. Own listings are observed.
        if row.owner == case.owner or spell_draw(seed, case.owner, row.unit, row.start) < case.score:
            visible.add((row.unit, row.start))
    return recent.loc[[pair in visible for pair in zip(recent.unit, recent.start)]]


def prices(case, rows, spread):
    matches = rows.loc[rows.match.eq(1)]
    copy_ask, n = copy_rent(matches.signed_rent.to_numpy(), matches.quality.to_numpy(), case.quality,
                            case.ask, case.floor, case.ceiling)
    menu = opening_menu(case.ask, case.floor, case.ceiling, spread)
    return dict(zip(ARMS, [*menu, copy_ask], strict=True)), n


def candidate_demand(forecast, rows, case, asks):
    if forecast.pricing.vacancy_forecast_rule == "unit_history" or not len(rows):
        # The standard now already uses listing outcomes. The three-quote decision
        # must use the identical curve when scoring the three alternative asks.
        return forecast.vacancy_demand
    return local_match_rates(forecast.vacancy_prior, list(asks.values()), case.floor,
        forecast.pricing.markdown_milestones, rows.ask.to_numpy(), rows.quality.to_numpy(),
        rows.match.to_numpy(), case.quality, price_width=forecast.pricing.outcome_price_width,
        quality_width=forecast.pricing.outcome_quality_width,prior_rounds=forecast.pricing.outcome_prior_rounds)


def forecast_scores(f, ask):
    path, _, _ = f.path(np.array([ask]), HORIZON, 0, None)
    mass = path.mass[:,0]
    offset = np.arange(len(mass))
    reserved = f.vacancy_demand.reserved_share
    # First payment is at the match or one month later for an advance reservation.
    def payment_probability(rounds):
        return mass[offset < rounds].sum() - reserved*mass[offset == rounds-1].sum()
    unpaid = HORIZON - float(mass @ np.maximum(0., HORIZON-offset-reserved))
    return dict(predicted_wait=unpaid, predicted_unpaid12=1.-payment_probability(12),
                predicted_match_first=float(path.first[0]),
                predicted_operating_pv=f.opening(f.floor,HORIZON,rent=ask).net)


@lru_cache(maxsize=3)
def baseline_files(folder):
    return (pd.read_csv(folder/"listing_rounds.csv"), pd.read_csv(folder/"baseline_months.csv").set_index("month"))


@lru_cache(maxsize=3)
def checkpoint_config(folder):
    raw = json.loads((folder/"config_resolved.json").read_text())
    return load_saved_config(folder), "renovation_decision_rule" not in raw["economy"]


def saved_control(folder, month):
    with (folder/f"before_{month}.pkl").open("rb") as stream:
        sim = pickle.load(stream)
    # Older pickles inherit newly added class defaults at unpickle time. Their
    # saved configuration describes which rules actually generated this city.
    sim.config, old_format = checkpoint_config(folder)
    sim.appraisal = LandlordAppraisal(sim.config,sim.city,sim.policy)
    return sim, old_format


def control_digest(events, old_format):
    if not old_format:
        return event_digest(events)
    newer_fields = {"rental_outside_use_pv","comparison_alternative","baseline_outside_use_pv","project_outside_use_pv"}
    return event_digest([{k:v for k,v in row.items() if k not in newer_fields} for row in events])


def follow(folder, case, price, *, control=False):
    sim, old_format = saved_control(folder,case.month)
    sim.focal = (case.month, case.unit)
    sim.trial_price = None if control else price
    _, months = baseline_files(folder)
    monthly = []
    for offset in range(HORIZON):
        sim.focal_viewers, sim.focal_affordable = set(), set()
        sim.step()
        t = sim.city.month
        if control and control_digest(sim.events,old_format) != months.at[t, "event_digest"]:
            raise ValueError(f"Control replay diverged: seed {case.seed}, month {t}, {case.unit}")
        events = [e for e in sim.events if e.get("apartment_id") == case.unit]
        posted = next((e for e in events if e["event"] == "listing_priced"), None)
        if offset == 0 and (sim.forecast_at_origin is None or posted is None
                            or not np.isclose(posted["asking_rent"], price, rtol=0, atol=1e-8)):
            raise ValueError(f"Focal price was not executed: {case.unit}, {price}")
        unit = sim.city.apartments[case.unit]
        lease = sim.city.leases.get(case.unit)
        reserved = case.unit in sim.city.reserved_ids()
        receipts = sum(e["amount"] for e in events if e["event"] == "rent_paid")
        costs = sum(e["amount"] for e in events if e["event"] == "operating_cost_paid")
        monthly.append(dict(offset=offset, month=t, ask=posted["asking_rent"] if posted else None,
                            sampled_viewers=len(sim.focal_viewers), cash_affordable_viewers=len(sim.focal_affordable),
                            listed=int(posted is not None), occupied=int(lease is not None), reserved=int(reserved),
                            matched=int(posted is not None and (lease is not None or reserved)),
                            receipts=receipts, upkeep=costs, state=unit.state,
                            withdrawn=int(unit.withdrawn), discounted_net=(receipts-costs)*
                            sim.config.economy.monthly_discount_factor**(offset+1)))
    return sim.forecast_at_origin, pd.DataFrame(monthly)


def trial(folder, values):
    from types import SimpleNamespace
    case = SimpleNamespace(**values)
    owner_history, _ = baseline_files(folder)
    rows = exposure_sample(owner_history, case, case.seed)
    current_f, typical = follow(folder, case, case.ask, control=True)
    asks, n_comparable = prices(case, rows, current_f.pricing.outcome_quote_spread)
    experimental_f = copy(current_f)  # Detached quote-time appraisal; never change a branch's subsequent decisions.
    experimental_f.vacancy_demand = candidate_demand(current_f, rows, case, asks)
    experimental_f.openings = {}
    experimental_f._review_context = None
    experimental_f._review_decisions = {}
    ledgers = {case.ask: typical}
    outcomes = []
    for name, price in asks.items():
        if price not in ledgers:
            _, ledgers[price] = follow(folder, case, price)
        months = ledgers[price]
        paid = months.loc[months.receipts.gt(0)]
        matches = months.loc[months.matched.eq(1)]
        wait = int(paid.offset.iloc[0]) if len(paid) else HORIZON
        current = forecast_scores(current_f, price)
        empirical = forecast_scores(experimental_f, price)
        outcomes.append(dict(**values, arm=name, price=price, observed_rounds=len(rows),
            observed_spells=len(rows[["unit","start"]].drop_duplicates()), signed_comps=n_comparable,
            unique_prices=len(set(asks.values())),wait=wait, unpaid12=int(wait>=12),
            continuous_listed12=int(months.iloc[:12].listed.eq(1).all() and months.iloc[:12].matched.eq(0).all()),
            match_first=int(months.matched.iloc[0]), match_wait=int(matches.offset.iloc[0]) if len(matches) else HORIZON,
            first_paid_rent=float(paid.receipts.iloc[0]) if len(paid) else None,
            operating_pv=months.discounted_net.sum(), current_replay=int(price==case.ask),
            **{"current_"+k:v for k,v in current.items()}, **{"candidate_"+k:v for k,v in empirical.items()}))
    ledgers = pd.concat([m.assign(seed=case.seed, origin=case.month, unit=case.unit, price=p)
                         for p,m in ledgers.items()],ignore_index=True)
    return pd.DataFrame(outcomes), ledgers


def select_cases(pool, seed, count):
    # Spread origins across calendar months before taking a second listing from any month.
    ranked = pool.sample(frac=1, random_state=seed).drop_duplicates("unit").copy()
    ranked["within_month"] = ranked.groupby("month").cumcount()
    return ranked.sort_values("within_month",kind="stable").head(count).drop(columns="within_month").assign(seed=seed)


def run_trials(root, workers):
    design = json.loads((root/"design.json").read_text())
    cases = pd.concat([select_cases(pd.read_csv(root/str(s)/"openings.csv",float_precision="round_trip"),s,design["per_seed"])
                       for s in design["seeds"]], ignore_index=True)
    cases.to_csv(root/"selected_listings.csv",index=False)
    pricing = json.loads((root/str(design["seeds"][0])/"config_resolved.json").read_text())["pricing"]
    settings = {k:pricing.get(k,getattr(PricingConfig,k)) for k in
                ("outcome_quote_spread","outcome_price_width","outcome_quality_width","outcome_prior_rounds")}
    (root/"trial_design.json").write_text(json.dumps(dict(
        workers=workers, **settings, selections="one random opening per unit, spread across origin months",
        clock="end-of-month cash, first search round at offset 0", arms=list(ARMS)), indent=2))
    out = root/"trials"
    out.mkdir(exist_ok=True)
    with ProcessPoolExecutor(max_workers=workers) as pool:
        jobs = {}
        for values in cases.to_dict("records"):
            key = f"{values['seed']}_{values['month']}_{values['unit']}"
            if not (out/f"{key}_outcomes.csv").exists():
                jobs[pool.submit(trial,root/str(values["seed"]),values)] = key
        for i,future in enumerate(as_completed(jobs),1):
            key = jobs[future]
            outcomes, ledger = future.result()
            ledger.to_csv(out/f"{key}_months.csv",index=False)
            outcomes.to_csv(out/f"{key}_outcomes.csv",index=False)
            print(f"{i}/{len(jobs)} completed {key}",flush=True)
    report(root)


def price_cut_room(ask, floor):
    room = ask - floor
    return np.select([room < 1e-7, room+1e-7 < ask*.1],
                     ["at floor", "partial cut"], default="full 10% cut feasible")


def check_floor_signal(openings, root):
    """Diagnostic only. Estimate simple risk groups on other seeds and score the held-out city."""
    if openings.seed.nunique() < 2:
        return
    data = openings.assign(cut_room_band=price_cut_room(openings.ask, openings.floor))
    scores = []
    for seed, test in data.groupby("seed"):
        train = data.loc[data.seed.ne(seed)]
        for outcome in ("match", "continuous_unmatched12"):
            prior = (1+train[outcome].sum())/(2+len(train))
            forecasts = {"overall": prior}
            # One success and one failure keep small groups away from artificial certainty.
            for group in ("quality_band", "cut_room_band"):
                counts = train.groupby(group, observed=True)[outcome].agg(["sum","size"])
                rate = (1+counts["sum"])/(2+counts["size"])
                forecasts[group] = test[group].map(rate).astype(float).fillna(prior)
            if outcome == "match":
                forecasts["current landlord"] = test.predicted_probability_first
            for name, probability in forecasts.items():
                error = probability-test[outcome].astype(float)
                scores.append(dict(held_out_seed=seed,n=len(test),outcome=outcome,signal=name,
                                   brier=(error**2).mean()))
    pd.DataFrame(scores).to_csv(root/"heldout_demand_signals.csv",index=False)


def baseline_duration_tables(root, design):
    stock = []
    for seed in design["seeds"]:
        folder = root/str(seed)
        rounds, _ = baseline_files(folder)
        first, last = min(design["origins"]), max(design["origins"])
        origin = rounds.loc[rounds.month.eq(rounds.start) & rounds.start.between(first,last)]
        window = rounds.loc[rounds.start.between(first,last) & (rounds.month-rounds.start < 12)]
        spells = window.groupby(["unit","start"]).agg(rounds=("month","size"), matches=("match","sum"))
        spells = origin.merge(spells, on=["unit","start"],validate="1:1")
        openings = pd.read_csv(folder/"openings.csv")[["month","unit","floor"]]
        spells = spells.merge(openings,on=["month","unit"],how="left",validate="1:1")
        spells["continuous_unmatched12"] = spells["rounds"].eq(12) & spells.matches.eq(0)
        spells["cut_room"] = 1-spells.floor/spells.ask
        spells["quality_band"] = pd.cut(spells.quality,[0,2,3,5,10],labels=["1–2",">2–3",">3–5",">5–10"])
        stock.append(spells.assign(seed=seed))
    stock = pd.concat(stock,ignore_index=True)
    stock.to_csv(root/"all_openings_12months.csv", index=False)
    stock.groupby("quality_band",observed=True).agg(openings=("unit","size"),
        continuously_unmatched12=("continuous_unmatched12","sum"), share=("continuous_unmatched12","mean"),
        mean_cut_room_when_recorded=("cut_room","mean"), with_recorded_floor=("floor","count")
        ).to_csv(root/"vacancy_by_quality.csv")
    observed = stock.loc[stock.floor.notna()].copy()
    observed["cut_room_band"] = price_cut_room(observed.ask, observed.floor)
    observed.groupby("cut_room_band").agg(openings=("unit","size"),
        continuously_unmatched12=("continuous_unmatched12","sum"), share=("continuous_unmatched12","mean"),
        mean_quality=("quality","mean"), mean_ask=("ask","mean"), mean_floor=("floor","mean")
        ).to_csv(root/"vacancy_by_price_floor.csv")


def report(root):
    """One vote per selected opening, even when several price arms hit the same bound."""
    trials = root/"trials"
    outcomes = pd.concat((pd.read_csv(f) for f in sorted(trials.glob("*_outcomes.csv"))), ignore_index=True)
    months = pd.concat((pd.read_csv(f) for f in sorted(trials.glob("*_months.csv"))), ignore_index=True)
    design = json.loads((root/"design.json").read_text())
    n = len(pd.read_csv(root/"selected_listings.csv"))
    if len(outcomes) != len(ARMS)*n or outcomes.duplicated(["seed","month","unit","arm"]).any():
        raise ValueError("Incomplete paired experiment")
    outcomes.to_csv(root/"listing_outcomes.csv",index=False)
    months.to_csv(root/"unit_months.csv",index=False)
    keys = ["seed","month","unit"]
    results = []
    for _, g in outcomes.groupby(keys, sort=False):
        by = g.set_index("arm", drop=False)
        menu = by.loc[["typical","conservative","ambitious"]]
        case = next(g.itertuples())
        history, _ = baseline_files(root/str(case.seed))
        known = exposure_sample(history, case, case.seed)
        agreements = ((r.unit, r.quality, r.signed_rent, r.month-r.start+1)
                      for r in known.loc[known.match.eq(1)].itertuples())
        confirmations = quick_comparable_count(agreements, case.quality, by.at["ambitious","price"], QUICK_ROUNDS)
        guarded = menu if confirmations >= CONFIRMATIONS else menu.loc[["typical","conservative"]]
        for label, row in [(a,by.loc[a]) for a in ARMS] + [
            ("three_quote_current_forecast", menu.loc[menu.current_predicted_operating_pv.idxmax()]),
            ("three_quote_local_outcomes", menu.loc[menu.candidate_predicted_operating_pv.idxmax()]),
            ("three_quote_confirmed_increase", guarded.loc[guarded.candidate_predicted_operating_pv.idxmax()])]:
            results.append(dict(**row.to_dict(), rule=label,
                                quick_comps_at_high_ask=confirmations,
                                paired_profit=row.operating_pv-by.at["typical","operating_pv"],
                                paired_wait=row.wait-by.at["typical","wait"]))
    selected = pd.DataFrame(results)
    selected.to_csv(root/"rule_choices.csv",index=False)
    def summarize(data):
        return data.groupby("rule",sort=False).agg(n=("unit","size"),mean_ask=("price","mean"),
            mean_wait=("wait","mean"),unpaid12=("unpaid12","mean"),continuously_listed12=("continuous_listed12","mean"),
            mean_profit=("operating_pv","mean"),profit_diff=("paired_profit","mean"),wait_diff=("paired_wait","mean"),
            higher_profit=("paired_profit",lambda s:s.gt(.005).sum()),lower_profit=("paired_profit",lambda s:s.lt(-.005).sum()))
    summary = summarize(selected)
    summary.to_csv(root/"rule_summary.csv")
    pd.concat({s:summarize(g) for s,g in selected.groupby("seed")}, names=["seed"]).to_csv(root/"rule_by_seed.csv")
    unique = outcomes.drop_duplicates(keys+["price"])
    errors = []
    for model in ("current","candidate"):
        for scope,g in [("all distinct treatments",unique),("current ask",outcomes.loc[outcomes.arm=="typical"])]:
            w = g[model+"_predicted_wait"]
            p = g[model+"_predicted_unpaid12"]
            v = g[model+"_predicted_operating_pv"]
            errors.append(dict(forecast=model, scope=scope,n=len(g), mean_wait_forecast=w.mean(),
                mean_wait_realized=g.wait.mean(), wait_mae=(w-g.wait).abs().mean(),
                predicted_unpaid12=p.mean(), actual_unpaid12=g.unpaid12.mean(), brier12=((p-g.unpaid12)**2).mean(),
                operating_pv_bias=(v-g.operating_pv).mean(), operating_pv_mae=(v-g.operating_pv).abs().mean()))
    pd.DataFrame(errors).to_csv(root/"forecast_accuracy.csv",index=False)
    tier = price_cut_room(selected.ask, selected.floor)
    pd.concat({level:summarize(group) for level,group in selected.groupby(tier)},
              names=["cut_room"]).to_csv(root/"rules_by_cut_room.csv")
    # Describe the background frequency among every fresh origin before the sampling of focal units.
    baseline_duration_tables(root, design)

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = ["Conservative","Current ask","Ambitious","Copy signed rent","Three quotes, current forecast",
             "Three quotes, local outcomes","Require two quick lettings to raise"]
    summary = summary.reindex([*ARMS,"three_quote_current_forecast","three_quote_local_outcomes","three_quote_confirmed_increase"])
    fig,axes=plt.subplots(1,2,figsize=(11,4.8),layout="constrained")
    colors=["#238b8b","#717a86","#b46920","#6776a8","#9881ab","#27649e","#3b7956"]
    for ax,col,xlabel in zip(axes,["mean_wait","profit_diff"],["Months until first rent, capped at 36",
                                                            "36-month operating profit vs current ask ($)"]):
        ax.barh(names,summary[col],color=colors)
        ax.axvline(0,color="black",lw=.8)
        ax.invert_yaxis()
        ax.set_xlabel(xlabel)
        ax.spines[["top","right"]].set_visible(False)
    axes[1].tick_params(labelleft=False)
    fig.suptitle(f"Paired opening-price decisions · {n} listings · free market")
    fig.savefig(root/"paired_price_results.png",dpi=170)
    plt.close(fig)
    verify_decisions(root)


def verify_decisions(root):
    """Reconstruct quote-time public information and verify the two production switches."""
    from dataclasses import replace
    from rental_abm.listing_outcomes import ObservedRounds

    choices = pd.read_csv(root/"rule_choices.csv")
    cases = pd.read_csv(root/"selected_listings.csv",float_precision="round_trip")
    checks = []
    origin_offers = {}
    for case in cases.itertuples():
        folder = root/str(case.seed)
        sim, old_format = saved_control(folder,case.month)
        history, digests = baseline_files(folder)
        recent = history[history.month.between(case.month-12, case.month-1)]
        for row in recent.itertuples():
            post = sim.city.posted_rents[row.month][row.unit]
            post.matched = bool(row.match)
            post.agreed_rent = row.signed_rent if row.match else None
        sim.focal = (case.month,case.unit)
        sim.focal_viewers, sim.focal_affordable = set(), set()
        sim.step()
        if control_digest(sim.events,old_format) != digests.at[case.month,"event_digest"]:
            raise ValueError("Reconstructed control changed the origin month's events")
        for event in sim.events:
            if event["event"] == "listing_priced" and "opening_quote" in event and event["listing_age"] == 0:
                key = case.seed, case.month, event["apartment_id"]
                origin_offers[key] = dict(seed=case.seed, month=case.month, unit=event["apartment_id"],
                    predicted_probability_first=event["first_month_lease_probability"],
                    predicted_operating_pv=event["opening_net_income_pv"])
        original = sim.forecast_at_origin
        evidence = ObservedRounds(sim.city, case.month, original.pricing.listing_history_months, case.seed,
                                  original.pricing.own_listing_memory_months)
        unit = sim.city.apartments[case.unit]
        for rule, label, confirmations in (("copy_signed_comparable","signed_comparable",0),
                ("three_quote_outcomes","three_quote_local_outcomes",0),
                ("three_quote_outcomes","three_quote_confirmed_increase",CONFIRMATIONS)):
            f = copy(original)
            f.pricing = replace(f.pricing,opening_decision_rule=rule,
                                vacancy_forecast_rule=("peer_history" if rule == "three_quote_outcomes" and
                                    original.pricing.vacancy_forecast_rule == "market_prior" else original.pricing.vacancy_forecast_rule),
                                outcome_min_quick_comps_for_increase=confirmations, outcome_quick_match_rounds=QUICK_ROUNDS)
            f.openings, f.departures = {}, {}
            f.vacancy_demand = original.vacancy_prior
            evidence.configure(f, unit, unit.quality, sim.city.landlords[unit.owner_id])
            quote = f.opening(f.floor).rent
            row = choices[(choices.seed == case.seed)&(choices.unit == case.unit)&(choices.rule == label)].iloc[0]
            checks.append(dict(seed=case.seed,month=case.month,unit=case.unit,rule=rule,variant=label,
                trial_quote=row.price,production_quote=quote,
                observed_rounds=f.observed_rounds, agreement=(np.isclose(quote,row.price,rtol=0,atol=1e-7)
                    and f.observed_rounds == row.observed_rounds and f.signed_comps == row.signed_comps)))
    checks = pd.DataFrame(checks)
    checks.to_csv(root/"decision_verification.csv",index=False)
    stock = pd.read_csv(root/"all_openings_12months.csv")
    forecast = pd.DataFrame(origin_offers.values()).merge(stock,on=["seed","month","unit"],validate="1:1")
    forecast.to_csv(root/"baseline_opening_forecasts.csv",index=False)
    check_floor_signal(forecast, root)
    if not checks.agreement.all():
        raise ValueError("Some production choices diverge from the ex ante diagnostic; inspect decision_verification.csv")
