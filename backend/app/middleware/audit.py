"""Audit middleware (N6) — logs every state-changing request (P3-4).

The middleware captures:
* ``actor_id`` — from the JWT ``sub`` claim (when present).
* ``action`` — the HTTP method.
* ``resource_type`` — first segment of the URL path (e.g. ``tickets``).
* ``resource_id`` — second path segment (e.g. the ticket UUID).
* ``request_id`` — from ``X-Request-ID`` (set by ``RequestIdMiddleware``).
* ``status_code`` — the response status.
* ``details`` — ``{path, status_code, duration_ms}``.

Audit entries are written to the ``audit_logs`` table via the repository
(after the response is sent, to avoid adding latency).  The middleware
is placed **before** the app in the stack (outermost last:
CORS → RequestId → RateLimit → Audit), so it sees every request.
"""

from __future__ import annotations

import time

from starlette.types import ASGIApp, Receive, Scope, Send

from backend.app.middleware.request_id import HEADER_NAME, resolve_request_id


class AuditMiddleware:
    """ASGI middleware that writes an audit-log record for state-changing requests.

    In Phase 3 the audit record is logged (structured JSON) rather than written
    to the database, because the repository layer depends on an async session
    that may not be available at startup.  Phase 4+ will persist to the
    ``audit_logs`` table.
    """

    # HTTP methods that are considered state-changing for audit purposes.
    STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "UNKNOWN")
        path = scope.get("path", "/")

        # Extract actor from Authorization header (best-effort).
        actor_id = _extract_actor_id(scope)

        # Resolve request-id from the header already set by RequestIdMiddleware.
        request_id = resolve_request_id(
            _header_value(scope, HEADER_NAME)
        )

        start = time.monotonic()

        # Intercept the response to capture status_code.
        status_code_container: list[int] = [0]

        async def send_and_record(message: dict) -> None:
            if message["type"] == "http.response.start":
                status_code_container[0] = message.get("status", 0)
            await send(message)

        await self.app(scope, receive, send_and_record)

        status_code = status_code_container[0]

        # Only audit state-changing methods.
        if method.upper() not in self.STATE_CHANGING_METHODS:
            return

        duration_ms = round((time.monotonic() - start) * 1000, 2)

        # Phase 3: log the audit record.  Phase 4+ will persist to DB.
        resource_type = path.strip("/").split("/")[0] if path.strip("/") else "unknown"
        parts = path.strip("/").split("/")
        resource_id = parts[1] if len(parts) >= 2 else None

        # Use log_context so the audit line carries the request_id.
        import logging

        logger = logging.getLogger("audit")
        logger.info(
            "audit",
            extra={
                "actor_id": actor_id,
                "action": method,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "request_id": request_id,
                "status_code": status_code,
                "duration_ms": duration_ms,
                "path": path,
            },
        )


def _header_value(scope: Scope, name: str) -> str | None:
    """Read a request header from an ASGI scope (case-insensitive)."""
    target = name.lower().encode("latin-1")
    for raw_name, raw_value in scope.get("headers", []):
        if raw_name.lower() == target:
            return raw_value.decode("latin-1")
    return None


def _extract_actor_id(scope: Scope) -> str | None:
    """Extract the actor_id (``sub``) from a Bearer JWT in the Authorization header.

    Does not validate the token — the ``require_role`` dependency does that.
    This is best-effort for audit purposes; a forged token will be caught at
    the route level anyway.
    """
    import base64
    import json

    auth = _header_value(scope, "Authorization")
    if not auth or not auth.startswith("Bearer "):
        return None

    token = auth[7:]
    # Decode without verification to extract sub.
    parts = token.split(".")
    if len(parts) != 3:
        return None

    try:
        # Add padding in case base64url is missing it.
        payload_encoded = parts[1]
        padding = 4 - len(payload_encoded) % 4
        if padding != 4:
            payload_encoded += "=" * padding
        payload_bytes = base64.urlsafe_b64decode(payload_encoded)
        payload = json.loads(payload_bytes)
        return payload.get("sub")
    except (ValueError, KeyError, json.JSONDecodeError):
        return None


__all__ = ["AuditMiddleware"]