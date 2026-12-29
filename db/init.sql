CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE TABLE IF NOT EXISTS readings (
    site_id text NOT NULL, point_id text NOT NULL, ts timestamptz NOT NULL,
    message_id uuid NOT NULL, value double precision, quality text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (site_id,point_id,ts),
    CHECK ((quality='comm_error' AND value IS NULL) OR
           (quality='good' AND value IS NOT NULL))
);
SELECT create_hypertable('readings', by_range('ts'), if_not_exists => TRUE);
