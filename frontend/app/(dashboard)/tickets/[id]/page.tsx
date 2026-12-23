"use client";

/**
 * P12-4 — read-only ticket detail. Polls `GET /tickets/{id}/workflow` and
 * `GET /tickets/{id}/events` every 2 s (CLAUDE.md §11) so a running
 * workflow's 12 steps advance live. Action controls are role-aware but
 * disabled in this phase — they land in Phase 14.
 */
import { use } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useFetch, usePolling } from "@/lib/hooks";
import { Card, PageHeader } from "@/components/ui/card";
import { ErrorState, LoadingState, NetworkBanner } from "@/components/ui/states";
import { CategoryPill, SeverityPill, StatusPill } from "@/components/ui/pill";
import { WorkflowSteps } from "@/components/workflow/workflowSteps";
import { formatDateTime, formatDurationMs, formatNumber } from "@/lib/format";
import type { TicketDetail } from "@/lib/types";

export default function TicketDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const detail = useFetch(() => api.getTicket(id));
  const workflow = usePolling(() => api.getWorkflow(id), 2000, !detail.loading);
  const events = usePolling(() => api.getEvents(id), 2000, !detail.loading);

  if (detail.loading) return <LoadingState label="Loading ticket…" />;
  if (detail.error && !detail.data) return <ErrorState message={detail.error} onRetry={detail.refresh} />;
  const ticket: TicketDetail | null = detail.data;
  if (!ticket) return <p className="text-sm text-slate-500">No ticket data.</p>;

  return (
    <div>
      <Link href="/tickets" className="text-sm font-medium text-accent hover:underline">← All tickets</Link>
      <div className="mt-2 flex flex-wrap items-baseline gap-3">
        <PageHeader title={`${ticket.ticket_number} — ${ticket.subject}`} />
      </div>
      <div className="mb-6 flex flex-wrap gap-2">
        <StatusPill status={ticket.status} />
        <SeverityPill severity={ticket.severity} />
        <CategoryPill category={ticket.category} />
        {ticket.escalation_required && (
          <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-800">Escalation required</span>
        )}
      </div>
      {(workflow.networkError || events.networkError) && <NetworkBanner onRetry={() => { workflow.refresh(); events.refresh(); }} />}

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card title="Customer message">
            <p className="text-sm whitespace-pre-wrap">{ticket.body}</p>
          </Card>
          <Card title="Workflow (12 steps)">
            {workflow.loading && !workflow.data ? (
              <LoadingState label="Waiting for workflow state…" />
            ) : (
              <WorkflowSteps state={workflow.data} />
            )}
          </Card>
          <Card title="Conversation">
            {ticket.messages.length === 0 ? (
              <p className="text-sm text-slate-500">No messages yet.</p>
            ) : (
              <ul className="space-y-3">
                {ticket.messages.map((m) => (
                  <li key={m.id} className="rounded-md border border-line bg-slate-50 px-3 py-2">
                    <p className="text-xs text-slate-500">
                      {m.author_name} · {formatDateTime(m.created_at)}{m.internal ? " · internal" : ""}
                    </p>
                    <p className="mt-1 text-sm whitespace-pre-wrap">{m.body}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div className="space-y-4">
          <Card title="Customer">
            <dl className="space-y-1 text-sm">
              <div className="flex justify-between"><dt className="text-slate-500">Name</dt><dd>{ticket.customer.name}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Email</dt><dd>{ticket.customer.email}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Plan</dt><dd>{ticket.customer.plan_name}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Created</dt><dd>{formatDateTime(ticket.created_at)}</dd></div>
            </dl>
          </Card>
          <Card title="Events">
            {events.loading && !events.data ? (
              <LoadingState label="Loading events…" />
            ) : events.data && events.data.length > 0 ? (
              <ul className="space-y-2 text-sm">
                {events.data.slice(-12).map((event) => (
                  <li key={event.id} className="border-b border-line pb-2 last:border-0">
                    <span className="font-medium">{event.event_type.replace(/_/g, " ")}</span>
                    {event.node && <span className="text-slate-500"> · {event.node}</span>}
                    <span className="block text-slate-500">{event.message}</span>
                    <span className="text-xs text-slate-400">{formatDateTime(event.created_at)}{event.duration_ms != null ? ` · ${formatDurationMs(event.duration_ms)}` : ""}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-slate-500">No events yet.</p>
            )}
          </Card>
          <Card title="Usage">
            <dl className="space-y-1 text-sm">
              <div className="flex justify-between"><dt className="text-slate-500">Tokens</dt><dd>{formatNumber(workflow.data?.token_usage.total_tokens)}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Estimated cost</dt><dd>{formatNumber(workflow.data?.token_usage.estimated_cost_usd, 2)}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Duration</dt><dd>{formatDurationMs(workflow.data?.duration_ms)}</dd></div>
            </dl>
          </Card>
        </div>
      </div>
    </div>
  );
}
