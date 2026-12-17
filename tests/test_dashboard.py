"""Smoke test: every dashboard tab renders without errors and shows pipeline numbers
(run src/run_sql.py and src/early_warning.py first)."""
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCORES = ROOT / "data" / "processed" / "test_scores.csv"
pytestmark = pytest.mark.skipif(not SCORES.exists(), reason="run the pipeline first")


@pytest.fixture(scope="module")
def app():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=300).run()


def test_all_tabs_render(app):
    assert not app.exception
    assert not app.error
    assert len(app.tabs) == 5


def test_headline_matches_report(app):
    s = pd.read_csv(ROOT / "reports" / "leaky_bucket_summary.csv").iloc[0]
    shown = {m.label: m.value for m in app.metric}
    assert shown["MRR now"] == f"{s.mrr_close / 1e6:,.2f}M THB"


def test_simulator_default_matches_intervention_report(app):
    # default simulator settings = SMS at the top 10%, the case reported in intervention_roi_by_tier.csv
    r = pd.read_csv(ROOT / "reports" / "intervention_roi_by_tier.csv")
    net = r[(r.tier == "10%") & (r.channel == "SMS / push")].net.iloc[0]
    shown = {m.label: m.value for m in app.metric}
    assert shown["Net value / month"] == f"{net / 1e3:,.1f}k THB"
