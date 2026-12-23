"use client";

/** P12-4 — read-only ticket list. Filters map 1:1 to `GET /api/v1/tickets`
 *  query params in `backend/app/api/tickets.py`. */
import { useState } from "react";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { PageHeader } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState, NetworkBanner } from "@/components/ui/states";
import { TicketTable } from "@/components/tickets/ticketTable";
import type { Category, Severity, TicketStatus } from "@/lib/types";

const STATUSES: Array<TicketStatus | ""> = ["", "new", "in_progress", "waiting_on_customer", "waiting_on_approval", "escalated", "resolved", "closed"];
const SEVERITIES: Array<Severity | ""> = ["", "low", "medium", "high", "critical"];
const CATEGORIES: Array<Category | ""> = ["", "login_issue", "billing", "api_failure", "workspace_permissions", "storage_quota", "integration", "feature_request", "account", "security", "other"];

const selectClass = "rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm";

export default function TicketsPage() {
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");

  const { data, loading, error, networkError, refresh } = useFetch(() =>
    api.listTickets({
      status: status || undefined,
      severity: severity || undefined,
      category: category || undefined,
      search: search || undefined,
      page_size: 25,
    }),
  );

  if (loading) return <LoadingState label="Loading tickets…" />;
  if (error && !data) return <ErrorState message={error} onRetry={refresh} />;

  return (
    <div>
      <PageHeader title="Tickets" subtitle="Filter by status, severity, category or search text." />
      {networkError && <NetworkBanner onRetry={refresh} />}
      <form
        className="mb-4 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          refresh();
        }}
      >
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} className={selectClass}>
          {STATUSES.map((s) => <option key={s || "all"} value={s}>{s ? s.replace(/_/g, " ") : "All statuses"}</option>)}
        </select>
        <select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value)} className={selectClass}>
          {SEVERITIES.map((s) => <option key={s || "all"} value={s}>{s || "All severities"}</option>)}
        </select>
        <select aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)} className={selectClass}>
          {CATEGORIES.map((c) => <option key={c || "all"} value={c}>{c ? c.replace(/_/g, " ") : "All categories"}</option>)}
        </select>
        <input
          aria-label="Search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search subject or number…"
          className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
        />
        <button type="submit" className="rounded-md bg-blue-700 px-3 py-1.5 text-sm font-medium text-white">Apply</button>
      </form>
      {data && data.items.length > 0 ? (
        <>
          <p className="mb-2 text-sm text-slate-500">{data.total} ticket{data.total === 1 ? "" : "s"}</p>
          <TicketTable tickets={data.items} />
        </>
      ) : (
        <EmptyState title="No tickets match">Try clearing a filter.</EmptyState>
      )}
    </div>
  );
}
