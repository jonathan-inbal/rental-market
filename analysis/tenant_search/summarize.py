"""Summarize a complete set of one-at-a-time waiting branches and fixed-menu choices."""
import argparse
from pathlib import Path
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


LABELS = {"current":"0.50 / 0", "add_0.125":"0.50 / 0.125", "add_0.25":"0.50 / 0.25",
          "split_0.125":"0.375 / 0.125", "split_0.25":"0.25 / 0.25"}


def summarize(path):
    c = pd.read_csv(path/"cohorts.csv")
    w = pd.read_csv(path/"waiting_choices.csv")
    a = pd.read_csv(path/"attachment_choices.csv")
    design = json.loads((path/"design.json").read_text())
    assert design["per_date"] == 0 and c.booked.equals(c.paired_sample)
    all_book = w[w.cohort.eq("forced_wait")].copy()
    natural = w[w.cohort.eq("natural_wait")]
    booked = all_book[all_book.control_move_completed.eq(True)].copy()
    assert np.allclose(booked.sample_weight, 1.)
    u = booked.waiting_gain_monthly_utility
    eps = 1e-7
    money = booked.waiting_gain_monthly_dollars
    measurable = money.notna() & u.abs().gt(eps)
    assert (np.sign(money[measurable]) == np.sign(u[measurable])).all()
    assert w.recall_gain_monthly_utility.dropna().ge(-eps).all()
    booked["direction"] = np.select([u.gt(eps), u.lt(-eps), u.abs().le(eps)], ["better", "worse", "equal"], default="unvalued")
    booked["band"] = pd.cut(booked.notice_cushion_dollars, [-np.inf,50,150,np.inf], labels=["up to $50","$50 to $150","over $150"])
    def describe(group):
        dollars = group.waiting_gain_monthly_dollars
        return dict(decisions=len(group), better=group.direction.eq("better").sum(),
                    worse=group.direction.eq("worse").sum(), equal=group.direction.eq("equal").sum(),
                    unvalued=group.direction.eq("unvalued").sum(),
                    favorite_lost_pct=100*(group.favorite_survived==False).mean(),
                    recall_improves_pct=100*group.recall_strict_gain.mean(),
                    rent_equivalents=dollars.notna().sum(), median_dollars=dollars.median(),
                    mean_dollars=dollars.mean(), p25_dollars=dollars.quantile(.25), p75_dollars=dollars.quantile(.75),
                    median_given_gain=dollars[group.direction.eq("better")].median(),
                    median_given_loss=dollars[group.direction.eq("worse")].median())
    by = pd.DataFrame([dict(band=label, **describe(g)) for label,g in
                       [("all",booked), *booked.groupby("band", observed=True),
                        ("no finite dollar cushion",booked[booked.band.isna()])]])
    by.to_csv(path/"waiting_summary.csv", index=False)
    counts = pd.crosstab(a.variant,a.choice).reindex(LABELS, fill_value=0)
    counts.to_csv(path/"attachment_summary.csv")
    pd.crosstab([a.variant, a.baseline],a.choice).to_csv(path/"attachment_transitions.csv")
    base = a[a.variant.eq("current")].copy()
    assert len(base)==c.notices.sum() and (base.choice==base.baseline).all()
    assert (base.area_months >= base.home_months).all()
    base["income_band"] = pd.qcut(base.income, 3, labels=["lower third","middle third","upper third"])
    base.groupby("income_band", observed=True).neighborhood_premium_dollars.agg(["count","median"]).to_csv(path/"attachment_rent_equivalents.csv")
    recall = w.groupby("cohort").agg(traced=("month","size"), strict_improvements=("recall_strict_gain","sum"),
        mean_extra_listings=("extra_from_recall","mean"), selected_prior_favorite=("chooses_old_favorite","sum"))
    seen = w.groupby("cohort")[["visible_first","remembered_live"]].sum()
    recall["prior_listing_exposures_lost_pct"] = 100*(1-seen.remembered_live/seen.visible_first)
    recall.to_csv(path/"recall_summary.csv")
    # Convert one household's timing strategy at a time. A threshold is evaluated on
    # its recorded eligible choices, without feeding its results back into future cohorts.
    thresholds = []
    for cap in (0, 50, 100, 150, 300, np.inf):
        select = booked.notice_cushion_dollars.le(cap) if cap != np.inf else pd.Series(True,index=booked.index)
        assert booked.loc[select,"waiting_gain_monthly_utility"].notna().all()
        metric = booked.waiting_gain_monthly_utility.where(select, 0)
        thresholds.append(dict(wait_if_cushion_at_most=cap, wait=select.sum(), book=len(select)-select.sum(),
                             mean_monthly_utility_change=metric.mean(),
                             changed_better=(metric>eps).sum(), changed_worse=(metric<-eps).sum()))
    pd.DataFrame(thresholds).to_csv(path/"waiting_thresholds.csv",index=False)
    fig, (ax, bx) = plt.subplots(1,2,figsize=(12,4.8),layout="constrained",gridspec_kw={"width_ratios":[1,1.3]})
    bands = by[by.band.isin(["up to $50","$50 to $150","over $150"]) & by.decisions.gt(0)]
    def stack(axis, xs, columns, colors, labels):
        left = np.zeros(len(xs))
        for h, col, label in zip(columns,colors,labels):
            axis.barh(xs,h,left=left,color=col,label=label)
            left = left+h
        axis.set_xlim(0,100)
        axis.set_xlabel("Share of decisions (%)")
        axis.invert_yaxis()
        axis.legend(loc="upper left",bbox_to_anchor=(0,-.2),ncol=2,frameon=False)
        axis.spines[["top","right"]].set_visible(False)
    stack(ax,[f"{s}  (n={n})" for s,n in zip(bands.band,bands.decisions)],
          [100*bands[k].values/bands.decisions.values for k in ["better","equal","worse"]],
          ["#007E72","#B1B6BD","#BC532F"],["Better","Equal","Worse"])
    ax.set_title("Waiting one month",loc="left")
    ax.set_ylabel("First favorite's lead over fallback\n(monthly rent equivalent)")
    keys = ["renew","within","across","suburbs"]
    shares = counts.reindex(columns=keys,fill_value=0).div(counts.sum(axis=1),axis=0)*100
    stack(bx,[LABELS[k] for k in shares.index],[shares[k].values for k in keys],
          ["#456684","#159187","#D38A2E","#7C6196"],["Renewal","Local move","Other neighborhood","Suburbs"])
    bx.set_title("Preferred option at notice",loc="left")
    bx.set_ylabel("Apartment / neighborhood weight")
    fig.savefig(path/"diagnostic.png",dpi=180)
    plt.close(fig)
    print(c.sum().to_string(), "\n",by.round(2).to_string(index=False), "\n",counts.to_string())
    print(recall.round(2).to_string(), "\n",pd.DataFrame(thresholds).round(5).to_string(index=False))
    print(base.neighborhood_premium_dollars.describe().round(2).to_string())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    summarize(p.parse_args().directory)
