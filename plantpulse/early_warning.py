"""Early warning of equipment failure from vibration (mills) or shell temperature (kiln).

v1  fixed alarm limit on every minute reading (7.0 mm/s vibration, 350 C shell)
v2  condition-based: ignore the first 30 minutes after a start and one-minute
    spikes by using hourly medians of running data, compare each hour with that
    machine's own trailing 7-day baseline (robust z-score using median and MAD),
    and alarm after 3 consecutive abnormal hours.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

V1_LIMIT = {"vibration": 7.0, "temperature": 350.0}
V2 = {"warmup_min": 30, "baseline_hours": 168, "min_baseline_hours": 48, "z": 5.0, "consecutive": 3}
EVENT_GAP = timedelta(hours=12)


def load(conn, eid):
    with conn.cursor() as cur:
        cur.execute("SELECT monitored_signal FROM equipment WHERE equipment_id = %s", (eid,))
        signal = cur.fetchone()[0]
        col = "vibration_mm_s" if signal == "vibration" else "temperature_c"
        cur.execute(f"SELECT ts, running, {col} FROM reading WHERE equipment_id = %s ORDER BY ts", (eid,))
        df = pd.DataFrame(cur.fetchall(), columns=["ts", "running", "value"])
    return signal, df


def _events(times):
    """Group alarm timestamps into alarm events (new event after a 12 h quiet gap)."""
    out = []
    for t in sorted(times):
        if not out or t - out[-1][1] > EVENT_GAP:
            out.append([t, t])
        else:
            out[-1][1] = t
    return [s for s, _ in out]


def detect_v1(signal, df):
    hits = df.loc[df.running & (df.value > V1_LIMIT[signal]), "ts"]
    return _events(list(hits))


def detect_v2(signal, df, cfg=V2):
    run = df.running.to_numpy()
    # minutes since last start
    since = np.zeros(len(df), dtype=np.int64)
    c = 10**6
    for i, r in enumerate(run):
        c = c + 1 if r else 0
        since[i] = c
    ok = run & (since >= cfg["warmup_min"])
    hourly = df.loc[ok].set_index("ts")["value"].resample("1h").median().dropna()
    roll = hourly.rolling(cfg["baseline_hours"], min_periods=cfg["min_baseline_hours"])
    med = roll.median().shift(1)
    mad = hourly.rolling(cfg["baseline_hours"], min_periods=cfg["min_baseline_hours"]).apply(
        lambda x: np.median(np.abs(x - np.median(x))), raw=True).shift(1)
    z = (hourly - med) / (1.4826 * mad.clip(lower=1e-6))
    high = (z >= cfg["z"]).astype(int)
    streak = high.groupby((high == 0).cumsum()).cumsum()
    return _events(list(hourly.index[streak >= cfg["consecutive"]]))


def score(alarms_by_eid: dict[int, list], truth: list[dict]) -> dict:
    detected, leads, false_alarms = 0, [], 0
    faults_by_eid: dict[int, list] = {}
    for f in truth:
        faults_by_eid.setdefault(f["equipment_id"], []).append(
            (datetime.fromisoformat(f["drift_start"]), datetime.fromisoformat(f["failure"])))
    for eid, alarms in alarms_by_eid.items():
        windows = faults_by_eid.get(eid, [])
        for a in alarms:
            if not any(s <= a <= f for s, f in windows):
                false_alarms += 1
        for s, f in windows:
            inside = [a for a in alarms if s <= a <= f]
            if inside:
                detected += 1
                leads.append((f - min(inside)).total_seconds() / 3600)
    return {
        "faults": len(truth), "detected": detected, "missed": len(truth) - detected,
        "false_alarms": false_alarms,
        "median_lead_time_h": round(float(np.median(leads)), 1) if leads else 0.0,
        "min_lead_time_h": round(float(min(leads)), 1) if leads else 0.0,
    }


def run_all(conn, truth, version):
    alarms = {}
    with conn.cursor() as cur:
        cur.execute("SELECT equipment_id FROM equipment ORDER BY 1")
        eids = [r[0] for r in cur.fetchall()]
    for eid in eids:
        signal, df = load(conn, eid)
        alarms[eid] = detect_v1(signal, df) if version == "v1" else detect_v2(signal, df)
    return alarms, score(alarms, truth)
