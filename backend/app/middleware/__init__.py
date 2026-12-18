"""ASGI middleware for the CloudDesk backend.

Order (outermost last): CORS → RequestId → RateLimit → Audit.  Only the request-id
middleware exists in Phase 1; rate limiting (N2) and audit (N6) arrive in Phase 3.
"""

from backend.app.middleware.request_id import (
    HEADER_NAME,
    RequestIdMiddleware,
    resolve_request_id,
)

__all__ = ["HEADER_NAME", "RequestIdMiddleware", "resolve_request_id"]