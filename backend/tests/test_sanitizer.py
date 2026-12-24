"""Kiểm thử đơn vị cho bộ lọc che mờ thông tin nhạy cảm (LogSanitizer)."""

import json

from app.ingestion.sanitizer import default_sanitizer


def test_mask_12_digit_id_and_unquoted_secret() -> None:
    raw = "Failed lookup id 001099012345 using password=MySecret123"
    res = default_sanitizer.sanitize(raw)
    assert "001099012345" not in res.sanitized_message
    assert "MySecret123" not in res.sanitized_message
    assert "<MASKED_ID_12>" in res.sanitized_message
    assert "<MASKED_SECRET>" in res.sanitized_message
    assert res.masked_count == 2


def test_mask_json_payload_preserves_valid_json() -> None:
    raw = '{"citizen_id": "001200012345", "password": "My(Secret)123}", "api_key": "sec_9988"}'
    res = default_sanitizer.sanitize(raw)
    parsed = json.loads(res.sanitized_message)
    assert parsed == {
        "citizen_id": "<MASKED_ID_12>",
        "password": "<MASKED_SECRET>",
        "api_key": "<MASKED_SECRET>",
    }
    assert res.masked_count == 3


def test_mask_jwt_and_opaque_bearer_tokens_without_double_count() -> None:
    jwt_res = default_sanitizer.sanitize("Auth header: Bearer eyJhbGci.eyJzdWIi.c2lnbmF0dXJl")
    assert jwt_res.sanitized_message == "Auth header: Bearer <MASKED_JWT>"
    assert jwt_res.masked_count == 1

    opaque_res = default_sanitizer.sanitize("Authorization: Bearer sk_live_987654321abcdef")
    assert opaque_res.sanitized_message == "Authorization: Bearer <MASKED_TOKEN>"
    assert opaque_res.masked_count == 1


def test_preserve_closing_parenthesis_and_uuid_trace_id() -> None:
    raw = (
        "PoolTimeout (token=my_secret_99) "
        "trace=550e8400-e29b-41d4-a716-446655440000 id=001200889911"
    )
    res = default_sanitizer.sanitize(raw)
    assert res.sanitized_message == (
        "PoolTimeout (token=<MASKED_SECRET>) "
        "trace=550e8400-e29b-41d4-a716-446655440000 id=<MASKED_ID_12>"
    )
    assert res.masked_count == 2


def test_mask_basic_auth_and_uri_passwords_idempotently() -> None:
    basic_raw = "Authorization: Basic dXNlcjpwYXNz Proxy-Authorization: Basic YWJjOjEyMw=="
    basic_res = default_sanitizer.sanitize(basic_raw)
    assert "dXNlcjpwYXNz" not in basic_res.sanitized_message
    assert "YWJjOjEyMw==" not in basic_res.sanitized_message
    assert basic_res.sanitized_message == (
        "Authorization: Basic <MASKED_BASIC_AUTH> Proxy-Authorization: Basic <MASKED_BASIC_AUTH>"
    )
    assert basic_res.masked_count == 2
    assert default_sanitizer.sanitize(basic_res.sanitized_message).masked_count == 0

    uri_raw = (
        "Connect jdbc:postgresql://ailog_admin:SuperSecret@localhost:5432/db "
        "and redis://:redisPass99@redis:6379/0 "
        "via https://internal.local:8443/api?user=ops@c06.vn"
    )
    uri_res = default_sanitizer.sanitize(uri_raw)
    assert "SuperSecret" not in uri_res.sanitized_message
    assert "redisPass99" not in uri_res.sanitized_message
    assert "jdbc:postgresql://ailog_admin:<MASKED_SECRET>@localhost:5432/db" in (
        uri_res.sanitized_message
    )
    assert "redis://:<MASKED_SECRET>@redis:6379/0" in uri_res.sanitized_message
    assert "https://internal.local:8443/api?user=ops@c06.vn" in uri_res.sanitized_message
    assert uri_res.masked_count == 2
    assert default_sanitizer.sanitize(uri_res.sanitized_message).masked_count == 0
