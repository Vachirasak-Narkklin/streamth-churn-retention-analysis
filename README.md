# StreamTH: Churn & Retention Analysis

**How much revenue does a Thai streaming service lose to churn, where does it leak, and which fixes are worth paying for?**

StreamTH is a fictional Thai subscription video service with 50,000 subscribers (Jan 2024 – Oct 2026). The project treats churn as a **revenue problem**, not just a prediction problem: it sizes the loss in baht, finds where it happens, builds an early-warning model, and prices each retention option before recommending one.

> **All customer data are synthetic** (generated with seed 42, see [Simulation assumptions](docs/simulation_assumptions.md)). The competitor review analysis is the only part built on real, public data.

![Dashboard](reports/figures/dashboard_leaky_bucket.png)

## Key findings

| | Finding | Evidence |
|---|---|---|
| 💧 | **65 THB of every 100 THB of new MRR only replaces what churn takes.** MRR grew 57% to 4.69M THB in the last 12 months, but churn removed 3.19M. | [Leaky bucket](docs/leaky_bucket.md) |
| 🧱 | **Growth has a ceiling.** At today's churn the monthly-plan business stops growing at about 5.76M THB MRR, however long acquisition continues. It is already at 66% of that. | [Leaky bucket](docs/leaky_bucket.md) |
| 📅 | **Half of lost revenue leaves in the first three months.** Churn of remaining customers peaks at 15.1% in month 3; month-3 retention is 62–70% in every one of 31 cohorts. | [Cohort retention](docs/cohort_retention.md) |
| 🎬 | **Activation is the strongest protective factor.** Watching 3+ titles in the first week cuts churn risk by 43% (hazard ratio 0.57); 2+ unresolved support tickets double it (1.97). | [Survival analysis](docs/survival_analysis.md) |
| 🚨 | **A model beats simple rules, but not by much.** Gradient boosting reaches the riskiest 5% of renewals with 28% precision (4.2× random); a 10-flag SQL scorecard gets 23%. Alerts arrive a median of 10 days before the cancel request. | [Early warning](docs/early_warning.md) |
| 💸 | **Blanket discounts lose money at every contact level.** 78% of customers they reach would have stayed anyway. SMS pays off above a 0.9% save rate; calls only for the riskiest 5%. | [Intervention plan](docs/intervention_plan.md) |
| 💳 | **The biggest fix is billing, not outreach.** Raising failed-payment recovery from 35% to 60% is worth about 1.5M THB over 12 months, the same as 148 extra signups a month. The outreach plan is worth 325k. | [Leaky bucket](docs/leaky_bucket.md) |

**Recommendation:** fix payment recovery first, then first-90-day activation, then run a targeted SMS / call programme with a holdout group. Move discounts from outreach into the cancel flow. All five fixes together raise the growth ceiling by about a third.

## What the project covers

| Step | Question | Methods | Output |
|---|---|---|---|
| 1. Data | Build a realistic subscription business | Discrete-time renewal simulation, 8 tables, data-quality tests | [`src/generate_data.py`](src/generate_data.py), [Data dictionary](docs/data_dictionary.md) |
| 2. Market context | Why do Thai users leave real streaming apps? | 4,616 Thai Google Play reviews, rule-based multi-label tagging, churn-intent lift | [Competitor pain points](docs/competitive_painpoints.md) |
| 3. Cohorts | When do we lose customers? | SQL (DuckDB): CTEs, window functions, logo / GRR / NRR retention, gaps-and-islands | [`sql/`](sql), [Cohort retention](docs/cohort_retention.md) |
| 4. Survival | What drives the risk, holding other factors constant? | Kaplan-Meier, log-rank, Cox PH with assumption checks, time-varying Cox | [Survival analysis](docs/survival_analysis.md) |
| 5. Behaviour | What happens before a cancellation? | Leakage-safe snapshots 21 days before renewal, signal lift by tenure band | [Behavioural drivers](docs/behavioural_drivers.md) |
| 6. Early warning | Who will cancel, and how early? | Rule scorecard vs logistic regression vs gradient boosting, SHAP, time-based split | [Early warning](docs/early_warning.md) |
| 7. Intervention | Which action pays off for whom? | ROI by tier, break-even and sensitivity analysis, budget optimiser, uplift proxies, A/B sample sizes | [Intervention plan](docs/intervention_plan.md) |
| 8. Revenue | What does churn cost, and what is each fix worth? | MRR bridge (reconciles to the baht), 12-month projection, scenario sizing | [Leaky bucket](docs/leaky_bucket.md) |
| 9. Delivery | Put it in front of decision makers | Streamlit dashboard, one-page summary | [`dashboard/app.py`](dashboard/app.py), [Executive summary](reports/executive_summary.md) |

## Dashboard

```bash
streamlit run dashboard/app.py
```

Five tabs, all read from the pipeline's outputs:
- **Leaky bucket:** MRR in and out by month, and what each fix is worth
- **Cohorts:** retention heatmap with logo / GRR / NRR switch
- **Survival:** Kaplan-Meier curves by signup type, activation, plan or channel
- **At-risk list:** this month's riskiest customers with their warning signals and a suggested action, downloadable as CSV
- **ROI simulator:** choose the contact tier, action, cost, save rate and backfire rate; see net value and break-even

![At-risk list](reports/figures/dashboard_at_risk.png)

## Quick start

Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python src/generate_data.py      # synthetic data -> data/raw/ (seed 42, ~20 s)
python src/run_sql.py            # SQL pipeline -> data/processed/
python src/plot_retention.py     # cohort charts
python src/survival.py           # Kaplan-Meier + Cox models
python src/behaviour.py          # behavioural drivers and warning signals
python src/early_warning.py      # rule score vs logistic regression vs gradient boosting
python src/intervention.py       # ROI by action and tier, budget plan, A/B test sizing
python src/leaky_bucket.py       # MRR bridge, revenue at risk, 12-month scenarios
pytest -q                        # data quality, pattern recovery, SQL, leakage and dashboard checks

streamlit run dashboard/app.py
```

The whole pipeline runs in about a minute on a laptop. Every run gives identical numbers.

## Project structure

```
├── dashboard/app.py        Streamlit dashboard
├── data/
│   ├── raw/                generated tables (not committed; rebuild with generate_data.py)
│   ├── processed/          SQL outputs, DuckDB database, model scores (not committed)
│   └── external/           public app reviews (not committed)
├── docs/                   write-up for each analysis step
├── reports/
│   ├── executive_summary.md
│   ├── figures/            all charts
│   └── *.csv               every number quoted in the docs
├── sql/                    01–07, numbered and commented
├── src/                    one script per analysis step
└── tests/                  pytest checks
```

## How the analysis protects itself

- **No invented numbers.** Every figure in the docs and this README comes from a CSV in `reports/` produced by the code.
- **No leakage.** Model features are measured 21 days before each renewal; a test checks that every cancel request comes after the scoring date.
- **Time-based validation.** Models are trained on 2024 – Oct 2025, tuned on Nov 2025 – Apr 2026 and tested once on May – Oct 2026.
- **The SQL is checked against pandas**, and the MRR bridge must reconcile to the baht in every month.
- **Assumptions are labelled.** Costs and save rates of retention actions are assumptions, so results are shown as break-even points and sensitivity ranges rather than a single number.
- **Planted patterns are recovered, not assumed.** The simulation builds in eight known effects; tests confirm the analysis finds them from raw tables.

## Limitations

- The data are simulated. Results show the method working on known patterns; they are not benchmarks for a real streaming business.
- No past retention campaigns exist in the data, so uplift (who responds to an offer) cannot be measured yet. The intervention plan includes the experiment that would measure it.
- Revenue scenarios are targets (for example "month-3 churn −5 points"), not measured effects.

## Docs

- [Executive summary](reports/executive_summary.md)
- [Competitor pain points from Thai app reviews](docs/competitive_painpoints.md)
- [Cohort retention](docs/cohort_retention.md)
- [Survival analysis](docs/survival_analysis.md)
- [Behavioural drivers](docs/behavioural_drivers.md)
- [Early warning system](docs/early_warning.md)
- [Intervention plan & ROI](docs/intervention_plan.md)
- [Leaky bucket: what churn costs](docs/leaky_bucket.md)
- [Data dictionary](docs/data_dictionary.md)
- [Simulation assumptions](docs/simulation_assumptions.md)

**Tools:** Python (pandas, NumPy, scikit-learn, lifelines, SHAP, matplotlib, Plotly), SQL (DuckDB, ANSI-compatible), Streamlit, pytest.
