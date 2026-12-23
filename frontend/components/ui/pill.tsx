import { cn } from "@/lib/cn";
import { humanize } from "@/lib/format";
import type { Severity, TicketStatus } from "@/lib/types";

const SEVERITY_STYLES: Record<Severity, string> = {
  low: "bg-slate-100 text-slate-700 ring-slate-300",
  medium: "bg-amber-100 text-amber-800 ring-amber-300",
  high: "bg-orange-100 text-orange-800 ring-orange-300",
  critical: "bg-red-100 text-red-800 ring-red-300",
};

const STATUS_STYLES: Record<TicketStatus, string> = {
  new: "bg-blue-100 text-blue-800 ring-blue-300",
  in_progress: "bg-indigo-100 text-indigo-800 ring-indigo-300",
  waiting_on_customer: "bg-amber-100 text-amber-800 ring-amber-300",
  waiting_on_approval: "bg-orange-100 text-orange-800 ring-orange-300",
  escalated: "bg-red-100 text-red-800 ring-red-300",
  resolved: "bg-green-100 text-green-800 ring-green-300",
  closed: "bg-slate-200 text-slate-700 ring-slate-300",
};

export function SeverityPill({ severity }: { severity: Severity | null | undefined }) {
  if (!severity) return <span className="text-slate-400">—</span>;
  return (
    <span
      data-testid="severity-pill"
      className={cn("inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset", SEVERITY_STYLES[severity])}
    >
      {humanize(severity)}
    </span>
  );
}

export function StatusPill({ status }: { status: TicketStatus | null | undefined }) {
  if (!status) return <span className="text-slate-400">—</span>;
  return (
    <span
      data-testid="status-pill"
      className={cn("inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset", STATUS_STYLES[status])}
    >
      {humanize(status)}
    </span>
  );
}

export function CategoryPill({ category }: { category: string | null | undefined }) {
  if (!category) return <span className="text-slate-400">—</span>;
  return (
    <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700 ring-1 ring-inset ring-slate-300">
      {humanize(category)}
    </span>
  );
}
