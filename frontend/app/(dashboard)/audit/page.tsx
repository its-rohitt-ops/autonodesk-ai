"use client";

/**
 * P12-4 — read-only audit log. `GET /api/v1/audit` is contract-only
 * until the P13 backend backfill; the page stays honest in the meantime.
 */
import { PageHeader } from "@/components/ui/card";
import { EndpointPendingState } from "@/components/ui/states";

export default function AuditPage() {
  return (
    <div>
      <PageHeader
        title="Audit log"
        subtitle="Every state-changing request the backend records — actor, action, resource and request id."
      />
      <EndpointPendingState endpoint="GET /api/v1/audit" />
    </div>
  );
}
