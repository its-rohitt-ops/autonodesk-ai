/**
 * The 12 workflow steps the ticket screen renders (CLAUDE.md §11).
 * Mirrors `GRAPH_NODES` in `agents/nodes/__init__.py` — same order, same ids.
 * Pure derivation from `WorkflowState`; unit-tested in `__tests__`.
 */
import type { WorkflowState } from "./types";

export interface WorkflowStep {
  id: string;
  label: string;
  /** done (in completed_nodes) · active (current_node) · waiting · pending */
  state: "done" | "active" | "waiting" | "pending";
}

export const WORKFLOW_STEP_DEFS: Array<{ id: string; label: string }> = [
  { id: "understand_ticket", label: "Understand ticket" },
  { id: "classify_severity", label: "Classify & severity" },
  { id: "customer_context", label: "Customer context" },
  { id: "knowledge_retrieval", label: "Knowledge retrieval" },
  { id: "troubleshooting", label: "Troubleshooting" },
  { id: "resolution_planning", label: "Resolution plan" },
  { id: "risk_check", label: "Risk check" },
  { id: "escalation", label: "Escalation" },
  { id: "human_approval", label: "Human approval" },
  { id: "execute_resolution", label: "Execute resolution" },
  { id: "ticket_summary", label: "Ticket summary" },
  { id: "memory_update", label: "Memory update" },
];

export function deriveSteps(state: WorkflowState | null | undefined): WorkflowStep[] {
  const done = new Set(state?.completed_nodes ?? []);
  const active = state?.current_node ?? null;
  const paused = state?.status === "waiting_for_approval";
  return WORKFLOW_STEP_DEFS.map((def) => {
    let stepState: WorkflowStep["state"] = "pending";
    if (done.has(def.id)) stepState = "done";
    else if (paused && def.id === "human_approval") stepState = "waiting";
    else if (active === def.id) stepState = "active";
    return { ...def, state: stepState };
  });
}

export function stepProgress(state: WorkflowState | null | undefined): { done: number; total: number } {
  return { done: state?.completed_nodes?.length ?? 0, total: WORKFLOW_STEP_DEFS.length };
}

/** Approve/Reject only while a decision is pending (CLAUDE.md §11). */
export function canDecideApproval(state: WorkflowState | null | undefined): boolean {
  return state?.approval_status === "pending";
}

/**
 * True while the graph is mid-run or parked on the approval interrupt —
 * the backend answers 409 for a second `run` in either state
 * (`ticket_service.start_run`), so the Run button disables here.
 */
export function isWorkflowBusy(state: WorkflowState | null | undefined): boolean {
  return state?.status === "queued" || state?.status === "running" || state?.status === "waiting_for_approval";
}

/** Run is offered only for an open ticket whose workflow is idle. */
export function canRunWorkflow(
  ticket: { status: string } | null | undefined,
  state: WorkflowState | null | undefined,
): boolean {
  if (!ticket || ticket.status === "resolved" || ticket.status === "closed") return false;
  return !isWorkflowBusy(state);
}
