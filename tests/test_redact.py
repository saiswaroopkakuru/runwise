import pytest

from runwise.redact import REDACTED, Redactor

redact = Redactor()


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("password=hunter2 connecting", "hunter2"),
        ('api_key: "abc123def456"', "abc123def456"),
        ("Authorization: Bearer eyJabc.def.ghi-token", "eyJabc.def.ghi-token"),
        ("using key AKIAIOSFODNN7EXAMPLE for s3", "AKIAIOSFODNN7EXAMPLE"),
        ("dsn postgres://app:s3cr3t@db:5432/orders", "s3cr3t"),
        ("token sk-ant-api03-abcdefghijklmnopqrstuvwx", "sk-ant-api03-abcdefghijklmnopqrstuvwx"),
        ("notify oncall@example.com about it", "oncall@example.com"),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123 pushed", "ghp_abcdefghijklmnopqrstuvwxyz0123"),
    ],
)
def test_secrets_are_removed(raw: str, secret: str) -> None:
    out = redact(raw)
    assert secret not in out
    assert REDACTED in out


def test_ordinary_log_lines_are_untouched() -> None:
    line = "ERROR KeyError: 'PAYMENTS_API_URL' is not set (attempt 3 of 5)"
    assert redact(line) == line


def test_connection_string_keeps_user_and_host() -> None:
    assert redact("postgres://app:pw@db:5432/x") == f"postgres://app:{REDACTED}@db:5432/x"


def test_extra_patterns() -> None:
    custom = Redactor([r"ACCT-\d{6}"])
    assert custom("customer ACCT-123456 failed") == f"customer {REDACTED} failed"


def test_empty_string() -> None:
    assert redact("") == ""
