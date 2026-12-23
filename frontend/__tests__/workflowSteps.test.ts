import { describe, expect, it } from "vitest";
import {
  canDecideApproval,
  canRunWorkflow,
  deriveSteps,
  isWorkflowBusy,
  stepProgress,
  WORKFLOW_STEP_DEFS,
} from "../lib/workflowSteps";
import type { WorkflowState } from "../lib/types";

function state(overrides: Partial<WorkflowState>): WorkflowState {
  return {
    workflow_id: "w1",
    ticket_id: "t1",
    status: "running",
    current_node: null,
    completed_nodes: [],
    classification: null,
    severity: null,
    severity_reason: null,
    customer_context: null,
    retrieved_docs: [],
    previous_cases: [],
    diagnosis: null,
    resolution_plan: null,
    actions: [],
    risk: null,
    escalation_required: false,
    escalation_reason: null,
    approval_status: "not_required",
    approval_request_id: null,
    final_response: null,
    ticket_summary: null,
    errors: [],
    started_at: null,
    finished_at: null,
    duration_ms: null,
    token_usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, estimated_cost_usd: 0 },
    ...overrides,
  };
}

describe("workflowSteps", () => {
  it("declares exactly the 12 GRAPH_NODES in order", () => {
    expect(WORKFLOW_STEP_DEFS).toHaveLength(12);
    expect(WORKFLOW_STEP_DEFS[0].id).toBe("understand_ticket");
    expect(WORKFLOW_STEP_DEFS[8].id).toBe("human_approval");
    expect(WORKFLOW_STEP_DEFS[11].id).toBe("memory_update");
  });

  it("marks every step pending with no state", () => {
    expect(deriveSteps(null).every((s) => s.state === "pending")).toBe(true);
    expect(stepProgress(null)).toEqual({ done: 0, total: 12 });
  });

  it("derives done and active from completed_nodes / current_node", () => {
    const steps = deriveSteps(
      state({ completed_nodes: ["understand_ticket", "classify_severity"], current_node: "customer_context" }),
    );
    expect(steps[0].state).toBe("done");
    expect(steps[1].state).toBe("done");
    expect(steps[2].state).toBe("active");
    expect(steps[3].state).toBe("pending");
    expect(stepProgress(state({ completed_nodes: ["understand_ticket", "classify_severity"] }))).toEqual({ done: 2, total: 12 });
  });

  it("shows human_approval as waiting while paused for approval", () => {
    const steps = deriveSteps(state({ status: "waiting_for_approval", completed_nodes: WORKFLOW_STEP_DEFS.slice(0, 8).map((d) => d.id) }));
    expect(steps[8].state).toBe("waiting");
  });

  it("gates approve/reject on a pending approval", () => {
    expect(canDecideApproval(state({ approval_status: "pending" }))).toBe(true);
    expect(canDecideApproval(state({ approval_status: "approved" }))).toBe(false);
    expect(canDecideApproval(null)).toBe(false);
  });

  it("treats queued, running and paused workflows as busy", () => {
    expect(isWorkflowBusy(state({ status: "queued" }))).toBe(true);
    expect(isWorkflowBusy(state({ status: "running" }))).toBe(true);
    expect(isWorkflowBusy(state({ status: "waiting_for_approval" }))).toBe(true);
    expect(isWorkflowBusy(state({ status: "completed" }))).toBe(false);
    expect(isWorkflowBusy(null)).toBe(false);
  });

  it("offers Run only for an open ticket with an idle workflow", () => {
    expect(canRunWorkflow({ status: "new" }, null)).toBe(true);
    expect(canRunWorkflow({ status: "new" }, state({ status: "running" }))).toBe(false);
    expect(canRunWorkflow({ status: "resolved" }, null)).toBe(false);
    expect(canRunWorkflow({ status: "closed" }, null)).toBe(false);
    expect(canRunWorkflow(null, null)).toBe(false);
  });
});
