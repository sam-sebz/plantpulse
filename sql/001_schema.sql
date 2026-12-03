-- PlantPulse schema: one cement plant, minute-level process data.
DROP TABLE IF EXISTS quality_test, downtime, reading, equipment CASCADE;

CREATE TABLE equipment (
    equipment_id   smallint PRIMARY KEY,
    code           text UNIQUE NOT NULL,
    name           text NOT NULL,
    area           text NOT NULL,
    rated_tph      real NOT NULL CHECK (rated_tph > 0),   -- design output, tonnes per hour
    rated_kw       real NOT NULL CHECK (rated_kw > 0),
    monitored_signal text NOT NULL CHECK (monitored_signal IN ('vibration', 'temperature'))
);

-- One row per equipment per minute (no performance indexes yet: see 002_performance.sql)
CREATE TABLE reading (
    equipment_id   smallint NOT NULL REFERENCES equipment,
    ts             timestamp NOT NULL,
    running        boolean NOT NULL,
    tph            real NOT NULL CHECK (tph >= 0),
    kw             real NOT NULL CHECK (kw >= 0),
    vibration_mm_s real NOT NULL CHECK (vibration_mm_s >= 0),
    temperature_c  real NOT NULL,
    CHECK (running OR tph = 0)          -- a stopped machine cannot produce
);

CREATE TABLE downtime (
    downtime_id    serial PRIMARY KEY,
    equipment_id   smallint NOT NULL REFERENCES equipment,
    start_ts       timestamp NOT NULL,
    end_ts         timestamp NOT NULL,
    category       text NOT NULL CHECK (category IN ('planned', 'unplanned')),
    reason         text NOT NULL,
    CHECK (end_ts > start_ts)
);

-- Hourly lab sample: did the product meet specification?
CREATE TABLE quality_test (
    equipment_id   smallint NOT NULL REFERENCES equipment,
    hour_ts        timestamp NOT NULL,
    within_spec    boolean NOT NULL,
    PRIMARY KEY (equipment_id, hour_ts)
);
