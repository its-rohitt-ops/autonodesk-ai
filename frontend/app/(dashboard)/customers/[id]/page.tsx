"use client";

/** P12-4 — read-only customer detail. `GET /api/v1/customers/{id}`. */
import { use } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { Card, PageHeader } from "@/components/ui/card";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { StatusPill } from "@/components/ui/pill";
import { formatDate, formatNumber, humanize } from "@/lib/format";

export default function CustomerDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data, loading, error, refresh } = useFetch(() => api.getCustomer(id));

  if (loading) return <LoadingState label="Loading customer…" />;
  if (error && !data) return <ErrorState message={error} onRetry={refresh} />;
  if (!data) return <p className="text-sm text-slate-500">No customer data.</p>;

  return (
    <div>
      <Link href="/customers" className="text-sm font-medium text-accent hover:underline">← All customers</Link>
      <PageHeader title={data.name} subtitle={`${data.email} · ${humanize(data.plan_name)} plan`} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Profile">
          <dl className="space-y-1 text-sm">
            <div className="flex justify-between"><dt className="text-slate-500">Company</dt><dd>{data.company ?? "—"}</dd></div>
            <div className="flex justify-between"><dt className="text-slate-500">Status</dt><dd>{humanize(data.status)}</dd></div>
            <div className="flex justify-between"><dt className="text-slate-500">Region</dt><dd>{data.region}</dd></div>
            <div className="flex justify-between"><dt className="text-slate-500">Lifetime value</dt><dd>${formatNumber(data.lifetime_value)}</dd></div>
            <div className="flex justify-between"><dt className="text-slate-500">Customer since</dt><dd>{formatDate(data.created_at)}</dd></div>
          </dl>
        </Card>
        {data.subscription && (
          <Card title="Subscription">
            <dl className="space-y-1 text-sm">
              <div className="flex justify-between"><dt className="text-slate-500">Plan</dt><dd>{humanize(data.subscription.plan)}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Seats</dt><dd>{data.subscription.seats}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">MRR</dt><dd>${formatNumber(data.subscription.mrr)}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Storage</dt><dd>{data.subscription.storage_used_gb} / {data.subscription.storage_quota_gb} GB</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">API rate limit</dt><dd>{formatNumber(data.subscription.api_rate_limit)}/min</dd></div>
            </dl>
          </Card>
        )}
        {data.workspace && (
          <Card title="Workspace">
            <dl className="space-y-1 text-sm">
              <div className="flex justify-between"><dt className="text-slate-500">Name</dt><dd>{data.workspace.name}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Members</dt><dd>{data.workspace.member_count}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">SSO</dt><dd>{data.workspace.sso_enabled ? "Enabled" : "Disabled"}</dd></div>
              <div className="flex justify-between"><dt className="text-slate-500">Integrations</dt><dd>{data.workspace.integrations.join(", ") || "None"}</dd></div>
            </dl>
          </Card>
        )}
        <Card title="Memory notes">
          {data.memory.length === 0 ? (
            <p className="text-sm text-slate-500">No memory notes yet.</p>
          ) : (
            <ul className="space-y-2 text-sm">
              {data.memory.map((note) => (
                <li key={note.id} className="border-b border-line pb-2 last:border-0">
                  <span className="text-xs text-slate-500">{humanize(note.memory_type)} · {formatDate(note.created_at)}</span>
                  <p>{note.content}</p>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Recent tickets">
          {data.tickets.length === 0 ? (
            <p className="text-sm text-slate-500">No tickets yet.</p>
          ) : (
            <ul className="divide-y divide-line">
              {data.tickets.map((ticket) => (
                <li key={ticket.id} className="flex items-baseline justify-between gap-4 py-2">
                  <Link href={`/tickets/${ticket.id}`} className="text-sm">
                    <span className="font-medium text-accent">{ticket.ticket_number}</span> — {ticket.subject}
                  </Link>
                  <StatusPill status={ticket.status} />
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
