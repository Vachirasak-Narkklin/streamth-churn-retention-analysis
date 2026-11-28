"""
Leaky bucket: how much revenue churn costs, where it leaks, and what plugging
each hole is worth (run src/run_sql.py, src/survival.py and src/intervention.py first).

    python src/leaky_bucket.py

Facts (from data): MRR bridge for the last 12 months (Nov 2025 - Oct 2026),
churned MRR by segment.
Estimates: 12-month revenue the churned customers would have paid had they
renewed like an average customer; a 12-month projection (Nov 2026 - Oct 2027)
of the monthly-plan business under five scenarios.

Projection model: monthly-plan subscribers tracked by tenure month. Each month
a cell renews with the voluntary and involuntary renewal rates observed at that
tenure over the last 12 months. New subscribers arrive at the last-12-month
average; win-backs return as a fixed share of churned customers three months
later. Annual plans (about 19% of MRR) are held out; none of the scenarios
target them.
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "streamth.duckdb"
REP = ROOT / "reports"
FIG = REP / "figures"
WINDOW_START, CUTOFF = "2025-11-01", "2026-10-31"
HORIZON = 12
MAX_K = 120
WINBACK_LAG = 3
RECOVERY_TARGET = 0.60    # share of failed payments recovered by retries (current rate is measured)
ACTIVATION_GAIN = 0.10

SURFACE, INK, INK2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#b9b8b3", "#e7e6e2"
BLUE, ORANGE, RED, TEAL = "#2a78d6", "#eb6834", "#c8442f", "#1a9e8f"


def con():
    return duckdb.connect(str(DB), read_only=True)


# --------------------------------------------------------------- 1. facts
def bridge_last_12m(c) -> tuple[pd.DataFrame, dict]:
    b = c.execute("SELECT * FROM mrr_bridge ORDER BY month_start").df()
    last = b[b.month_start >= WINDOW_START]
    s = {
        "mrr_open": last.mrr_open.iloc[0], "mrr_close": last.mrr_close.iloc[-1],
        "mrr_new": last.mrr_new.sum(), "mrr_winback": last.mrr_winback.sum(),
        "mrr_voluntary": last.mrr_voluntary.sum(), "mrr_involuntary": last.mrr_involuntary.sum(),
        "subs_open": int(b[b.month_start < WINDOW_START].subs_close.iloc[-1]),
        "subs_close": int(last.subs_close.iloc[-1]),
        "subs_new": int(last.subs_new.sum()), "subs_winback": int(last.subs_winback.sum()),
        "subs_churned": int(last.subs_churned.sum()),
    }
    s["mrr_added"] = s["mrr_new"] + s["mrr_winback"]
    s["mrr_churned"] = s["mrr_voluntary"] + s["mrr_involuntary"]
    s["churn_share_of_added"] = s["mrr_churned"] / s["mrr_added"]
    s["net_growth"] = s["mrr_close"] - s["mrr_open"]
    return b, s


def leak_breakdown(c) -> pd.DataFrame:
    d = c.execute("SELECT * FROM churn_last_12m").df()
    total = d.mrr.sum()
    d["tenure_band"] = pd.cut(d.tenure_months, [-1, 3, 6, 12, 999],
                              labels=["Months 1–3", "Months 4–6", "Months 7–12", "Month 13+"]).astype(str)
    d["plan"] = d.plan_id.map({"P1": "Basic with ads", "P2": "Standard", "P3": "Premium", "P4": "Annual"})
    d["type"] = d.cancel_type.map({"voluntary": "Voluntary", "involuntary": "Payment failure"})
    d["signup"] = np.where(d.acquired_with_promo & d.is_first, "Promo signup",
                           np.where(d.is_first, "Full-price signup", "Win-back"))
    rows = []
    for dim, col in (("Type", "type"), ("Tenure at churn", "tenure_band"), ("Plan", "plan"),
                     ("Signup", "signup"), ("Channel", "acquisition_channel")):
        for seg, g in d.groupby(col):
            rows.append({"dimension": dim, "segment": seg, "churned_subs": len(g),
                         "churned_mrr": g.mrr.sum(), "share_of_churned_mrr": g.mrr.sum() / total})
    return pd.DataFrame(rows)


def hazards(c) -> pd.DataFrame:
    """MRR-weighted renewal hazards by tenure, last 12 months (monthly plans)."""
    h = c.execute(f"""
        SELECT r.k,
               SUM(CASE WHEN r.churned THEN p.price_thb ELSE 0 END) * 1.0 / SUM(p.price_thb)            AS h_vol,
               SUM(CASE WHEN r.ended_involuntary THEN p.price_thb ELSE 0 END) * 1.0 / SUM(p.price_thb)  AS h_inv,
               COUNT(*) AS n
        FROM renewal_snapshots r JOIN plans p USING (plan_id)
        WHERE r.renewal_day >= DATE '{WINDOW_START}'
        GROUP BY r.k ORDER BY r.k""").df().set_index("k")
    pooled = h[h.index >= 24]                                  # sparse cells: pool long tenure
    tail = pd.Series({"h_vol": np.average(pooled.h_vol, weights=pooled.n),
                      "h_inv": np.average(pooled.h_inv, weights=pooled.n)})
    out = pd.DataFrame(index=range(1, MAX_K + 1), columns=["h_vol", "h_inv"], dtype=float)
    for k in out.index:
        out.loc[k] = h.loc[k, ["h_vol", "h_inv"]] if k < 24 and k in h.index else tail
    return out


def revenue_at_risk(c, hz: pd.DataFrame) -> dict:
    """Estimate: revenue churned customers would have paid over the next 12 months
    had they renewed and then behaved like an average customer of the same tenure."""
    d = c.execute("SELECT mrr, tenure_months, billing_cycle FROM churn_last_12m").df()
    h = (hz.h_vol + hz.h_inv).to_numpy()

    def months(k):
        alive, tot = 1.0, 1.0
        for j in range(1, 12):
            alive *= 1 - h[min(k + j, MAX_K) - 1]
            tot += alive
        return tot
    m = np.where(d.billing_cycle == "annual", 12.0, d.tenure_months.clip(1).map(months))
    return {"churned_mrr_12m": d.mrr.sum(), "revenue_at_risk_12m": float((d.mrr * m).sum()),
            "avg_months_kept_if_saved": float(np.average(m, weights=d.mrr))}


# ------------------------------------------------------------ 2. projection
def inputs(c) -> dict:
    new = c.execute(f"""
        WITH f AS (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY start_date) rn FROM subscriptions s)
        SELECT COUNT(*) / 12.0, SUM(p.price_thb) / 12.0
        FROM f JOIN plans p USING (plan_id)
        WHERE rn = 1 AND p.billing_cycle = 'monthly'
          AND start_date BETWEEN DATE '{WINDOW_START}' AND DATE '{CUTOFF}'""").fetchone()
    wb = c.execute(f"""
        WITH f AS (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY start_date) rn FROM subscriptions s)
        SELECT
          (SELECT SUM(p.price_thb) FROM f JOIN plans p USING (plan_id)
            WHERE rn > 1 AND p.billing_cycle = 'monthly'
              AND start_date BETWEEN DATE '{WINDOW_START}' AND DATE '{CUTOFF}'),
          (SELECT SUM(p.price_thb) FROM subscriptions s JOIN plans p USING (plan_id)
            WHERE p.billing_cycle = 'monthly'
              AND end_date BETWEEN DATE '{WINDOW_START}' - INTERVAL {WINBACK_LAG} MONTH
                               AND DATE '{CUTOFF}' - INTERVAL {WINBACK_LAG} MONTH)""").fetchone()
    base = c.execute(f"""
        SELECT LEAST(CAST(FLOOR(DATEDIFF('day', start_date, DATE '{CUTOFF}') / 30) AS INTEGER) + 1, {MAX_K}) AS k,
               SUM(p.price_thb) AS mrr, COUNT(*) AS subs
        FROM subscriptions s JOIN plans p USING (plan_id)
        WHERE p.billing_cycle = 'monthly' AND s.end_date IS NULL
        GROUP BY 1 ORDER BY 1""").df().set_index("k")
    lag_churn = c.execute(f"""
        SELECT DATE_TRUNC('month', end_date) m, SUM(p.price_thb)
        FROM subscriptions s JOIN plans p USING (plan_id)
        WHERE p.billing_cycle = 'monthly'
          AND end_date > DATE '{CUTOFF}' - INTERVAL {WINBACK_LAG} MONTH
        GROUP BY 1 ORDER BY 1""").df().iloc[:, 1].tolist()
    annual = c.execute("""SELECT SUM(p.price_thb / 12.0) FROM subscriptions s JOIN plans p USING (plan_id)
                          WHERE p.billing_cycle = 'annual' AND s.end_date IS NULL""").fetchone()[0]
    act = c.execute(f"""
        SELECT AVG(a) FROM (
            SELECT (COUNT(DISTINCT CASE WHEN v.start_ts < u.signup_date + INTERVAL 7 DAY
                                        THEN v.title_id END) >= 3)::INT AS a
            FROM users u LEFT JOIN viewing_sessions v USING (user_id)
            WHERE u.signup_date BETWEEN DATE '{WINDOW_START}' AND DATE '{CUTOFF}'
            GROUP BY u.user_id)""").fetchone()[0]
    recovery = c.execute(f"""
        SELECT AVG(EXISTS (SELECT 1 FROM payments p
                           WHERE p.sub_id = f.sub_id AND p.status = 'success'
                             AND p.payment_date > f.payment_date
                             AND p.payment_date <= f.payment_date + INTERVAL 5 DAY)::INT)
        FROM payments f
        WHERE f.status = 'failed' AND f.payment_date >= DATE '{WINDOW_START}'""").fetchone()[0]
    mrr0 = np.zeros(MAX_K)
    mrr0[base.index.to_numpy() - 1] = base.mrr.to_numpy()
    return {"new_subs": new[0], "new_mrr": new[1], "winback_ratio": wb[0] / wb[1],
            "base_mrr": mrr0, "base_subs": int(base.subs.sum()), "lag_churn": lag_churn,
            "annual_mrr": annual, "activation_now": act, "recovery_now": recovery}


def project(inp: dict, h_vol_base, h_inv_base, h_vol_new, h_inv_new, extra_new_mrr=0.0,
            months=HORIZON, include_base=True) -> pd.DataFrame:
    """MRR by tenure for the existing base and for new cohorts (separate hazards)."""
    base = inp["base_mrr"].copy() if include_base else np.zeros(MAX_K)
    new = np.zeros(MAX_K)
    churn_hist = list(inp["lag_churn"]) if include_base else [0.0] * WINBACK_LAG
    rows = []
    for t in range(1, months + 1):
        lost = 0.0
        for layer, hv, hi in ((base, h_vol_base, h_inv_base), (new, h_vol_new, h_inv_new)):
            churn = layer * (hv + hi)
            lost += churn.sum()
            surv = layer - churn
            layer[1:] = surv[:-1]
            layer[-1] += surv[-1]
            layer[0] = 0.0
        winback = inp["winback_ratio"] * churn_hist[-WINBACK_LAG]
        new[0] += inp["new_mrr"] + extra_new_mrr + winback
        churn_hist.append(lost)
        rows.append({"month": t, "mrr": base.sum() + new.sum(), "churned_mrr": lost, "winback_mrr": winback})
    return pd.DataFrame(rows)


def scenarios(inp: dict, hz: pd.DataFrame, plan_saves_share: float, plan_cost: float, hr_act: float) -> dict:
    hv, hi = hz.h_vol.to_numpy(), hz.h_inv.to_numpy()
    a0, a1 = inp["activation_now"], inp["activation_now"] + ACTIVATION_GAIN
    act_factor = (a1 * hr_act + 1 - a1) / (a0 * hr_act + 1 - a0)
    rec_factor = (1 - RECOVERY_TARGET) / (1 - inp["recovery_now"])

    def m3(delta):
        x = hv.copy()
        x[2] = max(0.0, x[2] - delta)
        return x
    s = {
        "Baseline": dict(hvb=hv, hib=hi, hvn=hv, hin=hi, cost=0.0),
        "Month-3 churn −2 pts": dict(hvb=m3(0.02), hib=hi, hvn=m3(0.02), hin=hi, cost=0.0),
        "Month-3 churn −5 pts": dict(hvb=m3(0.05), hib=hi, hvn=m3(0.05), hin=hi, cost=0.0),
        f"Payment recovery {inp['recovery_now']:.0%} → {RECOVERY_TARGET:.0%}": dict(hvb=hv, hib=hi * rec_factor, hvn=hv, hin=hi * rec_factor, cost=0.0),
        "Activation +10 pts (new customers)": dict(hvb=hv, hib=hi, hvn=hv * act_factor, hin=hi, cost=0.0),
        "Retention outreach plan": dict(hvb=hv * (1 - plan_saves_share), hib=hi,
                                        hvn=hv * (1 - plan_saves_share), hin=hi, cost=plan_cost),
    }
    comb = m3(0.05) * (1 - plan_saves_share)
    s["All five combined*"] = dict(hvb=comb, hib=hi * rec_factor, hvn=comb * act_factor,
                                   hin=hi * rec_factor, cost=plan_cost)
    return s, act_factor, rec_factor


def evaluate(inp, sc) -> pd.DataFrame:
    base = project(inp, sc["Baseline"]["hvb"], sc["Baseline"]["hib"], sc["Baseline"]["hvn"], sc["Baseline"]["hin"])
    # marginal effect of one extra new subscriber per month on month-12 MRR
    one = project(inp, sc["Baseline"]["hvb"], sc["Baseline"]["hib"], sc["Baseline"]["hvn"],
                  sc["Baseline"]["hin"], extra_new_mrr=inp["new_mrr"] / inp["new_subs"])
    per_extra_sub = one.mrr.iloc[-1] - base.mrr.iloc[-1]
    rows = []
    for name, p in sc.items():
        r = project(inp, p["hvb"], p["hib"], p["hvn"], p["hin"])
        # long-run level: new cohorts only, run until steady state
        lr = project(inp, p["hvn"], p["hin"], p["hvn"], p["hin"], months=600, include_base=False)
        d_mrr12 = r.mrr.iloc[-1] - base.mrr.iloc[-1]
        rows.append({
            "scenario": name,
            "mrr_month_12": r.mrr.iloc[-1],
            "revenue_12m": r.mrr.sum(),
            "extra_mrr_month_12": d_mrr12,
            "extra_revenue_12m": r.mrr.sum() - base.mrr.sum(),
            "programme_cost_12m": p["cost"] * HORIZON,
            "net_extra_revenue_12m": r.mrr.sum() - base.mrr.sum() - p["cost"] * HORIZON,
            "equivalent_extra_signups_per_month": d_mrr12 / per_extra_sub,
            "long_run_mrr_ceiling": lr.mrr.iloc[-1],
        })
    out = pd.DataFrame(rows)
    out["ceiling_vs_baseline"] = out.long_run_mrr_ceiling / out.long_run_mrr_ceiling.iloc[0] - 1
    return out, base


# ----------------------------------------------------------------- charts
def style(ax):
    ax.set_facecolor(SURFACE)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.tick_params(colors=INK2, labelsize=9, length=0)


def plot_waterfall(s: dict):
    steps = [("MRR\nNov 2025", s["mrr_open"], "total"), ("New\ncustomers", s["mrr_new"], "up"),
             ("Win-backs", s["mrr_winback"], "up"), ("Cancelled", -s["mrr_voluntary"], "down"),
             ("Payment\nfailed", -s["mrr_involuntary"], "down"), ("MRR\nOct 2026", s["mrr_close"], "total")]
    fig, ax = plt.subplots(figsize=(10, 5.4), facecolor=SURFACE)
    style(ax)
    level = 0.0
    for i, (lab, v, kind) in enumerate(steps):
        if kind == "total":
            bottom, height, col = 0, v, MUTED
            level = v
        else:
            bottom = level if v >= 0 else level + v
            height, col = abs(v), (BLUE if v >= 0 else ORANGE)
            level += v
        ax.bar(i, height / 1e6, bottom=bottom / 1e6, color=col, width=0.62, edgecolor=SURFACE, linewidth=2)
        txt = f"{v / 1e6:.2f}M" if kind == "total" else f"{v / 1e6:+.2f}M"
        ax.text(i, (bottom + height) / 1e6 + 0.06, txt, ha="center", va="bottom", fontsize=9.5, color=INK)
        if i < len(steps) - 1:
            ax.plot([i + 0.31, i + 0.69], [level / 1e6] * 2, color=INK2, linewidth=0.8)
    ax.set_xticks(range(len(steps)))
    ax.set_xticklabels([x[0] for x in steps], fontsize=9.5, color=INK)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}M"))
    ax.set_ylim(0, max(s["mrr_open"] + s["mrr_added"], s["mrr_close"]) / 1e6 * 1.12)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_ylabel("Monthly recurring revenue (THB)", color=INK2, fontsize=9.5)
    fig.suptitle(f"Of every 100 THB of MRR won in the last year, {s['churn_share_of_added'] * 100:.0f} THB "
                 "only replaced what churn took away", x=0.07, ha="left", fontsize=12.5,
                 fontweight="bold", color=INK)
    fig.text(0.07, 0.885, "MRR bridge, Nov 2025 – Oct 2026 (list prices; annual plans ÷ 12)",
             fontsize=9, color=INK2)
    fig.subplots_adjust(left=0.08, right=0.98, top=0.82, bottom=0.12)
    fig.savefig(FIG / "leaky_bucket_waterfall.png", dpi=200, facecolor=SURFACE)
    plt.close(fig)


def plot_scenarios(res: pd.DataFrame):
    d = res[res.scenario != "Baseline"].iloc[::-1]
    fig, ax = plt.subplots(figsize=(10, 5.2), facecolor=SURFACE)
    style(ax)
    cols = [MUTED if n.startswith("All") else BLUE for n in d.scenario]
    bars = ax.barh(d.scenario, d.net_extra_revenue_12m / 1e3, color=cols, height=0.6,
                   edgecolor=SURFACE, linewidth=2)
    for b, (_, r) in zip(bars, d.iterrows()):
        ax.text(b.get_width() + 15, b.get_y() + b.get_height() / 2,
                f"+{r.net_extra_revenue_12m / 1e3:,.0f}k  ·  ≈ {r.equivalent_extra_signups_per_month:,.0f} extra signups/month",
                va="center", fontsize=9, color=INK)
    ax.tick_params(axis="y", colors=INK, labelsize=9.5)
    ax.set_xlim(0, d.net_extra_revenue_12m.max() / 1e3 * 1.55)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}k"))
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_xlabel("Extra revenue over the next 12 months after programme cost (THB)", color=INK2, fontsize=9.5)
    best = d.drop(d.index[d.scenario.str.startswith("All")]).sort_values("net_extra_revenue_12m").iloc[-1]
    fig.suptitle(f"{best.scenario} is the biggest single plug in the bucket",
                 x=0.03, ha="left", fontsize=12.5, fontweight="bold", color=INK)
    fig.text(0.03, 0.885, "Projection of the monthly-plan business, Nov 2026 – Oct 2027, vs. no change. "
             "Signup equivalent = new customers per month needed for the same MRR in Oct 2027.",
             fontsize=8.5, color=INK2)
    fig.subplots_adjust(left=0.29, right=0.97, top=0.82, bottom=0.12)
    fig.savefig(FIG / "leaky_bucket_scenarios.png", dpi=200, facecolor=SURFACE)
    plt.close(fig)


# ------------------------------------------------------------------- main
def main():
    FIG.mkdir(parents=True, exist_ok=True)
    c = con()
    bridge, summary = bridge_last_12m(c)
    leak = leak_breakdown(c)
    hz = hazards(c)
    risk = revenue_at_risk(c, hz)
    inp = inputs(c)
    c.close()

    budget = pd.read_csv(REP / "intervention_budget.csv")
    best = budget[budget.backfire_rate == 0].sort_values("realised_net").iloc[-1]
    snap = duckdb.connect(str(DB), read_only=True)
    vol_per_month = snap.execute("""SELECT SUM(churned::INT) / 6.0 FROM renewal_snapshots
                                    WHERE renewal_day >= DATE '2026-05-01'""").fetchone()[0]
    snap.close()
    saves_share = best.saves / vol_per_month
    hr_act = pd.read_csv(REP / "survival_cox.csv").set_index("covariate").loc["activated", "hazard_ratio"]

    sc, act_factor, rec_factor = scenarios(inp, hz, saves_share, best.spend, hr_act)
    res, base_path = evaluate(inp, sc)

    pd.DataFrame([summary]).round(4).to_csv(REP / "leaky_bucket_summary.csv", index=False)
    leak.round(4).to_csv(REP / "leaky_bucket_breakdown.csv", index=False)
    pd.DataFrame([risk]).round(2).to_csv(REP / "leaky_bucket_revenue_at_risk.csv", index=False)
    res.round(4).to_csv(REP / "leaky_bucket_scenarios.csv", index=False)
    pd.DataFrame([{
        "new_subs_per_month": inp["new_subs"], "new_mrr_per_month": inp["new_mrr"],
        "winback_ratio": inp["winback_ratio"], "monthly_plan_base_mrr": inp["base_mrr"].sum(),
        "monthly_plan_base_subs": inp["base_subs"], "annual_plan_mrr": inp["annual_mrr"],
        "activation_now": inp["activation_now"], "activation_hazard_ratio": hr_act,
        "payment_recovery_now": inp["recovery_now"],
        "activation_factor": act_factor, "payment_recovery_factor": rec_factor,
        "retention_plan_saves_per_month": best.saves, "voluntary_churners_per_month": vol_per_month,
        "retention_plan_share_saved": saves_share, "retention_plan_cost_per_month": best.spend,
        "month3_voluntary_hazard": hz.h_vol.iloc[2],
    }]).round(4).to_csv(REP / "leaky_bucket_assumptions.csv", index=False)
    plot_waterfall(summary)
    plot_scenarios(res)

    pd.set_option("display.width", 220)
    print("Bridge, last 12 months:", {k: round(v, 3) for k, v in summary.items()})
    print("\nLeak breakdown:\n", leak.round(3).to_string(index=False))
    print("\nRevenue at risk:", {k: round(v, 1) for k, v in risk.items()})
    print("\nInputs: new subs/month %.0f, new MRR %.0f, win-back ratio %.3f, base MRR %.0f (%d subs), annual MRR %.0f, "
          "activation %.3f, HR %.3f -> factor %.3f, recovery factor %.3f, plan saves %.1f/%.1f = %.3f, cost %.0f, M3 hazard %.4f"
          % (inp["new_subs"], inp["new_mrr"], inp["winback_ratio"], inp["base_mrr"].sum(), inp["base_subs"],
             inp["annual_mrr"], inp["activation_now"], hr_act, act_factor, rec_factor, best.saves,
             vol_per_month, saves_share, best.spend, hz.h_vol.iloc[2]))
    print("\nBaseline path:\n", base_path.round(0).to_string(index=False))
    print("\nScenarios:\n", res.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
