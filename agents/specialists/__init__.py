"""Specialist agents — Phase 9, P9-2 through P9-7 (CLAUDE.md §7.1).

Each module in this package implements one specialist agent that handles one
stage of the pipeline: Supervisor → Customer → Knowledge → Troubleshooting
→ Resolution → Escalation.  Every specialist returns its Pydantic model
(defined in ``backend.app.schemas.workflow``) through
``backend.app.core.llm.call_structured`` and calls tools only via
``get_tool_registry().execute(...)``.

No module here writes SQL directly, imports a provider SDK, or reaches
into the graph (CLAUDE.md §4.2 — layering rule).
"""

from agents.specialists.customer import CustomerAgent
from agents.specialists.escalation import EscalationAgent
from agents.specialists.knowledge import KnowledgeAgent
from agents.specialists.resolution import ResolutionAgent
from agents.specialists.supervisor import SupportSupervisorAgent
from agents.specialists.troubleshooting import TroubleshootingAgent

__all__ = [
    "CustomerAgent",
    "EscalationAgent",
    "KnowledgeAgent",
    "ResolutionAgent",
    "SupportSupervisorAgent",
    "TroubleshootingAgent",
]