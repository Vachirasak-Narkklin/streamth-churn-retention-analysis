# Early Warning System

**Question:** Which customers are about to cancel, early enough to do something about it, and how much does a machine-learning model add over simple rules?

Run: `python src/run_sql.py` then `python src/early_warning.py`.

## Setup
- **Unit:** one monthly-plan renewal, scored **21 days before** the renewal date (`renewal_snapshots`). Payment failures are left out; they need billing fixes, not retention offers.
- **Label:** the customer cancels at that renewal.
- **Business framing:** each month the retention team can contact the riskiest **5%, 10% or 20%** of customers up for renewal. Every model is judged on what those contacts would find.

## Three checks before modelling
| Check | How it was tested | Result |
|---|---|---|
| **No leakage** | Compared each churner's cancel request date with the day the model scores them; listed feature columns | All 15,547 requests come **after** the snapshot (1–20 days, median 11). No label, date or ID is a feature. Both checks are in `tests/test_early_warning.py` |
| **Time-based split** | Train / validation / test by renewal date, never shuffled | Churn per renewal falls from 8.4% (train) to 7.2% (validation) to 6.7% (test) as the customer base matures. A random split would hide this drift and flatter the model |
| **Class imbalance** | Only 6.7% of test renewals churn | A model that predicts "nobody cancels" is 93% accurate and useless, so accuracy is not reported. Models are compared on PR-AUC, ROC-AUC and precision / recall / lift at each contact capacity |

| Split | Renewals | Churners | Churn rate | Renewal dates |
|---|---|---|---|---|
| Train | 136,185 | 11,384 | 8.4% | Jan 2024 – Oct 2025 |
| Validation | 80,242 | 5,761 | 7.2% | Nov 2025 – Apr 2026 |
| Test | 102,664 | 6,861 | 6.7% | May – Oct 2026 |

Validation was used only to choose hyper-parameters. Final models were refit on train + validation and scored **once** on the test period. Rows are read in a fixed order so every run gives the same result.

## The three models
1. **Rule-based health score.** Ten yes/no flags from earlier analysis. Points = round(2 × ln(relative risk)), measured on training data only, so the score is a plain scorecard a CRM team could run in SQL.

   | Flag | Points |
   |---|---|
   | Tenure months 1–3 | 2 |
   | Month-3 renewal | 2 |
   | Promo signup, months 1–3 | 2 |
   | Not activated in first week | 2 |
   | Binge on one title (months 1–3) | 2 |
   | 14+ days since last viewing | 1 |
   | Viewing fell by half or more | 1 |
   | Unresolved ticket in last 60 days | 1 |
   | 2+ unresolved tickets | 1 |
   | Basic plan with ads | 1 |

2. **Logistic regression** on the same information as continuous inputs (tenure in buckets, usage counts on a log scale).
3. **Gradient boosting** (scikit-learn `HistGradientBoostingClassifier`), with SHAP values to explain each score.

## Results on the test period (May–Oct 2026)
![Cumulative gains](../reports/figures/early_warning_gains.png)

| Model | ROC-AUC | PR-AUC | PR-AUC vs random |
|---|---|---|---|
| Rule-based score | 0.710 | 0.161 | 2.4× |
| Logistic regression | 0.727 | 0.171 | 2.6× |
| Gradient boosting | **0.743** | **0.199** | **3.0×** |

### By monthly contact capacity
About 17,100 customers come up for renewal each month in the test period, of whom about 1,140 cancel.

| Capacity | Contacts / month | Model | Precision | Recall | Lift | Churners reached / month |
|---|---|---|---|---|---|---|
| **5%** | 855 | Rules | 23.4% | 17.5% | 3.5× | 200 |
| | | Logistic | 24.8% | 18.5% | 3.7× | 212 |
| | | Boosting | **28.1%** | **21.0%** | **4.2×** | **240** |
| **10%** | 1,711 | Rules | 20.0% | 29.9% | 3.0× | 342 |
| | | Logistic | 20.6% | 30.8% | 3.1× | 353 |
| | | Boosting | **22.1%** | **33.1%** | **3.3×** | **378** |
| **20%** | 3,422 | Rules | 15.5% | 46.3% | 2.3× | 529 |
| | | Logistic | 16.2% | 48.6% | 2.4× | 555 |
| | | Boosting | **17.0%** | **50.8%** | **2.5×** | **581** |

*Precision* = share of contacted customers who would have cancelled. *Recall* = share of all cancellations reached. *Lift* = precision ÷ random contact (6.7%).

The predicted probabilities are well calibrated: in the top 5% the model predicts 26.7% and 28.1% cancel; in the next 5%, 16.4% vs 16.1%. The intervention plan relies on this.

### What each extra tier buys (gradient boosting)
| Step | Extra contacts / month | Extra churners reached | Hit rate of the extra contacts |
|---|---|---|---|
| 0 → 5% | 855 | 240 | 28.1% |
| 5 → 10% | 856 | 138 | 16.1% |
| 10 → 20% | 1,711 | 203 | 11.9% |

Returns fall quickly: the second 5% of contacts finds 43% fewer churners than the first, and the step from 10% to 20% doubles the contact volume for 54% more churners reached. Which tier is worth it depends on what a contact costs and what a saved customer is worth; that is sized in the [intervention plan](intervention_plan.md).

### Lead time
For churners caught at the 10% tier who answered the exit survey, the alert comes a **median of 10 days before the cancel request** and at least 7 days before it in 68% of cases. The renewal itself is 21 days after the alert. Results are the same across models and tiers.

## What the model sees that the scorecard misses
![SHAP importance](../reports/figures/early_warning_shap.png)

The model leans most on tenure, first-week activation and days since last viewing; age band ranks 15th of 18 inputs.

Each month about 400 customers are in the model's top 10% but not the scorecard's, and another 400 the other way round:

| Flagged by | Customers / month | Cancel at renewal | In months 1–3 | Activated | Silent 14+ days | Unresolved ticket, 60 days |
|---|---|---|---|---|---|---|
| Model only | 400 | **19.9%** | 69% | 20% | 26% | 15% |
| Scorecard only | 400 | 10.9% | 96% | 41% | 14% | 8% |

The scorecard hands out up to 6 points just for being new (tenure 1–3, month 3, promo), so it fills its list with new customers, many of whom are already engaged. The model weighs tenure *together with* behaviour: it swaps those for established customers who have gone quiet or have an unresolved problem. That swap is worth about 80 vs 44 churners reached per month.

The scorecard also shows the Simpson's paradox found earlier: measured on its own, "2+ unresolved tickets" has a relative risk of only 1.14 because long-tenure customers collect tickets and rarely leave. The models, which see tenure at the same time, are not misled.

## Recommendation
- **Use gradient boosting for the target list**, with the top SHAP reasons attached to each customer so the team knows *why* they are being called (e.g. "silent 18 days", "unresolved billing ticket").
- **Keep the scorecard as a fallback** and as a sanity check. It is 3–5 points of recall behind and can run in SQL with no model to maintain.
- **Start at the 5–10% tier.** The first 5% of contacts is more than four times as likely to reach a churner as random contact; beyond 10% each extra contact finds far fewer.
- Expect to miss about half of cancellations even at 20%: many customers give no behavioural warning. Product fixes (activation, billing trust, group plans) are needed alongside any outreach.

## Caveats
- A high score means *likely to cancel*, not *will respond to an offer*. Some high-risk customers would leave anyway, and some would stay without help. The intervention plan addresses this with uplift segments and a holdout test.
- Data are synthetic. Performance here reflects how strong the simulated signals are, not a benchmark for real streaming data.
