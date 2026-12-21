"""Agent-side tools: registry, policy and the tool functions (CLAUDE.md §7.4).

``policy``     — which tools write, which need human approval (the policy half of F9).
``registry``   — ``ToolRegistry.execute`` is the ONLY execute path; unknown tools
                 require approval, timeouts are enforced, failures become
                 ``ToolResult(ok=False)``.
``support_tools`` — the five read-only tools (P6-2).
``write_tools``   — the write tools, two of them approval-gated (P6-3).

Importing this package registers every tool into the shared registry.
"""

from backend.app.tools.policy import ToolPolicy, default_policy
from backend.app.tools.registry import (
    ToolRegistry,
    ToolResult,
    get_tool_registry,
    reset_tool_registry,
)

__all__ = [
    "ToolPolicy",
    "ToolRegistry",
    "ToolResult",
    "default_policy",
    "get_tool_registry",
    "reset_tool_registry",
]