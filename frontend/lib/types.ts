/**
 * TypeScript mirror of `docs/API_CONTRACT.md` and the real backend schemas
 * (`backend/app/schemas/{common,ticket,workflow}.py`,
 * `backend/app/services/{ticket,customer,knowledge}_service.py`).
 *
 * Rule (CLAUDE.md §12): if an endpoint changes, update the contract, the
 * backend schema and this file in the same change.
 *
 * Where the contract doc and the shipped backend disagree, the shipped
 * backend wins — see the `TODO(P13)` notes: ticket summaries have no
 * `approval_status` yet, and `/dashboard/summary`, `/escalations`,
 * `/agents`, `/audit`, `/settings` have no router yet (Phase 13 backfill).
 */

export type TicketStatus =
  | "new"
  | "in_progress"
  | "waiting_on_customer"
  | "waiting_on_approval"
  | "escalated"
  | "resolved"
  | "closed";

export type Severity = "low" | "medium" | "high" | "critical";

export type Category =
  | "login_issue"
  | "billing"
  | "api_failure"
  | "workspace_permissions"
  | "storage_quota"
  | "integration"
  | "feature_request"
  | "account"
  | "security"
  | "other";

export type Channel = "email" | "chat" | "web" | "api";

export type Role = "viewer" | "agent" | "admin";

export type ApprovalStatus = "not_required" | "pending" | "approved" | "rejected";

export type WorkflowStatus =
  | "queued"
  | "running"
  | "waiting_for_approval"
  | "completed"
  | "failed"
  | "escalated";

export type PlanTier = "free" | "pro" | "business" | "enterprise";

export type SearchMode = "hybrid" | "semantic" | "keyword";

// ── Auth ────────────────────────────────────────────────────────────────────

export interface User {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
}

export interface DemoLoginRequest {
  email?: string;
  role?: Role;
}

export interface DemoLoginResponse {
  access_token: string;
  token_type: "bearer";
  user: User;
}

// ── Pagination ──────────────────────────────────────────────────────────────

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// ── Customers (backend/app/services/customer_service.py) ────────────────────

export interface Customer {
  id: string;
  name: string;
  email: string;
  company: string | null;
  plan_name: PlanTier;
  status: "active" | "trial" | "past_due" | "churned";
  region: string;
  created_at: string;
  lifetime_value: number;
}

export interface Subscription {
  id: string;
  customer_id: string;
  plan: PlanTier;
  seats: number;
  status: string;
  renews_at: string | null;
  mrr: number;
  storage_quota_gb: number;
  storage_used_gb: number;
  api_rate_limit: number;
}

export interface Workspace {
  id: string;
  customer_id: string;
  name: string;
  member_count: number;
  storage_used_gb: number;
  integrations: string[];
  sso_enabled: boolean;
}

export interface CustomerMemory {
  id: string;
  customer_id: string;
  memory_type: "preference" | "past_issue" | "troubleshooting" | "note";
  content: string;
  source_ticket_id: string | null;
  created_at: string;
}

export interface CustomerTicketSummary {
  id: string;
  ticket_number: string;
  subject: string;
  status: TicketStatus;
  severity: Severity | null;
  category: Category | null;
  channel: Channel;
  created_at: string;
  updated_at: string;
}

export interface CustomerDetail extends Customer {
  subscription: Subscription | null;
  workspace: Workspace | null;
  tickets: CustomerTicketSummary[];
  memory: CustomerMemory[];
}

// ── Tickets (backend/app/schemas/ticket.py, ticket_service.py) ──────────────

export interface TicketSummary {
  id: string;
  ticket_number: string;
  subject: string;
  status: TicketStatus;
  severity: Severity | null;
  category: Category | null;
  customer_id: string;
  customer_name: string;
  channel: Channel;
  created_at: string;
  updated_at: string;
  escalation_required: boolean;
}

export interface Ticket extends TicketSummary {
  summary: string | null;
  severity_reason: string | null;
}

export interface TicketMessage {
  id: string;
  ticket_id: string;
  role: "customer" | "agent" | "system" | "ai";
  author_name: string;
  body: string;
  internal: boolean;
  attachments: Array<{ name: string; url: string; size: number }>;
  created_at: string;
}

export interface CustomerSummary {
  id: string;
  external_id: string;
  name: string;
  email: string;
  company: string | null;
  plan_name: PlanTier;
  status: string;
  is_enterprise: boolean;
  region: string;
  lifetime_value: number;
  created_at: string;
  updated_at: string;
}

export interface Incident {
  id: string;
  title: string;
  description: string | null;
  severity: Severity;
  status: string;
  started_at: string;
  resolved_at: string | null;
}

export interface TicketDetail extends Ticket {
  body: string;
  assigned_to: string | null;
  resolved_at: string | null;
  tags: string[];
  messages: TicketMessage[];
  customer: CustomerSummary;
  subscription: Subscription | null;
  workspace: Workspace | null;
  history: TicketSummary[];
  workflow: WorkflowState | null;
  resolution_actions: ResolutionAction[];
  escalation: Escalation | null;
  incident: Incident | null;
}

export interface Escalation {
  id: string;
  ticket_id: string;
  ticket_number: string;
  reason: string;
  priority: "normal" | "urgent";
  status: string;
  created_by: "ai" | "human";
  assigned_team: string;
  created_at: string;
  resolved_at: string | null;
}

// ── Workflow (backend/app/schemas/ticket.py WorkflowState / WorkflowEvent) ──
// WorkflowState is shaped from the stored state JSON, so the nested shapes
// stay permissive (`Record`) — see build_workflow_state in ticket_service.

export interface Classification {
  category: Category;
  intent: string;
  summary: string;
  confidence: number;
}

export interface Evidence {
  id: string;
  title: string;
  source: string;
  snippet: string;
  score: number;
  article_id?: string;
}

export interface PreviousCase {
  ticket_number: string;
  subject: string;
  resolution_summary: string;
  similarity: number;
}

export interface Diagnosis {
  problem: string;
  probable_causes: string[];
  troubleshooting_steps: string[];
  confidence: number;
}

export interface PlannedAction {
  tool: string;
  arguments: Record<string, unknown>;
  requires_approval: boolean;
  description: string;
}

export interface ResolutionPlan {
  summary: string;
  customer_response: string;
  internal_notes: string;
  actions: PlannedAction[];
}

export interface RiskAssessment {
  level: "low" | "medium" | "high";
  reasons: string[];
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
}

export interface WorkflowState {
  workflow_id: string;
  ticket_id: string;
  status: string;
  current_node: string | null;
  completed_nodes: string[];
  classification: Classification | null;
  severity: Severity | null;
  severity_reason: string | null;
  customer_context: Record<string, unknown> | null;
  retrieved_docs: Evidence[];
  previous_cases: PreviousCase[];
  diagnosis: Diagnosis | null;
  resolution_plan: ResolutionPlan | null;
  actions: ResolutionAction[];
  risk: RiskAssessment | null;
  escalation_required: boolean;
  escalation_reason: string | null;
  approval_status: ApprovalStatus;
  approval_request_id: string | null;
  final_response: string | null;
  ticket_summary: string | null;
  errors: string[];
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  token_usage: TokenUsage;
}

export interface ResolutionAction {
  id: string;
  ticket_id: string;
  tool: string;
  arguments: Record<string, unknown>;
  status: "planned" | "pending_approval" | "approved" | "executed" | "rejected" | "failed";
  result: Record<string, unknown> | null;
  requires_approval: boolean;
  created_at: string;
  executed_at: string | null;
}

export interface WorkflowEvent {
  id: string;
  workflow_id: string;
  ticket_id: string;
  event_type:
    | "node_started"
    | "node_completed"
    | "tool_called"
    | "llm_called"
    | "approval_requested"
    | "approval_resolved"
    | "error"
    | "workflow_completed";
  node: string | null;
  tool: string | null;
  message: string;
  duration_ms: number | null;
  payload: Record<string, unknown>;
  created_at: string;
}

// ── Run / approvals ─────────────────────────────────────────────────────────

export interface RunResponse {
  workflow_id: string;
  ticket_id: string;
  status: "queued";
  ticket: TicketDetail;
}

/** 201 body of POST /tickets/{id}/request-info (contract §3.6). */
export interface RequestInfoResponse {
  message: TicketMessage;
  ticket: TicketDetail;
}

/** 201 body of POST /tickets/{id}/escalate (contract §3.7). */
export interface EscalationResponse {
  escalation: Escalation;
  ticket: TicketDetail;
}

/** Shaped by backend/app/api/approvals.py `_approval_summary`. */
export interface ApprovalRequest {
  id: string;
  run_id: string;
  ticket_id: string;
  reason: string;
  status: "pending" | "approved" | "rejected";
  decided_by: string | null;
  decision_note: string | null;
  created_at: string | null;
  decided_at: string | null;
}

export interface ApprovalsListResponse {
  approvals: ApprovalRequest[];
  total: number;
}

// ── Knowledge (backend/app/api/knowledge.py) ────────────────────────────────

export interface KnowledgeSearchRequest {
  query: string;
  top_k?: number;
  mode?: SearchMode;
}

export interface KnowledgeSearchResponse {
  results: Evidence[];
  mode: SearchMode;
  took_ms: number;
}

export interface ReindexResponse {
  indexed: number;
}

// ── Contract-only pages (backend router not built yet — see file header) ────
// Typed against docs/API_CONTRACT.md so the pages can land read-only; the
// API client marks these calls as expected to 404 until the backend backfill.

export interface DashboardSummary {
  open_tickets: number;
  resolved_today: number;
  pending_approvals: number;
  escalations_open: number;
  avg_resolution_minutes: number;
  by_severity: Record<Severity, number>;
  by_category: Partial<Record<Category, number>>;
  recent_tickets: TicketSummary[];
  agent_activity: WorkflowEvent[];
}

export interface AgentInfo {
  name: string;
  role: string;
  description: string;
  tools: string[];
  last_run_at: string | null;
  runs: number;
  avg_duration_ms: number;
}

export interface AgentsOverview {
  agents: AgentInfo[];
  graph: {
    nodes: Array<{ id: string; label: string }>;
    edges: Array<{ source: string; target: string; label?: string }>;
  };
  recent_runs: WorkflowState[];
  stats: {
    runs_total: number;
    runs_completed: number;
    runs_failed: number;
    avg_duration_ms: number;
    total_tokens: number;
    total_estimated_cost_usd: number;
  };
}

export interface AuditLog {
  id: string;
  actor: string;
  actor_type: "user" | "agent" | "system";
  action: string;
  resource_type: string;
  resource_id: string;
  details: Record<string, unknown>;
  request_id: string;
  created_at: string;
}

export interface AuditPage {
  items: AuditLog[];
  total: number;
}

export interface SettingsInfo {
  demo_mode: boolean;
  environment: string;
  llm: {
    llm_provider: string;
    llm_model: string;
    embedding_provider: string;
    embedding_model: string;
    api_key_configured: boolean;
    tracing: boolean;
  };
  vector_store: string;
  redis: "real" | "fake";
  database: "sqlite" | "postgres";
  approval_policy: {
    refunds_require_approval: boolean;
    max_refund_without_approval: number;
    approval_required_tools: string[];
  };
}

export interface HealthResponse {
  status: string;
  service?: string;
  version?: string;
  environment?: string;
}

export interface HealthReadyResponse {
  status: string;
  checks: Record<string, { status: string; detail?: string }>;
}
