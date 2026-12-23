"use client";

/**
 * P12-4 — read-only dashboard. Real aggregate cards come from
 * `/api/v1/dashboard/summary` (contract-only until P13); today the page
 * composes live data from the shipped routers: first tickets page,
 * pending approvals, and backend health.
 */
import Link from "next/link";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { Card, PageHeader } from "@/components/ui/card";
import { ErrorState, LoadingState, NetworkBanner } from "@/components/ui/states";

export default function DashboardPage() {
  const tickets = useFetch(() => api.listTickets({ page_size: 5 }));
  const approvals = useFetch(() => api.listApprovals());
  const health = useFetch(() => api.healthReady(), true);

  if (tickets.loading && approvals.loading) return <LoadingState label="Loading dashboard…" />;
  if (tickets.error && !tickets.data) return <ErrorState message={tickets.error} onRetry={tickets.refresh} />;

  const openTickets = tickets.data?.total ?? 0;
  const pendingApprovals = approvals.data?.total ?? 0;
  const active = tickets.data?.items ?? [];
  const dbCheck = health.data?.checks?.database;
  const backendUp = health.data?.status === "ok" && dbCheck?.status === "ok";

  return (
    <div>
      <PageHeader title="Dashboard" subtitle="Tickets, approvals and system health at a glance." />
      {tickets.networkError && <NetworkBanner onRetry={tickets.refresh} />}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card title="Tickets in system">
          <p className="text-2xl font-semibold">{openTickets}</p>
          <Link href="/tickets" className="text-sm font-medium text-accent hover:underline">
            View all tickets →
          </Link>
        </Card>
        <Card title="Pending approvals">
          <p className="text-2xl font-semibold">{pendingApprovals}</p>
          <p className="text-xs text-slate-500">Waiting on a human decision</p>
        </Card>
        <Card title="Backend health">
          <p className="text-2xl font-semibold">{backendUp ? "Healthy" : "Degraded"}</p>
          <p className="text-xs text-slate-500">
            {dbCheck?.detail ?? health.data?.status ?? "checking…"}
          </p>
        </Card>
        <Card title="Workflow">
          <p className="text-2xl font-semibold">12 steps</p>
          <p className="text-xs text-slate-500">Understand → … → Memory update</p>
        </Card>
      </div>

      <div className="mt-6">
        <Card title="Latest tickets">
          {active.length === 0 ? (
            <p className="text-sm text-slate-500">No tickets yet.</p>
          ) : (
            <ul className="divide-y divide-line">
              {active.map((ticket) => (
                <li key={ticket.id}>
                  <Link href={`/tickets/${ticket.id}`} className="flex items-baseline justify-between gap-4 py-2 hover:bg-slate-50">
                    <span className="text-sm">
                      <span className="font-medium">{ticket.ticket_number}</span> — {ticket.subject}
                    </span>
                    <span className="shrink-0 text-xs text-slate-500">{ticket.status.replace(/_/g, " ")}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
