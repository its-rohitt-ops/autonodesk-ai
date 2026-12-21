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

Output validation (P7-3, N5) lives here too:
:func:`validate_customer_output` checks a drafted customer reply before it
is shown; a failed validation is defined as risk ``high`` (Phase 10/11).

Secret scrubbing (P7-4, N7) is the third piece:
:func:`scrub` removes card numbers, API keys, and passwords from text that
is about to be stored (memory notes, workflow events) — detection flags,
``scrub`` removes.

Public helpers
--------------
* :func:`scan_for_injection` — return the matched patterns for untrusted text.
* :class:`InjectionScan` — frozen result: ``flagged``, ``patterns``, ``text``.
* :func:`validate_customer_output` — block internal URLs, secrets, and
  another customer's data in a customer-facing reply.
* :class:`OutputValidation` — frozen result: ``ok``, ``violations``,
  ``risk`` (``"high"`` on any violation, ``None`` otherwise).
* :func:`scrub` — replace secrets (cards, API keys, passwords) in stored text.
* :class:`ScrubResult` — frozen result: ``text``, ``removed``.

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


# ---------------------------------------------------------------------------
# Output validation (P7-3, N5)
# ---------------------------------------------------------------------------

#: Internal hosts and URL shapes that must never reach a customer reply
#: (CLAUDE.md §9: "blocks internal URLs"). Hosts are CloudDesk-internal;
#: private ranges and localhost cover any operator-internal service.
_INTERNAL_HOSTS = re.compile(
    r"(?:https?://|www\.)?(?:localhost|\d{1,3}(?:\.\d{1,3}){3}"
    r"|(?:[\w-]+\.)*(?:internal|local|intranet|corp|lan|staging|dev)(?::\d+)?)"
    r"(?:/[\w./?%&=+-]*)?",
    re.IGNORECASE,
)

#: Private IPv4 ranges written as hostnames (10.x, 192.168.x, 172.16-31.x).
_PRIVATE_IP = re.compile(
    r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}"
    r"|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b"
)

#: Secret material that must never appear in a reply (CLAUDE.md §9, §13 N7):
#: key-shaped tokens, credential assignments, and connection strings.
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("credential_assignment", re.compile(r"(?:api[_\s-]?key|secret|password|passwd|token|credential)\s*[:=]\s*\S{6,}", re.IGNORECASE)),
    # "sk_live_..." and friends: prefix, separator, then a long run of
    # digits/letters that may include underscores (sk_live_9f8a...b0c).
    ("secret_token", re.compile(r"\b(?:sk|pk|api|key|tok|sess|ghp|gho|xox[baprs]|AKIA|AIza)[_\-][A-Za-z0-9_\-]{12,}")),
    ("connection_string", re.compile(r"(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://\S+", re.IGNORECASE)),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*", re.IGNORECASE)),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
)

#: A payment card (13-19 digits, optional spaces/dashes) — customer PII that
#: never belongs in a support reply.
_CARD_NUMBER = re.compile(r"\b(?:\d[ -]?){13,19}\b")

#: Placeholder *suffixes* that mark example values (checked at the end of the
#: matched token, so a real key that merely contains "test" is still caught).
_PLACEHOLDER_SUFFIX = re.compile(
    r"(?:[-_.]?(?:example|placeholder|sample|dummy|test|demo|your|mine|redacted|masked)"
    r"[-_.]?[A-Za-z0-9]*"
    r"|[-_.]?x{3,}[-_.A-Za-z0-9]*"
    r"|<[^>]+>|\{[^}]+\})$"
)


@dataclass(frozen=True)
class OutputValidation:
    """Result of :func:`validate_customer_output`.

    ``ok`` is True when no violation was found; ``violations`` lists the
    stable violation names (audit-friendly, deduplicated); ``risk`` is
    ``"high"`` when validation failed (PLAN_PHASE Phase 7: "that failure is
    defined as risk ``high``") and ``None`` otherwise, so the graph node can
    raise the run's risk directly from the result.
    """

    ok: bool
    violations: tuple[str, ...]
    risk: str | None


def _is_placeholder(match: re.Match[str]) -> bool:
    """True when the matched token is a documentation placeholder, not a real secret.

    Checked at the token's end (``sk_live_...-example``, ``4111-xxxx-xxxx``,
    ``<your-key>``, ``{api_key}``) so genuine keys that happen to contain a
    placeholder word in the middle are still flagged.
    """
    token = match.group(0)
    if "<" in token or "{" in token:
        return True
    return bool(_PLACEHOLDER_SUFFIX.search(token))


def validate_customer_output(
    reply: str,
    *,
    allowed_customers: tuple[str, ...] = (),
    forbidden_customers: tuple[str, ...] = (),
) -> OutputValidation:
    """Validate a drafted customer-facing reply before it is shown (N5).

    Blocks (CLAUDE.md §9): **internal URLs** (localhost, internal hosts,
    private IPs), **secrets** (key-shaped tokens, credential assignments,
    connection strings, bearer tokens, AWS keys, card numbers), and
    **another customer's data** — any email or customer reference that is
    not in ``allowed_customers`` (e.g. the ticket owner) while appearing in
    ``forbidden_customers`` (other customers' known identifiers).

    Deterministic and pure. ``reply`` must be the final text; the check runs
    again at send time in Phase 11 — this is the first gate. Any violation
    sets ``risk="high"``; the caller (Phase 10/11) blocks the reply or
    escalates instead of shipping it.
    """
    text = reply or ""
    violations: list[str] = []

    def add(name: str) -> None:
        if name not in violations:
            violations.append(name)

    # 1. Internal URLs and hosts.
    if _INTERNAL_HOSTS.search(text) or _PRIVATE_IP.search(text):
        add("internal_url")

    # 2. Secrets (key-shaped tokens and credential assignments).
    for name, pattern in _SECRET_PATTERNS:
        if any(not _is_placeholder(m) for m in pattern.finditer(text)):
            add(name)

    # 3. Card numbers — unless they are documentation placeholders.
    if any(not _is_placeholder(m) for m in _CARD_NUMBER.finditer(text)):
        add("card_number")

    # 4. Another customer's data.
    emails = {m.group(0).lower() for m in re.finditer(r"[\w.+-]+@[\w.-]+\.\w{2,}", text)}
    forbidden_emails = {e.lower() for e in forbidden_customers}
    if emails & (forbidden_emails - {e.lower() for e in allowed_customers}):
        add("other_customer_email")
    refs = {m.group(0) for m in re.finditer(r"\bCD-\d{4}\b", text)}
    forbidden_refs = {r for r in forbidden_customers if r.upper().startswith("CD-")}
    if refs & (forbidden_refs - {r.upper() for r in allowed_customers}):
        add("other_customer_ref")

    return OutputValidation(
        ok=not violations,
        violations=tuple(violations),
        risk="high" if violations else None,
    )


# ---------------------------------------------------------------------------
# Secret scrub (P7-4, N7)
# ---------------------------------------------------------------------------

#: Passwords written as assignments — the whole assignment is redacted.
_PASSWORD_ASSIGNMENT = re.compile(
    r"(?:password|passwd|pwd)\s*[:=]\s*[^\s,;]{6,}", re.IGNORECASE
)

#: Individual entries of ``_SECRET_PATTERNS`` used by :func:`scrub` (kept in
#: the same table so detection and scrubbing can never drift apart).
_SECRET_BY_NAME: dict[str, re.Pattern[str]] = {
    name: pattern for name, pattern in _SECRET_PATTERNS
}


@dataclass(frozen=True)
class ScrubResult:
    """Result of :func:`scrub`.

    ``text`` is the cleaned text with every secret replaced by a redaction
    marker; ``removed`` lists the stable category names that were stripped
    (audit-friendly, deduplicated) so the caller can record *that* a note
    contained secrets without ever storing the secrets.
    """

    text: str
    removed: tuple[str, ...]


def _redact(src: str, pattern: re.Pattern[str], marker: str) -> tuple[str, bool]:
    """Replace every non-placeholder match of ``pattern`` in ``src``.

    Returns the new text and whether anything was replaced. Placeholder
    exemption matches :func:`validate_customer_output` exactly, so what the
    validator would ship is never scrubbed away from documentation.
    """
    out: list[str] = []
    last = 0
    hit = False
    for m in pattern.finditer(src):
        if _is_placeholder(m):
            continue
        out.append(src[last : m.start()])
        out.append(marker)
        last = m.end()
        hit = True
    if not hit:
        return src, False
    out.append(src[last:])
    return "".join(out), True


def scrub(text: str, *, marker: str = "[REDACTED]") -> ScrubResult:
    """Remove secrets from text before it is stored (N7 — CLAUDE.md §13).

    Strips the three secret classes the spec names — **card numbers**,
    **API keys**, and **passwords** — plus the other credential shapes the
    validator knows (secret tokens, connection strings, bearer tokens, AWS
    access keys, credential assignments). Each match is replaced by
    ``marker``; documentation placeholders (``sk_live_...-example``,
    ``<your-key>``, ``4111-xxxx-xxxx``) are left untouched, exactly as in
    :func:`validate_customer_output`.

    Order matters: credential-shaped assignments first (most specific), then
    key-shaped tokens, then the generic card-number pattern last, so a long
    digit run inside an already-redacted token is never counted as a card and
    one secret is reported once, under its first (most specific) category.
    Deterministic and pure. Memory notes (Phase 8) and workflow events
    (Phase 10) pass every string through this before persisting, so a
    customer who pasted a key in a ticket can never leak it via memory.
    """
    src = text or ""
    removed: list[str] = []

    # Ordered (name, pattern) table: first category to match a region wins.
    ordered: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("credential_assignment", _SECRET_BY_NAME["credential_assignment"]),
        ("password", _PASSWORD_ASSIGNMENT),
        ("api_key", _SECRET_BY_NAME["secret_token"]),
        ("api_key", _SECRET_BY_NAME["aws_access_key"]),
        ("connection_string", _SECRET_BY_NAME["connection_string"]),
        ("bearer_token", _SECRET_BY_NAME["bearer_token"]),
        ("card_number", _CARD_NUMBER),
    )

    # Single pass: collect every non-placeholder match from every pattern,
    # then walk the text left to right claiming each region for the first
    # category that matched it (earliest match wins; ties go to the earlier
    # table entry). Overlapping later matches are skipped.
    candidates: list[tuple[int, int, str]] = []
    for name, pattern in ordered:
        for m in pattern.finditer(src):
            if not _is_placeholder(m):
                candidates.append((m.start(), m.end(), name))
    # Sort by start, then end, then table order (most specific category wins
    # when two matches start at the same position).
    name_index = {name: i for i, (name, _) in enumerate(ordered)}
    candidates.sort(key=lambda c: (c[0], c[1], name_index[c[2]]))

    parts: list[str] = []
    last = 0
    for start, end, name in candidates:
        if start < last:
            continue  # region already claimed by an earlier (more specific) match
        parts.append(src[last:start])
        parts.append(marker)
        last = end
        if name not in removed:
            removed.append(name)
    parts.append(src[last:])

    return ScrubResult(text="".join(parts), removed=tuple(removed))


__all__ = [
    "InjectionScan",
    "OutputValidation",
    "ScrubResult",
    "scan_for_injection",
    "scrub",
    "validate_customer_output",
]