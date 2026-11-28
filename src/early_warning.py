"""
Early-warning models for voluntary churn (run src/run_sql.py first).

    python src/early_warning.py

Unit: one monthly-plan renewal, scored 21 days before the renewal date
(table renewal_snapshots). Payment failures are excluded: they need billing
fixes, not retention offers.

Three models, compared on the same untouched test period:
  1. Rule-based health score  - points per warning flag, derived on training data
  2. Logistic regression
  3. Gradient boosting (+ SHAP to explain each customer's score)

Time-based split (labels must be known before the next period starts):
  train      renewals before 2025-11-01
  validation 2025-11-01 .. 2026-04-30   (model choice / tuning only)
  test       2026-05-01 .. 2026-10-31   (scored once, after retraining on train + validation)

Business view: each month the retention team can contact the riskiest 5%, 10%
or 20% of customers who are up for renewal. We report how many of those
contacts are real churners (precision), how many churners they reach (recall)
and how much better that is than contacting at random (lift).
"""
from __future__ import annotations

import warnings
from pathlib import Path

import duckdb
import matplotlib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
SEED = 42
ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "streamth.duckdb"
REP = ROOT / "reports"
FIG = REP / "figures"

TRAIN_END = pd.Timestamp("2025-11-01")
TEST_START = pd.Timestamp("2026-05-01")
CAPACITIES = (0.05, 0.10, 0.20)

SURFACE, INK, INK2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#b9b8b3", "#e7e6e2"
MODEL_COLORS = {"Rule-based score": "#9a9893", "Logistic regression": "#2a78d6",
                "Gradient boosting": "#eb6834"}

QUERY = """
WITH activation AS (               -- >= 3 distinct titles in the first 7 days after signup
    SELECT u.user_id,
           (COUNT(DISTINCT CASE WHEN v.start_ts < u.signup_date + INTERVAL 7 DAY
                                THEN v.title_id END) >= 3)::INT AS activated
    FROM users u LEFT JOIN viewing_sessions v USING (user_id)
    GROUP BY u.user_id)
SELECT r.*, a.activated
FROM renewal_snapshots r
JOIN activation a USING (user_id)
WHERE NOT r.ended_involuntary
ORDER BY r.sub_id, r.k            -- fixed row order: DuckDB runs in parallel, so results are
                                  -- otherwise unordered and seeded steps would not repeat
"""

NUMERIC = ["k", "sessions_14d", "sessions_prev_14d", "sessions_30d", "minutes_14d",
           "usage_ratio_14d", "top_title_share", "days_since_last_view",
           "unresolved_total", "unresolved_60d", "tickets_30d"]
FLAGS = ["is_first_sub", "promo_first_sub", "activated", "binge_early"]
CATEGORICAL = ["plan_id", "acquisition_channel", "age_band"]


# ----------------------------------------------------------------- data
def load() -> pd.DataFrame:
    con = duckdb.connect(str(DB), read_only=True)
    df = con.execute(QUERY).df().reset_index(drop=True)
    con.close()
    df["renewal_day"] = pd.to_datetime(df.renewal_day)
    df["snapshot_day"] = pd.to_datetime(df.snapshot_day)
    df["month"] = df.renewal_day.dt.to_period("M")
    df["y"] = df.churned.astype(int)
    df["binge_early"] = ((df.top_title_share >= 0.5) & (df.sessions_30d >= 4) & (df.k <= 3)).astype(int)
    for c in ["is_first_sub", "promo_first_sub", "activated"]:
        df[c] = df[c].astype(int)
    df["split"] = np.where(df.renewal_day < TRAIN_END, "train",
                           np.where(df.renewal_day < TEST_START, "validation", "test"))
    return df


# ------------------------------------------------------- 1. rule-based score
RULES = {
    "Tenure months 1-3": lambda d: d.k <= 3,
    "Month-3 renewal": lambda d: d.k == 3,
    "14+ days since last viewing": lambda d: d.days_since_last_view >= 14,
    "Viewing fell by half or more": lambda d: d.usage_ratio_14d < 0.5,
    "Binge on one title (months 1-3)": lambda d: d.binge_early == 1,
    "2+ unresolved tickets": lambda d: d.unresolved_total >= 2,
    "Unresolved ticket in last 60 days": lambda d: d.unresolved_60d >= 1,
    "Promo signup, months 1-3": lambda d: (d.promo_first_sub == 1) & (d.k <= 3),
    "Basic plan with ads": lambda d: d.plan_id == "P1",
    "Not activated in first week": lambda d: d.activated == 0,
}


def fit_rules(train: pd.DataFrame) -> pd.DataFrame:
    """Points = round(2 x ln(relative risk)), measured on training data only."""
    rows = []
    for name, f in RULES.items():
        m = f(train).fillna(False).astype(bool)
        rr = train.y[m].mean() / train.y[~m].mean()
        rows.append({"rule": name, "flagged_share": m.mean(), "relative_risk": rr,
                     "points": int(max(1, round(2 * np.log(rr))))})
    return pd.DataFrame(rows)


def score_rules(d: pd.DataFrame, card: pd.DataFrame) -> np.ndarray:
    pts = dict(zip(card.rule, card.points))
    s = sum(RULES[r](d).fillna(False).astype(int) * p for r, p in pts.items())
    # tiny seeded jitter so ties are broken at random, not by row order
    return s.to_numpy() + np.random.default_rng(SEED).uniform(0, 0.01, len(d))


# --------------------------------------------- 2/3. logistic + gradient boosting
def lr_frame(d: pd.DataFrame) -> pd.DataFrame:
    x = d[NUMERIC + FLAGS + CATEGORICAL].copy()
    x["usage_ratio_missing"] = x.usage_ratio_14d.isna().astype(int)
    x["usage_ratio_14d"] = x.usage_ratio_14d.fillna(1).clip(0, 3)
    x["top_title_share"] = x.top_title_share.fillna(0)
    x["days_since_last_view"] = x.days_since_last_view.clip(0, 60)
    for c in ["sessions_14d", "sessions_prev_14d", "sessions_30d", "minutes_14d",
              "unresolved_total", "tickets_30d"]:
        x[c] = np.log1p(x[c])
    # tenure as buckets: the risk curve is not a straight line
    x["tenure"] = pd.cut(d.k, [0, 1, 2, 3, 6, 12, 99], labels=["1", "2", "3", "4-6", "7-12", "13+"]).astype(str)
    return x.drop(columns="k")


def make_lr(C: float) -> Pipeline:
    num = [c for c in NUMERIC if c != "k"] + ["usage_ratio_missing"]
    pre = ColumnTransformer([
        ("num", StandardScaler(), num),
        ("flags", "passthrough", FLAGS),
        ("cat", OneHotEncoder(handle_unknown="ignore", drop="first"), CATEGORICAL + ["tenure"]),
    ])
    return Pipeline([("pre", pre), ("lr", LogisticRegression(C=C, max_iter=2000))])


CAT_LEVELS = {"plan_id": ["P1", "P2", "P3"],
              "acquisition_channel": ["organic", "social_ads", "search", "referral", "telco_bundle"],
              "age_band": ["18-24", "25-34", "35-44", "45-54", "55+"]}


def gb_frame(d: pd.DataFrame) -> pd.DataFrame:
    """Numeric + one-hot categoricals (fixed levels, so SHAP can read every split).
    Missing numeric values are left as NaN; the trees learn where to send them."""
    x = d[NUMERIC + FLAGS].copy()
    for c, levels in CAT_LEVELS.items():
        for lv in levels:
            x[f"{c}={lv}"] = (d[c] == lv).astype(int)
    return x


def make_gb(lr: float, leaves: int) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        learning_rate=lr, max_leaf_nodes=leaves, min_samples_leaf=200, l2_regularization=1.0,
        max_iter=600, early_stopping=True, validation_fraction=0.1, n_iter_no_change=30,
        random_state=SEED)


def tune(train: pd.DataFrame, valid: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    """Pick hyper-parameters by PR-AUC on the validation period."""
    log = []
    for C in (0.01, 0.1, 1.0):
        p = make_lr(C).fit(lr_frame(train), train.y).predict_proba(lr_frame(valid))[:, 1]
        log.append({"model": "Logistic regression", "params": f"C={C}", "C": C,
                    "pr_auc": average_precision_score(valid.y, p)})
    for lr in (0.05, 0.1):
        for leaves in (15, 31):
            p = make_gb(lr, leaves).fit(gb_frame(train), train.y).predict_proba(gb_frame(valid))[:, 1]
            log.append({"model": "Gradient boosting", "params": f"lr={lr}, leaves={leaves}",
                        "lr": lr, "leaves": leaves, "pr_auc": average_precision_score(valid.y, p)})
    log = pd.DataFrame(log)
    best_lr = log[log.model == "Logistic regression"].sort_values("pr_auc").iloc[-1]
    best_gb = log[log.model == "Gradient boosting"].sort_values("pr_auc").iloc[-1]
    return {"C": best_lr.C, "lr": best_gb.lr, "leaves": int(best_gb.leaves)}, log


# ------------------------------------------------------------ evaluation
def capacity_metrics(d: pd.DataFrame, score: np.ndarray, name: str) -> list[dict]:
    """Each month, contact the top X% of that month's renewals by score."""
    d = d.assign(score=score)
    d["rank_pct"] = d.groupby("month").score.rank(ascending=False, pct=True, method="first")
    base = d.y.mean()
    out = []
    for cap in CAPACITIES:
        sel = d.rank_pct <= cap
        prec = d.y[sel].mean()
        out.append({"model": name, "capacity": cap, "contacts_per_month": sel.sum() / d.month.nunique(),
                    "precision": prec, "recall": d.y[sel].sum() / d.y.sum(), "lift": prec / base})
    return out


def gains_curve(d: pd.DataFrame, score: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(-score)
    y = d.y.to_numpy()[order]
    x = np.arange(1, len(y) + 1) / len(y)
    return x, np.cumsum(y) / y.sum()


def lead_time(d: pd.DataFrame, score: np.ndarray, cap: float) -> pd.Series:
    """Days from the alert (snapshot) to the customer's cancel request, for flagged churners."""
    d = d.assign(score=score)
    d["rank_pct"] = d.groupby("month").score.rank(ascending=False, pct=True, method="first")
    hit = d[(d.rank_pct <= cap) & (d.y == 1)]
    con = duckdb.connect(str(DB), read_only=True)
    req = con.execute("SELECT sub_id, CAST(cancel_date AS DATE) AS cancel_date FROM exit_survey").df()
    con.close()
    req["cancel_date"] = pd.to_datetime(req.cancel_date)
    m = hit.merge(req, on="sub_id")
    return (m.cancel_date - m.snapshot_day).dt.days


# ------------------------------------------------------------------ SHAP
SHAP_LABELS = {
    "k": "Tenure (months)", "days_since_last_view": "Days since last viewing",
    "usage_ratio_14d": "Viewing trend (last 14 d vs prior)", "sessions_14d": "Sessions, last 14 days",
    "sessions_30d": "Sessions, last 30 days", "sessions_prev_14d": "Sessions, prior 14 days",
    "minutes_14d": "Minutes, last 14 days", "top_title_share": "Share of viewing on one title",
    "unresolved_total": "Unresolved tickets (total)", "unresolved_60d": "Unresolved tickets, 60 days",
    "tickets_30d": "Tickets, last 30 days", "is_first_sub": "First subscription (not win-back)",
    "promo_first_sub": "Joined on promo", "activated": "Activated in first week",
    "binge_early": "Early binge on one title", "plan_id": "Plan",
    "acquisition_channel": "Acquisition channel", "age_band": "Age band",
}


def shap_values(model, x: pd.DataFrame) -> pd.DataFrame:
    import shap
    explainer = shap.TreeExplainer(model)
    sv = explainer.shap_values(x)
    if isinstance(sv, list):
        sv = sv[1]
    return pd.DataFrame(np.asarray(sv), columns=x.columns, index=x.index)


# ---------------------------------------------------------------- charts
def style(ax):
    ax.set_facecolor(SURFACE)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.tick_params(colors=INK2, labelsize=9, length=0)


def plot_gains(curves: dict, cap_df: pd.DataFrame):
    fig, ax = plt.subplots(figsize=(10, 5.6), facecolor=SURFACE)
    style(ax)
    ax.plot([0, 1], [0, 1], color=MUTED, linewidth=1.2, linestyle=(0, (3, 3)))
    ax.text(0.62, 0.55, "random contact", color=INK2, fontsize=8.5, rotation=0)
    for name, (x, g) in curves.items():
        ax.plot(x, g, color=MODEL_COLORS[name], linewidth=2, label=name)
    for cap in CAPACITIES:
        ax.axvline(cap, color=GRID, linewidth=1, zorder=0)
        ax.text(cap, 1.01, f"{cap:.0%}", ha="center", va="bottom", fontsize=8.5, color=INK2)
    gb = cap_df[cap_df.model == "Gradient boosting"].set_index("capacity")
    for cap in CAPACITIES:
        r = gb.loc[cap, "recall"]
        ax.plot([cap], [r], "o", color=MODEL_COLORS["Gradient boosting"], markersize=7,
                markeredgecolor=SURFACE, markeredgewidth=2, zorder=4)
        ax.text(cap + 0.008, r - 0.035, f"{r:.0%}", fontsize=9, color=INK)
    ax.set_xlim(0, 0.6)
    ax.set_ylim(0, 1.0)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_xlabel("Share of renewing customers contacted each month (riskiest first)",
                  color=INK2, fontsize=9.5)
    ax.set_ylabel("Share of cancellations reached", color=INK2, fontsize=9.5)
    ax.legend(frameon=False, loc="lower right", fontsize=9, labelcolor=INK)
    fig.suptitle("Contacting the riskiest 20% each month reaches about half of the cancellations",
                 x=0.07, ha="left", fontsize=12.5, fontweight="bold", color=INK)
    fig.text(0.07, 0.885, "Cumulative gains on the test period (May–Oct 2026), "
             "customers scored 21 days before renewal", fontsize=9, color=INK2)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.8, bottom=0.11)
    fig.savefig(FIG / "early_warning_gains.png", dpi=200, facecolor=SURFACE)
    plt.close(fig)


def plot_shap(imp: pd.Series):
    imp = imp.sort_values().tail(10)
    fig, ax = plt.subplots(figsize=(10, 5.2), facecolor=SURFACE)
    style(ax)
    bars = ax.barh([SHAP_LABELS.get(c, c) for c in imp.index], imp.values,
                   color="#2a78d6", height=0.6, edgecolor=SURFACE, linewidth=2)
    for b, v in zip(bars, imp.values):
        ax.text(v, b.get_y() + b.get_height() / 2, f"  {v:.3f}", va="center", fontsize=9, color=INK)
    ax.tick_params(axis="y", colors=INK, labelsize=9.5)
    ax.set_xlim(0, imp.max() * 1.2)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_xlabel("Mean |SHAP value| (average impact on the churn score, log-odds)",
                  color=INK2, fontsize=9.5)
    fig.suptitle("Tenure and viewing behaviour drive the score; demographics barely matter",
                 x=0.03, ha="left", fontsize=12.5, fontweight="bold", color=INK)
    fig.text(0.03, 0.885, "Top 10 inputs of the gradient-boosting model, test period",
             fontsize=9, color=INK2)
    fig.subplots_adjust(left=0.3, right=0.96, top=0.82, bottom=0.12)
    fig.savefig(FIG / "early_warning_shap.png", dpi=200, facecolor=SURFACE)
    plt.close(fig)


# ------------------------------------------------------------------ main
def main():
    FIG.mkdir(parents=True, exist_ok=True)
    df = load()
    train, valid, test = (df[df.split == s] for s in ("train", "validation", "test"))
    fit_all = df[df.split != "test"]

    split_summary = df.groupby("split").agg(
        renewals=("y", "size"), churners=("y", "sum"), churn_rate=("y", "mean"),
        first_renewal=("renewal_day", "min"), last_renewal=("renewal_day", "max")
    ).reindex(["train", "validation", "test"])

    best, tuning = tune(train, valid)

    # final models: rules and models refit on train + validation, scored once on test
    card = fit_rules(fit_all)
    s_rule = score_rules(test, card)
    lr_model = make_lr(best["C"]).fit(lr_frame(fit_all), fit_all.y)
    s_lr = lr_model.predict_proba(lr_frame(test))[:, 1]
    gb_model = make_gb(best["lr"], best["leaves"]).fit(gb_frame(fit_all), fit_all.y)
    s_gb = gb_model.predict_proba(gb_frame(test))[:, 1]
    scores = {"Rule-based score": s_rule, "Logistic regression": s_lr, "Gradient boosting": s_gb}

    overall = pd.DataFrame([{
        "model": n,
        "roc_auc": roc_auc_score(test.y, s),
        "pr_auc": average_precision_score(test.y, s),
        "brier": brier_score_loss(test.y, s) if n != "Rule-based score" else np.nan,
    } for n, s in scores.items()])
    overall["pr_auc_lift_vs_random"] = overall.pr_auc / test.y.mean()

    cap = pd.DataFrame([r for n, s in scores.items() for r in capacity_metrics(test, s, n)])
    curves = {n: gains_curve(test, s) for n, s in scores.items()}

    lead = pd.DataFrame([{"model": n, "capacity": c, "churners_with_request_date": len(lt := lead_time(test, s, c)),
                          "median_days_before_cancel_request": lt.median(),
                          "share_7_days_or_more": (lt >= 7).mean()}
                         for n, s in scores.items() for c in CAPACITIES])

    x_test = gb_frame(test)
    sample = x_test.sample(20_000, random_state=SEED)
    sv = shap_values(gb_model, sample)
    # add one-hot columns back up to their original feature before ranking
    group = {c: c.split("=")[0] for c in sv.columns}
    sv_grouped = sv.T.groupby(group).sum().T
    imp = sv_grouped.abs().mean()
    # explain the single riskiest customer in the sample
    top = s_gb[test.index.get_indexer(sample.index)].argmax()
    top_row = sample.iloc[top]
    top_contrib = sv_grouped.iloc[top].sort_values(ascending=False).head(4)

    # ---- save
    split_summary.to_csv(REP / "early_warning_splits.csv")
    tuning.round(4).to_csv(REP / "early_warning_tuning.csv", index=False)
    card.round(3).to_csv(REP / "early_warning_scorecard.csv", index=False)
    overall.round(4).to_csv(REP / "early_warning_overall.csv", index=False)
    cap.round(4).to_csv(REP / "early_warning_capacity.csv", index=False)
    lead.round(3).to_csv(REP / "early_warning_lead_time.csv", index=False)
    imp.sort_values(ascending=False).round(4).rename("mean_abs_shap").to_csv(REP / "early_warning_shap.csv")
    plot_gains(curves, cap)
    plot_shap(imp)
    # test-period scores, used by the intervention plan
    test.assign(p_churn=s_gb, rule_score=np.floor(s_rule))[
        ["sub_id", "user_id", "k", "month", "renewal_day", "plan_id", "promo_first_sub",
         "is_first_sub", "activated", "age_band", "days_since_last_view", "usage_ratio_14d",
         "unresolved_total", "unresolved_60d", "binge_early", "sessions_30d", "y",
         "p_churn", "rule_score"]
    ].to_csv(ROOT / "data" / "processed" / "test_scores.csv", index=False)

    pd.set_option("display.width", 170)
    print("Splits:\n", split_summary.round(4).to_string())
    print("\nTuning (validation PR-AUC):\n", tuning[["model", "params", "pr_auc"]].round(4).to_string(index=False))
    print("Chosen:", best)
    print("\nScorecard (fit on train + validation):\n", card.round(3).to_string(index=False))
    print("\nTest, overall:\n", overall.round(4).to_string(index=False))
    print("\nTest, by monthly contact capacity:\n", cap.round(4).to_string(index=False))
    print("\nLead time:\n", lead.round(3).to_string(index=False))
    print("\nSHAP importance:\n", imp.sort_values(ascending=False).round(4).to_string())
    print("\nRiskiest sampled customer:", top_row.to_dict())
    print("Top SHAP contributions:", top_contrib.round(3).to_dict())


if __name__ == "__main__":
    main()
