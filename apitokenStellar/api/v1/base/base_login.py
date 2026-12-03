import secrets
import uuid
from datetime import timedelta, datetime, timezone
from functools import lru_cache
from typing import Optional, Tuple

from fastapi import HTTPException, Depends, Request
from jose import jwt, JWTError
from passlib.context import CryptContext
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette import status

from api.v1 import roles, deps
from api.v1.deps import _get_db, _reusable_oauth2
from api.v1.models import models_security, models_user
from api.v1.services import access

TOKEN_USE_ACCESS = "access"
TOKEN_USE_REFRESH = "refresh"


class UserCurrentLogin(BaseModel):
    id: int
    role: str
    # Effective back-office role (`ROLE_SUPERADMIN` / `ROLE_PROJECT_ADMIN`), read
    # from `users_admins.role` on every request. Always None for an investor.
    admin_role: Optional[str] = None
    # Comma-separated invests the principal may administer. Resolved from
    # `admin_invest_scope`, never from the token: `None` means "no restriction"
    # (superadmin, or an investor who is filtered by ownership instead).
    invest_ids: Optional[str] = None  # Añade = None
    email: Optional[str] = None
    username: Optional[str] = None
    kyc_valid: Optional[int] = None
    language: Optional[str] = None
    user_type: Optional[int] = None
    name: Optional[str] = None
    wallet_address: Optional[str] = None



pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    """A real bcrypt hash to verify against when the account does not exist.

    Login must spend the same work for an unknown identifier as for a wrong
    password (task 8.5): without this, a missing account answers in
    microseconds and a present one in ~250 ms, which is the enumeration oracle
    the spec forbids. Hashing once per process is enough; the value is never
    compared against anything secret.
    """
    return pwd_context.hash(secrets.token_urlsafe(32))


def _get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def _create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    """Sign a short-lived access token.

    `token_use` is always added: every token declares its purpose, and
    `_get_user_login` refuses anything that is not an access token. Callers that
    do not pass `token_version` get 0, which is the version every account starts
    at, so old call sites keep working.
    """
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta or timedelta(minutes=deps.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.setdefault("token_use", TOKEN_USE_ACCESS)
    to_encode.setdefault("token_version", 0)
    to_encode.setdefault("jti", uuid.uuid4().hex)
    to_encode.update({"iat": now, "exp": expire})
    encoded_jwt = jwt.encode(to_encode, deps.SECRET_KEY, algorithm=deps.ALGORITHM)
    return encoded_jwt


def _verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect email or password",
        )


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _decode_access_token(token: str) -> dict:
    """Decode a bearer token and enforce that it is an *access* token."""
    try:
        payload = jwt.decode(token, deps.SECRET_KEY, algorithms=[deps.ALGORITHM])
    except JWTError:
        raise _unauthorized()
    if payload.get("token_use") != TOKEN_USE_ACCESS:
        # Refresh tokens, legacy tokens without a purpose and anything else
        # minted with the same key are not bearer credentials.
        raise _unauthorized()
    return payload


def _principal_from_db(
    db: Session, *, user_id: int, role: str
) -> Tuple[UserCurrentLogin, Optional[int]]:
    """Load the account and return the principal plus its `token_version`.

    The claims of a token are never trusted for status, role, KYC or wallet:
    those come from the current row, which is what makes a deactivation or a
    rebinding take effect immediately. Admins have no `token_version`, so the
    second element is `None` for them and only row existence is checked.
    """
    try:
        identifier = int(user_id)
    except (TypeError, ValueError):
        raise _unauthorized()

    if role == roles.ROLE_ADMIN:
        admin = (
            db.query(models_user.UserAdmin)
            .filter(models_user.UserAdmin.id == identifier)
            .first()
        )
        if not admin:
            raise _unauthorized()
        # The token only proves "an administrator". Which administrator, and how
        # far their authority reaches, is read here so a demotion or a scope
        # change applies to the next request instead of the next login.
        admin_role = getattr(admin, "role", None)
        if admin_role not in (roles.ROLE_SUPERADMIN, roles.ROLE_PROJECT_ADMIN):
            # Fail closed: an unknown/NULL role is a scoped administrator.
            admin_role = roles.ROLE_PROJECT_ADMIN
        principal = UserCurrentLogin(
            id=admin.id,
            role=roles.ROLE_ADMIN,
            admin_role=admin_role,
            username=admin.user,
        )
        principal.invest_ids = access.scope_filter(db, principal)
        return principal, None

    if role != roles.ROLE_USER:
        raise _unauthorized()

    user = db.query(models_user.User).filter(models_user.User.id == identifier).first()
    if not user or not user.is_active:
        raise _unauthorized()

    principal = UserCurrentLogin(
        id=user.id,
        role=roles.ROLE_USER,
        email=user.email,
        kyc_valid=int(user.kyc_valid or 0),
        language=user.language,
        user_type=user.user_type,
        wallet_address=user.wallet_address,
    )
    return principal, int(user.token_version or 0)


def _principal_claims(
    principal: UserCurrentLogin, *, token_version: Optional[int] = None
) -> dict:
    """Claims for an access token, built from current data only.

    Scope is deliberately absent: `admin_invest_scope` is re-read on every
    request (`_principal_from_db`), so a token can never carry a stale grant.
    """
    if principal.role == roles.ROLE_ADMIN:
        return {
            "id": str(principal.id),
            "role": roles.ROLE_ADMIN,
            "username": principal.username,
        }
    claims = {
        "id": str(principal.id),
        "role": roles.ROLE_USER,
        "email": principal.email,
        "kyc_valid": principal.kyc_valid,
        "language": principal.language,
        "user_type": principal.user_type,
    }
    if token_version is not None:
        claims["token_version"] = int(token_version)
    return claims


def _get_user_login(
        *,
        token: str = Depends(_reusable_oauth2),
        request: Request,
        db: Session = Depends(_get_db),
) -> UserCurrentLogin:
    # comprueba que el usuario o administrador esta logado si no lo esta error
    payload = _decode_access_token(token)
    user_id = payload.get("sub") or payload.get("id")
    role = payload.get("role")
    if user_id in (None, "") or role not in (roles.ROLE_ADMIN, roles.ROLE_USER):
        raise _unauthorized()

    principal, current_version = _principal_from_db(
        db, user_id=user_id, role=role
    )
    if current_version is not None:
        try:
            presented_version = int(payload.get("token_version", -1))
        except (TypeError, ValueError):
            raise _unauthorized()
        if presented_version != current_version:
            # Password, role, KYC or wallet changed after this token was minted.
            raise _unauthorized()

    request.state.user = principal
    return principal


def _require_sensitive_eligibility(
        *,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
) -> UserCurrentLogin:
    """Re-check KYC and the current wallet before a signing/issuance action.

    The token is valid, but a valid token is not enough: the investor must still
    be active, KYC-approved and hold a wallet that matches the stored binding.
    """
    if current_user.role != roles.ROLE_USER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="server.Sensitive action requires an investor account",
        )

    user = (
        db.query(models_user.User)
        .filter(models_user.User.id == int(current_user.id))
        .first()
    )
    if not user or not user.is_active:
        raise _unauthorized()
    if int(user.kyc_valid or 0) != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="server.KYC is not valid for this account",
        )

    wallet = str(user.wallet_address or "").strip()
    if not wallet:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.User has no bound wallet",
        )
    binding = (
        db.query(models_security.WalletBinding)
        .filter(models_security.WalletBinding.user_id == int(user.id))
        .first()
    )
    if binding and binding.wallet_address != wallet:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="server.Wallet binding does not match the current wallet",
        )
    return current_user


def require_invest_scope(*, param: str = "invest_id"):
    """Authorization dependency for every administrative invest operation.

    Resolution order for the target: path parameter, then query string. Only
    administrators are checked; an investor request passes through because the
    investor endpoints bind results to `current_user.id` themselves.

    A `project_admin` whose persisted scope does not cover the target gets a
    `404` (never a `403`: the response must not confirm that the invest exists)
    and the attempt is written to the security audit trail. If an admin endpoint
    offers no invest to check, a scoped administrator is refused rather than
    silently allowed.
    """

    def dependency(
        request: Request,
        db: Session = Depends(_get_db),
        current_user: UserCurrentLogin = Depends(_get_user_login),
    ) -> UserCurrentLogin:
        raw = request.path_params.get(param)
        if raw is None:
            raw = request.query_params.get(param)

        if raw in (None, ""):
            if access.is_admin(current_user) and not access.is_superadmin(
                current_user
            ):
                access.record_denial(
                    db, current_user, request, detail="missing_target"
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="server.Invest scope is required",
                )
            return current_user

        access.require_invest_access(db, current_user, raw, request)
        return current_user

    return dependency


def _get_user_if_login(
        *,
        token: str = Depends(_reusable_oauth2)
):
    # comprueba que el usuario esta logado pero no es obligatorio, es por si se necesitan mas datos
    try:
        payload = jwt.decode(token, deps.SECRET_KEY, algorithms=[deps.ALGORITHM])
        if payload.get("token_use") != TOKEN_USE_ACCESS:
            return None
        user_id: int = payload.get("id")
        if not user_id:
            return -1
    except Exception:
        return None
    return user_id
