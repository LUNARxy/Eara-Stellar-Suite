"""Status codes for the invest-phase handlers (OpenSpec 12.7).

The update handler used to raise `HTTPException(status_de=...)`, which is not a
valid argument, so a missing invest answered 500 instead of 404. These tests
pin the expected status for a missing invest and for inverted dates on both the
create and update handlers.
"""

import uuid
from datetime import datetime, timedelta, timezone

from api.v1 import const
from api.v1.base.base_login import _create_access_token
from api.v1.database import SessionLocal
from api.v1 import roles
from api.v1.models import models_invest, models_user

PREFIX = "/v1/private/invest/phases_mint"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(admin_id):
    token = _create_access_token(
        {"id": str(admin_id), "role": roles.ROLE_ADMIN, "username": "admin"},
        timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


def _form(*, date_start: datetime, date_end: datetime):
    return {
        "phase": f"phase-{uuid.uuid4().hex[:8]}",
        "is_private": "false",
        "max_tokens": "10",
        "num_tokens_min_to_buy": "1",
        "symbol_fiat": "EUR",
        "price_fiat": "100.00",
        "date_start": date_start.isoformat(),
        "date_end": date_end.isoformat(),
    }


def _seed_admin_and_invest():
    session = SessionLocal()
    suffix = uuid.uuid4().hex
    try:
        admin = models_user.UserAdmin(
            user=f"phases-admin-{suffix}",
            hashed_password="not-a-real-hash",
            role=roles.ROLE_SUPERADMIN,
            date_created=_now(),
        )
        invest = models_invest.Invest(
            slug=f"phases-{suffix}",
            is_draft=False,
            is_completed=False,
            is_paused=False,
            category_id=const.INVEST_CATEGORY_ID_INTEREST,
            name="Phases Test",
            title="Phases Test",
            summary="summary",
            description="description",
            file="file.png",
            file_top="file.png",
            risk=1,
            is_important=False,
            date_created=_now(),
        )
        session.add_all([admin, invest])
        session.commit()
        return admin.id, invest.id
    finally:
        session.close()


def _cleanup(admin_id, invest_id):
    session = SessionLocal()
    try:
        session.query(models_user.UserAdmin).filter(
            models_user.UserAdmin.id == admin_id
        ).delete(synchronize_session=False)
        session.query(models_invest.InvestMintPhases).filter(
            models_invest.InvestMintPhases.invest_id == invest_id
        ).delete(synchronize_session=False)
        session.query(models_invest.Invest).filter(
            models_invest.Invest.id == invest_id
        ).delete(synchronize_session=False)
        session.commit()
    finally:
        session.close()


def test_update_missing_invest_returns_404(migrated_database, client):
    admin_id, invest_id = _seed_admin_and_invest()
    try:
        start = _now()
        response = client.put(
            f"{PREFIX}/99999999",
            headers=_auth(admin_id),
            data=_form(date_start=start, date_end=start + timedelta(days=1)),
        )
        assert response.status_code == 404, response.text
    finally:
        _cleanup(admin_id, invest_id)


def test_update_inverted_dates_returns_400(migrated_database, client):
    admin_id, invest_id = _seed_admin_and_invest()
    try:
        start = _now()
        response = client.put(
            f"{PREFIX}/{invest_id}",
            headers=_auth(admin_id),
            data=_form(date_start=start, date_end=start - timedelta(days=1)),
        )
        assert response.status_code == 400, response.text
    finally:
        _cleanup(admin_id, invest_id)


def test_create_inverted_dates_returns_400(migrated_database, client):
    admin_id, invest_id = _seed_admin_and_invest()
    try:
        start = _now()
        response = client.post(
            f"{PREFIX}/{invest_id}",
            headers=_auth(admin_id),
            data=_form(date_start=start, date_end=start - timedelta(days=1)),
        )
        assert response.status_code == 400, response.text
    finally:
        _cleanup(admin_id, invest_id)
