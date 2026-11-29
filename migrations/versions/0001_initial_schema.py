"""Initial PostgreSQL schema.

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# Plates are stored as written (e.g. "ABC 1234"); plate_key drops spaces and dashes so
# "ABC1234" and "ABC 1234" are the same vehicle for matching and uniqueness.
PLATE_KEY = "text GENERATED ALWAYS AS (regexp_replace(plate, '[^A-Z0-9]', '', 'g')) STORED"
CATEGORY = "text CHECK (category IN ('Motorcycle','FourWheel'))"


def upgrade():
    op.execute(f"""
CREATE TABLE accounts (
  id serial PRIMARY KEY,
  username text NOT NULL CHECK (username ~ '^[A-Za-z0-9._-]{{3,32}}$'),
  full_name text NOT NULL DEFAULT '',
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('admin','guard')),
  active boolean NOT NULL DEFAULT true,
  must_change_password boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX accounts_username_key ON accounts (lower(username));

CREATE TABLE people (
  id serial PRIMARY KEY,
  id_number text NOT NULL CHECK (btrim(id_number) <> ''),
  name text NOT NULL CHECK (btrim(name) <> ''),
  role text NOT NULL CHECK (role IN ('Student','Faculty','Staff')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX people_id_number_key ON people (lower(id_number));

CREATE TABLE vehicles (
  id serial PRIMARY KEY,
  plate text NOT NULL CHECK (plate ~ '^[A-Z0-9][A-Z0-9 -]{{0,19}}$'),
  plate_key {PLATE_KEY},
  person_id integer NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
  category {CATEGORY},            -- NULL = Unclassified
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX vehicles_plate_key ON vehicles (plate_key);
CREATE INDEX vehicles_person ON vehicles (person_id);

-- One row per visit. Owner details are copied in at entry so history survives
-- later edits, transfers or deletion of the person or vehicle.
CREATE TABLE parking_sessions (
  id bigserial PRIMARY KEY,
  plate text NOT NULL,
  plate_key {PLATE_KEY},
  vehicle_id integer REFERENCES vehicles(id) ON DELETE SET NULL,
  is_visitor boolean NOT NULL,
  category {CATEGORY},            -- NULL only for sessions imported from the old system
  owner_name text,
  owner_id_number text,
  owner_role text,
  visitor_name text,
  visitor_purpose text,
  visitor_visiting text,
  status text NOT NULL CHECK (status IN ('INSIDE','COMPLETED','NO_EXIT')),
  entered_at timestamptz NOT NULL,
  exited_at timestamptz,
  closed_note text,
  CHECK (status <> 'COMPLETED' OR exited_at IS NOT NULL),
  CHECK (status <> 'INSIDE' OR exited_at IS NULL)
);
-- the database itself refuses a second INSIDE session for the same plate
CREATE UNIQUE INDEX parking_sessions_one_inside ON parking_sessions (plate_key) WHERE status = 'INSIDE';
CREATE INDEX parking_sessions_status ON parking_sessions (status, category);
CREATE INDEX parking_sessions_entered ON parking_sessions (entered_at);
CREATE INDEX parking_sessions_exited ON parking_sessions (exited_at);

-- One row per gate transaction (allowed, denied or overridden), from either station.
CREATE TABLE gate_events (
  id bigserial PRIMARY KEY,
  station text NOT NULL CHECK (station IN ('ENTRY','EXIT')),
  direction text NOT NULL CHECK (direction IN ('ENTRY','EXIT')),
  plate text NOT NULL,
  plate_key {PLATE_KEY},
  source text NOT NULL CHECK (source IN ('CAMERA','MANUAL')),
  result text NOT NULL CHECK (result IN ('ALLOWED','DENIED_DUPLICATE','DENIED_CAPACITY','DENIED_NO_SESSION',
                                         'OVERRIDE_DUPLICATE','OVERRIDE_CAPACITY','OVERRIDE_NO_SESSION')),
  reason text,
  overridden boolean NOT NULL DEFAULT false,
  session_id bigint REFERENCES parking_sessions(id) ON DELETE SET NULL,
  is_visitor boolean NOT NULL,
  category {CATEGORY},
  owner_name text,
  owner_id_number text,
  owner_role text,
  ocr_plate text,
  ocr_confidence real,
  corrected_plate text,
  corrected_at timestamptz,
  corrected_by text,
  image_path text,
  image_deleted_at timestamptz,
  account_username text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX gate_events_direction_time ON gate_events (direction, created_at);
CREATE INDEX gate_events_plate ON gate_events (plate_key);
CREATE INDEX gate_events_session ON gate_events (session_id);

CREATE TABLE activity_logs (
  id bigserial PRIMARY KEY,
  account_username text,          -- NULL = system / station event
  action text NOT NULL,
  target text NOT NULL DEFAULT '',
  details jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX activity_logs_time ON activity_logs (created_at);

-- Activity logs are append-only, enforced by the database as well as the API.
CREATE FUNCTION activity_logs_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'activity_logs is append-only';
END $$;
CREATE TRIGGER activity_logs_no_change BEFORE UPDATE OR DELETE ON activity_logs
  FOR EACH ROW EXECUTE FUNCTION activity_logs_append_only();

CREATE TABLE settings (
  key text PRIMARY KEY,
  value jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Live state of each gate station (shared by every browser and station process).
CREATE TABLE stations (
  name text PRIMARY KEY CHECK (name IN ('ENTRY','EXIT')),
  barrier text NOT NULL DEFAULT 'CLOSED' CHECK (barrier IN ('OPEN','CLOSED')),
  barrier_until timestamptz,      -- automatic close time; NULL = stays until closed
  camera_ok boolean NOT NULL DEFAULT false,
  camera_error text,
  preview_url text,
  last_seen timestamptz,
  pending jsonb,                  -- action waiting for the guard (manual plate, category)
  last_event_id bigint REFERENCES gate_events(id) ON DELETE SET NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO stations (name) VALUES ('ENTRY'), ('EXIT');
""")


def downgrade():
    op.execute("""
DROP TABLE IF EXISTS stations, settings, activity_logs, gate_events, parking_sessions, vehicles, people, accounts CASCADE;
DROP FUNCTION IF EXISTS activity_logs_append_only();
""")
