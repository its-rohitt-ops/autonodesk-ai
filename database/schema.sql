-- ============================================================================
-- CloudDesk — Postgres / Supabase schema (CLAUDE.md §6)
--
-- This file is the authority for the cloud schema. The SQLAlchemy models in
-- backend/app/models/entities.py MUST agree with it; tests/unit/test_schema_parity.py
-- fails if any table, column, type, nullability, primary key, unique constraint,
-- index or foreign key drifts.
--
-- Deliberate portability choices (CLAUDE.md §6):
--   * ids are varchar(36) UUID text, NOT Postgres `uuid`
--   * JSON, never JSONB
--   * enum columns are varchar with a CHECK, never `CREATE TYPE`
--     (the models use Enum(..., native_enum=False), so a Postgres ENUM would
--     make the two schemas disagree)
--   timestamps are `timestamp` (naive UTC), matching SQLAlchemy `DateTime`
--
-- 16 tables: profiles, customers, subscriptions, workspaces, products, tickets,
-- ticket_messages, support_articles, incidents, workflow_runs, workflow_events,
-- resolution_actions, approval_requests, escalations, customer_memory, audit_logs.
--
-- Run order for a fresh Supabase project or a bare Postgres database:
--     psql "$DATABASE_URL" -f database/schema.sql
--     psql "$DATABASE_URL" -f database/rls_policies.sql
-- Both are idempotent (they drop and recreate, or use IF NOT EXISTS).
-- ============================================================================

BEGIN;

-- ============================================================================
-- Helper: keep updated_at honest
-- ============================================================================
-- The application also sets updated_at (onupdate=_utcnow), but a row edited by
-- hand in the SQL editor must not keep a stale timestamp (CLAUDE.md §6).

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

COMMENT ON FUNCTION set_updated_at() IS
    'BEFORE UPDATE trigger: stamp updated_at with now(). Applied to every table that has an updated_at column.';

-- ============================================================================
-- Identity and accounts
-- ============================================================================

CREATE TABLE IF NOT EXISTS profiles (
    id          varchar(36)  PRIMARY KEY,
    email       varchar(320) NOT NULL UNIQUE,
    full_name   varchar(200),
    role        varchar(20)  NOT NULL DEFAULT 'viewer',
    is_active   boolean      NOT NULL DEFAULT TRUE,
    created_at  timestamp    NOT NULL DEFAULT now(),
    updated_at  timestamp    NOT NULL DEFAULT now(),
    CONSTRAINT ck_profiles_role CHECK (role IN ('viewer', 'agent', 'admin'))
);

COMMENT ON TABLE profiles IS 'App users (agent/admin/viewer); mirrors Supabase auth.users.';

CREATE TABLE IF NOT EXISTS customers (
    id            varchar(36)  PRIMARY KEY,
    external_id   varchar(64)  NOT NULL UNIQUE,
    name          varchar(200) NOT NULL,
    email         varchar(320) NOT NULL,
    company       varchar(200),
    plan_tier     varchar(20)  NOT NULL DEFAULT 'free',
    is_enterprise boolean      NOT NULL DEFAULT FALSE,
    created_at    timestamp    NOT NULL DEFAULT now(),
    updated_at    timestamp    NOT NULL DEFAULT now(),
    CONSTRAINT ck_customers_plan_tier CHECK (plan_tier IN ('free', 'pro', 'business', 'enterprise'))
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id             varchar(36)    PRIMARY KEY,
    customer_id    varchar(36)    NOT NULL REFERENCES customers (id),
    plan_tier      varchar(20)    NOT NULL,
    seats          integer        NOT NULL DEFAULT 1,
    monthly_price  double precision NOT NULL DEFAULT 0,
    status         varchar(20)    NOT NULL DEFAULT 'active',
    started_at     timestamp,
    expires_at     timestamp,
    created_at     timestamp      NOT NULL DEFAULT now(),
    updated_at     timestamp      NOT NULL DEFAULT now(),
    CONSTRAINT ck_subscriptions_plan_tier CHECK (plan_tier IN ('free', 'pro', 'business', 'enterprise'))
);

CREATE TABLE IF NOT EXISTS workspaces (
    id                  varchar(36)  PRIMARY KEY,
    customer_id         varchar(36)  NOT NULL REFERENCES customers (id),
    name                varchar(200) NOT NULL,
    region              varchar(40)  NOT NULL DEFAULT 'us-east-1',
    storage_used_bytes  integer      NOT NULL DEFAULT 0,
    storage_quota_bytes integer      NOT NULL DEFAULT 0,
    is_active           boolean      NOT NULL DEFAULT TRUE,
    created_at          timestamp    NOT NULL DEFAULT now(),
    updated_at          timestamp    NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS products (
    id          varchar(36)  PRIMARY KEY,
    name        varchar(120) NOT NULL,
    slug        varchar(120) NOT NULL UNIQUE,
    description text,
    created_at  timestamp    NOT NULL DEFAULT now(),
    updated_at  timestamp    NOT NULL DEFAULT now()
);

-- ============================================================================
-- Tickets and messages
-- ============================================================================

CREATE TABLE IF NOT EXISTS incidents (
    id                 varchar(36)  PRIMARY KEY,
    title              varchar(300) NOT NULL,
    description        text,
    severity           varchar(20)  NOT NULL,
    status             varchar(20)  NOT NULL DEFAULT 'investigating',
    affected_products  json,
    started_at         timestamp    NOT NULL DEFAULT now(),
    resolved_at        timestamp,
    created_at         timestamp    NOT NULL DEFAULT now(),
    updated_at         timestamp    NOT NULL DEFAULT now(),
    CONSTRAINT ck_incidents_severity CHECK (severity IN ('low', 'medium', 'high', 'critical'))
);

CREATE TABLE IF NOT EXISTS tickets (
    id               varchar(36)  PRIMARY KEY,
    reference        varchar(20)  NOT NULL UNIQUE,
    customer_id      varchar(36)  NOT NULL REFERENCES customers (id),
    workspace_id     varchar(36)  REFERENCES workspaces (id),
    subject          varchar(300) NOT NULL,
    body             text         NOT NULL,
    category         varchar(30),
    summary          text,
    status           varchar(30)  NOT NULL DEFAULT 'new',
    severity         varchar(20),
    severity_reason  text,
    channel          varchar(20)  NOT NULL DEFAULT 'web',
    incident_id      varchar(36)  REFERENCES incidents (id),
    created_at       timestamp    NOT NULL DEFAULT now(),
    updated_at       timestamp    NOT NULL DEFAULT now(),
    -- Tickets start with no category/severity (the workflow sets them, F2/F3);
    -- Postgres CHECK passes for NULL, so both columns may be null until classified.
    CONSTRAINT ck_tickets_category CHECK (category IN (
        'login_issue', 'billing', 'api_failure', 'workspace_permissions',
        'storage_quota', 'integration', 'feature_request', 'account', 'security', 'other')),
    CONSTRAINT ck_tickets_status CHECK (status IN (
        'new', 'in_progress', 'waiting_on_customer', 'waiting_on_approval',
        'escalated', 'resolved', 'closed')),
    CONSTRAINT ck_tickets_severity CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    CONSTRAINT ck_tickets_channel CHECK (channel IN ('email', 'chat', 'web', 'api'))
);

CREATE TABLE IF NOT EXISTS ticket_messages (
    id           varchar(36)  PRIMARY KEY,
    ticket_id    varchar(36)  NOT NULL REFERENCES tickets (id),
    author_type  varchar(20)  NOT NULL,
    author_id    varchar(36),
    body         text         NOT NULL,
    is_internal  boolean      NOT NULL DEFAULT FALSE,
    created_at   timestamp    NOT NULL DEFAULT now()
);

-- ============================================================================
-- Knowledge and workflow-as-data
-- ============================================================================

CREATE TABLE IF NOT EXISTS support_articles (
    id            varchar(36)  PRIMARY KEY,
    slug          varchar(200) NOT NULL UNIQUE,
    title         varchar(300) NOT NULL,
    body          text         NOT NULL,
    category      varchar(30),
    tags          json,
    is_published  boolean      NOT NULL DEFAULT TRUE,
    created_at    timestamp    NOT NULL DEFAULT now(),
    updated_at    timestamp    NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    id           varchar(36)   PRIMARY KEY,
    ticket_id    varchar(36)   NOT NULL REFERENCES tickets (id),
    status       varchar(20)   NOT NULL DEFAULT 'queued',
    state        json,
    thread_id    varchar(64)   NOT NULL UNIQUE,
    error        text,
    started_at   timestamp     NOT NULL DEFAULT now(),
    finished_at  timestamp,
    created_at   timestamp     NOT NULL DEFAULT now(),
    updated_at   timestamp     NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workflow_events (
    id           varchar(36)      PRIMARY KEY,
    run_id       varchar(36)      NOT NULL REFERENCES workflow_runs (id),
    sequence     integer          NOT NULL DEFAULT 0,
    node         varchar(60)      NOT NULL,
    event_type   varchar(30)      NOT NULL,
    payload      json,
    duration_ms  double precision,
    tokens_in    integer,
    tokens_out   integer,
    cost_usd     double precision,
    created_at   timestamp        NOT NULL DEFAULT now(),
    CONSTRAINT uq_workflow_events_run_sequence UNIQUE (run_id, sequence)
);

CREATE TABLE IF NOT EXISTS resolution_actions (
    id                 varchar(36)      PRIMARY KEY,
    ticket_id          varchar(36)      NOT NULL,
    run_id             varchar(36)      REFERENCES workflow_runs (id),
    action_type        varchar(40)      NOT NULL,
    payload            json,
    requires_approval  boolean          NOT NULL DEFAULT FALSE,
    status             varchar(20)      NOT NULL DEFAULT 'planned',
    created_at         timestamp        NOT NULL DEFAULT now(),
    updated_at         timestamp        NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS approval_requests (
    id             varchar(36)  PRIMARY KEY,
    run_id         varchar(36)  NOT NULL REFERENCES workflow_runs (id),
    action_id      varchar(36)  REFERENCES resolution_actions (id),
    ticket_id      varchar(36)  NOT NULL,
    reason         text         NOT NULL,
    status         varchar(20)  NOT NULL DEFAULT 'pending',
    decided_by     varchar(36),
    decision_note  text,
    created_at     timestamp    NOT NULL DEFAULT now(),
    decided_at     timestamp,
    updated_at     timestamp    NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS escalations (
    id           varchar(36)  PRIMARY KEY,
    ticket_id    varchar(36)  NOT NULL,
    run_id       varchar(36)  REFERENCES workflow_runs (id),
    team         varchar(60)  NOT NULL,
    reason       text         NOT NULL,
    status       varchar(20)  NOT NULL DEFAULT 'open',
    assigned_to  varchar(36),
    created_at   timestamp    NOT NULL DEFAULT now(),
    resolved_at  timestamp,
    updated_at   timestamp    NOT NULL DEFAULT now()
);

-- ============================================================================
-- Memory and audit
-- ============================================================================

CREATE TABLE IF NOT EXISTS customer_memory (
    id           varchar(36)  PRIMARY KEY,
    customer_id  varchar(36)  NOT NULL REFERENCES customers (id),
    kind         varchar(20)  NOT NULL,
    content      text         NOT NULL,
    ticket_id    varchar(36),
    created_at   timestamp    NOT NULL DEFAULT now(),
    updated_at   timestamp    NOT NULL DEFAULT now(),
    CONSTRAINT ck_customer_memory_kind CHECK (kind IN ('preference', 'past_issue', 'troubleshooting', 'note'))
);

COMMENT ON TABLE customer_memory IS
    'Long-term customer memory (F11). Notes must never contain secrets (N7).';

CREATE TABLE IF NOT EXISTS audit_logs (
    id             varchar(36)  PRIMARY KEY,
    actor_id       varchar(36),
    action         varchar(60)  NOT NULL,
    resource_type  varchar(40)  NOT NULL,
    resource_id    varchar(36),
    request_id     varchar(64),
    details        json,
    created_at     timestamp    NOT NULL DEFAULT now()
);

COMMENT ON TABLE audit_logs IS 'Append-only audit of every state-changing request (N6).';

-- ============================================================================
-- Indexes (names and columns must match the models' Index(...) objects)
-- ============================================================================

CREATE INDEX IF NOT EXISTS ix_tickets_status             ON tickets (status);
CREATE INDEX IF NOT EXISTS ix_ticket_messages_ticket     ON ticket_messages (ticket_id);
CREATE INDEX IF NOT EXISTS ix_workflow_runs_ticket       ON workflow_runs (ticket_id);
CREATE INDEX IF NOT EXISTS ix_resolution_actions_ticket  ON resolution_actions (ticket_id);
CREATE INDEX IF NOT EXISTS ix_approval_requests_ticket   ON approval_requests (ticket_id);
CREATE INDEX IF NOT EXISTS ix_escalations_ticket         ON escalations (ticket_id);
CREATE INDEX IF NOT EXISTS ix_customer_memory_customer   ON customer_memory (customer_id);
CREATE INDEX IF NOT EXISTS ix_audit_logs_actor           ON audit_logs (actor_id);

-- ============================================================================
-- updated_at triggers — every table that HAS an updated_at column.
--
-- audit_logs and workflow_events are append-only and have no updated_at, so
-- they get no trigger. That asymmetry is asserted by
-- tests/unit/test_schema_parity.py::test_updated_at_triggers_match_columns.
-- ============================================================================

DROP TRIGGER IF EXISTS trg_set_updated_at ON profiles;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON profiles
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON customers;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON customers
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON subscriptions;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON subscriptions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON workspaces;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON workspaces
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON products;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON products
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON tickets;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON tickets
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON incidents;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON incidents
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON support_articles;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON support_articles
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON workflow_runs;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON workflow_runs
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON resolution_actions;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON resolution_actions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON approval_requests;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON approval_requests
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON escalations;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON escalations
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_set_updated_at ON customer_memory;
CREATE TRIGGER trg_set_updated_at BEFORE UPDATE ON customer_memory
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMIT;