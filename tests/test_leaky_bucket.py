"""Checks for the MRR bridge and the leaky-bucket projection (run src/run_sql.py first)."""
import sys
from pathlib import Path

import duckdb
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "streamth.duckdb"
sys.path.insert(0, str(ROOT / "src"))
pytestmark = pytest.mark.skipif(not DB.exists(), reason="run src/run_sql.py first")


def test_mrr_bridge_reconciles_every_month():
    c = duckdb.connect(str(DB), read_only=True)
    b = c.execute("SELECT * FROM mrr_bridge ORDER BY month_start").df()
    c.close()
    flow = b.mrr_open + b.mrr_new + b.mrr_winback - b.mrr_voluntary - b.mrr_involuntary
    assert np.allclose(flow, b.mrr_close)
    assert np.allclose(b.mrr_open.iloc[1:].to_numpy(), b.mrr_close.iloc[:-1].to_numpy())


def test_projection_mechanics():
    import leaky_bucket as lb
    c = lb.con()
    inp = lb.inputs(c)
    hz = lb.hazards(c)
    c.close()
    zero = np.zeros(lb.MAX_K)
    # no churn and no new customers: MRR stays exactly where it is
    flat = lb.project({**inp, "new_mrr": 0.0, "winback_ratio": 0.0}, zero, zero, zero, zero)
    assert np.allclose(flat.mrr, inp["base_mrr"].sum())
    # lower churn can only help
    hv, hi = hz.h_vol.to_numpy(), hz.h_inv.to_numpy()
    base = lb.project(inp, hv, hi, hv, hi)
    better = lb.project(inp, hv * 0.9, hi, hv * 0.9, hi)
    assert (better.mrr >= base.mrr - 1e-6).all()
