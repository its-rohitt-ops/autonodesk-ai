/** Pure display formatters — no React, no network. Unit-tested in __tests__. */

/** `2026-12-19T09:00:00Z` → `19 Dec 2026, 09:00 UTC`; null/undefined → `—`. */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const isoDate = d.toISOString(); // YYYY-MM-DDTHH:MM:SS.sssZ (always UTC)
  const year = isoDate.slice(0, 4);
  const month = months[Number(isoDate.slice(5, 7)) - 1];
  const day = isoDate.slice(8, 10);
  return `${day} ${month} ${year}, ${isoDate.slice(11, 16)} UTC`;
}

/** `2026-12-19T09:00:00Z` → `19 Dec 2026`; null/undefined → `—`. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return formatDateTime(iso).split(",")[0];
}

/** `critical` → `Critical`; `waiting_on_approval` → `Waiting on approval`. */
export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  return value.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** 1234 → `1,234`; 1234.5 → `1,234.50`; null/undefined → `—`. */
export function formatNumber(value: number | null | undefined, decimals = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

/** 0.1234 → `$0.12`; null/undefined → `—`. */
export function formatCost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined || Number.isNaN(usd)) return "—";
  return `$${usd.toFixed(2)}`;
}

/** 4500 → `4.5s`; 250 → `250ms`; null/undefined → `—`. */
export function formatDurationMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`;
}

/** 0.86 → `86%`; null/undefined → `—`. */
export function formatPercent(fraction: number | null | undefined): string {
  if (fraction === null || fraction === undefined || Number.isNaN(fraction)) return "—";
  return `${Math.round(fraction * 100)}%`;
}
