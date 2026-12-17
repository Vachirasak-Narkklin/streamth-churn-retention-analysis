"""
StreamTH churn & retention dashboard.

    python src/generate_data.py && python src/run_sql.py && python src/early_warning.py
    streamlit run dashboard/app.py

Four views: the leaky bucket (MRR in and out), cohort retention, survival curves,
this month's at-risk list, and an ROI simulator for retention actions.
Every number on screen is read from the pipeline's outputs; nothing is typed in.
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import intervention as iv  # noqa: E402
from early_warning import RULES  # noqa: E402

PROC = ROOT / "data" / "processed"
REP = ROOT / "reports"
DB = PROC / "streamth.duckdb"
CUTOFF = "DATE '2026-10-31'"

BLUE, ORANGE, TEAL, GREY = "#2a78d6", "#eb6834", "#1a9e8f", "#8a8984"
INK, MUTED = "#0b0b0b", "#52514e"
PLAN_NAMES = {"P1": "Basic with ads", "P2": "Standard", "P3": "Premium", "P4": "Annual"}

st.set_page_config(page_title="StreamTH churn dashboard", page_icon="📉", layout="wide")


# ----------------------------------------------------------------- data
def ready(*paths: Path) -> bool:
    missing = [p.relative_to(ROOT).as_posix() for p in paths if not p.exists()]
    if missing:
        st.error("Missing pipeline output: " + ", ".join(missing) + ". Run the Quick start "
                 "commands in the README first (generate_data → run_sql → early_warning).")
    return not missing


@st.cache_data
def load_bridge() -> pd.DataFrame:
    return pd.read_csv(PROC / "mrr_bridge.csv", parse_dates=["month_start"])


@st.cache_data
def load_cohorts() -> pd.DataFrame:
    return pd.read_csv(PROC / "retention_matrix.csv", parse_dates=["cohort_month"])


@st.cache_data
def load_first_subs() -> pd.DataFrame:
    # same definition as src/survival.py: each customer's first subscription
    q = f"""
    WITH fs AS (
        SELECT s.*, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY start_date) AS rn
        FROM subscriptions s),
    activation AS (
        SELECT u.user_id,
               COUNT(DISTINCT CASE WHEN v.start_ts < u.signup_date + INTERVAL 7 DAY
                                   THEN v.title_id END) >= 3 AS activated
        FROM users u LEFT JOIN viewing_sessions v USING (user_id)
        GROUP BY u.user_id)
    SELECT f.plan_id, c.acquisition_channel AS channel, c.acquired_with_promo AS promo,
           a.activated,
           DATEDIFF('day', f.start_date, COALESCE(f.end_date, {CUTOFF})) / 30.0 AS months,
           (f.end_date IS NOT NULL)::INT AS event
    FROM fs f
    JOIN cohort_base c USING (user_id)
    JOIN activation a USING (user_id)
    WHERE f.rn = 1 AND DATEDIFF('day', f.start_date, COALESCE(f.end_date, {CUTOFF})) > 0
    ORDER BY f.sub_id
    """
    con = duckdb.connect(str(DB), read_only=True)
    df = con.execute(q).df()
    con.close()
    df["Plan"] = df.plan_id.map(PLAN_NAMES)
    df["Signup"] = np.where(df.promo, "Promo", "Full price")
    df["Activation"] = np.where(df.activated, "3+ titles in week 1", "Not activated")
    df["Channel"] = df.channel.str.replace("_", " ").str.capitalize()
    return df


@st.cache_data
def load_scores() -> pd.DataFrame:
    d = iv.load()
    d["Plan"] = d.plan_id.map(PLAN_NAMES)
    return d


def km_curve(t: pd.Series, e: pd.Series, horizon: int = 24) -> pd.DataFrame:
    """Kaplan-Meier survival at each whole month (plain numpy, no model object to cache)."""
    t, e = t.to_numpy(), e.to_numpy()
    times = np.sort(np.unique(t[e == 1]))
    surv, s = [], 1.0
    for x in times:
        at_risk = (t >= x).sum()
        s *= 1 - ((t == x) & (e == 1)).sum() / at_risk
        surv.append(s)
    curve = pd.Series(surv, index=times)
    grid = np.arange(0, horizon + 1)
    return pd.DataFrame({"month": grid,
                         "survival": [curve[curve.index <= m].iloc[-1] if (curve.index <= m).any()
                                      else 1.0 for m in grid]})


def thb(x: float) -> str:
    return f"{x / 1e6:,.2f}M" if abs(x) >= 1e6 else f"{x / 1e3:,.1f}k" if abs(x) >= 1e3 else f"{x:,.0f}"


def layout(fig: go.Figure, height: int = 380, **kw) -> go.Figure:
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=30, b=10),
                      plot_bgcolor="white", paper_bgcolor="white",
                      font=dict(color=INK), legend=dict(orientation="h", y=1.08), **kw)
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#e7e6e2")
    return fig


# ------------------------------------------------------------------ pages
def page_bucket():
    if not ready(PROC / "mrr_bridge.csv", REP / "leaky_bucket_summary.csv"):
        return
    b = load_bridge()
    s = pd.read_csv(REP / "leaky_bucket_summary.csv").iloc[0]
    sc = pd.read_csv(REP / "leaky_bucket_scenarios.csv")
    ceiling = sc.loc[sc.scenario == "Baseline", "long_run_mrr_ceiling"].iloc[0]
    a = pd.read_csv(REP / "leaky_bucket_assumptions.csv").iloc[0]

    st.subheader("The leaky bucket: last 12 months (Nov 2025 – Oct 2026)")
    c = st.columns(4)
    c[0].metric("MRR now", f"{thb(s.mrr_close)} THB", f"{s.mrr_close / s.mrr_open - 1:+.0%} in 12 months")
    c[1].metric("MRR won", f"{thb(s.mrr_added)} THB", "new + win-back", delta_color="off")
    c[2].metric("MRR lost to churn", f"{thb(s.mrr_churned)} THB", f"{s.churn_share_of_added:.0%} of MRR won",
                delta_color="inverse")
    c[3].metric("Monthly-plan ceiling", f"{thb(ceiling)} THB",
                f"now at {a.monthly_plan_base_mrr / ceiling:.0%} of it", delta_color="off")

    last = b.tail(12)
    fig = go.Figure()
    fig.add_bar(x=last.month_start, y=last.mrr_new + last.mrr_winback, name="New + win-back", marker_color=BLUE)
    fig.add_bar(x=last.month_start, y=-last.mrr_voluntary, name="Cancelled", marker_color=ORANGE)
    fig.add_bar(x=last.month_start, y=-last.mrr_involuntary, name="Payment failed", marker_color="#f3a27f")
    fig.add_scatter(x=last.month_start, y=last.mrr_close - last.mrr_open, name="Net change",
                    mode="lines+markers", line=dict(color=INK, width=2))
    fig.update_layout(barmode="relative", yaxis_title="MRR (THB)")
    st.plotly_chart(layout(fig), width="stretch")
    st.caption("MRR = list price of active subscriptions, annual plans ÷ 12. Promo discounts excluded.")

    st.subheader("What each fix is worth over the next 12 months")
    t = sc[sc.scenario != "Baseline"][["scenario", "extra_mrr_month_12", "net_extra_revenue_12m",
                                       "equivalent_extra_signups_per_month", "ceiling_vs_baseline"]]
    t.columns = ["Scenario", "Extra MRR in Oct 2027", "Extra revenue, 12 months (after cost)",
                 "Same as extra signups / month", "Ceiling raised by"]
    st.dataframe(t.style.format({t.columns[1]: "{:,.0f}", t.columns[2]: "{:,.0f}",
                                 t.columns[3]: "{:,.0f}", t.columns[4]: "{:+.0%}"}),
                 hide_index=True, width="stretch")
    st.caption("Projections, not measured effects. Combined effects overlap. See docs/leaky_bucket.md.")


def page_cohorts():
    if not ready(PROC / "retention_matrix.csv"):
        return
    m = load_cohorts()
    metric = st.radio("Metric", ["Logo retention", "GRR", "NRR"], horizontal=True)
    col = {"Logo retention": "logo_retention", "GRR": "grr", "NRR": "nrr"}[metric]
    max_k = st.slider("Tenure months shown", 3, 24, 12)

    grid = m[m.k <= max_k].pivot(index="cohort_month", columns="k", values=col).sort_index()
    labels = grid.index.strftime("%Y-%m")
    fig = go.Figure(go.Heatmap(
        z=grid.values, x=grid.columns, y=labels, zmin=0.35, zmax=1,
        colorscale=[[0, "#fbe3d8"], [0.5, "#9cc3ee"], [1, "#0f3e7a"]],
        text=grid.map(lambda v: "" if pd.isna(v) else f"{v:.0%}".rstrip("%")).values,
        texttemplate="%{text}", hovertemplate="Cohort %{y}<br>Month %{x}: %{z:.1%}<extra></extra>",
        colorbar=dict(tickformat=".0%")))
    fig.update_yaxes(autorange="reversed", title="Cohort (first paid month)")
    fig.update_xaxes(title="Tenure month", dtick=1)
    st.plotly_chart(layout(fig, height=640), width="stretch")

    k3 = m[(m.k == 3)][col]
    k12 = m[(m.k == 12)][col]
    c = st.columns(3)
    c[0].metric(f"Month-3 {metric.lower()}", f"{k3.min():.0%} – {k3.max():.0%}", f"{len(k3)} cohorts", delta_color="off")
    c[1].metric(f"Month-12 {metric.lower()}", f"{k12.min():.0%} – {k12.max():.0%}", f"{len(k12)} cohorts",
                delta_color="off")
    c[2].metric("Customers in cohorts", f"{m[m.k == 0].n_customers.sum():,}")
    st.caption("Cells appear only once every customer in the cohort has reached that month "
               "before the 31 Oct 2026 cut-off.")


def page_survival():
    if not ready(DB):
        return
    df = load_first_subs()
    by = st.radio("Compare by", ["Signup", "Activation", "Plan", "Channel"], horizontal=True)
    if by == "Plan":
        st.caption("Annual plans can only end at a yearly renewal, so their curve is flat until month 12.")
    fig = go.Figure()
    palette = [BLUE, ORANGE, TEAL, "#7b5cc4", GREY]
    rows = []
    for i, (name, g) in enumerate(df.groupby(by)):
        km = km_curve(g.months, g.event)
        fig.add_scatter(x=km.month, y=km.survival, name=f"{name} (n={len(g):,})", mode="lines",
                        line=dict(color=palette[i % len(palette)], width=2.5, shape="hv"))
        s = km.set_index("month").survival
        median = s[s <= 0.5].index.min()
        rows.append({by: name, "Customers": len(g), "Still subscribed at month 3": s[3],
                     "Month 6": s[6], "Month 12": s[12],
                     "Median months": "> 24" if pd.isna(median) else int(median)})
    fig.update_yaxes(tickformat=".0%", range=[0, 1.02], title="Share still on first subscription")
    fig.update_xaxes(title="Months since first subscription", dtick=3)
    st.plotly_chart(layout(fig, height=420), width="stretch")
    st.dataframe(pd.DataFrame(rows).style.format({"Customers": "{:,}", "Still subscribed at month 3": "{:.0%}",
                                                  "Month 6": "{:.0%}", "Month 12": "{:.0%}"}),
                 hide_index=True, width="stretch")
    st.caption("Kaplan-Meier estimates on each customer's first subscription; customers still active "
               "on 31 Oct 2026 are censored.")


def suggested_action(r: pd.Series, top5: bool) -> str:
    # the playbook from docs/intervention_plan.md
    if r.unresolved_60d >= 1:
        return "Fix open ticket, then call"
    if r.binge_early == 1:
        return "Recommend next series before finale"
    if top5 and r.plan_id == "P3":
        return "Retention call"
    return "SMS / push with recommendations"


def page_at_risk():
    if not ready(PROC / "test_scores.csv", DB):
        return
    d = load_scores()
    months = sorted(d.month.unique())
    c = st.columns([1, 1, 2])
    month = c[0].selectbox("Renewal month", months, index=len(months) - 1)
    cap = c[1].select_slider("Contact capacity", [0.05, 0.10, 0.20], value=0.10, format_func=lambda x: f"Top {x:.0%}")
    m = d[d.month == month]
    top = m[m["rank"] <= cap].sort_values("p_churn", ascending=False).copy()

    signals = {name: rule(top) for name, rule in RULES.items()
               if name not in ("Basic plan with ads", "Month-3 renewal", "Tenure months 1-3")}
    top["Warning signals"] = [", ".join(n for n, s in signals.items() if s.loc[i]) or "—" for i in top.index]
    top["Suggested action"] = [suggested_action(r, r["rank"] <= 0.05) for _, r in top.iterrows()]

    k = st.columns(4)
    k[0].metric("Up for renewal", f"{len(m):,}")
    k[1].metric("On the list", f"{len(top):,}")
    k[2].metric("Predicted to cancel", f"{top.p_churn.mean():.1%}", f"vs {m.p_churn.mean():.1%} for everyone",
                delta_color="off")
    k[3].metric("Actually cancelled (hindsight)", f"{top.y.mean():.1%}",
                f"{top.y.sum() / max(m.y.sum(), 1):.0%} of all cancellations", delta_color="off")

    show = top[["user_id", "Plan", "k", "p_churn", "days_since_last_view", "Warning signals",
                "Suggested action"]].rename(columns={
        "user_id": "Customer", "k": "Renewal no.", "p_churn": "Churn risk",
        "days_since_last_view": "Days since last viewing"})
    plan_filter = st.multiselect("Plan", sorted(show.Plan.unique()), default=sorted(show.Plan.unique()))
    show = show[show.Plan.isin(plan_filter)]
    st.dataframe(show.style.format({"Churn risk": "{:.0%}"}).background_gradient(
        subset=["Churn risk"], cmap="Oranges"), hide_index=True, width="stretch", height=460)
    st.download_button("Download list (CSV)", show.to_csv(index=False).encode("utf-8"),
                       file_name=f"at_risk_{month}_top{cap:.0%}.csv", mime="text/csv")

    mix = top["Suggested action"].value_counts()
    fig = go.Figure(go.Bar(x=mix.values, y=mix.index, orientation="h", marker_color=BLUE,
                           text=mix.values, textposition="outside"))
    fig.update_yaxes(autorange="reversed")
    st.plotly_chart(layout(fig, height=220, title="Actions on this list"), width="stretch")
    st.caption("Scores come from the gradient-boosting model, 21 days before each renewal, test period "
               "May–Oct 2026. Outcomes are shown only to check the model; the team would not see them.")


def page_roi():
    if not ready(PROC / "test_scores.csv", DB):
        return
    d = load_scores()
    st.subheader("ROI simulator")
    st.write("Pick who to contact and how. Costs and save rates are assumptions; the model's risk "
             "scores and the customers' actual outcomes are real (test period, May–Oct 2026).")
    c = st.columns(3)
    with c[0]:
        tier = st.slider("Contact the riskiest …", 1, 30, 10, format="%d%%") / 100
        action = st.selectbox("Action", list(iv.CHANNELS))
    defaults = iv.CHANNELS[action]
    with c[1]:
        cost = st.number_input("Cost per contact (THB)", 0.0, 500.0, float(defaults["cost"]), step=1.0)
        save = st.slider("Save rate (share of would-be cancellers kept)", 0, 40,
                         int(defaults["save"] * 100), format="%d%%") / 100
    with c[2]:
        discount = 0.0
        if "discount" in defaults:
            discount = st.slider("Discount on next month", 10, 100, int(defaults["discount"] * 100),
                                 step=10, format="%d%%") / 100
        backfire = st.slider("Backfire rate (would-stay customers who cancel after contact)",
                             0.0, 3.0, 0.0, 0.25, format="%.2f%%") / 100

    g = d[d["rank"] <= tier]
    r = iv.net_value(g, action, save, backfire, unit_cost=cost, discount=discount)
    n0 = iv.net_value(g, action, 0, backfire, unit_cost=cost, discount=discount)["net"]
    n1 = iv.net_value(g, action, 1, backfire, unit_cost=cost, discount=discount)["net"]
    be = -n0 / (n1 - n0) if n1 != n0 else np.nan

    k = st.columns(5)
    k[0].metric("Contacts / month", f"{r['contacts']:,.0f}")
    k[1].metric("Customers kept / month", f"{r['saves']:,.0f}", f"of {r['churners']:,.0f} who would cancel",
                delta_color="off")
    k[2].metric("Cost / month", f"{thb(r['cost'])} THB")
    k[3].metric("Net value / month", f"{thb(r['net'])} THB",
                "pays off" if r["net"] > 0 else "loses money", delta_color="normal" if r["net"] > 0 else "inverse")
    k[4].metric("Break-even save rate", "n/a" if np.isnan(be) or be > 1 else f"{be:.1%}")

    grid = np.round(np.arange(0, 0.41, 0.01), 2)
    nets = [iv.net_value(g, action, s, backfire, unit_cost=cost, discount=discount)["net"] for s in grid]
    fig = go.Figure()
    fig.add_scatter(x=grid, y=nets, mode="lines", line=dict(color=BLUE, width=2.5), name="Net value")
    fig.add_hline(y=0, line_color=GREY)
    fig.add_scatter(x=[save], y=[r["net"]], mode="markers", marker=dict(size=11, color=ORANGE),
                    name="Your assumption")
    fig.update_xaxes(tickformat=".0%", title="Save rate")
    fig.update_yaxes(title="Net value per month (THB)")
    st.plotly_chart(layout(fig, height=360), width="stretch")

    stay = 1 - g.y.mean()
    st.info(f"{stay:.0%} of the customers in this group would have renewed anyway. Every baht spent on "
            "them, and any of them who cancel because they were reminded, is pure cost. That is why "
            "blanket discounts lose money and why a holdout group is required.")
    st.caption("Value of a kept customer: plan price × expected paid months over the next 12, assuming "
               "a saved customer is twice as likely to churn as a typical one. See docs/intervention_plan.md.")


# ------------------------------------------------------------------- shell
st.title("StreamTH · Churn & Retention")
st.caption("Fictional Thai streaming service. All customer data are synthetic (seed 42).")

tabs = st.tabs(["💧 Leaky bucket", "🧊 Cohorts", "📉 Survival", "🚨 At-risk list", "🧮 ROI simulator"])
with tabs[0]:
    page_bucket()
with tabs[1]:
    page_cohorts()
with tabs[2]:
    page_survival()
with tabs[3]:
    page_at_risk()
with tabs[4]:
    page_roi()
