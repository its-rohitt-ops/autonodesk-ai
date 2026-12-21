"""API routers for the CloudDesk backend.

Phase 3: auth routes (demo-login, me).  Phase 4: tickets, customers.
Phase 5: knowledge search + admin reindex.
Phase 6+: workflows, approvals, escalations, agents, audit.
"""

from backend.app.api.auth import router as auth_router
from backend.app.api.customers import router as customers_router
from backend.app.api.knowledge import router as knowledge_router
from backend.app.api.tickets import router as tickets_router

__all__ = ["auth_router", "customers_router", "knowledge_router", "tickets_router"]