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

-- Stage 3-1. Immutable revisions, history, observed anomalies and separate corrections.
CREATE TABLE IF NOT EXISTS points (
    site_id text NOT NULL, point_id text NOT NULL, name text NOT NULL,
    source text NOT NULL, address integer NOT NULL, revision bigint NOT NULL,
    spec jsonb NOT NULL, state text NOT NULL CHECK(state IN
        ('registered','testing','operating','maintenance','disabled')),
    PRIMARY KEY(site_id,point_id), UNIQUE(site_id,name)
);
CREATE UNIQUE INDEX IF NOT EXISTS points_address ON points(site_id,source,address)
    WHERE state!='disabled';
CREATE TABLE IF NOT EXISTS point_configs (
    revision bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, site_id text NOT NULL,
    point_id text NOT NULL, spec jsonb NOT NULL, state text NOT NULL,
    effective_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor text NOT NULL, reason text NOT NULL
);
CREATE INDEX IF NOT EXISTS config_time ON point_configs(site_id,point_id,effective_at DESC);
CREATE TABLE IF NOT EXISTS device_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, site_id text NOT NULL,
    point_id text NOT NULL, kind text NOT NULL, detail jsonb NOT NULL,
    actor text NOT NULL, happened_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS templates (
    site_id text, model text, spec jsonb NOT NULL, actor text NOT NULL,
    PRIMARY KEY(site_id,model)
);
CREATE TABLE IF NOT EXISTS corrections (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, site_id text NOT NULL,
    point_id text NOT NULL, ts timestamptz NOT NULL, value double precision NOT NULL,
    reason text NOT NULL, actor text NOT NULL, created_at timestamptz DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS corrections_lookup ON corrections(site_id,point_id,ts,id DESC);
CREATE OR REPLACE VIEW effective_readings AS
SELECT r.site_id,r.point_id,r.ts,r.value AS raw_value,r.quality AS raw_quality,
       coalesce(c.value,r.value) AS value, CASE WHEN c.id IS NULL THEN r.quality ELSE 'good' END AS quality,
       c.id IS NOT NULL AS corrected, r.received_at
FROM readings r LEFT JOIN (
    SELECT DISTINCT ON (site_id,point_id,ts) site_id,point_id,ts,value,id
    FROM corrections ORDER BY site_id,point_id,ts,id DESC
) c USING(site_id,point_id,ts);
CREATE TABLE IF NOT EXISTS data_issues (
    site_id text NOT NULL, point_id text NOT NULL, kind text NOT NULL,
    start_at timestamptz NOT NULL, end_at timestamptz NOT NULL, detail jsonb NOT NULL,
    PRIMARY KEY(site_id,point_id,kind,start_at)
);
CREATE TABLE IF NOT EXISTS reception_stats (
    site_id text NOT NULL, point_id text NOT NULL, bucket timestamptz NOT NULL,
    expected int NOT NULL, timely int NOT NULL, final_count int NOT NULL, excluded_s double precision NOT NULL,
    PRIMARY KEY(site_id,point_id,bucket)
);
CREATE TABLE IF NOT EXISTS quality_limits (
    site_id text PRIMARY KEY, normal double precision NOT NULL, warning double precision NOT NULL
);
INSERT INTO quality_limits VALUES ('demo',0.99,0.95) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS quality_jobs (
    site_id text, point_id text, bucket timestamptz, PRIMARY KEY(site_id,point_id,bucket)
);
CREATE TABLE IF NOT EXISTS config_feedback (
    request_id text PRIMARY KEY, body jsonb NOT NULL, received_at timestamptz DEFAULT clock_timestamp()
);
ALTER TABLE readings_15m ADD COLUMN IF NOT EXISTS corrected boolean NOT NULL DEFAULT false;
ALTER TABLE readings_1h ADD COLUMN IF NOT EXISTS corrected boolean NOT NULL DEFAULT false;
ALTER TABLE readings_1d ADD COLUMN IF NOT EXISTS corrected boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS data_issues_range ON data_issues(site_id,start_at);
CREATE INDEX IF NOT EXISTS status_time ON gateway_status(site_id,gateway_id,received_at);
CREATE INDEX IF NOT EXISTS reception_time ON reception_stats(site_id,bucket);
CREATE TABLE IF NOT EXISTS quality_checkpoint(site_id text PRIMARY KEY, bucket timestamptz NOT NULL);
