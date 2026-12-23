/**
 * Typed API client — the ONLY place the browser talks to the backend
 * (CLAUDE.md §11). Bearer token from `localStorage`; 401 → redirect to
 * `/login?reason=expired`; network failures raise `NetworkError` so the UI
 * can show a banner and auto-retry (hooks.ts `usePolling`).
 */
import type {
  ApprovalsListResponse,
  AuditPage,
  AgentsOverview,
  CustomerDetail,
  Customer,
  DashboardSummary,
  DemoLoginRequest,
  DemoLoginResponse,
  EscalationResponse,
  HealthReadyResponse,
  HealthResponse,
  KnowledgeSearchRequest,
  KnowledgeSearchResponse,
  Page,
  ReindexResponse,
  RequestInfoResponse,
  RunResponse,
  SettingsInfo,
  TicketDetail,
  TicketMessage,
  TicketSummary,
  User,
  WorkflowEvent,
  WorkflowState,
} from "./types";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const TOKEN_KEY = "clouddesk_token";
export const USER_KEY = "clouddesk_user";

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** fetch threw before any response arrived (offline, backend down, DNS). */
export class NetworkError extends Error {
  constructor(cause?: unknown) {
    super("Cannot reach the API. Check the backend is running.");
    this.name = "NetworkError";
    if (cause) this.cause = cause;
  }
}

function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function saveSession(response: DemoLoginResponse): void {
  try {
    localStorage.setItem(TOKEN_KEY, response.access_token);
    localStorage.setItem(USER_KEY, JSON.stringify(response.user));
  } catch {
    /* private mode: session is in-memory only for this tab */
  }
}

export function clearSession(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  } catch {
    /* ignore */
  }
}

export function storedUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  } catch {
    return null;
  }
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  { auth = true }: { auth?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (auth) {
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch (cause) {
    throw new NetworkError(cause);
  }
  if (response.status === 401 && typeof window !== "undefined") {
    clearSession();
    window.location.href = "/login?reason=expired";
    // The redirect is async; keep the caller from rendering stale data.
    throw new ApiError(401, "Session expired");
  }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      /* non-JSON error body: keep statusText */
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function qs(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  // Health (no auth)
  health: () => request<HealthResponse>("/health", {}, { auth: false }),
  healthReady: () => request<HealthReadyResponse>("/health/ready", {}, { auth: false }),

  // Auth
  demoLogin: (body: DemoLoginRequest) =>
    request<DemoLoginResponse>("/api/v1/auth/demo-login", { method: "POST", body: JSON.stringify(body) }, { auth: false }),
  me: () => request<User>("/api/v1/auth/me"),

  // Tickets
  listTickets: (params: { status?: string; severity?: string; category?: string; customer_id?: string; search?: string; page?: number; page_size?: number } = {}) =>
    request<Page<TicketSummary>>(`/api/v1/tickets${qs(params)}`),
  getTicket: (id: string) => request<TicketDetail>(`/api/v1/tickets/${encodeURIComponent(id)}`),
  runTicket: (id: string) =>
    request<RunResponse>(`/api/v1/tickets/${encodeURIComponent(id)}/run`, { method: "POST" }),
  getWorkflow: (id: string) => request<WorkflowState | null>(`/api/v1/tickets/${encodeURIComponent(id)}/workflow`),
  /** Backend wraps the list: `{events: [...]}` (tickets.py `_workflow_events_sync`). */
  getEvents: async (id: string): Promise<WorkflowEvent[]> => {
    const payload = await request<{ events: WorkflowEvent[] }>(
      `/api/v1/tickets/${encodeURIComponent(id)}/events`,
    );
    return payload.events ?? [];
  },
  reply: (id: string, body: string, internal = false) =>
    request<TicketMessage>(`/api/v1/tickets/${encodeURIComponent(id)}/reply`, {
      method: "POST",
      body: JSON.stringify({ body, internal }),
    }),
  requestInfo: (id: string, questions: string[]) =>
    request<RequestInfoResponse>(`/api/v1/tickets/${encodeURIComponent(id)}/request-info`, {
      method: "POST",
      body: JSON.stringify({ questions }),
    }),
  escalateTicket: (id: string, reason: string, priority: "normal" | "urgent" = "normal") =>
    request<EscalationResponse>(`/api/v1/tickets/${encodeURIComponent(id)}/escalate`, {
      method: "POST",
      body: JSON.stringify({ reason, priority }),
    }),

  // Approvals
  listApprovals: (params: { ticket_id?: string; status?: string } = {}) =>
    request<ApprovalsListResponse>(`/api/v1/approvals${qs(params)}`),
  decideApproval: (id: string, approved: boolean, note?: string) =>
    request<{ detail: string }>(`/api/v1/approvals/${encodeURIComponent(id)}/${approved ? "approve" : "reject"}`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),

  // Customers
  listCustomers: (params: { search?: string; page?: number; page_size?: number } = {}) =>
    request<Page<Customer>>(`/api/v1/customers${qs(params)}`),
  getCustomer: (id: string) => request<CustomerDetail>(`/api/v1/customers/${encodeURIComponent(id)}`),

  // Knowledge
  searchKnowledge: (body: KnowledgeSearchRequest) =>
    request<KnowledgeSearchResponse>("/api/v1/knowledge/search", { method: "POST", body: JSON.stringify(body) }),
  reindex: () => request<ReindexResponse>("/api/v1/knowledge/reindex", { method: "POST" }),

  // Contract-only (backend router not built yet — callers degrade to
  // an honest empty state on 404; see P13 backend backfill).
  dashboardSummary: () => request<DashboardSummary>("/api/v1/dashboard/summary"),
  listEscalations: (params: { status?: string } = {}) =>
    request<unknown[]>(`/api/v1/escalations${qs(params)}`),
  agentsOverview: () => request<AgentsOverview>("/api/v1/agents"),
  auditLogs: (params: { page?: number; page_size?: number; actor?: string; action?: string } = {}) =>
    request<AuditPage>(`/api/v1/audit${qs(params)}`),
  settings: () => request<SettingsInfo>("/api/v1/settings"),
};
