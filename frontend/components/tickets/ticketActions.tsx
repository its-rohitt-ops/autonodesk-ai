/**
 * P13-3 — the human half of F12. Every control lives in one place so the
 * role rules are visible at a glance:
 *   - a viewer sees every control disabled (backend would 403 anyway);
 *   - Approve / Reject render only while `approval_status` is `pending`
 *     and use `approval_request_id` from the polled workflow state;
 *   - Run disables while the graph is queued/running/paused (backend 409);
 *   - each form validates locally against the service rules (blank body,
 *     1–10 questions, non-blank reason) before a request is made.
 *
 * Forms submit through `onAction`, which performs the API call and refreshes
 * the ticket + workflow polls; this component only owns field state and
 * per-form busy/error state.
 */
"use client";

import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { canDecideApproval, canRunWorkflow } from "@/lib/workflowSteps";
import type { User, WorkflowState } from "@/lib/types";

export type TicketActionResult = "run" | "approve" | "reject" | "reply" | "request-info" | "escalate";

export interface TicketActionHandlers {
  onRun: () => Promise<void>;
  onDecide: (approved: boolean, note: string) => Promise<void>;
  onReply: (body: string, internal: boolean) => Promise<void>;
  onRequestInfo: (questions: string[]) => Promise<void>;
  onEscalate: (reason: string, priority: "normal" | "urgent") => Promise<void>;
}

const VIEWER_TITLE = "Agents only — a viewer cannot make changes";

function useBusy() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

function ActionError({ error }: { error: string | null }) {
  return error ? (
    <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>
  ) : null;
}

const inputClass =
  "w-full rounded-md border border-line px-3 py-2 text-sm shadow-sm focus:border-blue-600 focus:outline-none focus:ring-1 focus:ring-blue-600 disabled:bg-slate-50 disabled:text-slate-400";
const labelClass = "mb-1 block text-sm font-medium text-slate-700";

export function TicketActions({
  ticket,
  workflow,
  user,
  handlers,
}: {
  ticket: { status: string };
  workflow: WorkflowState | null | undefined;
  user: User | null;
  handlers: TicketActionHandlers;
}) {
  const canAct = user?.role === "agent" || user?.role === "admin";
  const run = useBusy();
  const decide = useBusy();
  const reply = useBusy();
  const info = useBusy();
  const escalate = useBusy();

  const runDisabled = !canAct || run.busy || !canRunWorkflow(ticket, workflow);

  return (
    <div className="space-y-4">
      {/* Run the workflow */}
      <Card title="Workflow">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary" disabled={runDisabled} title={!canAct ? VIEWER_TITLE : undefined}
            onClick={() => run.run(handlers.onRun)}>
            Run AI workflow
          </Button>
          {!canAct && <span className="text-sm text-slate-500">Read-only for viewers</span>}
          {runDisabled && canAct && <span className="text-sm text-slate-500">Workflow in progress</span>}
        </div>
        <ActionError error={run.error} />
      </Card>

      {/* Approve / reject, only while an approval is pending */}
      {canDecideApproval(workflow) && (
        <ApprovalForm canAct={canAct} busy={decide.busy} error={decide.error}
          onDecide={(approved, note) => decide.run(() => handlers.onDecide(approved, note))} />
      )}

      {/* Reply to the customer */}
      <ReplyForm canAct={canAct} busy={reply.busy} error={reply.error}
        onReply={(body, internal) => reply.run(() => handlers.onReply(body, internal))} />

      {/* Ask the customer for more information */}
      <RequestInfoForm canAct={canAct} busy={info.busy} error={info.error}
        onRequestInfo={(questions) => info.run(() => handlers.onRequestInfo(questions))} />

      {/* Hand off to a human team */}
      <EscalateForm canAct={canAct} busy={escalate.busy} error={escalate.error}
        onEscalate={(reason, priority) => escalate.run(() => handlers.onEscalate(reason, priority))} />
    </div>
  );
}

function ApprovalForm({ canAct, busy, error, onDecide }: {
  canAct: boolean;
  busy: boolean;
  error: string | null;
  onDecide: (approved: boolean, note: string) => void;
}) {
  const [note, setNote] = useState("");
  return (
    <Card title="Approval needed">
      <p className="mb-3 text-sm text-slate-600">
        The workflow paused on a consequential action. Decide whether to let it continue.
      </p>
      <form
        onSubmit={(e: FormEvent) => { e.preventDefault(); onDecide(true, note.trim()); setNote(""); }}
        className="space-y-3"
      >
        <div>
          <label className={labelClass} htmlFor="approval-note">Decision note (optional)</label>
          <textarea id="approval-note" value={note} onChange={(e) => setNote(e.target.value)}
            disabled={!canAct || busy} rows={2} className={inputClass}
            placeholder="Why this decision?" />
        </div>
        <div className="flex gap-2">
          <Button variant="primary" type="submit" disabled={!canAct || busy} title={!canAct ? VIEWER_TITLE : undefined}>
            Approve
          </Button>
          <Button variant="danger" disabled={!canAct || busy} title={!canAct ? VIEWER_TITLE : undefined}
            onClick={() => onDecide(false, note.trim())}>
            Reject
          </Button>
        </div>
      </form>
      <ActionError error={error} />
    </Card>
  );
}

function ReplyForm({ canAct, busy, error, onReply }: {
  canAct: boolean;
  busy: boolean;
  error: string | null;
  onReply: (body: string, internal: boolean) => void;
}) {
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const valid = body.trim().length > 0;
  return (
    <Card title="Reply to customer">
      <form
        onSubmit={(e: FormEvent) => { e.preventDefault(); onReply(body.trim(), internal); setBody(""); }}
        className="space-y-3"
      >
        <div>
          <label className={labelClass} htmlFor="reply-body">Message</label>
          <textarea id="reply-body" value={body} onChange={(e) => setBody(e.target.value)}
            disabled={!canAct || busy} rows={4} className={inputClass}
            placeholder="Final reply, edited by you before it goes out…" />
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)}
            disabled={!canAct || busy} />
          Internal note (not sent to the customer)
        </label>
        <Button variant="primary" type="submit" disabled={!canAct || busy || !valid}
          title={!canAct ? VIEWER_TITLE : undefined}>
          Send reply
        </Button>
      </form>
      <ActionError error={error} />
    </Card>
  );
}

function RequestInfoForm({ canAct, busy, error, onRequestInfo }: {
  canAct: boolean;
  busy: boolean;
  error: string | null;
  onRequestInfo: (questions: string[]) => void;
}) {
  const [draft, setDraft] = useState("");
  const questions = draft.split("\n").map((q) => q.trim()).filter(Boolean);
  const valid = questions.length >= 1 && questions.length <= 10;
  return (
    <Card title="Request information">
      <p className="mb-3 text-sm text-slate-600">
        One question per line (1–10). The ticket moves to “waiting on customer”.
      </p>
      <form
        onSubmit={(e: FormEvent) => { e.preventDefault(); onRequestInfo(questions); setDraft(""); }}
        className="space-y-3"
      >
        <div>
          <label className={labelClass} htmlFor="info-questions">Questions</label>
          <textarea id="info-questions" value={draft} onChange={(e) => setDraft(e.target.value)}
            disabled={!canAct || busy} rows={3} className={inputClass}
            placeholder={"Which browser are you using?\nDid this start after the last update?"} />
        </div>
        <Button variant="secondary" type="submit" disabled={!canAct || busy || !valid}
          title={!canAct ? VIEWER_TITLE : undefined}>
          Send request
        </Button>
      </form>
      <ActionError error={error} />
    </Card>
  );
}

function EscalateForm({ canAct, busy, error, onEscalate }: {
  canAct: boolean;
  busy: boolean;
  error: string | null;
  onEscalate: (reason: string, priority: "normal" | "urgent") => void;
}) {
  const [reason, setReason] = useState("");
  const [priority, setPriority] = useState<"normal" | "urgent">("normal");
  const valid = reason.trim().length > 0;
  return (
    <Card title="Escalate">
      <form
        onSubmit={(e: FormEvent) => { e.preventDefault(); onEscalate(reason.trim(), priority); setReason(""); }}
        className="space-y-3"
      >
        <div>
          <label className={labelClass} htmlFor="escalate-reason">Reason</label>
          <textarea id="escalate-reason" value={reason} onChange={(e) => setReason(e.target.value)}
            disabled={!canAct || busy} rows={3} className={inputClass}
            placeholder="Why does this need a human team?" />
        </div>
        <div>
          <label className={labelClass} htmlFor="escalate-priority">Priority</label>
          <select id="escalate-priority" value={priority}
            onChange={(e) => setPriority(e.target.value as "normal" | "urgent")}
            disabled={!canAct || busy} className={inputClass}>
            <option value="normal">Normal</option>
            <option value="urgent">Urgent</option>
          </select>
        </div>
        <Button variant="danger" type="submit" disabled={!canAct || busy || !valid}
          title={!canAct ? VIEWER_TITLE : undefined}>
          Escalate to support-escalations
        </Button>
      </form>
      <ActionError error={error} />
    </Card>
  );
}
