# Phase 3 — Interview Q&A

> Questions an interviewer might ask about Phase 3 (Identity and Request Guards),
> with concise, accurate answers.

---

## Security & Authentication

### Q: Why did you choose JWT over server-side sessions?

**A:** JWT is **stateless** — the server doesn't need to store session data in
memory or a database. The token itself carries the user's identity and role,
signed with a secret key. This means:
- No session store to manage or scale.
- Works naturally with horizontal scaling (any server can verify any token).
- The token can be verified without a database round-trip (though we do check
  the profile is still active).

The tradeoff is that we can't revoke a token before it expires — but for an
8-hour demo token, that's acceptable. In production with Supabase Auth, we'd
use their refresh-token rotation for revocation.

### Q: What algorithm did you use for JWT and why?

**A:** **HS256** (HMAC with SHA-256). It's the simplest asymmetric option —
one shared secret signs and verifies. For a single-server deployment, this is
fine. If we had multiple services that need to verify tokens independently,
we'd switch to RS256 (asymmetric — one private key signs, many public keys
verify). But for v1, HS256 keeps the setup simple.

### Q: How does `require_role` prevent privilege escalation?

**A:** Three layers:
1. The JWT is signed — if someone modifies the `role` field, the signature
   breaks and we reject the token.
2. The role comparison uses a rank system (viewer=1, agent=2, admin=3). The
   route declares the *minimum* role needed; the user's role must be >= that.
3. Even with a valid token, we load the profile from the database and check
   it's still `active`. If an admin deactivates a user, their next request
   fails even with a valid token.

### Q: What happens when a token expires?

**A:** The JWT includes an `exp` (expiration) claim. PyJWT automatically
rejects expired tokens — `decode_access_token` raises an exception, and the
`require_role` dependency returns a 401. The client would need to re-authenticate
and get a fresh token.

---

## Rate Limiting

### Q: Why fixed-window rate limiting instead of sliding window or token bucket?

**A:** Fixed window is the **simplest to implement and reason about**. With
Redis's atomic `INCR`, it's one operation per request. The tradeoff is the
"boundary burst" problem (120 requests at second 59, then 120 at second 01),
but for a support platform handling ~100 requests/minute in normal operation,
this isn't a concern. We can upgrade to sliding window later without changing
the middleware interface.

### Q: What happens if Redis goes down?

**A:** Currently, if `get_redis()` can't connect, the rate-limit middleware
would raise an exception and the request would fail with a 500. In production,
we'd want a **fail-open** strategy: if Redis is unreachable, allow the request
through (better to allow than to block all users). This is a Phase 4+
improvement. For now, the demo uses fakeredis which can't go down.

### Q: Why rate-limit by IP and not by user/token?

**A:** IP-based rate limiting protects against **unauthenticated floods** —
attackers that haven't even logged in yet. Token-based limiting would only
protect authenticated users, leaving the login endpoint and health checks
exposed. We could add a second layer of per-user limiting later, but IP-based
is the first line of defense.

### Q: What's the `Retry-After` header for?

**A:** It tells the client how many seconds to wait before retrying. This is
the HTTP standard for 429 responses. A well-behaved client (or API consumer)
will respect it and not hammer the server immediately.

---

## Audit Logging

### Q: Why log only POST/PUT/PATCH/DELETE and not GET?

**A:** GET requests are **idempotent reads** — they don't change anything.
Logging every page view would create thousands of entries with no actionable
information. State-changing operations (create, update, delete) are what matter
for:
- Compliance (GDPR, SOC 2 require audit trails of data changes)
- Security (tracing who modified what)
- Debugging (reconstructing the sequence of changes)

### Q: How does the audit middleware know who made the request?

**A:** It decodes the JWT from the `Authorization` header **without verification**
(best-effort). This is intentional — the middleware runs before the route's
auth check, so the token might be invalid. We extract the `sub` claim (user ID)
for logging purposes. The **real** authentication happens at the route level via
`require_role`. The audit log is best-effort attribution, not a security check.

### Q: Where are audit logs stored?

**A:** Currently they're written to **structured JSON logs** (stdout). In
Phase 4+, we'll persist them to the `audit_logs` database table for querying
and compliance reporting. The log record fields map directly to the table
columns, so the migration is straightforward.

### Q: What if the request fails (500 error)?

**A:** The audit middleware records the status code **after** the response is
sent. So even failed requests are logged — with a 500 status code. This is
important for debugging: "who triggered the error that caused the outage?"

---

## Architecture & Design

### Q: Why middleware instead of putting auth/rate-limit logic in each route?

**A:** **DRY (Don't Repeat Yourself)** and **consistency**:
- Every route gets the same protection without boilerplate.
- New routes automatically inherit rate limiting and audit logging.
- Changing the rate limit or audit format is a one-file change, not 50 routes.
- The middleware stack is composable — we can add/remove layers without
  touching route code.

### Q: What's the middleware execution order and why?

**A:** CORS → RequestId → RateLimit → Audit (outermost to innermost).

1. **CORS first** — handle preflight OPTIONS before anything else.
2. **RequestId second** — every inner middleware needs the request ID for
   correlation.
3. **RateLimit third** — reject floods before spending time on audit/auth.
4. **Audit innermost** — closest to the route, so it measures actual processing
   time and sees the final status code.

### Q: How does the system work offline (no Redis, no real database)?

**A:** The **offline harness** in `conftest.py` sets:
- `USE_FAKE_REDIS=true` → `fakeredis.FakeRedis` (in-memory, no network)
- `LLM_PROVIDER=fake` → no LLM calls
- SQLite file-backed database → no PostgreSQL needed
- `DEMO_MODE=true` → demo-login route available

All 316 tests run in ~30 seconds with no external dependencies. This is
critical for CI/CD and for new developers — they can run the full test suite
without installing Redis, PostgreSQL, or an LLM API key.

### Q: What's the test coverage for Phase 3?

**A:** 54 new tests:
- `test_security.py` (24): token creation, decoding, expiry, role ranks,
  `require_role` with various scenarios.
- `test_auth.py` (13): demo-login, `/me` endpoint, error cases.
- `test_rate_limit.py` (7): Redis client fallback, counter logic, 429 response.
- `test_audit.py` (10): middleware behavior, actor extraction, resource parsing.

Total suite: 316 tests, all passing, deterministic (no network, no sleeps).

---

## Production Readiness

### Q: What would you change for production?

**A:** Three things:
1. **Real identity provider** — replace demo-login with Supabase Auth or
   Auth0. The JWT verification code stays the same; only the token-issuing
   endpoint changes.
2. **Fail-open rate limiting** — if Redis is down, allow requests through
   rather than blocking everyone. Add a circuit breaker.
3. **Persist audit logs** — write to the `audit_logs` table for compliance
   queries and long-term retention.

### Q: How would you scale this horizontally?

**A:** The current design already supports it:
- **Stateless JWT** — any server can verify any token.
- **Redis for rate limits** — shared state across workers.
- **No session affinity** — requests can go to any backend instance.

The only change needed is a load balancer in front of multiple FastAPI workers
(e.g., 4 uvicorns behind nginx). The middleware stack works identically on
each worker.

### Q: What about DDoS protection?

**A:** Rate limiting is one layer. For a full DDoS defense, we'd also need:
- A CDN/WAF (Cloudflare, AWS Shield) in front of the API.
- Connection-level limits (nginx `limit_conn`).
- Anomaly detection (flag IPs that exceed 10x the normal rate).

Phase 3 provides the **application-layer** defense. Network-layer defense is
infrastructure work (Phase 13+).