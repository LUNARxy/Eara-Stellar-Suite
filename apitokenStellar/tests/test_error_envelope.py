"""Uniform error envelope (OpenSpec security-hardening 12.5).

The contract under test is the `client-api-contract` spec: every error carries
`error_code`, a safe message and a `request_id`; a validation failure names the
field and reason without echoing the value; an unexpected failure is generic and
traceable; and a secret submitted in a field never comes back.
"""

import json

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

SECRET = "LEAK-MARKER-SECRET-DO-NOT-ECHO"


def _add_route(app, path, handler):
    route = APIRoute(path, handler, methods=["GET"], include_in_schema=False)
    app.router.routes.append(route)
    return route


def _remove_route(app, route):
    app.router.routes.remove(route)


def _assert_envelope(payload, *, expected_code=None):
    assert isinstance(payload["error_code"], str) and payload["error_code"]
    assert isinstance(payload["message"], str) and payload["message"]
    assert isinstance(payload["request_id"], str) and payload["request_id"]
    assert isinstance(payload["detail"], str)
    if expected_code:
        assert payload["error_code"] == expected_code


def test_http_exception_returns_traceable_envelope(client):
    response = client.get(
        "/v1/private/invest/list",
        headers={"X-Request-ID": "request-id-from-client"},
    )

    assert response.status_code == 401
    payload = response.json()
    _assert_envelope(payload)
    # The id is the one the log used, echoed in the header for correlation.
    assert payload["request_id"] == "request-id-from-client"
    assert response.headers["X-Request-ID"] == "request-id-from-client"
    # The existing UI contract (`detail`) survives unchanged.
    assert payload["detail"] == payload["message"]


def test_validation_failure_names_the_field_not_the_value(client):
    response = client.post(
        "/v1/public/login/password_reset/confirm",
        # Shorter than the model's 20-character minimum, so validation fails
        # before the endpoint (and its rate limiter) runs.
        json={"token": "LEAK-SECRET-MARK", "new_password": "a-valid-password"},
    )

    assert response.status_code == 422
    payload = response.json()
    _assert_envelope(payload, expected_code="validation_error")
    assert payload["fields"], "the offending field must be named"
    names = [entry["field"] for entry in payload["fields"]]
    assert "token" in names
    for entry in payload["fields"]:
        assert entry["reason"]
    # Neither the value nor a stack trace may appear anywhere in the body.
    body = json.dumps(payload)
    assert "LEAK-SECRET-MARK" not in body
    assert "Traceback" not in body
    # The legacy validation payload is still there for the current frontends.
    assert isinstance(payload["data"], list)
    assert payload["data"]
    exposed = {field["loc"][-1] for field in payload["data"]}
    assert "token" in exposed


def test_unhandled_error_is_generic_and_traceable(app):
    def boom():
        raise RuntimeError(f"crash while handling {SECRET}")

    route = _add_route(app, "/__test__/envelope/unhandled", boom)
    try:
        with TestClient(app, raise_server_exceptions=False) as test_client:
            response = test_client.get("/__test__/envelope/unhandled")
    finally:
        _remove_route(app, route)

    assert response.status_code == 500
    payload = response.json()
    _assert_envelope(payload, expected_code="internal_error")
    assert SECRET not in response.text
    assert "RuntimeError" not in response.text
    assert "Traceback" not in response.text


def test_database_failure_never_leaks_sql_or_parameters(app):
    from sqlalchemy.exc import OperationalError

    def broken_query():
        raise OperationalError(
            f"SELECT password FROM users WHERE token = '{SECRET}'",
            {"token": SECRET},
            Exception("connection lost"),
        )

    route = _add_route(app, "/__test__/envelope/database", broken_query)
    try:
        with TestClient(app, raise_server_exceptions=False) as test_client:
            response = test_client.get("/__test__/envelope/database")
    finally:
        _remove_route(app, route)

    assert response.status_code == 503
    payload = response.json()
    _assert_envelope(payload, expected_code="database_error")
    body = response.text
    assert SECRET not in body
    assert "SELECT" not in body
    assert "OperationalError" not in body


def test_request_id_is_assigned_when_the_client_sends_none(client):
    first = client.get("/v1/private/invest/list")
    second = client.get("/v1/private/invest/list")

    assert first.json()["request_id"] != second.json()["request_id"]
    assert first.json()["request_id"] == first.headers["X-Request-ID"]
