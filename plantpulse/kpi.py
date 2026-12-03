"""Plant KPIs: OEE, specific power consumption, downtime Pareto, MTBF and MTTR.

OEE = Availability x Performance x Quality, per machine per day:
  Availability = running minutes / (1440 - planned downtime minutes)
  Performance  = tonnes produced / (rated t/h x running hours)
  Quality      = tonnes from hours whose lab sample was within spec / tonnes produced
Specific power = kWh / tonne.
"""
from __future__ import annotations

import pandas as pd

HOURLY_FROM_RAW = """
    SELECT equipment_id, date_trunc('hour', ts) AS hour_ts,
           count(*) FILTER (WHERE running) AS run_min, sum(tph) / 60.0 AS tonnes, sum(kw) / 60.0 AS kwh
    FROM reading WHERE ts >= %(start)s AND ts < %(end)s
    GROUP BY 1, 2"""
HOURLY_FROM_ROLLUP = """
    SELECT equipment_id, hour_ts, run_min, tonnes, kwh
    FROM reading_hourly WHERE hour_ts >= %(start)s AND hour_ts < %(end)s"""

DAILY_OEE = """
WITH hourly AS ({hourly}),
days AS (SELECT generate_series(%(start)s::date, %(end)s::date - 1, interval '1 day')::date AS day),
planned AS (
    SELECT e.equipment_id, d.day,
           -- FILTER is required: LEAST/GREATEST ignore NULLs, so a day with no shutdown
           -- would otherwise count as 1440 planned minutes.
           coalesce(sum(extract(epoch FROM least(dt.end_ts, d.day + 1) - greatest(dt.start_ts, d.day::timestamp)) / 60)
                    FILTER (WHERE dt.downtime_id IS NOT NULL), 0) AS planned_min
    FROM equipment e CROSS JOIN days d
    LEFT JOIN downtime dt ON dt.equipment_id = e.equipment_id AND dt.category = 'planned'
         AND dt.start_ts < d.day + 1 AND dt.end_ts > d.day
    GROUP BY 1, 2),
daily AS (
    SELECT h.equipment_id, h.hour_ts::date AS day, sum(h.run_min) AS run_min, sum(h.tonnes) AS tonnes,
           sum(h.kwh) AS kwh, sum(h.tonnes) FILTER (WHERE coalesce(q.within_spec, true)) AS good_tonnes
    FROM hourly h LEFT JOIN quality_test q ON q.equipment_id = h.equipment_id AND q.hour_ts = h.hour_ts
    GROUP BY 1, 2)
SELECT e.code, d.day, d.run_min, round(d.tonnes::numeric, 1) AS tonnes,
       round((d.run_min / nullif(1440 - p.planned_min, 0))::numeric, 4) AS availability,
       round((d.tonnes / nullif(e.rated_tph * d.run_min / 60.0, 0))::numeric, 4) AS performance,
       round((d.good_tonnes / nullif(d.tonnes, 0))::numeric, 4) AS quality,
       round((d.kwh / nullif(d.tonnes, 0))::numeric, 2) AS kwh_per_t
FROM daily d JOIN equipment e USING (equipment_id) JOIN planned p USING (equipment_id, day)
ORDER BY e.code, d.day"""

TREND_24H = """
SELECT ts, vibration_mm_s, temperature_c, tph FROM reading
WHERE equipment_id = %(eid)s AND ts >= %(end)s::timestamp - interval '24 hours' AND ts < %(end)s
ORDER BY ts"""

DOWNTIME_PARETO = """
SELECT reason, category, count(*) AS stops,
       round(sum(extract(epoch FROM end_ts - start_ts)) / 3600.0, 1) AS hours
FROM downtime WHERE start_ts >= %(start)s AND start_ts < %(end)s
GROUP BY 1, 2 ORDER BY hours DESC"""

RELIABILITY = """
SELECT e.code,
       count(*) FILTER (WHERE dt.category = 'unplanned') AS unplanned_stops,
       round((sum(extract(epoch FROM dt.end_ts - dt.start_ts)) FILTER (WHERE dt.category = 'unplanned') / 3600.0
              / nullif(count(*) FILTER (WHERE dt.category = 'unplanned'), 0))::numeric, 2) AS mttr_h,
       round(((extract(epoch FROM %(end)s::timestamp - %(start)s::timestamp) / 3600.0
              - coalesce(sum(extract(epoch FROM dt.end_ts - dt.start_ts)) / 3600.0, 0))
              / nullif(count(*) FILTER (WHERE dt.category = 'unplanned'), 0))::numeric, 1) AS mtbf_h
FROM equipment e LEFT JOIN downtime dt ON dt.equipment_id = e.equipment_id
     AND dt.start_ts >= %(start)s AND dt.start_ts < %(end)s
GROUP BY e.code ORDER BY e.code"""


def daily_oee(conn, start, end, use_rollup=True) -> pd.DataFrame:
    sql = DAILY_OEE.format(hourly=HOURLY_FROM_ROLLUP if use_rollup else HOURLY_FROM_RAW)
    df = _q(conn, sql, {"start": start, "end": end})
    for c in ("availability", "performance", "quality", "tonnes", "kwh_per_t"):
        df[c] = df[c].astype(float)
    df["oee"] = (df.availability * df.performance * df.quality).round(4)
    return df


def _q(conn, sql, params) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def downtime_pareto(conn, start, end):
    return _q(conn, DOWNTIME_PARETO, {"start": start, "end": end})


def reliability(conn, start, end):
    return _q(conn, RELIABILITY, {"start": start, "end": end})


def trend_24h(conn, eid, end):
    return _q(conn, TREND_24H, {"eid": eid, "end": end})
