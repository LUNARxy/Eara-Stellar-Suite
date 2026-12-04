"""Allowlisted request logging (OpenSpec 7.3)."""

import json
import logging
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _records(caplog):
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "eara.request"
    ]


def test_request_log_has_only_allowlisted_fields(client, caplog):
    with caplog.at_level(logging.INFO, logger="eara.request"):
        response = client.get("/v1/private/invest/list")

    assert response.status_code == 401
    records = _records(caplog)
    assert records
    record = records[-1]
    assert set(record) == {
        "request_id",
        "method",
        "path",
        "status",
        "latency_ms",
        "user_id",
        "error_code",
    }
    assert record["method"] == "GET"
    assert record["path"] == "/v1/private/invest/list"
    assert record["status"] == 401
    assert record["error_code"]


def test_request_logger_emits_after_app_startup_without_caplog_level(client, caplog):
    """The app configures its own loggers; raising caplog's level is not needed.

    This is the regression test for the access log being created but never
    emitted: with the application loggers left at the root logger's WARNING
    level, an INFO record is dropped before any handler sees it.
    """
    response = client.get("/v1/private/invest/list")
    assert response.status_code == 401

    records = [record for record in caplog.records if record.name == "eara.request"]
    assert records, (
        "eara.request emitted nothing: the application loggers are still at the "
        "root logger's WARNING level (configure_logging must run at startup)"
    )
    payload = json.loads(records[-1].getMessage())
    assert set(payload) == {
        "request_id",
        "method",
        "path",
        "status",
        "latency_ms",
        "user_id",
        "error_code",
    }
    assert payload["path"] == "/v1/private/invest/list"
    assert payload["status"] == 401


def test_configure_logging_does_not_stack_handlers():
    """Repeated startup (reload, test client) must not add a second handler."""
    from api.v1.logging_config import _HANDLER_MARKER, configure_logging

    logger = logging.getLogger("eara")
    configure_logging()
    configure_logging()

    marked = [
        handler
        for handler in logger.handlers
        if getattr(handler, _HANDLER_MARKER, False)
    ]
    assert len(marked) == 1


def test_uvicorn_does_not_duplicate_the_request_log():
    """The server must not log its own access line (it leaks the query string)."""
    dev = (REPO_ROOT / "docker" / "backend.Dockerfile").read_text(encoding="utf-8")
    prod = (REPO_ROOT / "docker" / "backend.prod.Dockerfile").read_text(
        encoding="utf-8"
    )
    gunicorn = (REPO_ROOT / "apitokenStellar" / "gunicorn.conf.py").read_text(
        encoding="utf-8"
    )

    for name, source in (("dev", dev), ("prod", prod)):
        assert '"--no-access-log"' in source, (
            f"{name} backend image still logs uvicorn's own access line"
        )
    assert "accesslog = None" in gunicorn, (
        "gunicorn's access log includes the query string; the app log replaces it"
    )


def test_allowlisted_request_log_is_still_configured():
    """`--no-access-log` must not remove the application's own access log."""
    source = (REPO_ROOT / "apitokenStellar" / "main.py").read_text(encoding="utf-8")

    assert 'logging.getLogger("eara.request")' in source
    assert "configure_logging()" in source
    for field in (
        "request_id",
        "method",
        "path",
        "status",
        "latency_ms",
        "user_id",
        "error_code",
    ):
        assert f'"{field}"' in source


def test_authorization_header_and_login_body_never_reach_the_log(client, caplog):
    token_marker = "BEARER-TOKEN-MUST-NOT-BE-LOGGED"
    password_marker = "LOGIN-PASSWORD-MUST-NOT-BE-LOGGED"

    with caplog.at_level(logging.INFO, logger="eara.request"):
        client.get(
            "/v1/private/invest/list",
            headers={"Authorization": f"Bearer {token_marker}"},
        )
        client.post(
            "/v1/public/login/access_token",
            data={"username": "nobody@example.com", "password": password_marker},
        )

    assert token_marker not in caplog.text
    assert password_marker not in caplog.text
    assert "Authorization" not in caplog.text


def test_kyc_and_payment_bodies_never_reach_the_log(client, caplog):
    kyc_marker = "KYC-DOCUMENT-CONTENT-MUST-NOT-BE-LOGGED"
    payment_marker = "PAYMENT-PROOF-MUST-NOT-BE-LOGGED"
    headers = {"Authorization": "Bearer invalid-token-for-logging-test"}

    with caplog.at_level(logging.INFO, logger="eara.request"):
        client.put(
            "/v1/private/users/update_kyc_status/1",
            data={"type_validate": 3, "kyc_no_valid_reason": kyc_marker},
            headers=headers,
        )
        client.post(
            "/v1/private/marketplace/buy_tokens",
            data={
                "invest_id": 1,
                "num_tokens": 1,
                "type_buy": 1,
                "note": payment_marker,
            },
            headers=headers,
        )

    assert kyc_marker not in caplog.text
    assert payment_marker not in caplog.text
