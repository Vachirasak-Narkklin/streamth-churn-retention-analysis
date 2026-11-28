"""
Guards for the early-warning setup (run src/run_sql.py first).

1. No leakage: every cancel request comes after the snapshot the model scores.
2. Features never include the label, dates or anything known only later.
3. Time split: train < validation < test with no overlap.
"""
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "streamth.duckdb"
sys.path.insert(0, str(ROOT / "src"))

pytestmark = pytest.mark.skipif(not DB.exists(), reason="run src/run_sql.py first")


def test_cancel_requests_happen_after_snapshot():
    con = duckdb.connect(str(DB), read_only=True)
    early = con.execute("""
        SELECT COUNT(*) FROM renewal_snapshots r
        JOIN exit_survey e ON e.sub_id = r.sub_id AND r.churned
        WHERE CAST(e.cancel_date AS DATE) <= r.snapshot_day""").fetchone()[0]
    con.close()
    assert early == 0


def test_features_exclude_label_and_future_columns():
    import early_warning as ew
    used = set(ew.NUMERIC + ew.FLAGS + ew.CATEGORICAL)
    forbidden = {"churned", "ended_involuntary", "y", "renewal_day", "snapshot_day",
                 "month", "split", "sub_id", "user_id"}
    assert used.isdisjoint(forbidden)


def test_time_split_is_ordered_and_disjoint():
    import early_warning as ew
    df = ew.load()
    rng = df.groupby("split").renewal_day.agg(["min", "max"])
    assert rng.loc["train", "max"] < rng.loc["validation", "min"]
    assert rng.loc["validation", "max"] < rng.loc["test", "min"]
    assert df.split.isin(["train", "validation", "test"]).all()
