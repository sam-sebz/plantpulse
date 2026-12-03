-- Performance tuning, applied after measuring the baseline.
-- 1. Composite key: every dashboard query filters by equipment and time range.
ALTER TABLE reading ADD PRIMARY KEY (equipment_id, ts);
CREATE INDEX IF NOT EXISTS downtime_eq_time ON downtime (equipment_id, start_ts);

-- 2. Hourly rollup: reports read 60x fewer rows than the raw minute data.
DROP MATERIALIZED VIEW IF EXISTS reading_hourly CASCADE;
CREATE MATERIALIZED VIEW reading_hourly AS
SELECT equipment_id,
       date_trunc('hour', ts)                       AS hour_ts,
       count(*) FILTER (WHERE running)              AS run_min,
       sum(tph) / 60.0                              AS tonnes,
       sum(kw) / 60.0                               AS kwh,
       avg(vibration_mm_s) FILTER (WHERE running)   AS avg_vibration,
       max(temperature_c)                           AS max_temperature
FROM reading
GROUP BY equipment_id, date_trunc('hour', ts);
CREATE UNIQUE INDEX reading_hourly_pk ON reading_hourly (equipment_id, hour_ts);
ANALYZE;
