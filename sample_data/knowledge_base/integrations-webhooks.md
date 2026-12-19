---
title: "Integrations and Webhooks"
category: "integration"
tags: ["integration", "slack", "webhook", "notifications", "connectors"]
summary: "How CloudDesk integrations and webhooks work, why notifications stop without errors, and how to reconnect safely."
---

# Integrations and Webhooks

## Integration model

CloudDesk integrations (Slack, Teams, calendar, storage bridges) connect via
OAuth or webhooks. Each integration has:

- A **connection state** (connected, degraded, disconnected) shown under
  **Admin → Settings → Integrations**.
- A **delivery log** of every outbound event with its HTTP status.

An integration can show *connected* while deliveries fail: the OAuth grant is
valid, but the receiving endpoint may reject payloads (changed webhook secret,
endpoint down, channel deleted).

## Notifications stopped but no error

Reconnecting completes without error because OAuth succeeds; the failure is on
delivery. Check in order:

1. **Delivery log** — **Admin → Settings → Integrations → Delivery log**. A run
   of 4xx/5xx statuses points at the receiver, not CloudDesk.
2. **Signing secret rotation** — after an API key rotation the webhook signing
   secret refreshes (see the API rate-limits and keys article); consumers
   caching the old secret reject valid deliveries. Re-fetch the secret and
   redeploy the receiver.
3. **Channel or target changes** — a deleted Slack channel or renamed Teams
   target silently drops events; recreate or repoint the integration.

## Webhook payloads and retries

Webhook events are signed (`X-CloudDesk-Signature`) and retried with
exponential backoff for up to 24 hours. A receiver must answer 2xx within
10 seconds or the delivery is marked failed and retried. Consumers that do
signature verification should use the current secret; verification failures
are logged as 401 on your side, not ours.

## Safe reconnect procedure

1. Note the integration ID and its delivery-log tail.
2. Reconnect from the integration settings.
3. Trigger a test event from the integration page.
4. Confirm the event in the delivery log with a 2xx status.

If step 3 fails with no log entry, the outbound queue is stuck — open a ticket
with the integration ID and timestamps.