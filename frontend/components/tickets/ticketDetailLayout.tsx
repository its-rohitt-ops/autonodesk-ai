/**
 * P13-1 — ticket detail layout. Pure presentation: header (number, subject,
 * status/severity/category pills), the customer-message card, the customer
 * side panel and the conversation thread. Data fetching and actions stay in
 * the page; this component renders only what it is given, so the same
 * layout serves the read-only and action-enabled states.
 */
import Link from "next/link";
import { Card, PageHeader } from "@/components/ui/card";
import { CategoryPill, SeverityPill, StatusPill } from "@/components/ui/pill";
import { formatDateTime, formatDurationMs, formatNumber } from "@/lib/format";
import type { TicketDetail, TicketMessage, WorkflowEvent, WorkflowState } from "@/lib/types";

export function TicketHeader({ ticket }: { ticket: TicketDetail }) {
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
    </div>
  );
}

/** The customer's original message, verbatim. */
export function CustomerMessageCard({ ticket }: { ticket: TicketDetail }) {
  return (
    <Card title="Customer message">
      <p className="text-sm whitespace-pre-wrap">{ticket.body}</p>
    </Card>
  );
}

/** Side panel: who the customer is, the ticket's context. */
export function CustomerPanel({ ticket }: { ticket: TicketDetail }) {
  return (
    <Card title="Customer">
      <dl className="space-y-1 text-sm">
        <div className="flex justify-between"><dt className="text-slate-500">Name</dt><dd>{ticket.customer.name}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Email</dt><dd>{ticket.customer.email}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Plan</dt><dd>{ticket.customer.plan_name}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Channel</dt><dd className="capitalize">{ticket.channel}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Created</dt><dd>{formatDateTime(ticket.created_at)}</dd></div>
        {ticket.assigned_to && (
          <div className="flex justify-between"><dt className="text-slate-500">Assigned to</dt><dd>{ticket.assigned_to}</dd></div>
        )}
      </dl>
    </Card>
  );
}

/**
 * The full conversation, oldest first (the API returns insertion order).
 * Internal notes are marked so an agent never mistakes them for a customer
 * reply; the AI's proposed reply is labelled by its author, not hidden.
 */
export function MessageThread({ messages }: { messages: TicketMessage[] }) {
  if (messages.length === 0) {
    return (
      <Card title="Conversation">
        <p className="text-sm text-slate-500">No messages yet.</p>
      </Card>
    );
  }
  return (
    <Card title="Conversation">
      <ul className="space-y-3">
        {messages.map((m) => (
          <li key={m.id} className="rounded-md border border-line bg-slate-50 px-3 py-2">
            <p className="text-xs text-slate-500">
              {m.author_name} · {formatDateTime(m.created_at)}{m.internal ? " · internal" : ""}
            </p>
            <p className="mt-1 text-sm whitespace-pre-wrap">{m.body}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Latest-run audit trail (F13): newest events last, capped for the panel. */
export function EventsPanel({ events }: { events: WorkflowEvent[] | null }) {
  return (
    <Card title="Events">
      {events && events.length > 0 ? (
        <ul className="space-y-2 text-sm">
          {events.slice(-12).map((event) => (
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
  );
}

/** Token and cost accounting for the latest run. */
export function UsagePanel({ state }: { state: WorkflowState | null | undefined }) {
  return (
    <Card title="Usage">
      <dl className="space-y-1 text-sm">
        <div className="flex justify-between"><dt className="text-slate-500">Tokens</dt><dd>{formatNumber(state?.token_usage.total_tokens)}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Estimated cost</dt><dd>{formatNumber(state?.token_usage.estimated_cost_usd, 2)}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Duration</dt><dd>{formatDurationMs(state?.duration_ms)}</dd></div>
      </dl>
    </Card>
  );
}
