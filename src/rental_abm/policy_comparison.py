"""Matched household comparisons from saved outcomes; never changes simulation decisions."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import t as student_t
from .social_preferences import composition_score
from .decisions.utility import QualityCurve, centered_quality, quality_center, spending_weight


def common_suburban_price(path, prices, economy):
    """Revalue observed resident months at identical outside prices, including newly feasible suburbs."""
    columns = ["month","status","income","alpha","utility_consumption","utility","suburbs_nonspending_utility"]
    pieces = []
    for rows in pd.read_csv(path/"tenants.csv", usecols=columns, chunksize=100000):
        rows = rows[rows.month.gt(0) & rows.status.eq("resident")].copy()
        spending = (rows.income - economy["monthly_nonhousing_expenses"] - rows.month.map(prices)).clip(lower=0)
        k = spending_weight(rows.alpha, economy["spending_utility_multiplier"])
        rows["common_price_consumer_surplus"] = rows.utility_consumption * (
            1 - spending * np.exp((rows.suburbs_nonspending_utility - rows.utility)/k))
        pieces.append(rows.groupby("month").common_price_consumer_surplus.sum())
    total = pd.concat(pieces).groupby(level=0).sum().reindex(prices.index,fill_value=0.)
    return total


def opening_outcomes(path, cfg):
    """One monthly outcome per shared opening resident until demographic exit."""
    initial = json.loads((path/"initial_state.json").read_text())
    members = {v["tenant_id"]:initial["tenants"][v["tenant_id"]] for v in initial["leases"].values()}
    households = pd.DataFrame.from_dict(members, orient="index")
    if households.empty:
        return pd.DataFrame(columns=["month","tenant_id","hardship","u","y","r","ref","k","b","d","time","exponent","sensitivity","expense"])
    households.index.name = "tenant_id"
    e = cfg["economy"]
    curve = QualityCurve.from_settings(e, initial.get("quality_income_ratios"), initial["commute_times"])
    months = pd.read_csv(path/"monthly.csv").set_index("month")
    fields = ["month","tenant_id","status","utility","income","rent","apartment_quality","attachment_utility_bonus",
              "coethnic_utility_bonus","commute_minutes","neighborhood_attachment_utility_bonus"]
    histories = pd.read_csv(path/"tenants.csv", usecols=lambda c: c in fields, dtype={"tenant_id":str})
    histories = histories[histories.tenant_id.isin(members) & histories.month.gt(0)]
    residents = histories[histories.status.eq("resident")].set_index(["month","tenant_id"])
    terminal = histories[histories.status.eq("priced_out")].set_index("tenant_id").month
    bench = (initial["outside_benchmark"] if e["outside_option_mode"] == "initial_average" else
             {"quality": e["outside_quality"], "attributes": e["outside_attributes"]})
    streams = {tid:list(v["buyout_income_streams"]) for tid,v in members.items()}
    with (path/"events.jsonl").open() as events:
        for line in events:
            if '"buyout_completed"' in line:
                deal = json.loads(line)
                if deal["tenant_id"] in streams:
                    streams[deal["tenant_id"]].append(dict(start_month=deal["income_stream_start_month"],
                        end_month=deal["income_stream_end_month"],monthly_amount=deal["monthly_income_added"]))
    attributes = bench["attributes"]
    level = e["utility_attribute_reference"]
    h = households
    exponent = e["income_preference_sensitivity"]
    sensitivity = e["commute_income_sensitivity"]
    expense = e["monthly_nonhousing_expenses"]
    b = h.theta.map(
        lambda theta: sum(w*max(0.,attributes.get(key,0.)-level) for key,w in theta.items()))
    if curve is None:
        b += h.alpha * max(0., np.log(bench["quality"] / e["utility_quality_reference"]))
    weights = e["demographics"].get("pop_dist",[.25]*4)
    shares = dict(zip("ABCD",np.array(weights)/sum(weights)))
    d = h.suburbs_affinity + h.coethnic_preference * composition_score(
        h.demographic_group.map(shares).fillna(0.), e.get("coethnic_target_share", 1.0))
    commute = h.work_neighborhood_id.map(initial["commute_times"].get("suburbs", {})).fillna(0.)
    months_by_id = h.demographic_exit_month.astype(float).fillna(np.inf)
    retirement = h.retirement_month.astype(float).fillna(np.inf)
    income_changes = pd.Series(1.,index=h.index)
    months_with_streams = {tid:ss for tid,ss in streams.items() if ss}
    recipients = list(months_with_streams)
    resident_months = set(residents.index.get_level_values("month"))
    records = []
    for month,market in months.iterrows():
        for change in cfg["income_changes"]:
            if change["month"] == month:
                if change["tenant_id"] == "*":
                    income_changes *= change["multiplier"]
                elif change["tenant_id"] in income_changes:
                    income_changes.loc[change["tenant_id"]] *= change["multiplier"]
        frame = pd.DataFrame(index=h.index)
        frame["y"] = h.income * market.income_price_index * income_changes * np.where(retirement<=month,h.retirement_ratio,1.)
        if recipients:
            payments = [sum(s["monthly_amount"] for s in ss if s["start_month"]<=month<s["end_month"])
                        for ss in months_with_streams.values()]
            frame.loc[recipients,"y"] += payments
        frame["r"] = market.suburbs_rent
        frame["b"],frame["d"] = b,d
        minutes = pd.Series(np.where((retirement<=month) | h.work_neighborhood_id.isna(),0.,commute),index=h.index)
        city = residents.loc[month] if month in resident_months else residents.droplevel(0).iloc[0:0]
        frame.loc[city.index,"r"] = city.rent
        frame.loc[city.index,"y"] = city.income
        frame.loc[city.index,"d"] = city.attachment_utility_bonus + city.coethnic_utility_bonus + city.get("neighborhood_attachment_utility_bonus", 0.)
        minutes.loc[city.index] = city.commute_minutes
        x = e["commute_utility_strength"] * minutes/60 if e["commuting_enabled"] else minutes*0
        frame["time"] = (1-h.alpha)*x/(1+x)
        frame["ref"] = market.utility_income_reference
        frame["k"] = spending_weight(h.alpha, e["spending_utility_multiplier"])
        frame["exponent"],frame["sensitivity"],frame["expense"] = exponent,sensitivity,expense
        spending = frame.y-frame.r-expense
        frame["hardship"] = (spending<=0) | terminal.reindex(h.index).eq(month)
        scale = (frame.y/frame.ref)**exponent
        with np.errstate(divide="ignore", invalid="ignore"):
            monetary = frame.k*np.log(spending.where(spending>0))-frame.time*np.log1p(sensitivity*frame.y/frame.ref)
        quality_term = pd.Series(0., index=h.index)
        if curve:
            frame["quality"] = bench["quality"]
            frame.loc[city.index, "quality"] = city.apartment_quality
            frame["center_intercept"] = curve.base + h.quality_center_offset
            frame["lower_slope"], frame["upper_slope"], frame["log_knot"] = curve.lower_slope, curve.upper_slope, curve.log_knot
            frame["quality_weight"] = curve.amplitude(h.alpha)
            frame["quality_softness"] = curve.softness
            center = curve.center(h.quality_center_offset, frame.y / frame.ref)
            quality_term = frame.quality_weight * centered_quality(frame.quality, center, curve.softness)
        # Strip the signed quality term before recovering the nonnegative amenity
        # premium. Counterfactual income changes each term by a different rule.
        residual = city.utility - (monetary + frame.d + quality_term).loc[city.index]
        frame.loc[city.index, "b"] = (residual / scale.loc[city.index]).clip(lower=0)
        frame["u"] = (monetary + scale * frame.b + frame.d + quality_term).where(~frame.hardship)
        frame["month"] = month
        records.append(frame[months_by_id>month].reset_index())
    return pd.concat(records,ignore_index=True)


def paired_income_gain(outcomes, reference, *, after_month=None):
    """Dollars removable from this month's realized bundle at the other policy's utility."""
    keys = ["month","tenant_id"]
    left = outcomes.set_index(keys).sort_index()
    right = reference.set_index(keys).sort_index()
    if not left.index.equals(right.index):
        raise ValueError("Fixed-cohort comparison requires identical opening households and survival")
    if after_month is not None:
        keep = left.index.get_level_values("month") > after_month
        left, right = left.loc[keep], right.loc[keep]
    observed = ~(left.hardship.astype(bool) | right.hardship.astype(bool))
    a = left[observed]
    goal = right.loc[observed,"u"].to_numpy()
    k,b,d,time,ref,exp,sens,expense,r,y = a[["k","b","d","time","ref","exponent","sensitivity","expense","r","y"]].to_numpy(float).T
    if "quality_weight" in a:
        q, intercept, lower_slope, upper_slope, knot, weight, softness = a[
            ["quality", "center_intercept", "lower_slope", "upper_slope", "log_knot", "quality_weight", "quality_softness"]].to_numpy(float).T
    def utility(c):
        total = c + r + expense
        value = k*np.log(c)+b*(total/ref)**exp+d-time*np.log1p(sens*total/ref)
        if "quality_weight" in a:
            value += weight * centered_quality(q, quality_center(intercept, lower_slope, upper_slope, knot, total/ref), softness)
        return value
    low = np.zeros(len(a))
    high = np.maximum(1.,y-r-expense)
    for _ in range(100):
        short = utility(high) < goal
        if not short.any():
            break
        high[short] *= 2
    else:
        raise ValueError("Could not bracket the income-equivalent comparison")
    for _ in range(64):
        mid = (low+high)/2
        short = utility(mid)<goal
        low,high = np.where(short,mid,low),np.where(short,high,mid)
    frame = pd.DataFrame(index=left.index)
    frame["valued_households"] = observed
    frame["policy_hardship_months"] = left.hardship
    frame["reference_hardship_months"] = right.hardship
    frame["unvalued_households"] = ~observed
    frame["realized_bundle_income_gain"] = np.nan
    frame.loc[observed,"realized_bundle_income_gain"] = y-(r+expense+(low+high)/2)
    return frame.groupby(level="month").sum(min_count=1)


def save_matched_accounts(paths, folder, *, reference_name="free_market"):
    from .report_window import burn_in_for_run
    paths = [Path(p) for p in paths]
    settings = {p:json.loads((p/"config_resolved.json").read_text()) for p in paths}
    base = next((p for p,c in settings.items() if c["run"]["scenario"]==reference_name), None)
    if base is None:
        return
    cfg = settings[base]
    def supported(settings):
        return (settings["economy"].get("utility_quality_reference") is not None
                and settings["components"]["utility"] == "income_sensitive"
                and settings["components"]["consumption"] == "income_budget")

    if not supported(cfg):
        return
    for path, run_settings in settings.items():
        if not supported(run_settings):
            raise ValueError(f"Matched welfare requires income_sensitive, income_budget and fixed utility anchors in {path}")
        if run_settings["economy"]["spending_utility_multiplier"] < 1:
            raise ValueError(f"Matched income inversion requires spending multiplier >= 1 in {path}")
    prices = pd.read_csv(base/"monthly.csv").set_index("month").suburbs_rent
    reference = opening_outcomes(base,cfg)
    results = []
    for path in paths:
        c = settings[path]
        outcomes = reference if path==base else opening_outcomes(path,c)
        burn = burn_in_for_run(path)
        monthly = paired_income_gain(outcomes,reference,after_month=burn).reindex(prices.index)
        for field in ["valued_households","policy_hardship_months","reference_hardship_months","unvalued_households"]:
            monthly[field] = monthly[field].fillna(0).astype(int)
        w = pd.read_csv(path/"monthly_surplus.csv").set_index("month")
        housing = common_suburban_price(path,prices,c["economy"])
        monthly["common_price_consumer_surplus"] = housing + w.get("buyout_lump_sums_received", 0.)
        monthly["common_price_social_surplus"] = monthly.common_price_consumer_surplus + w.producer_surplus
        monthly["common_suburban_rent"] = prices
        monthly["policy"],monthly["reference"],monthly["seed"] = c["run"]["scenario"],reference_name,c["run"]["seed"]
        results.append(monthly.loc[monthly.index > burn])
    pd.concat(results).to_csv(Path(folder)/"matched_monthly_accounts.csv")


def save_paired_intervals(summary, folder, control):
    rows = []
    metrics = ["consumer_surplus","producer_surplus","social_surplus","renovation_displacements","buyouts","final_occupancy"]
    for name, group in summary.groupby("scenario"):
        if name==control:
            continue
        delta = group.set_index("seed")[metrics] - summary[summary.scenario==control].set_index("seed")[metrics]
        for metric in metrics:
            values=delta[metric].dropna()
            n=len(values)
            margin=student_t.ppf(.975,n-1)*values.std()/np.sqrt(n) if n>1 else np.nan
            avg=values.mean()
            rows.append((name,control,metric,n,avg,avg-margin,avg+margin))
    pd.DataFrame(rows,columns=["policy","control","metric","paired_seeds","mean_difference","lower_95","upper_95"]).to_csv(
        Path(folder)/"paired_policy_differences.csv",index=False)

