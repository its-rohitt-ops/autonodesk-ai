-- ============================================================================
-- CloudDesk — Row Level Security (CLAUDE.md §6, N1)
--
-- RLS is enabled on ALL 16 data tables, including `profiles`.
--
-- The rule is deliberately simple and safe by default:
--
--   * No policy grants anything to `anon` or `authenticated`.
--   * RLS enabled means "deny by default" for those roles, so a leaked anon key
--     cannot read a single row. This is the point of the exercise: the browser
--     gets only the anon key (MEMORY.md, locked decision) and every read goes
--     through the FastAPI backend.
--   * The backend connects with the service-role key and is covered by
--     `clouddesk_service_role_bypass`, so it sees everything.
--   * Postgres' `postgres` and `supabase_admin` own the tables and get
--     BYPASSRLS implicitly; they are not listed here.
--
-- Authorisation by ROLE (viewer 1 < agent 2 < admin 3, CLAUDE.md §2) is NOT
-- done here. It is `require_role` in backend/app/core/security.py, because the
-- backend is the only client and it already resolves the JWT to a profile.
-- Encoding the same rule in two places would let them drift.
--
-- Run AFTER schema.sql:
--     psql "$DATABASE_URL" -f database/schema.sql
--     psql "$DATABASE_URL" -f database/rls_policies.sql
-- Idempotent: policies are dropped and recreated, RLS toggles are safe to repeat.
-- ============================================================================

BEGIN;

-- ============================================================================
-- The service-role bypass
-- ============================================================================
-- `service_role` is Supabase's built-in role for server-side callers. One
-- permissive policy per table is enough: any policy that returns TRUE admits
-- the row.

CREATE OR REPLACE FUNCTION clouddesk_service_role_bypass() RETURNS boolean
LANGUAGE sql
STABLE
AS $$
    SELECT coalesce(
        current_setting('role', true) = 'service_role',
        current_user = 'service_role'
    );
$$;

COMMENT ON FUNCTION clouddesk_service_role_bypass() IS
    'True when the connection uses the Supabase service role. The backend is the only holder of that key (CLAUDE.md §6).';

-- ============================================================================
-- Enable RLS on all 16 tables
-- ============================================================================

ALTER TABLE profiles         ENABLE ROW LEVEL SECURITY;
ALTER TABLE customers        ENABLE ROW LEVEL SECURITY;
ALTER TABLE subscriptions    ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspaces       ENABLE ROW LEVEL SECURITY;
ALTER TABLE products         ENABLE ROW LEVEL SECURITY;
ALTER TABLE tickets          ENABLE ROW LEVEL SECURITY;
ALTER TABLE ticket_messages  ENABLE ROW LEVEL SECURITY;
ALTER TABLE support_articles ENABLE ROW LEVEL SECURITY;
ALTER TABLE incidents        ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_runs    ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_events  ENABLE ROW LEVEL SECURITY;
ALTER TABLE resolution_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE approval_requests  ENABLE ROW LEVEL SECURITY;
ALTER TABLE escalations      ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_memory  ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs       ENABLE ROW LEVEL SECURITY;

-- FORCE makes RLS apply to the table owner too, so a stray
-- `SET ROLE` cannot silently widen access. The service-role policy still runs.
ALTER TABLE profiles           FORCE ROW LEVEL SECURITY;
ALTER TABLE customers          FORCE ROW LEVEL SECURITY;
ALTER TABLE subscriptions      FORCE ROW LEVEL SECURITY;
ALTER TABLE workspaces         FORCE ROW LEVEL SECURITY;
ALTER TABLE products           FORCE ROW LEVEL SECURITY;
ALTER TABLE tickets            FORCE ROW LEVEL SECURITY;
ALTER TABLE ticket_messages    FORCE ROW LEVEL SECURITY;
ALTER TABLE support_articles   FORCE ROW LEVEL SECURITY;
ALTER TABLE incidents          FORCE ROW LEVEL SECURITY;
ALTER TABLE workflow_runs      FORCE ROW LEVEL SECURITY;
ALTER TABLE workflow_events    FORCE ROW LEVEL SECURITY;
ALTER TABLE resolution_actions FORCE ROW LEVEL SECURITY;
ALTER TABLE approval_requests  FORCE ROW LEVEL SECURITY;
ALTER TABLE escalations        FORCE ROW LEVEL SECURITY;
ALTER TABLE customer_memory    FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_logs         FORCE ROW LEVEL SECURITY;

-- ============================================================================
-- Policies — one service-role read policy per table
-- ============================================================================

DROP POLICY IF EXISTS clouddesk_service_role_all ON profiles;
CREATE POLICY clouddesk_service_role_all ON profiles
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON customers;
CREATE POLICY clouddesk_service_role_all ON customers
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON subscriptions;
CREATE POLICY clouddesk_service_role_all ON subscriptions
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON workspaces;
CREATE POLICY clouddesk_service_role_all ON workspaces
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON products;
CREATE POLICY clouddesk_service_role_all ON products
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON tickets;
CREATE POLICY clouddesk_service_role_all ON tickets
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON ticket_messages;
CREATE POLICY clouddesk_service_role_all ON ticket_messages
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON support_articles;
CREATE POLICY clouddesk_service_role_all ON support_articles
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON incidents;
CREATE POLICY clouddesk_service_role_all ON incidents
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON workflow_runs;
CREATE POLICY clouddesk_service_role_all ON workflow_runs
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON workflow_events;
CREATE POLICY clouddesk_service_role_all ON workflow_events
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON resolution_actions;
CREATE POLICY clouddesk_service_role_all ON resolution_actions
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON approval_requests;
CREATE POLICY clouddesk_service_role_all ON approval_requests
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON escalations;
CREATE POLICY clouddesk_service_role_all ON escalations
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_all ON customer_memory;
CREATE POLICY clouddesk_service_role_all ON customer_memory
    FOR ALL TO service_role
    USING (clouddesk_service_role_bypass())
    WITH CHECK (clouddesk_service_role_bypass());

-- `audit_logs` is NOT given the generic FOR ALL policy below. It is append-only
-- even for the service role; see its own section at the end of this file.

-- ============================================================================
-- audit_logs is append-only even for the service role (N6)
-- ============================================================================
-- The audit trail must not be editable through the API. The backend only ever
-- INSERTs into audit_logs (AuditMiddleware), so it gets INSERT and SELECT and
-- nothing else. An UPDATE or DELETE there — from the API, from a stray
-- migration, or from a leaked service-role key — is refused by Postgres.

DROP POLICY IF EXISTS clouddesk_service_role_insert ON audit_logs;
CREATE POLICY clouddesk_service_role_insert ON audit_logs
    FOR INSERT TO service_role
    WITH CHECK (clouddesk_service_role_bypass());

DROP POLICY IF EXISTS clouddesk_service_role_select ON audit_logs;
CREATE POLICY clouddesk_service_role_select ON audit_logs
    FOR SELECT TO service_role
    USING (clouddesk_service_role_bypass());

COMMIT;

-- ============================================================================
-- Verification (run by hand after applying; not part of the transaction)
--
-- Every data table must say `true` for both columns:
--     SELECT relname, relrowsecurity, relforcerowsecurity
--     FROM pg_class
--     WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
--     ORDER BY relname;
--
-- Exactly one policy on audit_logs' INSERT/SELECT and no policy allowing its
-- UPDATE or DELETE:
--     SELECT cmd, role, qual, with_check
--     FROM pg_policies WHERE tablename = 'audit_logs' ORDER BY cmd;
--
-- As anon, a read must return zero rows:
--     SET ROLE anon; SELECT count(*) FROM tickets; RESET ROLE;
-- ============================================================================