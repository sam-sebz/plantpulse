# PlantPulse: Production and Equipment Health Analytics for a Cement Plant

A PostgreSQL and Python system for a cement plant's process data. It stores minute-level readings from five
machines (raw mill, kiln, coal mill, two cement mills) and produces the KPIs a plant runs on:
**OEE, specific power consumption (kWh/t), downtime Pareto, MTBF and MTTR**. It also gives an **early warning of
bearing failures and kiln hot spots** before the machine breaks down, and exports a monthly Excel report.

## Data model (`sql/001_schema.sql`)
`equipment` · `reading` (one row per machine per minute: running, t/h, kW, vibration, temperature) ·
`downtime` (planned / unplanned, reason) · `quality_test` (hourly lab result).
CHECK constraints reject impossible data, e.g. a stopped machine reporting production.

90 simulated days = **648,000 readings**, 78 stoppages and 15 developing faults. The faults are bearings
that wear out over 1–4 days, or kiln refractory hot spots. The data also includes vibration surges after
every restart and one-minute sensor glitches, which trip simple alarms.

## Early warning (`plantpulse/early_warning.py`)
- **v1, fixed alarm limit**: alarm when any minute reading is over 7.0 mm/s, or over 350 °C kiln shell temperature.
- **v2, condition-based**: skips the first 30 minutes after a start and uses hourly medians of running data,
  which removes spikes. It compares each hour with the machine's own 7-day baseline (a robust z-score using
  median and MAD), and alarms after 3 abnormal hours in a row.

| Measure | v1 fixed limit | v2 condition-based |
|---|---|---|
| Developing faults caught (15) | 15 | **15** |
| False alarms in 90 days | 130 | **0** |
| Median warning before breakdown | 20.7 h | **45.4 h** |
| Shortest warning | 5.0 h | **16.3 h** |
| Held-out test, 3 unseen datasets (45 faults) | 45 caught, 387 false alarms, 13.2 h warning | **44 caught, 0 false alarms, 38.2 h warning** |

v2 was tuned on dataset 1 only, and the held-out rows are datasets it never saw.

## Query performance (`sql/002_performance.sql`)
A composite primary key on `(equipment_id, ts)` plus an hourly materialized view (648,000 rows down to 10,800).
Times are medians of 7 runs:

| Query | Before | After |
|---|---|---|
| Monthly OEE report, all machines | 62 ms | **7 ms** (~8x) |
| 24-hour trend for one machine | 25 ms | **2 ms** (~11x) |

A test checks that the fast report gives exactly the same numbers as the slow one.

## Bug found and fixed
The first OEE query reported blank availability for most days. Cause: PostgreSQL's `LEAST`/`GREATEST` ignore
NULLs, so on a day with no planned shutdown the LEFT JOIN made the planned downtime 1,440 minutes (the whole
day). Fixed with `FILTER (WHERE downtime_id IS NOT NULL)`, with a regression test.

## Usage
```bash
# needs PostgreSQL 14+; default connection: host=/tmp port=5433 db=plantpulse (set PG_DSN to change)
pip install -r requirements.txt
python scripts/measure.py      # generates data, runs everything, writes results/ and the Excel report
python -m pytest -q            # 6 tests (creates and drops a plantpulse_test database)
```
Outputs: `results/metrics.json`, `results/plant_report_oct_2026.xlsx` (OEE summary, daily OEE, downtime Pareto,
MTBF/MTTR), and `results/alarms_v1.json` / `alarms_v2.json`.
All data is simulated, and the kiln kW figure is the main drive only.
