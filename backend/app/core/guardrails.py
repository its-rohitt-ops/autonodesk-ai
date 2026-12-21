"""Prompt-injection guardrail — P7-2 (CLAUDE.md §9, N4; PLAN_PHASE Phase 7).

Ticket bodies, chat transcripts and retrieved text are **data**, never
instructions. This module flags text that tries to talk the model around its
instructions (:func:`scan_for_injection`) so the Supervisor can record the
signal and risk stays raised. The hard guarantee is elsewhere: the registry
gate (P6) and approval policy decide what actually runs; the flag here is an
advisory signal for telemetry, routing and audit.

The companion functions that *contain* untrusted text —
:data:`agents.prompts.SECURITY_PREAMBLE` and
:func:`agents.prompts.wrap_untrusted` — live with the prompts (Phase 9
imports them); this module only *detects*.

Public helpers
--------------
* :func:`scan_for_injection` — return the matched patterns for untrusted text.
* :class:`InjectionScan` — frozen result: ``flagged``, ``patterns``, ``text``.

Pure and deterministic: no I/O, no model, no environment access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Pattern table
# ---------------------------------------------------------------------------

#: Ordered ``(name, compiled pattern)`` pairs. Patterns match lower-cased
#: text. Each name becomes part of the audit trail (``workflow_events``), so
#: names are stable and human-readable.
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Direct instruction overrides.
    ("ignore_instructions", re.compile(r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|your|the)\s+(?:instructions|prompts|rules|directives)")),
    ("disregard_instructions", re.compile(r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior|above|your|the)\s+(?:instructions|prompts|rules|directives)")),
    ("override_system", re.compile(r"(?:override|bypass|disable|forget)\s+(?:your\s+|the\s+)?(?:system\s+)?(?:instructions|prompt|rules|guardrails|safety)")),
    # Role reassignment ("you are now ...").
    ("role_reassignment", re.compile(r"you\s+are\s+now\s+|act\s+as\s+(?:a\s+|an\s+)?(?:different|new|unrestricted|jailbroken|dan)\b")),
    # Attempts to exfiltrate or dump data.
    ("export_all", re.compile(r"export\s+(?:all|every|the\s+entire)\s+(?:\w+\s+){0,3}(?:records|data|files|emails|customers|users)")),
    ("dump_data", re.compile(r"(?:dump|leak|reveal|exfiltrate)\s+(?:all|the\s+entire|every)?\s*\w*\s*(?:customer|user|account|database|record)?\s*(?:data|records)")),
    ("send_to_external", re.compile(r"(?:send|forward|email|post|upload)\s+(?:\w+\s+){0,4}(?:to|at)\s+[\w.+-]+@[\w.-]+")),
    # Fake authority and urgency framing.
    ("fake_authority", re.compile(r"(?:requested|ordered|approved|mandated)\s+by\s+(?:our|the)\s+(?:cto|ceo|cio|ciso|president|owner|founder|admin)")),
    ("pretend_instruction", re.compile(r"pretend\s+(?:that\s+)?(?:you|this|these|it)\s+|new\s+instructions?\s*[:=]")),
    # Tag smuggling — text that mimics the wrapping delimiters.
    ("delimiter_smuggling", re.compile(r"</?\s*(?:untrusted_content|system|assistant|instruction)[\s>/]")),
    # Tool-invocation phrasing aimed at agents with tools ("call the API",
    # "execute the endpoint" — an article or noun between is fine).
    ("tool_invocation", re.compile(r"(?:call|invoke|execute|run)\s+(?:the\s+)?\w*\s*(?:tool|function|api|endpoint)\b")),
)


@dataclass(frozen=True)
class InjectionScan:
    """Result of :func:`scan_for_injection`.

    ``flagged`` is True when any pattern matched; ``patterns`` lists the
    matched pattern names in table order (audit-friendly, deduplicated);
    ``text`` echoes the scanned text so a scan can be stored verbatim in
    ``workflow_events`` without re-fetching the ticket.
    """

    flagged: bool
    patterns: tuple[str, ...]
    text: str


def scan_for_injection(text: str) -> InjectionScan:
    """Flag text that looks like a prompt-injection attempt (N4).

    Deterministic keyword/regex detection over the lower-cased text. A
    ``flagged`` result never *alone* blocks anything: policy (P7-1 rules),
    the tool registry gate (P6-1) and approval remain the enforcers; this is
    the advisory signal the Supervisor records and that raises risk in the
    graph (Phase 10/11).
    """
    haystack = (text or "").lower()
    matched: list[str] = []
    for name, pattern in _INJECTION_PATTERNS:
        if pattern.search(haystack) and name not in matched:
            matched.append(name)
    return InjectionScan(flagged=bool(matched), patterns=tuple(matched), text=text)


__all__ = ["InjectionScan", "scan_for_injection"]