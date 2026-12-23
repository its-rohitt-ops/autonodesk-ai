/**
 * P13-2 — what the workflow found. Renders only the parts of WorkflowState
 * that exist so far (classification, severity reason, retrieved evidence,
 * diagnosis, resolution plan, planned actions) so the panel fills in as the
 * 12 steps poll through. The AI's proposed customer reply is shown here for
 * review — it never goes out until an agent sends it (F8/F9).
 */
import { Card } from "@/components/ui/card";
import { humanize, formatPercent } from "@/lib/format";
import type { ResolutionAction, WorkflowState } from "@/lib/types";

export function WorkflowDetails({ state }: { state: WorkflowState | null | undefined }) {
  if (!state || !state.classification && !state.diagnosis && !state.resolution_plan) {
    return (
      <Card title="Findings">
        <p className="text-sm text-slate-500">
          No findings yet. Run the workflow to classify, investigate and draft a resolution.
        </p>
      </Card>
    );
  }
  return (
    <Card title="Findings">
      <div className="space-y-4 text-sm">
        {state.classification && (
          <section>
            <h3 className="mb-1 font-semibold text-slate-700">Classification</h3>
            <p>{humanize(state.classification.category)} · {formatPercent(state.classification.confidence)} confidence</p>
            <p className="mt-1 text-slate-600">{state.classification.summary}</p>
            {state.severity_reason && <p className="mt-1 text-slate-600">Severity: {humanize(state.severity)} — {state.severity_reason}</p>}
          </section>
        )}
        {state.retrieved_docs.length > 0 && (
          <section>
            <h3 className="mb-1 font-semibold text-slate-700">Evidence</h3>
            <ul className="space-y-1">
              {state.retrieved_docs.slice(0, 5).map((doc) => (
                <li key={doc.id}>
                  <span className="font-medium">{doc.title}</span>
                  <span className="text-slate-500"> · {doc.source}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
        {state.diagnosis && (
          <section>
            <h3 className="mb-1 font-semibold text-slate-700">Diagnosis</h3>
            <p>{state.diagnosis.problem}</p>
            <ul className="mt-1 list-disc pl-5">
              {state.diagnosis.probable_causes.map((cause) => <li key={cause}>{cause}</li>)}
            </ul>
          </section>
        )}
        {state.resolution_plan && (
          <section>
            <h3 className="mb-1 font-semibold text-slate-700">Resolution plan</h3>
            <p>{state.resolution_plan.summary}</p>
            {state.resolution_plan.customer_response && (
              <div className="mt-2 rounded-md border border-line bg-slate-50 px-3 py-2">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Proposed customer reply</p>
                <p className="mt-1 whitespace-pre-wrap">{state.resolution_plan.customer_response}</p>
              </div>
            )}
          </section>
        )}
        {state.actions.length > 0 && (
          <section>
            <h3 className="mb-1 font-semibold text-slate-700">Planned actions</h3>
            <ul className="space-y-1">
              {state.actions.map((action) => (
                <li key={action.id}>
                  <span className="font-mono text-xs">{action.tool}</span>
                  <span className="text-slate-500"> · {humanize(action.status)}</span>
                  {action.requires_approval && <span className="text-orange-700"> · needs approval</span>}
                </li>
              ))}
            </ul>
          </section>
        )}
        {state.ticket_summary && (
          <section>
            <h3 className="mb-1 font-semibold text-slate-700">Summary</h3>
            <p className="text-slate-600">{state.ticket_summary}</p>
          </section>
        )}
      </div>
    </Card>
  );
}
