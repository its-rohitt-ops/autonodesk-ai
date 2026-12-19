# Phase 3 — Identity and Request Guards (Explained Simply)

> This document is written so you can read it out loud to a non-technical audience
> and they will understand what we built in Phase 3.

---

## What is Phase 3 about?

Phase 3 is about **trust and safety**. Before anyone can use our support platform,
we need to answer three questions:

1. **Who are you?** (Identity — "Are you really the person you say you are?")
2. **How fast are you going?** (Rate limiting — "Are you flooding us with requests?")
3. **What did you do?** (Audit — "Can we prove what happened later?")

Think of it like a building: Phase 2 built the rooms (database tables). Phase 3
puts a **security desk** at the front door, a **turnstile** that counts how many
people enter, and a **sign-in book** that records who came and went.

---

## Piece 1 — The Security Badge (JWT and Roles)

**File:** `backend/app/core/security.py`

Imagine every user gets a **badge** when they sign in. This badge is a small
piece of data called a **JWT** (JSON Web Token). It has three parts:

- **Who** the person is (their ID and email).
- **What they can do** (their role: viewer, agent, or admin).
- **When it expires** (8 hours in our demo).

The badge is **signed** with a secret key, like a tamper-proof stamp. If someone
tries to change the badge (say, upgrade themselves from "viewer" to "admin"),
the signature won't match, and the system rejects it immediately.

### Roles

| Role | What they can do |
|------|-----------------|
| Viewer | Read everything, change nothing |
| Agent | Read + act on tickets, reply to customers |
| Admin | Everything an agent can do + system settings |

### The Guard (`require_role`)

Every protected door in the building has a guard. The guard checks:

1. Do you have a badge? (No badge → 401 "Unauthorized")
2. Is the badge valid and not expired? (Invalid → 401)
3. Is your role high enough for this room? (Too low → 403 "Forbidden")
4. Is your profile still active in our system? (Deactivated → 401)

If all four pass, you're in. This guard is reusable — we just attach it to any
route that needs protection.

---

## Piece 2 — The Demo Login (Auth Routes)

**File:** `backend/app/api/auth.py`

For demos and testing, we need a quick way to get a badge without a full
password system. We have two routes:

### `POST /api/v1/auth/demo-login`

- Only works when `DEMO_MODE=true` (safety: never available in production).
- You can say "I want to be admin" or "I want to be the viewer user" or just
  leave it empty (defaults to admin).
- We hand you a signed badge (JWT) that lasts 8 hours.
- No password needed — it's a demo shortcut.

### `GET /api/v1/auth/me`

- You show your badge.
- We check it's real, then tell you who you are.
- Useful for the frontend to display "Logged in as Sam Agent (agent)".

---

## Piece 3 — The Turnstile (Rate Limiting)

**File:** `backend/app/middleware/rate_limit.py`

Imagine a store that only lets 120 people in per minute. If you try to rush in
the 121st time, the turnstile stops you and says "come back in 60 seconds."

This is **rate limiting**. It prevents:

- A buggy script from hammering our API with thousands of requests.
- A bad actor from overwhelming the server (a "denial of service" attack).
- One noisy customer from slowing everyone else down.

### How it works

1. Every request carries the visitor's IP address (like their building's address).
2. We count how many requests that IP made in the last minute.
3. If the count is under 120 (our default limit), the request passes through.
4. If it's over 120, we send back a **429 Too Many Requests** response with a
   `Retry-After` header telling them when to come back.

### Where the counts live

In production, counts are stored in **Redis** (a super-fast in-memory database).
For demos and tests, we use **fakeredis** — a pretend Redis that lives in the
same process. Same code, no network needed. This means tests run offline, and
the demo works without installing Redis.

---

## Piece 4 — The Sign-In Book (Audit Logging)

**File:** `backend/app/middleware/audit.py`

Every time someone does something that **changes** data (creates, updates, or
deletes something), we write a line in an audit log. Think of it like a bank
teller's journal:

- **Who** did it (from their badge).
- **What** they did (the HTTP method: POST, PUT, PATCH, DELETE).
- **What** they touched (the resource, like "tickets" and ticket CD-1001).
- **When** it happened (timestamp).
- **How long** it took (duration in milliseconds).
- **Which request** it was (the request ID from Phase 1).

We do NOT log simple reads (GET requests) — nobody needs a journal entry for
"someone looked at a page."

### Why audit matters

- **Security:** If something goes wrong, we can trace exactly who did what.
- **Compliance:** Many regulations (GDPR, SOC 2) require audit trails.
- **Debugging:** When a customer says "nobody deleted my data," we can prove
  (or disprove) who touched it.

---

## How it all fits together

Here's the journey of a request through Phase 3:

```text
Request arrives
    ↓
[Request ID] — "Every request gets a tracking number" (Phase 1)
    ↓
[Rate Limit] — "Are you going too fast?" (429 if over limit)
    ↓
[Audit] — "If this is a change, record it" (fires after the response)
    ↓
[Auth Guard] — "Who are you? Do you have the right badge?" (401/403 if not)
    ↓
Route handler — the actual business logic runs
```

The middleware stack is like security checkpoints at an airport:
1. First, your boarding pass gets a tracking number (request ID).
2. Then, the line-counter checks you're not cutting (rate limit).
3. Then, the camera records you passing through (audit).
4. Finally, the gate agent checks your seat assignment (auth/role check).

---

## What Phase 3 gives us

| Before Phase 3 | After Phase 3 |
|----------------|---------------|
| Any request works, no identity needed | Every request must prove who it is |
| No limit on requests | 120 requests/minute per IP, with clear errors |
| No record of what happened | Every state change is logged with full details |
| No role distinction | Three roles with escalating permissions |

---

## Key numbers to remember

- **8 hours** — how long a demo badge (JWT) lasts.
- **120 requests/minute** — the default rate limit per IP.
- **3 roles** — viewer, agent, admin (viewer < agent < admin).
- **4 middleware** — CORS, Request ID, Rate Limit, Audit (in that order).
- **47 new tests** — covering all Phase 3 code (security, auth, rate limit, audit).

---

## One-sentence summary

Phase 3 added a **security layer** that verifies identity, limits abuse, and
records every action — so the platform is safe, auditable, and ready for real
users.