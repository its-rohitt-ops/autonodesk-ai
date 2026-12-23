"use client";

/**
 * P12-4 — read-only settings. `GET /api/v1/settings` is contract-only
 * until the P13 backend backfill. The two values that are knowable today
 * (build-time API URL, client-stored user) are shown live.
 */
import { PageHeader } from "@/components/ui/card";
import { EndpointPendingState } from "@/components/ui/states";
import { API_BASE, storedUser } from "@/lib/api";

export default function SettingsPage() {
  const user = storedUser();
  return (
    <div>
      <PageHeader title="Settings" subtitle="Read-only view of how this console is configured." />
      <dl className="mb-6 space-y-1 rounded-lg border border-line bg-white px-4 py-3 text-sm">
        <div className="flex justify-between"><dt className="text-slate-500">API base URL</dt><dd className="font-mono">{API_BASE}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Signed in as</dt><dd>{user?.email ?? "—"}</dd></div>
        <div className="flex justify-between"><dt className="text-slate-500">Role</dt><dd>{user?.role ?? "—"}</dd></div>
      </dl>
      <EndpointPendingState endpoint="GET /api/v1/settings" />
    </div>
  );
}
