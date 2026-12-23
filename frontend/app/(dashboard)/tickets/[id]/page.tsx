"use client";

/**
 * P13 — ticket workflow screen (F12): the one screen an agent uses to run
 * the workflow, watch the 12 steps poll, decide on a pending approval, and
 * reply / ask for information / escalate. Layout and panels are pure
 * components (`components/tickets/`, `components/workflow/`); this page
 * owns the data hooks and the action handlers that refresh them.
 *
 * Polling: `workflow` and `events` re-fetch every 2 s (CLAUDE.md §11) and
 * keep the last good value on network failure (banner, not a blank page).
 * After an action the page refreshes the ticket, the workflow state and
 * the events so the screen never shows a stale picture.
 */
import { use } from "react";
import { api, storedUser } from "@/lib/api";
import { useFetch, usePolling } from "@/lib/hooks";
import { Card } from "@/components/ui/card";
import { ErrorState, LoadingState, NetworkBanner } from "@/components/ui/states";
import { WorkflowSteps } from "@/components/workflow/workflowSteps";
import { WorkflowDetails } from "@/components/workflow/workflowDetails";
import {
  CustomerMessageCard,
  CustomerPanel,
  EventsPanel,
  MessageThread,
  TicketHeader,
  UsagePanel,
} from "@/components/tickets/ticketDetailLayout";
import { TicketActions, type TicketActionHandlers } from "@/components/tickets/ticketActions";
import type { TicketDetail } from "@/lib/types";

export default function TicketDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const detail = useFetch(() => api.getTicket(id));
  const workflow = usePolling(() => api.getWorkflow(id), 2000, !detail.loading);
  const events = usePolling(() => api.getEvents(id), 2000, !detail.loading);
  const user = storedUser();

  const refreshAll = () => {
    detail.refresh();
    workflow.refresh();
    events.refresh();
  };

  const handlers: TicketActionHandlers = {
    onRun: async () => {
      await api.runTicket(id);
      refreshAll();
    },
    onDecide: async (approved, note) => {
      const requestId = workflow.data?.approval_request_id;
      if (!requestId) throw new Error("No pending approval to decide on");
      await api.decideApproval(requestId, approved, note || undefined);
      refreshAll();
    },
    onReply: async (body, internal) => {
      await api.reply(id, body, internal);
      refreshAll();
    },
    onRequestInfo: async (questions) => {
      await api.requestInfo(id, questions);
      refreshAll();
    },
    onEscalate: async (reason, priority) => {
      await api.escalateTicket(id, reason, priority);
      refreshAll();
    },
  };

  if (detail.loading) return <LoadingState label="Loading ticket…" />;
  if (detail.error && !detail.data) return <ErrorState message={detail.error} onRetry={detail.refresh} />;
  const ticket: TicketDetail | null = detail.data;
  if (!ticket) return <p className="text-sm text-slate-500">No ticket data.</p>;

  return (
    <div>
      <TicketHeader ticket={ticket} />
      {(workflow.networkError || events.networkError) && (
        <NetworkBanner onRetry={() => { workflow.refresh(); events.refresh(); }} />
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <CustomerMessageCard ticket={ticket} />
          <Card title="Workflow (12 steps)">
            {workflow.loading && !workflow.data ? (
              <LoadingState label="Waiting for workflow state…" />
            ) : (
              <WorkflowSteps state={workflow.data} />
            )}
          </Card>
          <WorkflowDetails state={workflow.data} />
          <MessageThread messages={ticket.messages} />
        </div>

        <div className="space-y-4">
          <CustomerPanel ticket={ticket} />
          <TicketActions ticket={ticket} workflow={workflow.data} user={user} handlers={handlers} />
          <EventsPanel events={events.data} />
          <UsagePanel state={workflow.data} />
        </div>
      </div>
    </div>
  );
}
