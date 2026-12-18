"""Tests for backend/app/core/logging.py — P1-1 JSON logging."""

import io
import json
import logging
import sys

from backend.app.core.logging import (
    JsonFormatter,
    TextFormatter,
    _redact,
    get_current_request_id,
    get_current_workflow_id,
    log_context,
    scrub_message,
    setup_logging,
)

# Clearly designated TEST-ONLY values — fixtures for the redaction tests.
# These are not real credentials; they exist only so the test can assert
# that the formatter replaces them with "***".
TEST_PASSWORD_VALUE = "test-only-password-value"
TEST_API_KEY_VALUE = "test-only-api-key-value"
TEST_SECRET_IN_MESSAGE = "test-only-inline-secret-value"


class TestJsonFormatter:
    """JsonFormatter should emit valid JSON with required fields."""

    def test_basic_json_output(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="Hello, world",
            args=(),
            exc_info=None,
        )
        output = formatter.format(record)
        parsed = json.loads(output)

        assert parsed["level"] == "INFO"
        assert parsed["logger"] == "test.logger"
        assert parsed["message"] == "Hello, world"
        assert "timestamp" in parsed
        assert parsed["request_id"] is None
        assert parsed["workflow_id"] is None

    def test_json_with_extras(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.WARNING,
            pathname="test.py",
            lineno=1,
            msg="Something happened",
            args=(),
            exc_info=None,
        )
        record.ticket_id = "CD-1001"
        record.amount = 42.5
        output = formatter.format(record)
        parsed = json.loads(output)

        assert parsed["extras"]["ticket_id"] == "CD-1001"
        assert parsed["extras"]["amount"] == 42.5

    def test_json_with_request_id_in_context(self):
        formatter = JsonFormatter()
        with log_context(request_id="req-abc-123"):
            record = logging.LogRecord(
                name="test.logger",
                level=logging.INFO,
                pathname="test.py",
                lineno=1,
                msg="With request id",
                args=(),
                exc_info=None,
            )
            output = formatter.format(record)
            parsed = json.loads(output)

        assert parsed["request_id"] == "req-abc-123"
        assert parsed["workflow_id"] is None

    def test_json_with_workflow_id_in_context(self):
        formatter = JsonFormatter()
        with log_context(workflow_id="wf-xyz-789"):
            record = logging.LogRecord(
                name="test.logger",
                level=logging.INFO,
                pathname="test.py",
                lineno=1,
                msg="With workflow id",
                args=(),
                exc_info=None,
            )
            output = formatter.format(record)
            parsed = json.loads(output)

        assert parsed["workflow_id"] == "wf-xyz-789"
        assert parsed["request_id"] is None

    def test_json_with_both_context_ids(self):
        formatter = JsonFormatter()
        with log_context(request_id="req-1", workflow_id="wf-2"):
            record = logging.LogRecord(
                name="test.logger",
                level=logging.ERROR,
                pathname="test.py",
                lineno=1,
                msg="Both ids set",
                args=(),
                exc_info=None,
            )
            output = formatter.format(record)
            parsed = json.loads(output)

        assert parsed["request_id"] == "req-1"
        assert parsed["workflow_id"] == "wf-2"

    def test_json_redacts_secrets(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="Secret test",
            args=(),
            exc_info=None,
        )
        record.password = TEST_PASSWORD_VALUE
        record.api_key = TEST_API_KEY_VALUE
        record.safe_field = "visible"
        output = formatter.format(record)
        parsed = json.loads(output)

        assert parsed["extras"]["password"] == "***"
        assert parsed["extras"]["api_key"] == "***"
        assert parsed["extras"]["safe_field"] == "visible"


class TestTextFormatter:
    """TextFormatter should include request_id and workflow_id."""

    def test_text_format_output(self):
        formatter = TextFormatter(fmt="%(message)s")
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="Hello text",
            args=(),
            exc_info=None,
        )
        with log_context(request_id="req-txt"):
            output = formatter.format(record)

        assert "[req=req-txt]" in output
        assert "Hello text" in output


class TestLogContext:
    """log_context should set and reset context variables."""

    def test_sets_request_id(self):
        with log_context(request_id="req-test"):
            assert get_current_request_id() == "req-test"
        assert get_current_request_id() is None

    def test_sets_workflow_id(self):
        with log_context(workflow_id="wf-test"):
            assert get_current_workflow_id() == "wf-test"
        assert get_current_workflow_id() is None

    def test_nested_context(self):
        with log_context(request_id="outer"):
            assert get_current_request_id() == "outer"
            with log_context(request_id="inner"):
                assert get_current_request_id() == "inner"
            assert get_current_request_id() == "outer"

    def test_no_context_returns_none(self):
        assert get_current_request_id() is None
        assert get_current_workflow_id() is None


class TestRedact:
    """_redact should remove secret values from nested structures."""

    def test_redacts_password_key(self):
        assert _redact({"password": TEST_PASSWORD_VALUE})["password"] == "***"

    def test_redacts_api_key(self):
        assert _redact({"api_key": TEST_API_KEY_VALUE})["api_key"] == "***"

    def test_redacts_nested(self):
        data = {"config": {"password": TEST_PASSWORD_VALUE, "name": "visible"}}
        result = _redact(data)
        assert result["config"]["password"] == "***"
        assert result["config"]["name"] == "visible"

    def test_redacts_list_items(self):
        data = [{"password": "p1"}, {"password": "p2"}]
        result = _redact(data)
        assert result[0]["password"] == "***"
        assert result[1]["password"] == "***"

    def test_passes_through_plain_values(self):
        assert _redact("hello") == "hello"
        assert _redact(42) == 42


class TestScrubMessage:
    """scrub_message should redact secret=value pairs embedded in text.

    Regression tests for the P1-1 review: exception text and URL query
    strings can carry secrets that key-based redaction never sees.
    """

    def test_scrubs_equals_form(self):
        assert scrub_message(f"login failed password={TEST_PASSWORD_VALUE}") == (
            "login failed password=***"
        )

    def test_scrubs_colon_form(self):
        assert scrub_message(f"config api_key: {TEST_API_KEY_VALUE}") == "config api_key: ***"

    def test_scrubs_url_query_string(self):
        msg = f"GET /callback?token={TEST_API_KEY_VALUE}&page=2"
        assert scrub_message(msg) == "GET /callback?token=***"

    def test_case_insensitive_key(self):
        assert scrub_message(f"Token={TEST_PASSWORD_VALUE}") == "Token=***"

    def test_leaves_plain_text_unchanged(self):
        assert scrub_message("ticket CD-1001 classified as billing") == (
            "ticket CD-1001 classified as billing"
        )

    def test_json_formatter_scrubs_message(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.ERROR,
            pathname="test.py",
            lineno=1,
            msg=f"request failed api_key={TEST_SECRET_IN_MESSAGE}",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert TEST_SECRET_IN_MESSAGE not in parsed["message"]
        assert parsed["message"] == "request failed api_key=***"

    def test_json_formatter_scrubs_exception_text(self):
        formatter = JsonFormatter()
        try:
            raise ValueError(f"upstream rejected api_key={TEST_SECRET_IN_MESSAGE}")
        except ValueError:
            exc_info = sys.exc_info()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.ERROR,
            pathname="test.py",
            lineno=1,
            msg="boom",
            args=(),
            exc_info=exc_info,
        )
        parsed = json.loads(formatter.format(record))
        assert TEST_SECRET_IN_MESSAGE not in parsed["exception"]

    def test_text_formatter_scrubs_message(self):
        formatter = TextFormatter(fmt="%(message)s")
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg=f"connect failed password={TEST_PASSWORD_VALUE}",
            args=(),
            exc_info=None,
        )
        output = formatter.format(record)
        assert TEST_PASSWORD_VALUE not in output
        assert "password=***" in output


class TestSetupLogging:
    """setup_logging should configure the root logger."""

    def test_setup_json_format(self):
        setup_logging(level="DEBUG", fmt="json")
        root = logging.getLogger()
        assert root.level == logging.DEBUG
        assert len(root.handlers) >= 1
        # Should have a handler with JsonFormatter
        formatter_types = [type(h.formatter) for h in root.handlers if h.formatter]
        assert JsonFormatter in formatter_types

    def test_setup_text_format(self):
        setup_logging(level="WARNING", fmt="text")
        root = logging.getLogger()
        assert root.level == logging.WARNING
        formatter_types = [type(h.formatter) for h in root.handlers if h.formatter]
        assert TextFormatter in formatter_types

    def test_setup_clears_old_handlers(self):
        # Add a dummy handler
        root = logging.getLogger()
        dummy = logging.StreamHandler(io.StringIO())
        root.addHandler(dummy)
        initial_count = len(root.handlers)

        setup_logging(level="INFO", fmt="json")

        # The dummy should be removed
        assert dummy not in root.handlers
        # Only the new handler should remain
        assert len(root.handlers) < initial_count