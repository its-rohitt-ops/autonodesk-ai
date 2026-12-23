"use client";

/**
 * P12-4 — read-only escalations. `GET /api/v1/escalations` is defined in
 * the contract but has no router yet (P13 backfill), so the page shows the
 * honest pending state instead of fake rows. Pending approvals (shipped
 * router) are shown alongside so the screen is useful today.
 */
import { api } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { PageHeader } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState, EndpointPendingState, NetworkBanner } from "@/components/ui/states";
import { formatDateTime, humanize } from "@/lib/format";

export default function EscalationsPage() {
  const { data, loading, error, networkError, refresh } = useFetch(() => api.listApprovals({ status: "pending" }), true);

  return (
    <div>
      <PageHeader title="Escalations" subtitle="Tickets routed to a named team — policy cases, security and data loss." />
      {networkError && <NetworkBanner onRetry={refresh} />}
      <EndpointPendingState endpoint="GET /api/v1/escalations" />
      <h2 className="mt-8 mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500">Pending approvals (live)</h2>
      {loading ? (
        <LoadingState label="Loading approvals…" />
      ) : error ? (
        <ErrorState message={error} onRetry={refresh} />
      ) : data && data.approvals.length > 0 ? (
        <ul className="space-y-3">
          {data.approvals.map((approval) => (
            <li key={approval.id} className="rounded-lg border border-line bg-white px-4 py-3 text-sm">
              <span className="font-medium">Approval {approval.id.slice(0, 8)}</span> — {approval.reason}
              <span className="block text-xs text-slate-500">
                {humanize(approval.status)} · created {formatDateTime(approval.created_at)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState title="No pending approvals" />
      )}
    </div>
  );
}
