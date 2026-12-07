-- Final PostgresSaver schema from langgraph-checkpoint-postgres 3.0.5, migrations 0–9.
-- Fold the two ALTER statements into CREATE TABLE and use regular indexes
-- on the new empty tables so the migration can run atomically.
CREATE SCHEMA inventory_checkpoints;
REVOKE ALL ON SCHEMA inventory_checkpoints FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA inventory_checkpoints TO service_role;

CREATE TABLE inventory_checkpoints.checkpoint_migrations (
  v integer PRIMARY KEY
);
CREATE TABLE inventory_checkpoints.checkpoints (
  thread_id text NOT NULL,
  checkpoint_ns text NOT NULL DEFAULT '',
  checkpoint_id text NOT NULL,
  parent_checkpoint_id text,
  type text,
  checkpoint jsonb NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{}',
  PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);
CREATE TABLE inventory_checkpoints.checkpoint_blobs (
  thread_id text NOT NULL,
  checkpoint_ns text NOT NULL DEFAULT '',
  channel text NOT NULL,
  version text NOT NULL,
  type text NOT NULL,
  blob bytea,
  PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
);
CREATE TABLE inventory_checkpoints.checkpoint_writes (
  thread_id text NOT NULL,
  checkpoint_ns text NOT NULL DEFAULT '',
  checkpoint_id text NOT NULL,
  task_id text NOT NULL,
  idx integer NOT NULL,
  channel text NOT NULL,
  type text,
  blob bytea NOT NULL,
  task_path text NOT NULL DEFAULT '',
  PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);
CREATE INDEX checkpoints_thread_id_idx ON inventory_checkpoints.checkpoints(thread_id);
CREATE INDEX checkpoint_blobs_thread_id_idx ON inventory_checkpoints.checkpoint_blobs(thread_id);
CREATE INDEX checkpoint_writes_thread_id_idx ON inventory_checkpoints.checkpoint_writes(thread_id);
INSERT INTO inventory_checkpoints.checkpoint_migrations SELECT generate_series(0,9);

ALTER TABLE inventory_checkpoints.checkpoint_migrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_checkpoints.checkpoints ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_checkpoints.checkpoint_blobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_checkpoints.checkpoint_writes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON ALL TABLES IN SCHEMA inventory_checkpoints FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON inventory_checkpoints.checkpoint_migrations TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON inventory_checkpoints.checkpoints,
  inventory_checkpoints.checkpoint_blobs, inventory_checkpoints.checkpoint_writes TO service_role;
