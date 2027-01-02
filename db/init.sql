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
CREATE UNIQUE INDEX IF NOT EXISTS polling_address ON points(site_id,source,address)
    WHERE state!='disabled' AND source!='push';
DROP INDEX IF EXISTS points_address;
CREATE TABLE IF NOT EXISTS push_gateways(
    site_id text NOT NULL, gateway_id text NOT NULL, name text NOT NULL, location text NOT NULL,
    token_digest text NOT NULL, enabled boolean NOT NULL DEFAULT true,
    last_seen timestamptz, timeout_s integer NOT NULL, revision bigint NOT NULL DEFAULT 1,
    PRIMARY KEY(site_id,gateway_id), UNIQUE(site_id,name)
);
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

-- Stage 4. Only committed samples enter the evaluator. The inbox survives restarts.
CREATE TABLE IF NOT EXISTS rule_inbox (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, site_id text NOT NULL,
    point_id text NOT NULL, ts timestamptz NOT NULL, value float8, quality text NOT NULL
);
CREATE TABLE IF NOT EXISTS rules (
    site_id text, code text, trip float8 NOT NULL, release float8 NOT NULL,
    hold_s integer NOT NULL CHECK(hold_s>=0), PRIMARY KEY(site_id,code)
);
INSERT INTO rules VALUES
 ('demo','hvac',0.5,0.3,1800),('demo','power',1.30,1.15,0),
 ('demo','co2',1000,900,600),('demo','heat',30,28,300),
 ('demo','exhibit',0.10,0.15,180),('demo','leak',1,0,0),
 ('demo','fire',1,0,0),('demo','fire_fault',1,0,0),
 ('demo','silent',3,1,0),('demo','gateway',125,65,0)
ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS calendars (
    site_id text, day date, kind text NOT NULL, opens time NOT NULL,
    closes time NOT NULL, note text NOT NULL, PRIMARY KEY(site_id,day)
);
CREATE TABLE IF NOT EXISTS rule_progress (
    site_id text, code text, target text, last_ts timestamptz NOT NULL,
    since_ts timestamptz, collecting boolean NOT NULL,
    PRIMARY KEY(site_id,code,target)
);
CREATE TABLE IF NOT EXISTS alerts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,site_id text NOT NULL,
    code text NOT NULL,target text NOT NULL,title text NOT NULL,
    opened_at timestamptz NOT NULL,recovered_at timestamptz,closed_at timestamptz,
    stage text NOT NULL DEFAULT 'open' CHECK(stage IN ('open','acknowledged','acted','closed')),
    detail jsonb NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS alert_active ON alerts(site_id,code,target)
    WHERE recovered_at IS NULL;
CREATE INDEX IF NOT EXISTS alert_time ON alerts(site_id,opened_at DESC);
CREATE TABLE IF NOT EXISTS alert_actions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id bigint REFERENCES alerts NOT NULL, actor text NOT NULL,
    action text NOT NULL, note text NOT NULL, at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS notification_jobs (
    alert_id bigint REFERENCES alerts, tier integer, due timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0, status text NOT NULL DEFAULT 'pending',
    last_error text, sent_at timestamptz, PRIMARY KEY(alert_id,tier)
);
CREATE INDEX IF NOT EXISTS notification_due ON notification_jobs(due) WHERE status='pending';

ALTER TABLE point_configs ADD COLUMN IF NOT EXISTS maintenance_until timestamptz;
CREATE TABLE IF NOT EXISTS console_users (
    site_id text, actor text, role text NOT NULL CHECK(role IN ('viewer','operator','admin')),
    digest text NOT NULL, PRIMARY KEY(site_id,actor)
);

CREATE TABLE IF NOT EXISTS advices (
    site_id text, day date, version text, evidence jsonb NOT NULL,
    sentence text, decision text, actor text, note text, reviewed_at timestamptz,
    PRIMARY KEY(site_id,day,version)
);
CREATE TABLE IF NOT EXISTS advice_budget (
    site_id text, month date, reserved_won bigint NOT NULL CHECK(reserved_won>=0),
    PRIMARY KEY(site_id,month)
);

CREATE TABLE IF NOT EXISTS platform_probe (
    site_id text PRIMARY KEY, checked_at timestamptz NOT NULL
);

-- Per-sensor keys are independent of the gateway credential and version history.
CREATE TABLE IF NOT EXISTS sensor_push_keys (
    site_id text NOT NULL, point_id text NOT NULL, digest text NOT NULL,
    PRIMARY KEY(site_id,point_id),
    FOREIGN KEY(site_id,point_id) REFERENCES points(site_id,point_id) ON DELETE CASCADE
);

-- One bounded counter per registered sender, endpoint and rejection code.
CREATE TABLE IF NOT EXISTS push_rejections (
    site_id text NOT NULL, sender text NOT NULL, channel text NOT NULL,
    code integer NOT NULL, attempts bigint NOT NULL DEFAULT 1,
    last_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,sender,channel,code)
);

CREATE TABLE IF NOT EXISTS sensor_thresholds (
    site_id text NOT NULL, point_id text NOT NULL,
    revision bigint NOT NULL, config jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,point_id),
    FOREIGN KEY(site_id,point_id) REFERENCES points(site_id,point_id)
);

-- Operator inventory hierarchy. Does not replace the ingestion site identifier.
CREATE TABLE IF NOT EXISTS inventory_nodes (
    site_id text NOT NULL,
    id bigint GENERATED ALWAYS AS IDENTITY,
    parent_id bigint,
    depth smallint NOT NULL CHECK(depth BETWEEN 1 AND 3),
    name text NOT NULL CHECK(length(name) BETWEEN 1 AND 80),
    revision bigint NOT NULL DEFAULT 1,
    PRIMARY KEY(site_id,id),
    FOREIGN KEY(site_id,parent_id) REFERENCES inventory_nodes(site_id,id),
    CHECK((depth=1)=(parent_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS inventory_siblings
    ON inventory_nodes(site_id,coalesce(parent_id,0),lower(name));
CREATE TABLE IF NOT EXISTS inventory_assignments (
    site_id text NOT NULL, asset text NOT NULL,
    zone_id bigint, revision bigint NOT NULL DEFAULT 1,
    PRIMARY KEY(site_id,asset),
    FOREIGN KEY(site_id,zone_id) REFERENCES inventory_nodes(site_id,id)
);

-- Historical readings before assignment are private to the operator.
ALTER TABLE inventory_assignments ADD COLUMN IF NOT EXISTS visible_from timestamptz;
UPDATE inventory_assignments SET visible_from=statement_timestamp() WHERE visible_from IS NULL;
ALTER TABLE inventory_assignments ALTER COLUMN visible_from SET DEFAULT clock_timestamp();
ALTER TABLE inventory_assignments ALTER COLUMN visible_from SET NOT NULL;

CREATE TABLE IF NOT EXISTS customer_readers (
    site_id text NOT NULL, username text NOT NULL, customer_id bigint NOT NULL,
    digest text, revision bigint NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,username),
    FOREIGN KEY(site_id,customer_id) REFERENCES inventory_nodes(site_id,id)
);

ALTER TABLE customer_readers ADD COLUMN IF NOT EXISTS dashboard jsonb NOT NULL DEFAULT '{}';
ALTER TABLE customer_readers ADD COLUMN IF NOT EXISTS dashboard_revision bigint NOT NULL DEFAULT 0;

ALTER TABLE push_gateways ADD COLUMN IF NOT EXISTS control_seen timestamptz;
ALTER TABLE push_gateways ADD COLUMN IF NOT EXISTS outputs jsonb NOT NULL DEFAULT '[]';

CREATE TABLE IF NOT EXISTS control_commands (
    site_id text NOT NULL, gateway_id text NOT NULL, command_id uuid PRIMARY KEY,
    channel text NOT NULL, label text NOT NULL, kind text NOT NULL, desired boolean NOT NULL,
    actor text NOT NULL, reason text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '30 seconds',
    claimed_at timestamptz, finished_at timestamptz, actual boolean, note text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sent','success','failed','cancelled')),
    FOREIGN KEY(site_id,gateway_id) REFERENCES push_gateways(site_id,gateway_id)
);
CREATE INDEX IF NOT EXISTS control_recent ON control_commands(site_id,gateway_id,created_at DESC);
CREATE INDEX IF NOT EXISTS control_active ON control_commands(site_id,gateway_id,expires_at)
    WHERE status IN ('queued','sent');

CREATE TABLE IF NOT EXISTS output_rules (
    site_id text NOT NULL, gateway_id text NOT NULL, channel text NOT NULL,
    version uuid NOT NULL, config jsonb NOT NULL, enabled boolean NOT NULL DEFAULT false,
    actor text NOT NULL, message text NOT NULL DEFAULT '활성화 대기',
    activated_at timestamptz, last_command uuid REFERENCES control_commands(command_id),
    PRIMARY KEY(site_id,gateway_id,channel),
    FOREIGN KEY(site_id,gateway_id) REFERENCES push_gateways(site_id,gateway_id)
);

ALTER TABLE output_rules ADD COLUMN IF NOT EXISTS additional_commands uuid[] NOT NULL DEFAULT '{}';
ALTER TABLE output_rules ADD COLUMN IF NOT EXISTS pending_target boolean;
ALTER TABLE output_rules ADD COLUMN IF NOT EXISTS pending_since timestamptz;
ALTER TABLE output_rules ADD COLUMN IF NOT EXISTS evaluated_at timestamptz;

CREATE TABLE IF NOT EXISTS facility_boards (
    site_id text NOT NULL, facility_id bigint NOT NULL, revision bigint NOT NULL,
    widgets jsonb NOT NULL, actor text NOT NULL, updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,facility_id),
    FOREIGN KEY(site_id,facility_id) REFERENCES inventory_nodes(site_id,id)
);
CREATE INDEX IF NOT EXISTS commands_by_output ON control_commands(site_id,gateway_id,channel,created_at DESC);

CREATE TABLE IF NOT EXISTS device_profiles (
    site_id text NOT NULL, id bigint GENERATED ALWAYS AS IDENTITY, manufacturer text NOT NULL,
    model text NOT NULL, revision bigint NOT NULL DEFAULT 1, config jsonb NOT NULL,
    PRIMARY KEY(site_id,id), UNIQUE(site_id,manufacturer,model)
);
CREATE TABLE IF NOT EXISTS profile_devices (
    site_id text NOT NULL, prefix text NOT NULL, name text NOT NULL, profile_id bigint NOT NULL,
    revision bigint NOT NULL, config jsonb NOT NULL, digest text, created_at timestamptz DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,prefix), FOREIGN KEY(site_id,profile_id) REFERENCES device_profiles(site_id,id)
);

CREATE TABLE IF NOT EXISTS alarm_policies (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id text NOT NULL, name text NOT NULL, config jsonb NOT NULL,
    since_ts timestamptz, UNIQUE(site_id,name)
);

CREATE TABLE IF NOT EXISTS live_quality_limits (
    site_id text NOT NULL, point_id text NOT NULL, revision bigint NOT NULL,
    config jsonb NOT NULL, version bigint NOT NULL DEFAULT 1,
    PRIMARY KEY(site_id,point_id),
    FOREIGN KEY(site_id,point_id) REFERENCES points ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS push_queue_status (
    site_id text NOT NULL, gateway_id text NOT NULL, body jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(site_id,gateway_id),
    FOREIGN KEY(site_id,gateway_id) REFERENCES push_gateways ON DELETE CASCADE
);

-- NULL preserves the existing site-wide account contract. An empty list grants no facilities.
ALTER TABLE console_users ADD COLUMN IF NOT EXISTS facilities bigint[];
ALTER TABLE console_users ADD COLUMN IF NOT EXISTS can_control boolean NOT NULL DEFAULT false;
ALTER TABLE console_users ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT true;
ALTER TABLE console_users ADD COLUMN IF NOT EXISTS access_version uuid NOT NULL DEFAULT gen_random_uuid();

CREATE TABLE IF NOT EXISTS tenant_policy (
    site_id text NOT NULL, customer_id bigint NOT NULL, enabled boolean NOT NULL,
    sensor_limit integer NOT NULL, history_days integer NOT NULL,
    version uuid NOT NULL DEFAULT gen_random_uuid(),
    PRIMARY KEY(site_id,customer_id),
    FOREIGN KEY(site_id,customer_id) REFERENCES inventory_nodes(site_id,id)
);
ALTER TABLE console_users ADD COLUMN IF NOT EXISTS tenant_id bigint;
ALTER TABLE console_users ADD COLUMN IF NOT EXISTS tenant_manager boolean NOT NULL DEFAULT false;

CREATE OR REPLACE VIEW tenant_points AS
SELECT p.site_id,p.point_id,f.parent_id AS customer_id FROM points p
JOIN inventory_assignments a ON a.site_id=p.site_id AND a.asset=CASE
    WHEN p.spec->>'gateway_id' IN ('_mqtt','_direct') THEN 'sensor:'||p.point_id
    ELSE 'gateway:'||coalesce(p.spec->>'gateway_id','gw-01') END
JOIN inventory_nodes z ON z.site_id=a.site_id AND z.id=a.zone_id AND z.depth=3
JOIN inventory_nodes f ON f.site_id=z.site_id AND f.id=z.parent_id AND f.depth=2;

CREATE TABLE IF NOT EXISTS agent_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), site_id text NOT NULL, gateway_id text NOT NULL,
    action text NOT NULL, period int NOT NULL, previous int NOT NULL, boot uuid NOT NULL,
    actor text NOT NULL, reason text NOT NULL, created timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires timestamptz NOT NULL DEFAULT clock_timestamp()+interval '150 seconds',
    status text NOT NULL DEFAULT 'pending', finished timestamptz
);
ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS target text;
ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS diagnostic jsonb;
CREATE INDEX IF NOT EXISTS agent_history ON agent_jobs(site_id,gateway_id,created DESC);

CREATE TABLE IF NOT EXISTS fleet_groups (
    site_id text NOT NULL, name text NOT NULL, members text[] NOT NULL,
    revision integer NOT NULL DEFAULT 1, PRIMARY KEY(site_id,name)
);
CREATE TABLE IF NOT EXISTS fleet_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), site_id text NOT NULL,
    name text NOT NULL, actor text NOT NULL, reason text NOT NULL,
    action text NOT NULL, target text NOT NULL, items jsonb NOT NULL,
    state text NOT NULL DEFAULT 'running', created timestamptz NOT NULL DEFAULT clock_timestamp(),
    parent uuid
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_fleet ON fleet_runs(site_id)
    WHERE state IN ('running','paused','stopping');

CREATE TABLE IF NOT EXISTS gateway_pairs (
    site_id text NOT NULL, main_id text NOT NULL, spare_id text NOT NULL,
    holder text NOT NULL, holder_boot uuid, generation uuid NOT NULL DEFAULT gen_random_uuid(),
    expires timestamptz NOT NULL DEFAULT clock_timestamp()+interval '40 seconds',
    desired text, switched timestamptz, switches int NOT NULL DEFAULT 0, confirmed boolean NOT NULL DEFAULT false,
    PRIMARY KEY(site_id,main_id), UNIQUE(site_id,spare_id),
    FOREIGN KEY(site_id,main_id) REFERENCES push_gateways,
    FOREIGN KEY(site_id,spare_id) REFERENCES push_gateways,
    CHECK(main_id<>spare_id AND holder IN (main_id,spare_id))
);
ALTER TABLE gateway_pairs ADD COLUMN IF NOT EXISTS first_good_at timestamptz;
ALTER TABLE gateway_pairs ADD COLUMN IF NOT EXISTS first_good_point text;
