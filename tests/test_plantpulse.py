import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import psycopg2
import pytest

from plantpulse.early_warning import detect_v1, detect_v2
from plantpulse.generate import generate
from plantpulse.kpi import daily_oee

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN = os.environ.get("PG_ADMIN_DSN", "host=/tmp port=5433 user=postgres dbname=postgres")


@pytest.fixture(scope="module")
def db():
    a = psycopg2.connect(ADMIN); a.autocommit = True
    a.cursor().execute("DROP DATABASE IF EXISTS plantpulse_test"); a.cursor().execute("CREATE DATABASE plantpulse_test")
    conn = psycopg2.connect(ADMIN.replace("dbname=postgres", "dbname=plantpulse_test"))
    generate(conn, seed=9, schema_sql=os.path.join(ROOT, "sql/001_schema.sql"))
    conn.cursor().execute(open(os.path.join(ROOT, "sql/002_performance.sql")).read()); conn.commit()
    yield conn
    conn.close(); a.cursor().execute("DROP DATABASE plantpulse_test")


def test_rollup_report_matches_raw_report(db):
    raw = daily_oee(db, "2026-09-01", "2026-09-30", use_rollup=False)
    fast = daily_oee(db, "2026-09-01", "2026-09-30", use_rollup=True)
    cols = ["availability", "performance", "quality", "kwh_per_t", "oee"]
    assert raw[cols].round(3).equals(fast[cols].round(3))


def test_day_without_planned_stop_uses_full_day(db):
    """Regression: LEAST/GREATEST ignore NULLs and once counted 1440 planned minutes."""
    df = daily_oee(db, "2026-09-01", "2026-09-30")
    assert df.availability.notna().all()
    full = df[df.run_min == 1440]
    assert (full.availability == 1.0).all()


def test_oee_components_are_fractions(db):
    df = daily_oee(db, "2026-08-01", "2026-10-30")
    for c in ("availability", "quality", "oee"):
        assert df[c].between(0, 1).all(), c


def test_stopped_machine_cannot_produce(db):
    with pytest.raises(psycopg2.errors.CheckViolation):
        db.cursor().execute("INSERT INTO reading VALUES (1, '2027-01-01', false, 50, 10, 1, 40)")
    db.rollback()


def _series(values, running=None, start=datetime(2026, 8, 1)):
    n = len(values)
    return pd.DataFrame({"ts": [start + timedelta(minutes=i) for i in range(n)],
                         "running": np.ones(n, bool) if running is None else running, "value": values})


def test_v2_ignores_spikes_and_restart_surges_that_trip_v1():
    rng = np.random.default_rng(0)
    v = 3 + rng.normal(0, 0.25, 14 * 1440)
    v[5000] = 10.5                                      # one-minute sensor glitch
    running = np.ones(len(v), bool); running[8000:8100] = False
    v[8100:8115] = 7.5                                  # surge just after restart
    df = _series(v, running)
    assert len(detect_v1("vibration", df)) == 2
    assert detect_v2("vibration", df) == []


def test_v2_warns_well_before_a_bearing_failure():
    rng = np.random.default_rng(1)
    n = 14 * 1440; fail = n - 1
    v = 3 + rng.normal(0, 0.25, n)
    drift = 72 * 60
    v[fail - drift:] += 4.5 * (np.arange(drift + 1) / drift) ** 2
    df = _series(v)
    first = detect_v2("vibration", df)[0]
    lead_h = (df.ts.iloc[fail] - first).total_seconds() / 3600
    assert lead_h > 24
