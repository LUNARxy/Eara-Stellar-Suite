"""CMS allowlist end to end, and KYC text as plain text (tasks 11.3 / 11.5).

`tests/test_html_sanitizer.py` proves the filter in isolation. This module
proves the two places it has to be wired:

* writing CMS content through the real endpoints stores the allowlisted value;
* serving a row that was stored *before* the filter existed (inserted straight
  into the database, as an old row would be) still comes back sanitized.

The second half is the point of "sanitize again at render": the backend must not
depend on the write path having been used.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from api.v1 import roles
from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_user

PASSWORD = "S3cure-Passphrase-For-Tests"
LOGIN = "/v1/public/login/access_token"

HOSTILE = (
    '<p onclick="alert(1)">Hola <strong>mundo</strong></p>'
    "<script>alert(2)</script>"
    '<a href="javascript:alert(3)">x</a>'
    "<iframe src=//evil.example></iframe>"
    '<img src=x onerror="alert(4)">'
    '<svg onload="alert(5)"></svg>'
    '<style>body{display:none}</style>'
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture
def ids():
    created = {"admins": [], "invests": [], "users": []}
    yield created
    session = SessionLocal()
    try:
        for model in (
            models_invest.InvestNews,
            models_invest.InvestDocuments,
            models_invest.InvestTeam,
            models_invest.InvestQuestions,
            models_invest.InvestStatusDescription,
        ):
            if created["invests"]:
                session.query(model).filter(
                    model.invest_id.in_(created["invests"])
                ).delete(synchronize_session=False)
        if created["users"]:
            session.query(models_user.User).filter(
                models_user.User.id.in_(created["users"])
            ).delete(synchronize_session=False)
        if created["admins"]:
            session.query(models_user.UserAdmin).filter(
                models_user.UserAdmin.id.in_(created["admins"])
            ).delete(synchronize_session=False)
        if created["invests"]:
            session.query(models_invest.Invest).filter(
                models_invest.Invest.id.in_(created["invests"])
            ).delete(synchronize_session=False)
        session.commit()
    finally:
        session.close()


def _admin(ids, role=roles.ROLE_SUPERADMIN):
    session = SessionLocal()
    try:
        row = models_user.UserAdmin(
            user=f"cms-admin-{uuid.uuid4().hex}",
            hashed_password=_get_password_hash(PASSWORD),
            role=role,
            date_created=_now(),
        )
        session.add(row)
        session.commit()
        ids["admins"].append(row.id)
        return row.user
    finally:
        session.close()


def _invest(ids, *, summary="summary", description="description"):
    session = SessionLocal()
    try:
        row = models_invest.Invest(
            slug=f"cms-invest-{uuid.uuid4().hex}",
            is_draft=False,
            is_completed=False,
            is_paused=False,
            category_id=2,
            name="CMS Invest",
            title="CMS Invest",
            summary=summary,
            description=description,
            file="file.png",
            file_top="file_top.png",
            risk=1,
            is_important=False,
            date_created=_now(),
        )
        session.add(row)
        session.commit()
        ids["invests"].append(row.id)
        return row.id
    finally:
        session.close()


def _user(ids):
    session = SessionLocal()
    try:
        row = models_user.User(
            email=f"cms-user-{uuid.uuid4().hex}@example.com",
            hashed_password=_get_password_hash(PASSWORD),
            is_active=True,
            is_promoter=False,
            kyc_valid=3,
            token_version=0,
            wallet_address=f"GWALLET{uuid.uuid4().hex[:16]}",
        )
        session.add(row)
        session.commit()
        ids["users"].append(row.id)
        return row.id
    finally:
        session.close()


def _login(client, username, *, admin=False):
    client.cookies.clear()
    data = {"username": username, "password": PASSWORD}
    if admin:
        data["scope"] = "admin"
    response = client.post(LOGIN, data=data)
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _assert_no_active_markup(value: str) -> None:
    lowered = value.lower()
    for needle in ("<script", "<iframe", "<svg", "<style", "onclick", "onerror", "onload", "javascript:"):
        assert needle not in lowered, f"{needle!r} survived in {value!r}"
    assert "style=" not in lowered


def test_stored_row_without_print_is_sanitized_on_serve(client, ids):
    """A row written before the filter existed is filtered when it is read."""
    invest_id = _invest(ids, summary=HOSTILE, description=HOSTILE)
    token = _login(client, _admin(ids), admin=True)

    response = client.get(
        f"/v1/private/invest/by_id/{invest_id}?get_all_info=true",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    _assert_no_active_markup(payload["summary"])
    _assert_no_active_markup(payload["description"])
    assert "Hola" in payload["summary"]
    assert "<strong>mundo</strong>" in payload["summary"]


def test_news_write_strips_markup_and_serve_keeps_it_clean(client, ids):
    invest_id = _invest(ids)
    token = _login(client, _admin(ids), admin=True)
    headers = {"Authorization": f"Bearer {token}"}

    created = client.post(
        f"/v1/private/invest/news/{invest_id}",
        headers=headers,
        data={"title": "Noticia", "summary": HOSTILE, "url": "https://example.com"},
    )
    assert created.status_code == 200, created.text

    stored = SessionLocal()
    try:
        row = (
            stored.query(models_invest.InvestNews)
            .filter(models_invest.InvestNews.invest_id == invest_id)
            .first()
        )
        assert row is not None
        _assert_no_active_markup(row.summary)
    finally:
        stored.close()

    listed = client.get(f"/v1/private/invest/news/list/{invest_id}", headers=headers)
    assert listed.status_code == 200, listed.text
    for item in listed.json():
        _assert_no_active_markup(item["summary"])


def test_question_write_strips_markup(client, ids):
    invest_id = _invest(ids)
    token = _login(client, _admin(ids), admin=True)

    created = client.post(
        f"/v1/private/invest/questions/{invest_id}",
        headers={"Authorization": f"Bearer {token}"},
        data={"title": "Q", "comment": HOSTILE},
    )
    assert created.status_code == 200, created.text

    session = SessionLocal()
    try:
        row = (
            session.query(models_invest.InvestQuestions)
            .filter(models_invest.InvestQuestions.invest_id == invest_id)
            .first()
        )
        assert row is not None
        _assert_no_active_markup(row.comment)
        assert "Hola" in row.comment
    finally:
        session.close()


def test_kyc_rejection_reason_is_plain_text(client, ids):
    """A KYC reason is stored and returned as text, never as markup."""
    user_id = _user(ids)
    token = _login(client, _admin(ids), admin=True)
    headers = {"Authorization": f"Bearer {token}"}

    response = client.put(
        f"/v1/private/users/update_kyc_status/{user_id}",
        headers=headers,
        data={
            "type_validate": 3,
            "kyc_no_valid_reason": HOSTILE,
            "kyc_no_valid_reason_EN": "<img src=x onerror=alert(1)>Rejected",
        },
    )
    assert response.status_code == 200, response.text

    session = SessionLocal()
    try:
        row = session.query(models_user.User).filter(models_user.User.id == user_id).first()
        assert "<" not in row.kyc_no_valid_reason
        assert "<" not in row.kyc_no_valid_reason_EN
        assert "Rejected" in row.kyc_no_valid_reason_EN
    finally:
        session.close()
