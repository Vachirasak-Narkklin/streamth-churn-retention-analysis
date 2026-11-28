# StreamTH — Churn & Retention Cohort Analysis

> 🚧 Work in progress — analysis is being added step by step.

Reducing subscription revenue loss for **StreamTH**, a fictional Thai streaming platform.
**All data is synthetic** — see [Simulation Assumptions](docs/simulation_assumptions.md).

## Quick start
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python src/generate_data.py      # ~20 s, writes data/raw/*.csv (seed 42)
python src/run_sql.py            # SQL pipeline -> data/processed/
python src/plot_retention.py     # charts -> reports/figures/
python src/survival.py           # Kaplan-Meier + Cox models
python src/behaviour.py          # behavioural drivers and warning signals
python src/early_warning.py      # rule score vs logistic regression vs gradient boosting
python src/intervention.py       # ROI by action and tier, budget plan, A/B test sizing
python src/leaky_bucket.py       # MRR bridge, revenue at risk, 12-month scenarios
pytest -q                        # data-quality, pattern-recovery and SQL checks
```

## Docs
- [Cohort retention findings](docs/cohort_retention.md)
- [Survival analysis](docs/survival_analysis.md)
- [Behavioural drivers](docs/behavioural_drivers.md)
- [Early warning system](docs/early_warning.md)
- [Intervention plan & ROI](docs/intervention_plan.md)
- [Leaky bucket: what churn costs](docs/leaky_bucket.md)
- [Data dictionary](docs/data_dictionary.md)
- [Simulation assumptions](docs/simulation_assumptions.md)
- [Competitor pain points from Thai app reviews](docs/competitive_painpoints.md)

## Roadmap
- [x] Synthetic subscription dataset + data-quality tests
- [x] Competitor pain points from Thai app reviews
- [x] SQL cohort retention
- [x] Survival analysis
- [x] Behavioural drivers
- [x] Early warning system
- [x] Intervention plan & ROI
- [x] Leaky-bucket sizing
- [ ] Streamlit dashboard
- [ ] Executive summary
