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

-- Stage 3. Use short-lived jobs in the same transaction as the raw batch.
CREATE TABLE IF NOT EXISTS rollup_jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id text NOT NULL, bucket timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS readings_15m (
    site_id text NOT NULL, point_id text NOT NULL, bucket timestamptz NOT NULL,
    n bigint NOT NULL, slots bigint NOT NULL, total double precision,
    minimum double precision, maximum double precision,
    usage_sum numeric, valid_deltas bigint NOT NULL,
    PRIMARY KEY(site_id,point_id,bucket)
);
CREATE TABLE IF NOT EXISTS readings_1h (LIKE readings_15m INCLUDING ALL);
CREATE TABLE IF NOT EXISTS readings_1d (LIKE readings_15m INCLUDING ALL);
CREATE TABLE IF NOT EXISTS meter_events (
    site_id text NOT NULL, point_id text NOT NULL, ts timestamptz NOT NULL,
    previous double precision, current_value double precision, reason text NOT NULL,
    PRIMARY KEY(site_id,point_id,ts)
);
CREATE TABLE IF NOT EXISTS meter_replacements (
    site_id text NOT NULL, point_id text NOT NULL, replaced_at timestamptz NOT NULL,
    old_serial text NOT NULL, new_serial text NOT NULL,
    last_value numeric NOT NULL, first_value numeric NOT NULL,
    PRIMARY KEY(site_id,point_id,replaced_at)
);
CREATE TABLE IF NOT EXISTS maintenance_state (
    site_id text PRIMARY KEY, last_cleanup date
);
DO $$
BEGIN
  INSERT INTO maintenance_state(site_id) VALUES ('demo') ON CONFLICT DO NOTHING;
  IF FOUND THEN
    INSERT INTO rollup_jobs(site_id,bucket)
      SELECT DISTINCT site_id,date_bin('15 minutes',ts,timestamptz '2000-01-01 00:00:00+09')
      FROM readings WHERE site_id='demo';
  END IF;
END $$;

-- Upgrade the 2-stage check on the parent hypertable and existing chunks only once.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='readings'::regclass
                   AND conname='readings_quality_value') THEN
        ALTER TABLE readings DROP CONSTRAINT IF EXISTS readings_check;
        ALTER TABLE readings ADD CONSTRAINT readings_quality_value CHECK (
            (quality='comm_error' AND value IS NULL) OR
            (quality IN ('good','stale','out_of_range') AND value IS NOT NULL)
        );
    END IF;
END $$;
