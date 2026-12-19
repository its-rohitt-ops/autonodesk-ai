---
title: "Service Status and Incident Communication"
category: "other"
tags: ["status", "incident", "outage", "maintenance", "notifications"]
summary: "Where to check CloudDesk service status, how incidents are announced, and what to include when reporting an issue that may be an outage."
---

# Service Status and Incident Communication

## Checking status

The status page lists every product surface (collaboration, file storage, API,
integrations, billing) with its current state: operational, degraded, or
partial outage. Historical incidents, including resolved ones, stay listed with
timeline and impact notes.

## Incident lifecycle

1. **Investigating** — abnormal error rates or latency detected or reported.
2. **Identified** — cause found; fix in progress.
3. **Monitoring** — fix deployed, watching metrics.
4. **Resolved** — normal operation restored; a summary follows within 5
   business days for customer-impacting incidents.

## Getting notified

Workspace admins subscribe to incident notices by email under
**Admin → Workspace → Notifications**. Ticket threads linked to an open
incident are updated automatically when the incident state changes, so agents
do not have to repeat answers during an outage.

## Reporting something that looks like an outage

Include: the affected surface, start time (UTC), the error text or codes, and
whether it affects one user or many. Many-users-at-once reports are matched
against active incidents first; if none matches, engineering triage starts the
same business day.

## During an outage

Support cannot fast-track individual accounts during a platform incident —
the fix applies to everyone at once. We keep the ticket updated with incident
progress and confirm resolution in the thread when the incident closes.