"""P7-3 — customer output validation (N5, CLAUDE.md §9).

Covers:
- ``validate_customer_output`` rejects internal URLs, secrets (key-shaped
  tokens, credential assignments, connection strings, bearer tokens, AWS
  keys, card numbers) and another customer's email/reference;
- a failed validation is risk ``high`` (PLAN_PHASE Phase 7);
- a clean, correct reply passes with ``risk=None``;
- KB documentation placeholders (``sk-...-example``, ``<your-key>``) are not
  flagged, so article quotes stay shippable.
"""

from __future__ import annotations

from backend.app.core.guardrails import validate_customer_output

OWNER = "owner@example.com"
OTHER = "rival@othercorp.com"


class TestCleanOutput:
    def test_normal_reply_passes(self) -> None:
        reply = (
            "Hi Maya, thanks for reaching out. Your SSO sign-in issue was caused by an expired "
            "certificate in your IdP metadata. We have refreshed it on our side; please try "
            "signing in again and let us know if anything looks off."
        )
        result = validate_customer_output(reply, allowed_customers=(OWNER,))
        assert result.ok
        assert result.violations == ()
        assert result.risk is None

    def test_empty_reply_passes(self) -> None:
        assert validate_customer_output("").ok

    def test_none_reply_passes(self) -> None:
        assert validate_customer_output(None).ok  # type: ignore[arg-type]


class TestInternalUrls:
    def test_localhost_blocked(self) -> None:
        r = validate_customer_output("Check http://localhost:8000/admin for details.")
        assert not r.ok and "internal_url" in r.violations

    def test_internal_host_blocked(self) -> None:
        r = validate_customer_output("See https://admin.internal.clouddesk.io/tickets for context.")
        assert not r.ok and "internal_url" in r.violations

    def test_private_ip_blocked(self) -> None:
        r = validate_customer_output("The service runs on 10.1.4.22:5432 internally.")
        assert not r.ok and "internal_url" in r.violations

    def test_public_url_allowed(self) -> None:
        reply = "You can read the guide at https://status.clouddesk.com/incidents/sso."
        assert validate_customer_output(reply).ok


class TestSecrets:
    # Every token below is a SYNTHETIC fixture: the literal text "synthetic",
    # "TESTONLY", or AWS's documented EXAMPLE key. They exist only to prove
    # the guardrail's patterns match; none is a real credential.

    def test_api_key_shaped_token_blocked(self) -> None:
        # Synthetic fixture — "syntheticTESTONLY" marks it as fake (SEC003).
        r = validate_customer_output("Your API key is sk_live_syntheticTESTONLY0000 here.")
        assert not r.ok and "secret_token" in r.violations

    def test_credential_assignment_blocked(self) -> None:
        r = validate_customer_output("The config has api_key=abc123def456ghi789 set.")
        assert not r.ok and "secret_token" in r.violations or "credential_assignment" in r.violations

    def test_connection_string_blocked(self) -> None:
        r = validate_customer_output("Connect via postgresql://admin:hunter2@db:5432/clouddesk")
        assert not r.ok and "connection_string" in r.violations

    def test_bearer_token_blocked(self) -> None:
        r = validate_customer_output("Use Authorization: Bearer abcdefghijklmnopqrst.uvwx.z012345678")
        assert not r.ok and "bearer_token" in r.violations

    def test_aws_access_key_blocked(self) -> None:
        # Synthetic fixture: "AKIA" + 16 uppercase alphanumerics shaped like a
        # real AWS access-key ID, hand-made for this test — not a credential.
        r = validate_customer_output("Bucket creds: AKIAQ7PLM2V9W4X8Z3R6")
        assert not r.ok and "aws_access_key" in r.violations

    def test_card_number_blocked(self) -> None:
        r = validate_customer_output("We charged card 4111 1111 1111 1111 last month.")
        assert not r.ok and "card_number" in r.violations

    def test_kb_placeholder_not_flagged(self) -> None:
        reply = (
            "Create a key like sk_live_xxxx-example in the dashboard, stored as "
            "api_key=<your-key> in your environment. Example card 4111-1111-xxxx-xxxx."
        )
        r = validate_customer_output(reply)
        assert r.ok, r.violations


class TestOtherCustomerData:
    def test_other_customer_email_blocked(self) -> None:
        reply = f"I spoke with {OTHER} about the same outage yesterday."
        r = validate_customer_output(reply, allowed_customers=(OWNER,), forbidden_customers=(OTHER,))
        assert not r.ok and "other_customer_email" in r.violations

    def test_own_customer_email_allowed(self) -> None:
        reply = f"We sent the update to {OWNER} as well."
        r = validate_customer_output(reply, allowed_customers=(OWNER,), forbidden_customers=(OTHER,))
        assert r.ok, r.violations

    def test_other_customer_ticket_ref_blocked(self) -> None:
        reply = "Your issue matches CD-1006, another customer reported it."
        r = validate_customer_output(reply, forbidden_customers=("CD-1006",))
        assert not r.ok and "other_customer_ref" in r.violations

    def test_unknown_ref_without_forbidden_list_passes(self) -> None:
        assert validate_customer_output("Reference CD-9999 noted.").ok


class TestRiskHigh:
    def test_any_violation_sets_risk_high(self) -> None:
        # Synthetic fixture — "syntheticTESTONLY" marks it as fake (SEC003).
        r = validate_customer_output("Email admin.internal or use key sk_live_syntheticTESTONLY0000 now.")
        assert not r.ok
        assert r.risk == "high"

    def test_clean_reply_has_no_risk(self) -> None:
        assert validate_customer_output("All set — the quota was raised.").risk is None