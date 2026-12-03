"""Reproduce every number in the README: python scripts/measure.py
Needs a PostgreSQL database (default: host=/tmp port=5433 db=plantpulse, override with PG_DSN)."""
import json
import os
import statistics
import sys
import time
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plantpulse.early_warning import run_all
from plantpulse.generate import generate
from plantpulse.kpi import daily_oee, downtime_pareto, reliability, trend_24h

DSN = os.environ.get("PG_DSN", "host=/tmp port=5433 user=postgres dbname=plantpulse")
RES = ROOT / "results"; RES.mkdir(exist_ok=True)
conn = psycopg2.connect(DSN)
out = {}


def fresh(seed):
    info = generate(conn, seed=seed, schema_sql=ROOT / "sql/001_schema.sql")
    with conn.cursor() as c:
        c.execute("ANALYZE")
    conn.commit()
    return info


def timed(fn, runs=7):
    fn()                                  # warm the cache
    ts = []
    for _ in range(runs):
        t0 = time.perf_counter(); fn(); ts.append((time.perf_counter() - t0) * 1000)
    return round(statistics.median(ts), 1)


# 1. held-out datasets (detector was tuned on seed 1 only)
held = {"v1": {"faults": 0, "detected": 0, "false_alarms": 0, "leads": []},
        "v2": {"faults": 0, "detected": 0, "false_alarms": 0, "leads": []}}
for seed in (2, 3, 4):
    info = fresh(seed)
    for v in ("v1", "v2"):
        _, s = run_all(conn, info["truth"], v)
        h = held[v]
        h["faults"] += s["faults"]; h["detected"] += s["detected"]; h["false_alarms"] += s["false_alarms"]
        h["leads"].append(s["median_lead_time_h"])
for h in held.values():
    h["median_lead_time_h"] = round(statistics.median(h.pop("leads")), 1)
out["held_out_seeds_2_3_4"] = held

# 2. main dataset (seed 1)
info = fresh(1)
truth = info.pop("truth")
(RES / "faults_truth.json").write_text(json.dumps(truth, indent=2))
out["dataset"] = {**info, "machines": 5, "days": 90}
for v in ("v1", "v2"):
    alarms, s = run_all(conn, truth, v)
    out[f"early_warning_{v}"] = s
    (RES / f"alarms_{v}.json").write_text(json.dumps({k: [a.isoformat() for a in x] for k, x in alarms.items()}, indent=2))

# 3. query performance: before tuning (raw minute data, no index) vs after (index + hourly rollup)
P = {"start": "2026-10-01", "end": "2026-10-30"}
before = {
    "monthly_oee_report_ms": timed(lambda: daily_oee(conn, P["start"], P["end"], use_rollup=False)),
    "trend_24h_one_machine_ms": timed(lambda: trend_24h(conn, 4, "2026-10-15 12:00")),
}
raw_oee = daily_oee(conn, P["start"], P["end"], use_rollup=False)
with conn.cursor() as c:
    t0 = time.perf_counter(); c.execute((ROOT / "sql/002_performance.sql").read_text()); conn.commit()
    build_s = round(time.perf_counter() - t0, 2)
after = {
    "monthly_oee_report_ms": timed(lambda: daily_oee(conn, P["start"], P["end"], use_rollup=True)),
    "trend_24h_one_machine_ms": timed(lambda: trend_24h(conn, 4, "2026-10-15 12:00")),
}
fast_oee = daily_oee(conn, P["start"], P["end"], use_rollup=True)
cols = ["availability", "performance", "quality", "kwh_per_t", "oee"]
same = bool(raw_oee[cols].round(3).equals(fast_oee[cols].round(3)))  # equals() treats NaN == NaN
out["query_performance"] = {
    "before": before, "after": after,
    "speedup": {k: round(before[k] / after[k], 1) for k in before},
    "rollup_and_index_build_s": build_s, "rollup_results_identical_to_raw": same,
    "rows_scanned_raw_vs_rollup": "648,000 minute rows -> 10,800 hourly rows",
}

# 4. October KPI report
oee = fast_oee
summary = oee.groupby("code").agg(tonnes=("tonnes", "sum"), availability=("availability", "mean"),
                                  performance=("performance", "mean"), quality=("quality", "mean"),
                                  oee=("oee", "mean"), kwh_per_t=("kwh_per_t", "mean")).round(3)
pareto = downtime_pareto(conn, P["start"], P["end"])
rel = reliability(conn, P["start"], P["end"])
with __import__("pandas").ExcelWriter(RES / "plant_report_oct_2026.xlsx") as xw:
    summary.to_excel(xw, sheet_name="OEE summary")
    oee.to_excel(xw, sheet_name="Daily OEE", index=False)
    pareto.to_excel(xw, sheet_name="Downtime Pareto", index=False)
    rel.to_excel(xw, sheet_name="MTBF MTTR", index=False)
out["october_kpis"] = {"oee_by_machine": summary["oee"].to_dict(), "kwh_per_t": summary["kwh_per_t"].to_dict()}
(RES / "metrics.json").write_text(json.dumps(out, indent=2, default=str))
print(json.dumps(out, indent=2, default=str))
