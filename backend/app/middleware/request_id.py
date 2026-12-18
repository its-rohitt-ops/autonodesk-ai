"""Request-id middleware (N3).

Every response carries ``X-Request-ID`` so a client, a log line and a trace can
be tied together.  The middleware

* echoes a caller-supplied ``X-Request-ID`` when it is **safe**, otherwise it
  assigns a fresh UUID4.  "Safe" means a bounded length of characters that are
  unambiguously valid inside an HTTP header value — an inbound id is
  attacker-controlled text, so it is validated rather than trusted;
* binds the id to the logging context (``log_context``) so every log line
  emitted while handling the request carries ``request_id``;
* sets the header on the **response**, including error responses, because the
  header is written in ``BaseHTTPMiddleware``'s finally-path.

Middleware order (outermost last): CORS → RequestId → RateLimit → Audit.
CORS sits outside this middleware and ``expose_headers`` this one, so browser
clients can read it.
"""

from __future__ import annotations

import re
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.app.core.logging import log_context

HEADER_NAME = "X-Request-ID"

# An inbound id is untrusted input.  Accept only characters that cannot break
# out of a header value or carry control / non-ASCII bytes, and cap the length
# so a caller cannot inflate memory or log volume.
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._~-]{1,64}$")


def resolve_request_id(candidate: str | None) -> str:
    """Return the request id to use for this request.

    Echoes ``candidate`` when it matches :data:`_SAFE_REQUEST_ID_RE`; otherwise
    generates a new UUID4 string.
    """
    if candidate and _SAFE_REQUEST_ID_RE.match(candidate):
        return candidate
    return str(uuid.uuid4())


class RequestIdMiddleware:
    """ASGI middleware that assigns, binds and echoes ``X-Request-ID``."""

    def __init__(self, app: ASGIApp, header_name: str = HEADER_NAME) -> None:
        self.app = app
        self.header_name = header_name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = resolve_request_id(_header_value(scope, self.header_name))

        async def send_with_header(message: dict) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[self.header_name] = request_id
            await send(message)

        with log_context(request_id=request_id):
            await self.app(scope, receive, send_with_header)


def _header_value(scope: Scope, name: str) -> str | None:
    """Read a request header from an ASGI scope (case-insensitive)."""
    target = name.lower().encode("latin-1")
    for raw_name, raw_value in scope.get("headers", []):
        if raw_name.lower() == target:
            return raw_value.decode("latin-1")
    return None