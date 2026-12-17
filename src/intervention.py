"""
Intervention plan: which retention action pays off at which contact tier
(run src/run_sql.py and src/early_warning.py first).

    python src/intervention.py

Inputs measured from data
  - churn probability per renewal (gradient boosting, test period May-Oct 2026)
  - whether the customer actually cancelled (y)
  - plan price, and the value of a saved customer: expected paid months over
    the next 12 months from renewal hazards at the same tenure

Assumptions (cannot be measured without an experiment; varied in sensitivity)
  - cost and save rate of each action (CHANNELS)
  - a saved customer stays twice as likely to churn as an average customer
    of the same tenure (SAVED_HAZARD_MULT)
"""
from __future__ import annotations

import warnings
from pathlib import Path

import duckdb
import matplotlib
import numpy as np
import pandas as pd
from scipy.stats import norm

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "streamth.duckdb"
SCORES = ROOT / "data" / "processed" / "test_scores.csv"
REP = ROOT / "reports"
FIG = REP / "figures"

PRICE = {"P1": 99, "P2": 219, "P3": 349}
HORIZON_MONTHS = 12
SAVED_HAZARD_MULT = 2.0
SMS_COST = 2.0

# cost per contacted customer and default save rate (share of would-be churners kept)
CHANNELS = {
    "SMS / push": {"cost": SMS_COST, "save": 0.05},
    "Retention call": {"cost": 40.0, "save": 0.15},
    "50% off next month": {"cost": SMS_COST, "save": 0.25, "discount": 0.5},
}
SAVE_GRID = np.round(np.arange(0, 0.4001, 0.01), 2)
BANDS = [("Top 5%", 0, 0.05), ("Next 5% (5–10%)", 0.05, 0.10), ("Next 10% (10–20%)", 0.10, 0.20)]
TIERS = (0.05, 0.10, 0.20)
COLORS = {"SMS / push": "#2a78d6", "Retention call": "#1a9e8f", "50% off next month": "#eb6834"}
SURFACE, INK, INK2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#b9b8b3", "#e7e6e2"


# ------------------------------------------------------------ value of a save
def renewal_hazards() -> pd.Series:
    con = duckdb.connect(str(DB), read_only=True)
    h = con.execute("""SELECT k, AVG((churned OR ended_involuntary)::INT) AS h
                       FROM renewal_snapshots GROUP BY k ORDER BY k""").df().set_index("k").h
    con.close()
    return h


def expected_paid_months(k: int, h: pd.Series, mult: float) -> float:
    """Paid months over the next 12 if the customer renews at tenure k."""
    late = h.iloc[-10:].mean()
    alive, total = 1.0, 1.0                      # pays this renewal
    for j in range(1, HORIZON_MONTHS):
        alive *= 1 - min(h.get(k + j, late) * mult, 0.95)
        total += alive
    return total


def load() -> pd.DataFrame:
    d = pd.read_csv(SCORES)
    h = renewal_hazards()
    months = {k: expected_paid_months(k, h, SAVED_HAZARD_MULT) for k in d.k.unique()}
    months_avg = {k: expected_paid_months(k, h, 1.0) for k in d.k.unique()}
    d["price"] = d.plan_id.map(PRICE)
    d["value_saved"] = d.price * d.k.map(months)        # value if a churner is kept
    d["value_avg"] = d.price * d.k.map(months_avg)      # value of an ordinary renewer
    d["rank"] = d.groupby("month").p_churn.rank(ascending=False, pct=True, method="first")
    return d


# ------------------------------------------------------------- ROI per group
def net_value(g: pd.DataFrame, ch: str, save: float, backfire: float = 0.0,
              unit_cost: float | None = None, discount: float | None = None) -> dict:
    """Monthly figures for contacting everyone in g with one action (realised outcomes).

    unit_cost / discount override the CHANNELS defaults (used by the dashboard simulator).
    """
    c = CHANNELS[ch]
    unit_cost = c["cost"] if unit_cost is None else unit_cost
    discount = c.get("discount", 0.0) if discount is None else discount
    months = g.month.nunique()
    churn, stay = g[g.y == 1], g[g.y == 0]
    saves = save * len(churn)
    gained = save * churn.value_saved.sum()
    cost = unit_cost * len(g)
    if discount:                 # everyone who pays next month gets the discount
        cost += discount * (stay.price.sum() + save * churn.price.sum())
    lost = backfire * stay.value_avg.sum()          # contact reminds them to cancel
    return {"contacts": len(g) / months, "churners": len(churn) / months, "saves": saves / months,
            "value_kept": gained / months, "cost": cost / months, "backfire_loss": lost / months,
            "net": (gained - cost - lost) / months}


def breakeven(g: pd.DataFrame, ch: str) -> float:
    n0, n1 = net_value(g, ch, 0)["net"], net_value(g, ch, 1)["net"]
    return -n0 / (n1 - n0)


def roi_tables(d: pd.DataFrame):
    tier_rows, band_rows, sens_rows = [], [], []
    for cap in TIERS:
        g = d[d["rank"] <= cap]
        for ch, c in CHANNELS.items():
            r = net_value(g, ch, c["save"])
            tier_rows.append({"tier": f"{cap:.0%}", "channel": ch, "save_rate": c["save"], **r,
                              "roi": r["net"] / r["cost"], "breakeven_save_rate": breakeven(g, ch)})
            for s in SAVE_GRID:
                sens_rows.append({"tier": f"{cap:.0%}", "channel": ch, "save_rate": s,
                                  "net": net_value(g, ch, s)["net"]})
    for name, lo, hi in BANDS:
        g = d[(d["rank"] > lo) & (d["rank"] <= hi)]
        for ch, c in CHANNELS.items():
            r = net_value(g, ch, c["save"])
            band_rows.append({"band": name, "channel": ch, "precision": g.y.mean(), **r,
                              "breakeven_save_rate": breakeven(g, ch)})
    return pd.DataFrame(tier_rows), pd.DataFrame(band_rows), pd.DataFrame(sens_rows)


def backfire_table(d: pd.DataFrame) -> pd.DataFrame:
    g = d[d["rank"] <= 0.10]
    rows = []
    for b in (0.0, 0.005, 0.01, 0.02):
        for ch, c in CHANNELS.items():
            r = net_value(g, ch, c["save"], backfire=b)
            rows.append({"backfire_rate": b, "channel": ch, "net": r["net"], "backfire_loss": r["backfire_loss"]})
    return pd.DataFrame(rows)


# ------------------------------------------------------- budget-constrained
def budget_plan(d: pd.DataFrame, budgets=(10_000, 30_000, 60_000, 100_000),
                backfire: float = 0.0) -> pd.DataFrame:
    """Each month, choose customers and one action each to maximise expected net value
    within a budget. Uses predicted probabilities, as the team would before knowing
    outcomes. Greedy on value per baht, where a customer can first get the cheapest
    worthwhile action and later be upgraded to a dearer one (multiple-choice knapsack)."""
    months = d.month.nunique()
    ev, cost = {}, {}
    for ch, c in CHANNELS.items():
        cost[ch] = c["cost"] + c.get("discount", 0) * d.price * (1 - d.p_churn + d.p_churn * c["save"])
        ev[ch] = (d.p_churn * c["save"] * d.value_saved - cost[ch]
                  - backfire * (1 - d.p_churn) * d.value_avg)
    order = sorted(CHANNELS, key=lambda ch: CHANNELS[ch]["cost"])      # SMS, call, discount
    steps = []
    for i in d.index:
        prev_ev, prev_cost, prev_ch = 0.0, 0.0, None
        for ch in order:
            e, c = ev[ch][i], cost[ch][i]
            if e > prev_ev and c > prev_cost:                          # a worthwhile step up
                steps.append((d.month[i], i, ch, prev_ch, e - prev_ev, c - prev_cost))
                prev_ev, prev_cost, prev_ch = e, c, ch
    st = pd.DataFrame(steps, columns=["month", "idx", "channel", "base", "d_ev", "d_cost"])
    st["ratio"] = st.d_ev / st.d_cost
    rows = []
    for B in budgets:
        chosen = {}
        for _, m in st.groupby("month"):
            spend = 0.0
            for r in m.sort_values("ratio", ascending=False).itertuples():
                if r.d_cost + spend > B:
                    continue
                if r.base is not None and chosen.get(r.idx) != r.base:
                    continue                                           # upgrade needs its base step
                chosen[r.idx] = r.channel
                spend += r.d_cost
        pick = pd.Series(chosen, name="channel")
        sub = d.loc[pick.index].assign(channel=pick.values)
        realised = sum(net_value(g, ch, CHANNELS[ch]["save"], backfire)["net"] * months
                       for ch, g in sub.groupby("channel")) / months
        spend = sum(cost[ch][g.index].sum() for ch, g in sub.groupby("channel")) / months
        exp_net = sum(ev[ch][g.index].sum() for ch, g in sub.groupby("channel")) / months
        mix = sub.channel.value_counts() / months
        keep = sub.y * sub.channel.map(lambda ch: CHANNELS[ch]["save"])   # realised saves
        rows.append({"backfire_rate": backfire, "budget_thb": B, "contacts": len(sub) / months,
                     "spend": spend, "expected_net": exp_net, "realised_net": realised,
                     "saves": keep.sum() / months, "saved_mrr": (keep * sub.price).sum() / months,
                     **{f"n_{k}": mix.get(k, 0) for k in CHANNELS}})
    return pd.DataFrame(rows)


# ---------------------------------------------------------- uplift segments
def uplift_proxies(d: pd.DataFrame) -> pd.DataFrame:
    """Observable proxies for the four uplift segments. These are hypotheses for the
    experiment to confirm; the data contain no treatment, so uplift itself is unknown."""
    top = d["rank"] <= 0.10
    months = d.month.nunique()
    groups = {
        "Lost cause? silent 30+ days (top 10%)": top & (d.days_since_last_view >= 30),
        "Persuadable? price-sensitive: Basic or promo, months 1–3 (top 10%)":
            top & (d.days_since_last_view < 30) & ((d.plan_id == "P1") | ((d.promo_first_sub == 1) & (d.k <= 3))),
        "Persuadable? service failure: unresolved ticket (top 10%)":
            top & (d.days_since_last_view < 30) & (d.unresolved_60d >= 1),
        "Persuadable? not activated, months 1–3 (top 10%)":
            top & (d.days_since_last_view < 30) & (d.activated == 0) & (d.k <= 3),
        "Persuadable? early binge on one title (top 10%)": top & (d.binge_early == 1),
        "Sleeping dog? 7+ months, ≤ 2 sessions in 30 days (outside top 10%)":
            ~top & (d.k >= 7) & (d.sessions_30d <= 2),
        "Sure thing: lowest-risk half": d["rank"] > 0.5,
    }
    return pd.DataFrame([{"segment": k, "customers_per_month": m.sum() / months,
                          "churn_rate": d.y[m].mean()} for k, m in groups.items()])


# ------------------------------------------------------------- group plan
def group_plan(seat_price: float = 115.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    con = duckdb.connect(str(DB), read_only=True)
    s = con.execute("""
        WITH vol AS (
            SELECT COUNT(*) AS cancels FROM subscriptions
            WHERE cancel_type = 'voluntary' AND end_date >= DATE '2026-05-01'),
        sv AS (
            SELECT COUNT(*) AS answers,
                   SUM((reason = 'joined_shared_account')::INT) AS shared,
                   SUM((reason = 'joined_shared_account' AND switched_to = 'StreamTH shared account')::INT) AS shared_streamth
            FROM exit_survey e JOIN subscriptions s USING (sub_id)
            WHERE s.end_date >= DATE '2026-05-01')
        SELECT * FROM vol, sv""").df().iloc[0]
    con.close()
    months = 6
    response = s.answers / s.cancels
    est = pd.DataFrame([{
        "voluntary_cancellations_per_month": s.cancels / months,
        "survey_response_rate": response,
        "shared_share_of_answers": s.shared / s.answers,
        "est_shared_leavers_per_month": s.cancels / months * s.shared / s.answers,
        "of_which_to_streamth_shared": s.shared_streamth / s.shared,
    }])
    # a solo subscriber who moves into a group seat pays seat_price instead of the plan price
    be = pd.DataFrame([{"solo_plan": n, "solo_price": p, "seat_price": seat_price,
                        "change_per_switcher": seat_price - p,
                        "new_paid_seats_to_offset_one_switcher": max(0, p - seat_price) / seat_price}
                       for n, p in (("Basic with ads", 99), ("Standard", 219), ("Premium", 349))])
    return est, be


# ------------------------------------------------------------ A/B test size
def sample_size(p0: float, p1: float, alpha=0.05, power=0.8) -> int:
    z_a, z_b = norm.ppf(1 - alpha / 2), norm.ppf(power)
    pbar = (p0 + p1) / 2
    n = ((z_a * np.sqrt(2 * pbar * (1 - pbar)) + z_b * np.sqrt(p0 * (1 - p0) + p1 * (1 - p1))) ** 2
         / (p0 - p1) ** 2)
    return int(np.ceil(n))


def ab_design(d: pd.DataFrame) -> pd.DataFrame:
    g = d[d["rank"] <= 0.10]
    p0 = g.y.mean()
    per_month = len(g) / g.month.nunique()
    rows = []
    for ch, c in CHANNELS.items():
        for s in (c["save"], breakeven(g, ch)):
            p1 = p0 * (1 - s)
            n = sample_size(p0, p1)
            rows.append({"arm": ch, "save_rate_to_detect": s, "control_churn": p0,
                         "treated_churn": p1, "n_per_arm": n,
                         "months_with_4_equal_arms": n / (per_month / 4),
                         "months_with_3_equal_arms": n / (per_month / 3)})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------- charts
def style(ax):
    ax.set_facecolor(SURFACE)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.tick_params(colors=INK2, labelsize=9, length=0)


def plot_sensitivity(sens: pd.DataFrame, tiers: pd.DataFrame):
    s = sens[sens.tier == "10%"]
    fig, ax = plt.subplots(figsize=(10, 5.6), facecolor=SURFACE)
    style(ax)
    ax.axhline(0, color=INK2, linewidth=1)
    for ch, col in COLORS.items():
        d = s[s.channel == ch]
        ax.plot(d.save_rate, d.net / 1000, color=col, linewidth=2, label=ch)
        t = tiers[(tiers.tier == "10%") & (tiers.channel == ch)].iloc[0]
        ax.plot([t.save_rate], [t.net / 1000], "o", color=col, markersize=8,
                markeredgecolor=SURFACE, markeredgewidth=2, zorder=4)
        ax.annotate(f"assumed {t.save_rate:.0%}: {t.net / 1000:+,.0f}k", (t.save_rate, t.net / 1000),
                    xytext=(8, -14 if ch != "SMS / push" else 8), textcoords="offset points",
                    fontsize=8.5, color=INK)
        be = t.breakeven_save_rate
        if 0 < be <= 0.4:
            ax.plot([be], [0], "|", color=col, markersize=14, markeredgewidth=2)
            if ch == "SMS / push":        # line is above zero to the right: label below-right
                ax.text(be + 0.004, -6, f"break-even {be:.1%}", fontsize=8.5, color=col,
                        ha="left", va="top")
            else:                         # line is below zero to the left: label above-left
                ax.text(be - 0.004, 5, f"break-even {be:.1%}", fontsize=8.5, color=col,
                        ha="right", va="bottom")
    ax.set_xlim(0, 0.4)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}k"))
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_xlabel("Save rate: share of would-be cancellers who stay because of the action",
                  color=INK2, fontsize=9.5)
    ax.set_ylabel("Net value per month (THB)", color=INK2, fontsize=9.5)
    ax.legend(frameon=False, loc="upper left", fontsize=9, labelcolor=INK)
    t10 = tiers[tiers.tier == "10%"].set_index("channel").breakeven_save_rate
    fig.suptitle(f"For the riskiest 10%, SMS pays off above a {t10['SMS / push']:.1%} save rate; "
                 f"a call needs {t10['Retention call']:.1%}, a discount {t10['50% off next month']:.1%}",
                 x=0.07, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.text(0.07, 0.885, "Contacting the riskiest 10% each month (about 1,700 customers), "
             "test period May–Oct 2026", fontsize=9, color=INK2)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.8, bottom=0.11)
    fig.savefig(FIG / "intervention_sensitivity.png", dpi=200, facecolor=SURFACE)
    plt.close(fig)


def plot_bands(bands: pd.DataFrame):
    fig, ax = plt.subplots(figsize=(10, 5.2), facecolor=SURFACE)
    style(ax)
    names = [b[0] for b in BANDS]
    x = np.arange(len(names))
    w = 0.26
    for i, (ch, col) in enumerate(COLORS.items()):
        v = bands[bands.channel == ch].set_index("band").loc[names, "net"] / 1000
        bars = ax.bar(x + (i - 1) * w, v, width=w - 0.02, color=col, label=ch,
                      edgecolor=SURFACE, linewidth=2)
        for b, val in zip(bars, v):
            ax.text(b.get_x() + b.get_width() / 2, val + (1.2 if val >= 0 else -1.2), f"{val:+,.0f}k",
                    ha="center", va="bottom" if val >= 0 else "top", fontsize=8.5, color=INK)
    ax.axhline(0, color=INK2, linewidth=1)
    prec = bands.drop_duplicates("band").set_index("band").loc[names, "precision"]
    ax.set_xticks(x)
    ax.set_xticklabels([f"{n}\n{p:.0%} would cancel" for n, p in zip(names, prec)], fontsize=9.5, color=INK)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}k"))
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_ylabel("Net value per month (THB)", color=INK2, fontsize=9.5)
    fig.legend(*ax.get_legend_handles_labels(), frameon=False, loc="upper left", ncol=3,
               bbox_to_anchor=(0.085, 0.86), fontsize=9, labelcolor=INK)
    fig.suptitle("SMS pays off in every band, a call only in the top 5%, a blanket discount in none",
                 x=0.07, ha="left", fontsize=12, fontweight="bold", color=INK)
    fig.text(0.07, 0.89, "Net value per month by risk band at the assumed save rates "
             "(SMS 5%, call 15%, discount 25%)", fontsize=9, color=INK2)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.78, bottom=0.14)
    fig.savefig(FIG / "intervention_by_band.png", dpi=200, facecolor=SURFACE)
    plt.close(fig)


# ------------------------------------------------------------------ main
def main():
    FIG.mkdir(parents=True, exist_ok=True)
    d = load()
    tiers, bands, sens = roi_tables(d)
    back = backfire_table(d)
    budget = pd.concat([budget_plan(d), budget_plan(d, backfire=0.005)])
    seg = uplift_proxies(d)
    gp_est, gp_be = group_plan()
    ab = ab_design(d)

    tiers.round(4).to_csv(REP / "intervention_roi_by_tier.csv", index=False)
    bands.round(4).to_csv(REP / "intervention_roi_by_band.csv", index=False)
    sens.round(2).to_csv(REP / "intervention_sensitivity.csv", index=False)
    back.round({"net": 0, "backfire_loss": 0}).to_csv(REP / "intervention_backfire.csv", index=False)
    budget.round({"spend": 0, "expected_net": 0, "realised_net": 0, "contacts": 0, "saves": 1, "saved_mrr": 0,
                  **{f"n_{k}": 0 for k in CHANNELS}}).to_csv(
        REP / "intervention_budget.csv", index=False)
    seg.round(4).to_csv(REP / "intervention_uplift_proxies.csv", index=False)
    gp_est.round(4).to_csv(REP / "intervention_group_plan_demand.csv", index=False)
    gp_be.round(3).to_csv(REP / "intervention_group_plan_breakeven.csv", index=False)
    ab.round(4).to_csv(REP / "intervention_ab_test.csv", index=False)
    plot_sensitivity(sens, tiers)
    plot_bands(bands)

    pd.set_option("display.width", 200)
    t = d[d["rank"] <= 0.10]
    print(f"Value of a save (top 10% churners): mean {t[t.y == 1].value_saved.mean():.0f} THB; "
          f"avg price {t[t.y == 1].price.mean():.0f}; ordinary renewer value {t[t.y == 0].value_avg.mean():.0f}")
    print("\nROI by tier:\n", tiers.round(3).to_string(index=False))
    print("\nROI by band:\n", bands.round(3).to_string(index=False))
    print("\nBackfire (top 10%):\n", back.round(0).to_string(index=False))
    print("\nBudget plan:\n", budget.round(0).to_string(index=False))
    print("\nUplift proxies:\n", seg.round(3).to_string(index=False))
    print("\nGroup plan demand:\n", gp_est.round(3).to_string(index=False))
    print("\nGroup plan break-even:\n", gp_be.round(2).to_string(index=False))
    print("\nA/B test:\n", ab.round(4).to_string(index=False))


if __name__ == "__main__":
    main()
