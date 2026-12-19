"""ASGI middleware for the CloudDesk backend.

Order (outermost last): CORS → RequestId → RateLimit → Audit.
Phase 3 adds rate limiting (N2) and audit (N6) middleware.
"""

from backend.app.middleware.audit import AuditMiddleware
from backend.app.middleware.rate_limit import RateLimitMiddleware
from backend.app.middleware.request_id import (
    HEADER_NAME,
    RequestIdMiddleware,
    resolve_request_id,
)

__all__ = [
    "HEADER_NAME",
    "AuditMiddleware",
    "RateLimitMiddleware",
    "RequestIdMiddleware",
    "resolve_request_id",
]