"""Simulate 90 days of minute-level process data for five cement plant machines.

Each machine has planned maintenance, random short stops (power trips, chute
blockages) and a few developing faults: a bearing that wears out (vibration
and bearing temperature climb for 1-4 days, then it fails) or a kiln
refractory hot spot (shell temperature climbs, then the kiln is stopped).
Realistic noise that fools simple alarms is included: vibration surges for
a few minutes after every restart, and occasional one-minute sensor spikes.

The ground truth list of developing faults is written separately and is only
used to score the early-warning detector.
"""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

START = datetime(2026, 8, 1)
DAYS = 90
N = DAYS * 1440

EQUIPMENT = [
    # id, code, name, area, rated_tph, rated_kw, monitored signal, base vibration/temperature
    (1, "RM1", "Raw Mill (vertical roller mill)", "Raw material grinding", 400, 3500, "vibration", 3.0),
    (2, "KL1", "Rotary Kiln", "Pyroprocessing", 250, 800, "temperature", 285.0),
    (3, "CM1", "Coal Mill", "Fuel preparation", 45, 900, "vibration", 2.6),
    (4, "CEM1", "Cement Mill 1 (ball mill)", "Cement grinding", 180, 5500, "vibration", 3.4),
    (5, "CEM2", "Cement Mill 2 (vertical roller mill)", "Cement grinding", 250, 4500, "vibration", 3.1),
]
SHORT_STOP_REASONS = ["Power trip", "Feed chute blockage", "Belt conveyor trip", "Hopper jam", "Process upset"]


def _free(busy, a, b, pad=180):
    return all(b + pad <= s or a >= e + pad for s, e in busy)


def build_timeline(rng, signal, faults_per_unit):
    """Return downtime events and developing faults as minute offsets."""
    busy, downtime, faults = [], [], []
    for _ in range(faults_per_unit):
        for _try in range(200):
            drift = int(rng.uniform(24, 96) * 60)
            fail = int(rng.integers(drift + 3 * 1440, N - 2 * 1440))
            repair = int(rng.uniform(6, 18) * 60)
            if _free(busy, fail - drift, fail + repair, pad=1440):
                busy.append((fail - drift, fail + repair))
                reason = "Bearing failure" if signal == "vibration" else "Refractory hot spot"
                downtime.append((fail, fail + repair, "unplanned", reason))
                faults.append((fail - drift, fail, reason))
                break
    for month in range(3):                      # one planned shutdown per month
        for _try in range(200):
            s = int(rng.integers(month * 30 * 1440, (month + 1) * 30 * 1440 - 1440))
            e = s + int(rng.uniform(8, 16) * 60)
            if _free(busy, s, e):
                busy.append((s, e)); downtime.append((s, e, "planned", "Planned maintenance")); break
    for _ in range(int(rng.integers(7, 12))):   # short unplanned stops with no warning signs
        for _try in range(200):
            s = int(rng.integers(0, N - 300))
            e = s + int(rng.uniform(20, 240))
            if _free(busy, s, e, pad=120):
                busy.append((s, e)); downtime.append((s, e, "unplanned", str(rng.choice(SHORT_STOP_REASONS)))); break
    return sorted(downtime), sorted(faults)


def simulate_unit(rng, eq, faults_per_unit):
    eid, code, _name, _area, rated_tph, rated_kw, signal, base = eq
    downtime, faults = build_timeline(rng, signal, faults_per_unit)
    t = np.arange(N)
    running = np.ones(N, bool)
    for s, e, *_ in downtime:
        running[s:e] = False

    # minutes since the machine last started (large number if it never stopped)
    since_start = np.full(N, 10**6, dtype=np.int64)
    for s, e, *_ in downtime:
        seg = np.arange(e, min(N, e + 240))
        since_start[seg] = np.minimum(since_start[seg], seg - e)

    # production: slowly wandering efficiency, ramp-up after each start
    eff = 0.91 + 0.04 * np.sin(t / (1440 * 3.7) + rng.uniform(0, 6)) + rng.normal(0, 0.015, N)
    ramp = np.clip(0.4 + 0.6 * since_start / 30, 0.4, 1.0)
    tph = np.where(running, rated_tph * np.clip(eff, 0.6, 1.0) * ramp, 0.0)

    degrade = np.zeros(N)              # 0 -> 1 over each developing fault
    for s, f, _ in faults:
        degrade[s:f] = ((t[s:f] - s) / (f - s)) ** 2
    kw = np.where(running, rated_kw * (0.3 + 0.7 * tph / rated_tph) * (1 + 0.06 * degrade) * rng.normal(1, 0.02, N),
                  rated_kw * 0.02)

    if signal == "vibration":
        rise = np.zeros(N)
        for s, f, _ in faults:
            rise[s:f] = degrade[s:f] * rng.uniform(3.5, 6.0)
        vib = base + rng.normal(0, 0.25, N) + rise
        vib += np.where(since_start < 20, 4.2 * np.exp(-since_start / 6.0), 0)     # restart surge
        spikes = rng.random(N) < 0.0002
        vib[spikes] = rng.uniform(7, 11, spikes.sum())                              # sensor glitches
        vib = np.where(running, vib, rng.uniform(0.1, 0.4, N))
        temp = 60 + 3 * np.sin(2 * np.pi * (t % 1440) / 1440) + rng.normal(0, 0.8, N) + 15 * degrade
        temp = np.where(running, temp, 40 + rng.normal(0, 0.5, N))
    else:
        vib = np.where(running, 1.2 + rng.normal(0, 0.1, N), 0.2)
        rise = np.zeros(N)
        for s, f, _ in faults:
            rise[s:f] = degrade[s:f] * rng.uniform(75, 110)
        temp = base + 5 * np.sin(2 * np.pi * (t % 1440) / 1440) + rng.normal(0, 6, N) + rise
        spikes = rng.random(N) < 0.0002
        temp[spikes] = rng.uniform(360, 420, spikes.sum())                          # pyrometer glitches
        temp = np.where(running, temp, np.maximum(80, temp - 150))

    # hourly lab results: more off-spec product just after a start and while a fault develops
    hours = N // 60
    p = np.full(hours, 0.03)
    run_h = running.reshape(hours, 60).mean(1)
    p += 0.12 * (since_start.reshape(hours, 60).min(1) < 60) + 0.10 * degrade.reshape(hours, 60).max(1)
    within = rng.random(hours) >= p
    quality = [(eid, h, bool(within[h])) for h in range(hours) if run_h[h] > 0]

    readings = (eid, running, tph, kw, np.maximum(vib, 0), temp)
    return readings, downtime, faults, quality


def ts(minute: int) -> datetime:
    return START + timedelta(minutes=int(minute))


def generate(conn, seed: int = 1, faults_per_unit: int = 3, schema_sql: Path | None = None) -> dict:
    rng = np.random.default_rng(seed)
    cur = conn.cursor()
    if schema_sql:
        cur.execute(Path(schema_sql).read_text())
    cur.executemany("INSERT INTO equipment VALUES (%s,%s,%s,%s,%s,%s,%s)", [e[:7] for e in EQUIPMENT])
    stamps = np.array([START + timedelta(minutes=i) for i in range(N)], dtype="datetime64[s]").astype(str)
    stamps = np.char.replace(stamps, "T", " ")
    truth, n_rows, n_down = [], 0, 0
    for eq in EQUIPMENT:
        (eid, running, tph, kw, vib, temp), downtime, faults, quality = simulate_unit(rng, eq, faults_per_unit)
        buf = io.StringIO()
        cols = np.column_stack([np.full(N, eid).astype(str), stamps, np.where(running, "t", "f"),
                                np.char.mod("%.2f", tph), np.char.mod("%.1f", kw),
                                np.char.mod("%.2f", vib), np.char.mod("%.1f", temp)])
        buf.write("\n".join(",".join(r) for r in cols)); buf.seek(0)
        cur.copy_expert("COPY reading FROM STDIN WITH (FORMAT csv)", buf)
        cur.executemany("INSERT INTO downtime (equipment_id,start_ts,end_ts,category,reason) VALUES (%s,%s,%s,%s,%s)",
                        [(eid, ts(s), ts(e), c, r) for s, e, c, r in downtime])
        cur.executemany("INSERT INTO quality_test VALUES (%s,%s,%s)",
                        [(e_, START + timedelta(hours=h), ok) for e_, h, ok in quality])
        for s, f, reason in faults:
            truth.append({"equipment_id": eid, "code": eq[1], "fault": reason,
                          "drift_start": ts(s).isoformat(), "failure": ts(f).isoformat()})
        n_rows += N; n_down += len(downtime)
    conn.commit()
    return {"readings": n_rows, "downtime_events": n_down, "developing_faults": len(truth), "truth": truth}


if __name__ == "__main__":
    import psycopg2
    root = Path(__file__).resolve().parents[1]
    c = psycopg2.connect(host="/tmp", port=5433, user="postgres", dbname="plantpulse")
    info = generate(c, schema_sql=root / "sql/001_schema.sql")
    (root / "results").mkdir(exist_ok=True)
    (root / "results/faults_truth.json").write_text(json.dumps(info.pop("truth"), indent=2))
    print(info)
