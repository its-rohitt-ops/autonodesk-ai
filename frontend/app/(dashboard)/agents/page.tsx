"use client";

/**
 * P12-4 — read-only agents overview. `GET /api/v1/agents` has no router
 * yet (P13 backfill). The page still documents the real 12-node graph so
 * the shape of the system is visible before the endpoint lands.
 */
import { PageHeader } from "@/components/ui/card";
import { EndpointPendingState } from "@/components/ui/states";
import { WORKFLOW_STEP_DEFS } from "@/lib/workflowSteps";

export default function AgentsPage() {
  return (
    <div>
      <PageHeader
        title="Agents"
        subtitle="Six specialist agents orchestrated by one LangGraph workflow. Per-run metrics land with GET /api/v1/agents."
      />
      <EndpointPendingState endpoint="GET /api/v1/agents" />
      <h2 className="mt-8 mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500">Workflow nodes (in order)</h2>
      <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-700">
        {WORKFLOW_STEP_DEFS.map((step) => (
          <li key={step.id}>
            <span className="font-medium">{step.label}</span>{" "}
            <code className="text-xs text-slate-500">{step.id}</code>
          </li>
        ))}
      </ol>
    </div>
  );
}
