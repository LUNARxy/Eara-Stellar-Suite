"""Allowlisted request logging (OpenSpec 7.3)."""

import json
import logging

import pytest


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
