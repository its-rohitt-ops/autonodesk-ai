import { deriveSteps, stepProgress } from "@/lib/workflowSteps";
import type { WorkflowState } from "@/lib/types";

const MARK: Record<string, string> = {
  done: "✓",
  active: "●",
  waiting: "⏸",
  pending: "○",
};

const MARK_CLASS: Record<string, string> = {
  done: "text-green-700",
  active: "text-blue-700",
  waiting: "text-orange-700",
  pending: "text-slate-400",
};

/** The 12-step workflow panel (CLAUDE.md §11). Derivation is pure — see lib/workflowSteps. */
export function WorkflowSteps({ state }: { state: WorkflowState | null | undefined }) {
  const steps = deriveSteps(state);
  const { done, total } = stepProgress(state);
  return (
    <div>
      <p className="mb-3 text-sm text-slate-500">
        {done} of {total} steps complete
        {state?.status && <span> · status: {state.status}</span>}
      </p>
      <ol className="space-y-1">
        {steps.map((step) => (
          <li key={step.id} className="flex items-baseline gap-2 text-sm">
            <span aria-hidden className={MARK_CLASS[step.state]}>{MARK[step.state]}</span>
            <span className={step.state === "pending" ? "text-slate-400" : "text-slate-800"}>
              {step.label}
            </span>
            {step.state === "waiting" && (
              <span className="text-xs font-medium text-orange-700">waiting for approval</span>
            )}
          </li>
        ))}
      </ol>
    </div>
  );
}
