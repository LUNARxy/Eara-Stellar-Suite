"""Access scoping: persisted project scope, portfolio ownership and child parents.

Maps to OpenSpec `access-control` (tasks 9.1-9.4) and to the rows AC-01..AC-12
of `docs/security-test-matrix.md`.

The scenario behind every test is the same: an authenticated principal supplies
an identifier it does not own. `superadmin` is global, `project_admin` is bound
to `admin_invest_scope`, investors are bound to their own `user_id`, and a child
resource is only reachable through a parent that owns it.
"""

import uuid
from datetime import datetime, timezone

import pytest

from api.v1 import const, roles
from api.v1.base.base_login import _get_password_hash
from api.v1.database import SessionLocal
from api.v1.models import models_invest, models_security, models_user

PASSWORD = "S3cure-Passphrase-For-Tests"
LOGIN = "/v1/public/login/access_token"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class World:
    """Creates and tears down the principals/resources a test needs."""

    def __init__(self):
        self.admin_ids = []
        self.invest_ids = []
        self.user_ids = []

    def admin(self, role=roles.ROLE_SUPERADMIN):
        session = SessionLocal()
        try:
            admin = models_user.UserAdmin(
                user=f"scope-admin-{uuid.uuid4().hex}",
                hashed_password=_get_password_hash(PASSWORD),
                role=role,
                date_created=_now(),
            )
            session.add(admin)
            session.commit()
            self.admin_ids.append(admin.id)
            return {"id": admin.id, "user": admin.user}
        finally:
            session.close()

    def invest(self):
        session = SessionLocal()
        try:
            invest = models_invest.Invest(
                slug=f"scoped-invest-{uuid.uuid4().hex}",
                is_draft=False,
                is_completed=False,
                is_paused=False,
                category_id=2,
                name="Scoped Invest",
                title="Scoped Invest",
                summary="summary",
                description="description",
                file="file.png",
                file_top="file_top.png",
                risk=1,
                is_important=False,
                date_created=_now(),
            )
            session.add(invest)
            session.commit()
            self.invest_ids.append(invest.id)
            return {"id": invest.id, "slug": invest.slug}
        finally:
            session.close()

    def user(self):
        session = SessionLocal()
        try:
            user = models_user.User(
                email=f"scoped-user-{uuid.uuid4().hex}@example.com",
                hashed_password=_get_password_hash(PASSWORD),
                is_active=True,
                is_promoter=False,
                kyc_valid=1,
                token_version=0,
                wallet_address=f"GWALLET{uuid.uuid4().hex[:16]}",
            )
            session.add(user)
            session.commit()
            self.user_ids.append(user.id)
            return {"id": user.id, "email": user.email}
        finally:
            session.close()

    def grant(self, admin_id, invest_id):
        session = SessionLocal()
        try:
            session.add(
                models_security.AdminInvestScope(
                    admin_id=admin_id,
                    invest_id=invest_id,
                    date_created=_now(),
                )
            )
            session.commit()
        finally:
            session.close()

    def buy(self, user_id, invest_id, num_tokens=10, value=1000):
        session = SessionLocal()
        try:
            row = models_user.UsersInvest(
                user_id=user_id,
                invest_id=invest_id,
                num_tokens=num_tokens,
                currency="EUR",
                price_token=100,
                value=value,
                date_created=_now(),
                type=const.USERS_INVEST_TYPE_BUY,
                phase="phase-1",
                fees=0,
                date_modified=_now(),
            )
            session.add(row)
            session.commit()
        finally:
            session.close()

    def child(self, model, invest_id, **fields):
        session = SessionLocal()
        try:
            row = model(invest_id=invest_id, **fields)
            session.add(row)
            session.commit()
            return row.id
        finally:
            session.close()

    def cleanup(self):
        session = SessionLocal()
        try:
            if self.admin_ids:
                session.query(models_security.AdminInvestScope).filter(
                    models_security.AdminInvestScope.admin_id.in_(self.admin_ids)
                ).delete(synchronize_session=False)
                session.query(models_security.SecurityAuditEvent).filter(
                    models_security.SecurityAuditEvent.user_id.in_(self.admin_ids)
                ).delete(synchronize_session=False)
            if self.user_ids:
                session.query(models_user.UsersInvest).filter(
                    models_user.UsersInvest.user_id.in_(self.user_ids)
                ).delete(synchronize_session=False)
            for model in (
                models_invest.InvestMedia,
                models_invest.InvestTeam,
                models_invest.InvestNews,
                models_invest.InvestDocuments,
                models_invest.InvestQuestions,
                models_invest.InvestStatusDescription,
            ):
                if self.invest_ids:
                    session.query(model).filter(
                        model.invest_id.in_(self.invest_ids)
                    ).delete(synchronize_session=False)
            if self.user_ids:
                session.query(models_user.User).filter(
                    models_user.User.id.in_(self.user_ids)
                ).delete(synchronize_session=False)
            if self.admin_ids:
                session.query(models_user.UserAdmin).filter(
                    models_user.UserAdmin.id.in_(self.admin_ids)
                ).delete(synchronize_session=False)
            if self.invest_ids:
                session.query(models_invest.Invest).filter(
                    models_invest.Invest.id.in_(self.invest_ids)
                ).delete(synchronize_session=False)
            session.commit()
        finally:
            session.close()


@pytest.fixture
def world(migrated_database):
    w = World()
    try:
        yield w
    finally:
        w.cleanup()


def _login(client, username, *, admin=False):
    client.cookies.clear()
    data = {"username": username, "password": PASSWORD}
    if admin:
        data["scope"] = "admin"
    response = client.post(LOGIN, data=data)
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _admin_token(client, world, admin):
    return _login(client, admin["user"], admin=True)


# ---------------------------------------------------------------------------
# 9.1 - scoped vs unscoped principal, global superadmin
# ---------------------------------------------------------------------------


def test_superadmin_reads_any_invest(client, world):
    """AC-02: a superadmin is not limited by the absence of scope rows."""
    invest = world.invest()
    superadmin = world.admin(roles.ROLE_SUPERADMIN)
    token = _admin_token(client, world, superadmin)

    response = client.get(
        f"/v1/private/invest/by_id/{invest['id']}", headers=_headers(token)
    )
    assert response.status_code == 200, response.text
    assert response.json()["id"] == invest["id"]


def test_missing_scope_denies(client, world):
    """AC-03: a project admin with no recorded scope is denied, not opened."""
    invest = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    token = _admin_token(client, world, admin)

    by_id = client.get(
        f"/v1/private/invest/by_id/{invest['id']}", headers=_headers(token)
    )
    assert by_id.status_code == 404, by_id.text

    listing = client.get("/v1/private/invest/list", headers=_headers(token))
    assert listing.status_code == 200, listing.text
    assert listing.json()["num_projects_all"] == 0

    for_select = client.get("/v1/private/invest/for_select", headers=_headers(token))
    assert for_select.status_code == 200, for_select.text
    assert for_select.json() == []


def test_unscoped_principal_sees_only_its_grant(client, world):
    """A project admin with one grant sees that invest and nothing else."""
    granted = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], granted["id"])
    token = _admin_token(client, world, admin)

    listing = client.get("/v1/private/invest/list", headers=_headers(token))
    assert listing.status_code == 200, listing.text
    names = [item["id"] for item in listing.json()["list_projects"]]
    assert names == [granted["id"]]
    assert foreign["id"] not in names

    own = client.get(
        f"/v1/private/invest/by_id/{granted['id']}", headers=_headers(token)
    )
    assert own.status_code == 200, own.text

    other = client.get(
        f"/v1/private/invest/by_id/{foreign['id']}", headers=_headers(token)
    )
    assert other.status_code == 404, other.text


# ---------------------------------------------------------------------------
# 9.2 - scope covers reads, writes, phases, deployment and governance
# ---------------------------------------------------------------------------


def test_scoped_admin_cannot_read_other_invest(client, world):
    """AC-01: a read outside the persisted scope is not found."""
    own = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    assert client.get(
        f"/v1/private/invest/by_id/{own['id']}", headers=_headers(token)
    ).status_code == 200
    assert client.get(
        f"/v1/private/invest/by_id/{foreign['id']}", headers=_headers(token)
    ).status_code == 404

    # Writes use the same check: the update never reaches the row.
    update = client.put(
        f"/v1/private/invest/{foreign['id']}",
        data={"name": "hijacked", "title": "t", "summary": "s", "description": "d"},
        headers=_headers(token),
    )
    assert update.status_code == 404, update.text

    session = SessionLocal()
    try:
        name = (
            session.query(models_invest.Invest.name)
            .filter(models_invest.Invest.id == foreign["id"])
            .scalar()
        )
    finally:
        session.close()
    assert name == "Scoped Invest"


def test_scoped_admin_cannot_manage_phases_elsewhere(client, world):
    """Phase management is an administrative write and follows the same scope."""
    own = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    response = client.post(
        f"/v1/private/invest/phases_mint/{foreign['id']}",
        data={
            "phase": "hijacked",
            "is_private": "false",
            "max_tokens": 100,
            "num_tokens_min_to_buy": 1,
            "price_fiat": 1,
            "date_start": "2026-01-01T00:00:00",
            "date_end": "2026-02-01T00:00:00",
        },
        headers=_headers(token),
    )
    assert response.status_code == 404, response.text

    session = SessionLocal()
    try:
        rows = (
            session.query(models_invest.InvestMintPhases)
            .filter(models_invest.InvestMintPhases.invest_id == foreign["id"])
            .count()
        )
    finally:
        session.close()
    assert rows == 0


def test_scoped_admin_cannot_deploy_other_invest(client, world):
    """AC-04: deployment is refused before any signing or Vault access."""
    own = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    response = client.post(
        f"/v1/private/invest/phases_mint/deploy_contract/{foreign['id']}",
        data={
            "admins": '["GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"]',
            "threshold": 1,
            "name": "Hijacked",
            "symbol": "HIJ",
        },
        headers=_headers(token),
    )
    # 404 from the scope check, not 503 from Vault: nothing was attempted.
    assert response.status_code == 404, response.text

    session = SessionLocal()
    try:
        contract = (
            session.query(models_invest.Invest.contract_address)
            .filter(models_invest.Invest.id == foreign["id"])
            .scalar()
        )
    finally:
        session.close()
    assert contract is None


def test_scoped_admin_cannot_run_governance_elsewhere(client, world):
    """AC-05: the console cannot load or mutate another tenant's contract.

    LunarXY governance itself is signed by the operator's wallet against the
    contract, with no backend route. What the backend must not do is hand over
    the contract identity of an invest outside the scope, or accept a client
    request that sets deployment state (`mark_deploy` is removed).
    """
    own = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    state = client.get(
        f"/v1/private/invest/by_id/{foreign['id']}?get_all_info=true",
        headers=_headers(token),
    )
    assert state.status_code == 404, state.text

    mark = client.put(
        f"/v1/private/invest/phases_mint/mark_deploy/{foreign['id']}",
        data={"status_invest": 2, "deploy_state": 1},
        headers=_headers(token),
    )
    # The route that accepted a client-supplied deploy state is gone (task 10.4);
    # the refusal is the same for every caller, scoped or not.
    assert mark.status_code in (404, 405), mark.text


def test_scoped_order_endpoints_are_limited_to_the_scope(client, world):
    """Approving or reading an order follows the invest of that order."""
    own = world.invest()
    foreign = world.invest()
    investor = world.user()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])

    session = SessionLocal()
    try:
        order = models_security.InvestOrder(
            id=str(uuid.uuid4()),
            user_id=investor["id"],
            invest_id=foreign["id"],
            kind="fiat",
            status="pending_payment",
            amount=10,
            unit_price=100,
            total_payment=1000,
            payment_token="native",
            treasury_address="GTREASURY",
            network="testnet",
            date_created=_now(),
            date_modified=_now(),
        )
        session.add(order)
        session.commit()
        order_id = order.id
    finally:
        session.close()

    token = _admin_token(client, world, admin)
    try:
        read = client.get(
            f"/v1/private/marketplace/buy_tokens/{order_id}", headers=_headers(token)
        )
        assert read.status_code == 404, read.text

        approve = client.post(
            f"/v1/private/marketplace/buy_tokens/{order_id}/approve",
            headers=_headers(token),
        )
        assert approve.status_code == 404, approve.text

        session = SessionLocal()
        try:
            status_value = (
                session.query(models_security.InvestOrder.status)
                .filter(models_security.InvestOrder.id == order_id)
                .scalar()
            )
        finally:
            session.close()
        assert status_value == "pending_payment"
    finally:
        session = SessionLocal()
        session.query(models_security.InvestOrder).filter(
            models_security.InvestOrder.id == order_id
        ).delete(synchronize_session=False)
        session.commit()
        session.close()


def test_cross_tenant_attempts_are_audited(client, world):
    """AC-06: every rejected attempt leaves an `invest_scope` audit row."""
    own = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    for _ in range(2):
        denied = client.get(
            f"/v1/private/invest/by_id/{foreign['id']}", headers=_headers(token)
        )
        assert denied.status_code == 404

    session = SessionLocal()
    try:
        rows = (
            session.query(models_security.SecurityAuditEvent)
            .filter(models_security.SecurityAuditEvent.event == "invest_scope")
            .filter(models_security.SecurityAuditEvent.outcome == "denied")
            .filter(models_security.SecurityAuditEvent.user_id == admin["id"])
            .all()
        )
    finally:
        session.close()
    assert len(rows) >= 2


# ---------------------------------------------------------------------------
# 9.3 - investor portfolio ownership and the scoped administrative endpoint
# ---------------------------------------------------------------------------


def test_investor_portfolio_ignores_foreign_user_filter(client, world):
    """AC-07: `user_id` is forced to the authenticated investor."""
    own = world.invest()
    other_invest = world.invest()
    investor = world.user()
    other = world.user()
    world.buy(investor["id"], own["id"])
    world.buy(other["id"], other_invest["id"])

    token = _login(client, investor["email"])
    response = client.get(
        f"/v1/private/portfolio/my_invest_active?user_id={other['id']}",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    invest_ids = [item["id"] for item in response.json()]
    assert invest_ids == [own["id"]]


def test_invest_filter_does_not_widen_portfolio(client, world):
    """AC-08: an `invest_id` only narrows inside the caller's own records."""
    invest = world.invest()
    investor = world.user()
    other = world.user()
    world.buy(investor["id"], invest["id"])
    world.buy(other["id"], invest["id"])

    token = _login(client, investor["email"])
    response = client.get(
        f"/v1/private/portfolio/activity?invest_id={invest['id']}&per_page=10",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Both investors hold one buy in this invest; only the caller's row counts.
    assert body["total"] == 1
    assert len(body["list"]) == 1


def test_admin_portfolio_endpoint_requires_scope(client, world):
    """AC-09: the administrative read exists on its own route and is scoped."""
    own = world.invest()
    foreign = world.invest()
    investor = world.user()
    world.buy(investor["id"], own["id"])
    world.buy(investor["id"], foreign["id"])

    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    response = client.get(
        f"/v1/private/portfolio/admin/user/{investor['id']}",
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1

    refused = client.get(
        f"/v1/private/portfolio/admin/user/{investor['id']}?invest_id={foreign['id']}",
        headers=_headers(token),
    )
    assert refused.status_code == 404, refused.text


def test_admin_portfolio_endpoint_rejects_investors(client, world):
    """The administrative route is not a second door for investor accounts."""
    investor = world.user()
    token = _login(client, investor["email"])
    response = client.get(
        f"/v1/private/portfolio/admin/user/{investor['id']}",
        headers=_headers(token),
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 9.4 - child resources are only reachable through their parent
# ---------------------------------------------------------------------------


def test_child_under_foreign_parent_returns_404(client, world):
    """AC-10: the child id alone is not enough; the parent must own it."""
    parent = world.invest()
    other_parent = world.invest()
    media_id = world.child(
        models_invest.InvestMedia,
        other_parent["id"],
        file="media.png",
        description="other",
        is_video=False,
    )
    superadmin = world.admin(roles.ROLE_SUPERADMIN)
    token = _admin_token(client, world, superadmin)

    response = client.delete(
        f"/v1/private/invest/media/{parent['id']}/{media_id}", headers=_headers(token)
    )
    assert response.status_code == 404, response.text

    session = SessionLocal()
    try:
        still_there = (
            session.query(models_invest.InvestMedia)
            .filter(models_invest.InvestMedia.id == media_id)
            .count()
        )
    finally:
        session.close()
    assert still_there == 1


def test_cross_parent_mutation_refused(client, world):
    """AC-11: an update through a parent that does not own the child is refused."""
    parent = world.invest()
    other_parent = world.invest()
    team_id = world.child(
        models_invest.InvestTeam,
        other_parent["id"],
        name="Original",
        job="job",
        description="description",
        url_linked_in="https://example.com",
        file=None,
    )
    superadmin = world.admin(roles.ROLE_SUPERADMIN)
    token = _admin_token(client, world, superadmin)

    response = client.put(
        f"/v1/private/invest/team/{parent['id']}/{team_id}",
        data={"name": "Hijacked", "job": "job", "description": "description"},
        headers=_headers(token),
    )
    assert response.status_code == 404, response.text

    session = SessionLocal()
    try:
        name = (
            session.query(models_invest.InvestTeam.name)
            .filter(models_invest.InvestTeam.id == team_id)
            .scalar()
        )
    finally:
        session.close()
    assert name == "Original"


def test_orphan_child_create_refused(client, world):
    """AC-12: a child cannot be created under a parent that does not exist."""
    superadmin = world.admin(roles.ROLE_SUPERADMIN)
    token = _admin_token(client, world, superadmin)

    response = client.post(
        "/v1/private/invest/media/999999999",
        files={"file": ("image.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        data={"description": "orphan"},
        headers=_headers(token),
    )
    assert response.status_code == 404, response.text


def test_orphan_child_create_outside_scope_refused(client, world):
    """A project admin cannot create a child under an invest outside its scope."""
    own = world.invest()
    foreign = world.invest()
    admin = world.admin(roles.ROLE_PROJECT_ADMIN)
    world.grant(admin["id"], own["id"])
    token = _admin_token(client, world, admin)

    response = client.post(
        f"/v1/private/invest/media/{foreign['id']}",
        files={"file": ("image.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        data={"description": "cross tenant"},
        headers=_headers(token),
    )
    assert response.status_code == 404, response.text

    session = SessionLocal()
    try:
        rows = (
            session.query(models_invest.InvestMedia)
            .filter(models_invest.InvestMedia.invest_id == foreign["id"])
            .count()
        )
    finally:
        session.close()
    assert rows == 0
