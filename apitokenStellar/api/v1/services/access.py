"""Persisted invest scope for back-office principals.

OpenSpec `access-control`, tasks 9.1-9.4. The rules enforced here:

* `superadmin` has global authority; `project_admin` acts only on the invests
  listed in `admin_invest_scope`.
* Absence of a scope row is a denial. An unrecognised role value is treated as
  `project_admin`, so a NULL or a future role never means "global".
* Nothing in the access token is trusted for scope: the rows are read from the
  database on every request, which is what makes a grant or a revocation take
  effect immediately.
* A denial is an `invest_scope` audit event and is reported as *not found*, so a
  scoped administrator cannot probe which invests exist outside their tenant.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles
from api.v1.models import models_security
from api.v1.services import audit

LOGGER = logging.getLogger("eara.access")

INVEST_NOT_FOUND = "server.Invest not found"


def effective_admin_role(principal) -> str:
    """Role to enforce, failing closed for anything that is not a superadmin."""
    if getattr(principal, "admin_role", None) == roles.ROLE_SUPERADMIN:
        return roles.ROLE_SUPERADMIN
    return roles.ROLE_PROJECT_ADMIN


def is_admin(principal) -> bool:
    return getattr(principal, "role", None) == roles.ROLE_ADMIN


def is_superadmin(principal) -> bool:
    return is_admin(principal) and effective_admin_role(principal) == roles.ROLE_SUPERADMIN


def scoped_invest_ids(db: Session, admin_id: int) -> list[int]:
    """Invests explicitly granted to one administrator."""
    rows = (
        db.query(models_security.AdminInvestScope.invest_id)
        .filter(models_security.AdminInvestScope.admin_id == int(admin_id))
        .all()
    )
    return sorted({int(row[0]) for row in rows})


def scope_filter(db: Session, principal) -> Optional[str]:
    """`only_invest_ids` value for the list helpers.

    `None` means "no restriction" and is only returned for a superadmin (or a
    non-admin, whose own ownership filters apply instead). A scoped
    administrator with no grants gets ``"-1"``: the helpers parse that into
    ``[-1]``, which matches nothing. Returning `None` there would widen access
    instead of denying it.
    """
    if not is_admin(principal):
        return None
    if is_superadmin(principal):
        return None
    ids = scoped_invest_ids(db, principal.id)
    return ",".join(str(invest_id) for invest_id in ids) if ids else "-1"


def has_invest_scope(db: Session, principal, invest_id) -> bool:
    if not is_admin(principal):
        # Investor endpoints enforce ownership on their own; this dependency
        # only expresses administrative tenancy.
        return True
    if is_superadmin(principal):
        return True
    try:
        target = int(invest_id)
    except (TypeError, ValueError):
        return False
    row = (
        db.query(models_security.AdminInvestScope.id)
        .filter(models_security.AdminInvestScope.admin_id == int(principal.id))
        .filter(models_security.AdminInvestScope.invest_id == target)
        .first()
    )
    return row is not None


def record_denial(
    db: Session, principal, request, *, detail: str = "invest_scope"
) -> None:
    """Append the rejected attempt to the security trail.

    Auditing must never turn a denial into a 500: `audit.record` swallows its
    own failures, and the extra guard covers a broken session.
    """
    try:
        audit.record(
            db,
            event=audit.INVEST_SCOPE,
            outcome=audit.DENIED,
            request=request,
            user_id=getattr(principal, "id", None),
            detail=detail,
        )
    except Exception:  # pragma: no cover - defensive
        LOGGER.warning("invest scope denial could not be audited")


def require_invest_access(
    db: Session, principal, invest_id, request=None, *, detail: str = "invest_scope"
) -> None:
    """Deny a scoped administrator whose grants do not cover `invest_id`."""
    if has_invest_scope(db, principal, invest_id):
        return
    record_denial(db, principal, request, detail=detail)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail=INVEST_NOT_FOUND
    )


def require_platform_admin(db: Session, principal, request=None) -> None:
    """Global-only action (creating an invest): a scoped admin is refused.

    A new invest has no scope to check yet, and only a global administrator may
    create the tenant that a scope would later point at.
    """
    if not is_admin(principal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="server.Administrator account required",
        )
    if is_superadmin(principal):
        return
    record_denial(db, principal, request, detail="global_action")
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="server.Only a superadmin can perform this action",
    )
