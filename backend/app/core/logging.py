"""Structured JSON logging for the CloudDesk backend.

Usage::

    from backend.app.core.logging import setup_logging, log_context

    setup_logging()  # call once at startup

    with log_context(request_id="abc-123"):
        logger.info("Ticket created", extra={"ticket_id": "CD-1001"})

Every log line includes ``request_id`` and ``workflow_id`` (``null`` when unset),
plus any extras passed through ``extra={}``.  Secrets (API keys, JWT tokens,
passwords) are redacted before writing.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from typing import Any, Self

# ── Context variables ─────────────────────────────────────────────────────

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_workflow_id: ContextVar[str | None] = ContextVar("workflow_id", default=None)

# ── Secret redaction ──────────────────────────────────────────────────────

_SECRET_KEYS = frozenset(
    {
        "password",
        "secret",
        "api_key",
        "apikey",
        "token",
        "authorization",
        "jwt",
        "private_key",
    }
)


def _is_secret_key(key: str) -> bool:
    """Return True if the key name looks like a secret field."""
    key_lower = key.lower()
    return (
        key_lower in _SECRET_KEYS
        or "secret" in key_lower
        or "password" in key_lower
        or "api_key" in key_lower
        or "token" in key_lower
    )


def _redact(value: Any) -> Any:
    """Recursively redact secret-looking keys from a dict / list."""
    if isinstance(value, dict):
        return {
            k: "***" if _is_secret_key(k) else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


# ── Message scrubbing ─────────────────────────────────────────────────────

# Matches ``key=value`` / ``key: value`` pairs where the key looks secret.
_SECRET_VALUE_RE = re.compile(
    r"(?P<key>[\w.-]*(?:secret|password|passwd|pwd|api[_-]?key|apikey|token|authorization|credential)[\w.-]*)"
    r"(?P<sep>\s*[=:]\s*)"
    r"(?P<value>\S+)",
    re.IGNORECASE,
)


def scrub_message(message: str) -> str:
    """Redact ``secret=value`` style pairs from a free-text log message.

    Protects against values embedded in the message body itself (e.g. from
    exception text or URL query strings), which key-based redaction misses.
    """
    return _SECRET_VALUE_RE.sub(lambda m: f"{m.group('key')}{m.group('sep')}***", message)


# ── JSON formatter ────────────────────────────────────────────────────────


class JsonFormatter(logging.Formatter):
    """Emit each log record as a single JSON line.

    Standard logging fields (``asctime``, ``name``, ``levelname``, ``message``)
    are always present.  Context variables (``request_id``, ``workflow_id``)
    are injected automatically.  Any ``extra={}`` keys are merged in, with
    secrets redacted.
    """

    def format(self, record: logging.LogRecord) -> str:
        log_entry: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_message(record.getMessage()),
            "request_id": _request_id.get(),
            "workflow_id": _workflow_id.get(),
        }

        # Merge extras, redacting secrets
        extras = {}
        for key, value in record.__dict__.items():
            if key.startswith("_") or key in (
                "args",
                "asctime",
                "created",
                "exc_info",
                "exc_text",
                "filename",
                "funcName",
                "levelname",
                "levelno",
                "lineno",
                "module",
                "msecs",
                "message",
                "msg",
                "name",
                "pathname",
                "process",
                "processName",
                "relativeCreated",
                "stack_info",
                "taskName",
                "thread",
                "threadName",
            ):
                continue
            extras[key] = "***" if _is_secret_key(key) else _redact(value)

        if extras:
            log_entry["extras"] = extras

        # Include exception info if present
        if record.exc_info and record.exc_info[0] is not None:
            log_entry["exception"] = scrub_message(self.formatException(record.exc_info))

        return json.dumps(log_entry, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """Human-readable text formatter (for development)."""

    def format(self, record: logging.LogRecord) -> str:
        request_id = _request_id.get() or "-"
        workflow_id = _workflow_id.get() or "-"
        base = super().format(record)
        return f"[req={request_id}] [wf={workflow_id}] {scrub_message(base)}"


# ── Setup ─────────────────────────────────────────────────────────────────


def setup_logging(
    level: str = "INFO",
    fmt: str = "json",
) -> None:
    """Configure the root logger for the application.

    Call once at startup (from ``main.py``).

    Args:
        level: Log level (``DEBUG``, ``INFO``, ``WARNING``, ``ERROR``).
        fmt:   ``"json"`` for structured logs or ``"text"`` for development.
    """
    root = logging.getLogger()
    root.setLevel(level.upper())

    # Remove existing handlers to avoid duplicates on reload
    for handler in root.handlers[:]:
        root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level.upper())

    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            TextFormatter(
                fmt="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S",
            )
        )

    root.addHandler(handler)

    # Reduce noise from third-party libraries
    for noisy in ("uvicorn.access", "httpcore", "httpx", "openai", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger(__name__).info("Logging configured", extra={"format": fmt, "level": level})


# ── Context manager ───────────────────────────────────────────────────────


class log_context:
    """Context manager that sets ``request_id`` and/or ``workflow_id`` for the duration.

    Usage::

        with log_context(request_id="abc-123", workflow_id="wf-456"):
            logger.info("Processing request")
    """

    def __init__(
        self,
        request_id: str | None = None,
        workflow_id: str | None = None,
    ) -> None:
        self._request_id = request_id
        self._workflow_id = workflow_id
        self._request_token: Any = None
        self._workflow_token: Any = None

    def __enter__(self) -> Self:
        if self._request_id is not None:
            self._request_token = _request_id.set(self._request_id)
        if self._workflow_id is not None:
            self._workflow_token = _workflow_id.set(self._workflow_id)
        return self

    def __exit__(self, *args: object) -> None:
        if self._request_token is not None:
            _request_id.reset(self._request_token)
        if self._workflow_token is not None:
            _workflow_id.reset(self._workflow_token)


# ── Convenience getters ───────────────────────────────────────────────────


def get_current_request_id() -> str | None:
    """Return the current request_id from context, or None."""
    return _request_id.get()


def get_current_workflow_id() -> str | None:
    """Return the current workflow_id from context, or None."""
    return _workflow_id.get()