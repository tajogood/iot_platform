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
CREATE TABLE IF NOT EXISTS ingest_messages (
    site_id text NOT NULL, gateway_id text NOT NULL, message_id uuid NOT NULL,
    digest bytea NOT NULL, received_at timestamptz DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,gateway_id,message_id)
);
CREATE TABLE IF NOT EXISTS gateway_status (
    site_id text NOT NULL, gateway_id text NOT NULL, body jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
