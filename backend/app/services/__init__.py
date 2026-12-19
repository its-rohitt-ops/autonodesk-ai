"""Service layer: orchestrate repositories and the workflow (CLAUDE.md §4.2).

Services never talk HTTP. This package currently holds the demo bootstrap
(:mod:`backend.app.services.seed_service`); API services are added in Phase 4.
"""

from backend.app.services.seed_service import bootstrap_demo_data

__all__ = ["bootstrap_demo_data"]
