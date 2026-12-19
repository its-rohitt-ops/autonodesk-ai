---
title: "API Rate Limits and 429 Errors"
category: "api_failure"
tags: ["api", "rate limit", "429", "backoff", "throttling", "sync"]
summary: "CloudDesk API rate limits per plan, why 429 responses happen, and how to design sync jobs that stay inside the budget."
---

# API Rate Limits and 429 Errors

## API keys and authentication

The API authenticates with `Authorization: Bearer <key>`. A 401 means the key
is missing, expired, revoked, or malformed; a 403 means it lacks permission
for that endpoint. Rotate keys without downtime: create the new key, deploy,
verify, then revoke the old one. If a key leaks, revoke it immediately and
report it as a security event (see the security incident article).

## The limits

| Plan | Requests per minute (per key) | Burst |
|---|---|---|
| Free | 20 | 40 |
| Pro | 60 | 120 |
| Business | 120 | 240 |
| Enterprise | 300 | 600 |

Limits are per API key, per minute, enforced with a sliding window. The burst
column is a short allowance above the steady rate; sustained traffic above the
per-minute figure gets 429 responses.

## Reading a 429 response

Every rate-limit response includes headers:

- `X-RateLimit-Limit` — your per-minute budget.
- `X-RateLimit-Remaining` — requests left in the current window.
- `Retry-After` — seconds to wait before the window resets.

A 429 means the client sent more requests than the budget allows. It is not a
server error, and retrying immediately just extends the rejection.

## Designing sync jobs correctly

1. **Read `X-RateLimit-Remaining`** and slow down before it reaches zero.
2. **Use exponential backoff with jitter** on 429: wait `Retry-After`, then
   retry; double the wait on each further 429 up to a cap.
3. **Batch operations.** One bulk endpoint call replaces many single-item
   calls; the API reference lists bulk variants for files, users, and events.
4. **Parallelize across keys, not within one.** Several keys multiply budget
   only if the workload is partitioned; hammering one key from ten threads
   exhausts it fastest.

## When 429s happen below your documented limit

A sudden change — a job that ran for months now failing — usually means a
platform change (gateway rollout, limit migration), not your code. Check the
status page and incident history; if a known incident window matches, we will
communicate the fix. If not, open a ticket with the request timestamps (UTC),
key ID prefix, and the headers from a rejected call.

## Raising your limit

Enterprise customers can request a higher per-key budget through their account
manager. Temporary raises for migration projects are reviewed case by case.