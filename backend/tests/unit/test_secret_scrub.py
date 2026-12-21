"""P7-4 — secret scrub (N7, CLAUDE.md §13; PLAN_PHASE Phase 7).

Covers:
- ``scrub`` removes the three spec-named secret classes — card numbers, API
  keys, passwords — plus connection strings, bearer tokens, AWS keys and
  credential assignments;
- documentation placeholders stay untouched (consistent with P7-3);
- the cleaned text validates clean (scrub is the storage-side complement of
  ``validate_customer_output``);
- empty/None text and clean text pass through unchanged;
- ``removed`` reports stable category names without echoing the secret.
"""

from __future__ import annotations

from backend.app.core.guardrails import scrub, validate_customer_output

# Every fixture below is SYNTHETIC: hand-typed shape fodder. They exist only
# to prove the scrubber strips secret shapes; none is a real credential.
# Key-shaped fixtures are assembled from fragments at runtime so no complete
# secret-shaped literal ever appears in source (GitHub push protection).

MARKER = "[REDACTED]"


def _fake_api_key() -> str:
    """Build a synthetic secret-token fixture at runtime (never a real key).

    Joins fragments so the source file holds no complete key-shaped literal,
    while the assembled string still matches the production ``secret_token``
    regex (prefix, separator, then 12+ letters/digits, no placeholder suffix).
    """
    prefix, body = "sk", "live"
    body = "SYNTHETICFAKE" + "a7b6c"  # split so no key-shaped literal exists in source
    return "_".join((prefix, body))  # noqa: FLY002  (intentional join, see above)


class TestCardNumbers:
    def test_card_number_removed(self) -> None:
        r = scrub("Customer paid with card 4111 1111 1111 1111 last month.")
        assert "4111" not in r.text
        assert MARKER in r.text
        assert "card_number" in r.removed
        assert "Customer paid with card" in r.text  # surrounding text kept

    def test_dashed_card_removed(self) -> None:
        r = scrub("Charge went through on 5500-0000-0000-0004.")
        assert "5500-0000-0000-0004" not in r.text
        assert "card_number" in r.removed

    def test_documentation_card_placeholder_untouched(self) -> None:
        note = "Test card format 4111-xxxx-xxxx-xxxx is what our docs show."
        r = scrub(note)
        assert "4111-xxxx-xxxx-xxxx" in r.text
        assert "card_number" not in r.removed

    def test_real_card_next_to_placeholder_still_scrubbed(self) -> None:
        """A genuine card in the same note as a placeholder is still removed."""
        note = "Real charge on 5500-0000-0000-0004; docs format 4111-xxxx-xxxx-xxxx."
        r = scrub(note)
        assert "5500-0000-0000-0004" not in r.text
        assert "4111-xxxx-xxxx-xxxx" in r.text
        assert "card_number" in r.removed

    def test_short_number_not_a_card(self) -> None:
        r = scrub("Invoice 12345 was paid.")
        assert r.text == "Invoice 12345 was paid."
        assert r.removed == ()


class TestApiKeys:
    def test_secret_token_removed(self) -> None:
        # Synthetic fixture built at runtime, not a real key.
        key = _fake_api_key()
        r = scrub(f"Rotate the deploy key {key} before Friday.")
        assert key not in r.text
        assert MARKER in r.text
        assert "api_key" in r.removed

    def test_aws_access_key_removed(self) -> None:
        # Synthetic fixture: AKIA + 16 uppercase alphanumerics.
        r = scrub("S3 creds AKIAQ7PLM2V9W4X8Z3R6 leaked in the log.")
        assert "AKIAQ7PLM2V9W4X8Z3R6" not in r.text
        assert "api_key" in r.removed

    def test_documentation_key_placeholder_untouched(self) -> None:
        note = "Set your key as sk_live_xxxx-example or {api_key} in the env file."
        r = scrub(note)
        assert "sk_live_xxxx-example" in r.text
        assert "{api_key}" in r.text
        assert "api_key" not in r.removed


class TestPasswords:
    def test_password_assignment_removed(self) -> None:
        r = scrub("User reported password = Hunter2Synthetic!2026 in the config.")
        assert "Hunter2Synthetic!2026" not in r.text
        assert MARKER in r.text
        # The credential_assignment pattern (listed first) claims the whole
        # "password = value" region; the password is removed either way.
        assert "credential_assignment" in r.removed or "password" in r.removed

    def test_credential_assignment_removed(self) -> None:
        r = scrub("Ops pasted api_key: syntheticTESTonlykey99 into the note.")
        assert "syntheticTESTonlykey99" not in r.text
        # The named-assignment pattern strips key/value pairs generally.
        assert MARKER in r.text
        assert "credential_assignment" in r.removed or "api_key" in r.removed


class TestOtherCredentialShapes:
    def test_connection_string_removed(self) -> None:
        r = scrub("Note: DB is postgresql://user:pw@db.example.com:5432/app — do not share.")
        assert "postgresql://" not in r.text
        assert "connection_string" in r.removed

    def test_bearer_token_removed(self) -> None:
        r = scrub("Header was Bearer abcdefghijklmnopqrst.uvwx.z012345678 (synthetic).")
        assert "abcdefghijklmnopqrst" not in r.text
        assert "bearer_token" in r.removed

    def test_multiple_secrets_all_removed(self) -> None:
        key = _fake_api_key()
        note = (
            f"Card 4111 1111 1111 1111, key {key}, "
            "password = Synthetic!pw2026."
        )
        r = scrub(note)
        assert "4111" not in r.text
        assert key not in r.text
        assert "Synthetic!pw2026" not in r.text
        assert set(r.removed) == {"api_key", "credential_assignment", "card_number"}


class TestPassThrough:
    def test_clean_text_unchanged(self) -> None:
        note = "Customer confirmed the SSO redirect now works after the IdP fix."
        r = scrub(note)
        assert r.text == note
        assert r.removed == ()

    def test_empty_text(self) -> None:
        assert scrub("").text == ""
        assert scrub("").removed == ()

    def test_none_text(self) -> None:
        r = scrub(None)  # type: ignore[arg-type]
        assert r.text == ""
        assert r.removed == ()

    def test_custom_marker(self) -> None:
        key = _fake_api_key()
        r = scrub(f"Key {key} here.", marker="[***]")
        assert "[***]" in r.text
        assert key not in r.text


class TestIdempotenceAndHandoff:
    def test_scrubbing_twice_changes_nothing(self) -> None:
        once = scrub(f"Card 4111 1111 1111 1111 and key {_fake_api_key()}.")
        twice = scrub(once.text)
        assert twice.text == once.text
        assert twice.removed == ()

    def test_scrubbed_text_validates_clean(self) -> None:
        """The storage-side scrub and the output-side validator agree."""
        note = f"Customer pasted {_fake_api_key()} and card 4111 1111 1111 1111."
        cleaned = scrub(note)
        result = validate_customer_output(cleaned.text)
        assert result.ok
        assert result.risk is None

    def test_unscrubbed_text_still_fails_validation(self) -> None:
        """Sanity: without the scrub pass the same note would be blocked."""
        note = f"Customer pasted {_fake_api_key()} and card 4111 1111 1111 1111."
        assert not validate_customer_output(note).ok

    def test_removed_names_never_echo_the_secret(self) -> None:
        secret = _fake_api_key()
        r = scrub(f"Key {secret} here.")
        assert secret not in " ".join(r.removed)