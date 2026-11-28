"""Arithmetic checks for the intervention plan (run src/early_warning.py first)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "processed" / "test_scores.csv").exists(),
                                reason="run src/early_warning.py first")


@pytest.fixture(scope="module")
def d():
    import intervention as iv
    return iv.load()


def test_breakeven_gives_zero_net(d):
    import intervention as iv
    g = d[d["rank"] <= 0.10]
    for ch in iv.CHANNELS:
        assert abs(iv.net_value(g, ch, iv.breakeven(g, ch))["net"]) < 1e-6


def test_budget_is_never_exceeded(d):
    import intervention as iv
    plan = iv.budget_plan(d, budgets=(10_000, 30_000))
    assert (plan.spend <= plan.budget_thb + 1e-6).all()


def test_value_of_save_is_positive_and_bounded(d):
    # at most 12 months of the plan price
    assert (d.value_saved > 0).all() and (d.value_saved <= d.price * 12 + 1e-9).all()
