"""Smoke tests: the app imports, the schema exists and routing works.

These prove the harness itself is wired correctly. Behavioural tests for the
security-hardening change are added alongside the tasks that implement them.
"""

from sqlalchemy import inspect, text

from api.v1.database import engine


def test_schema_is_created_by_migrations(app):
    tables = set(inspect(engine).get_table_names())

    assert {"users", "users_admins", "invest", "alembic_version"}.issubset(tables)


def test_database_connection_is_usable():
    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1


def test_openapi_document_is_served(client):
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.json()["openapi"]


def test_private_route_rejects_anonymous_requests(client):
    response = client.get("/v1/private/invest/list")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
