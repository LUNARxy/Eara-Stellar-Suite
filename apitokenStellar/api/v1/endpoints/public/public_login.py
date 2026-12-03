import time
from datetime import timedelta
from typing import Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
)
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette import status

import config
from api.v1 import deps, roles
from api.v1.base.base import Object, _create
from api.v1.base.base_login import (
    UserCurrentLogin,
    _create_access_token,
    _dummy_password_hash,
    _get_password_hash,
    _principal_claims,
    _principal_from_db,
    _verify_password,
)
from api.v1.deps import _get_db
from api.v1.emails import emails
from api.v1.models import models_user
from api.v1.services import audit, password_reset, rate_limit, sessions

router = APIRouter()

# One message for every credential failure. An unknown account, a wrong
# password and a malformed stored hash must be indistinguishable (task 8.5).
INVALID_CREDENTIALS = "server.Incorrect email or password"
INVALID_RESET_TOKEN = "server.Invalid or expired reset token"


class Token(BaseModel):
    """Login/refresh response.

    The refresh token is NOT part of the body any more (task 8.1): it travels in
    an `HttpOnly` cookie. `csrf_token` is echoed here so a client can keep it in
    memory as well as in the readable cookie; `expiration` keeps its original
    meaning (refresh-session expiry in ms) and `expires_in` is the access-token
    lifetime in seconds.
    """

    access_token: str
    token_type: str
    user_id: Optional[int] = 0
    expiration: int
    expires_in: int
    csrf_token: str


class CreatedUser(BaseModel):
    """Stable response for `POST /v1/public/login/create_user`.

    The endpoint used to return the ORM row, which FastAPI serialized as `{}`.
    The client needs the id of the account it just created plus its state, and
    the password hash must never leave the database.
    """

    id: int
    email: str
    is_active: bool
    kyc_valid: int
    language: str


class PasswordResetRequest(BaseModel):
    email: str = Field(..., max_length=100)
    language: str = Field("es", max_length=2)


class PasswordResetConfirm(BaseModel):
    token: str = Field(..., min_length=20, max_length=200)
    new_password: str = Field(..., min_length=8, max_length=50)


def _session_expiration_ms() -> int:
    return int((time.time() + (60 * deps.REFRESH_TOKEN_EXPIRE_MINUTES)) * 1000)


def _token_response(
    *,
    principal: UserCurrentLogin,
    token_version: Optional[int],
    issuance: dict,
    response: Response,
) -> Token:
    access_token = _create_access_token(
        data=_principal_claims(principal, token_version=token_version),
        expires_delta=timedelta(minutes=deps.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    sessions.set_auth_cookies(
        response,
        refresh_token=issuance["refresh_token"],
        csrf_token=issuance["csrf_token"],
        max_age=issuance["max_age"],
    )
    return Token(
        access_token=access_token,
        token_type="bearer",
        user_id=principal.id,
        expiration=_session_expiration_ms(),
        expires_in=issuance["expires_in"],
        csrf_token=issuance["csrf_token"],
    )


def _password_matches(password: str, stored_hash: Optional[str]) -> bool:
    """Cost-equal password check, including the "no account" case.

    A missing account or a malformed stored hash verifies against a fixed dummy
    bcrypt hash, so the request spends the same work as a real wrong password.
    """
    if not stored_hash:
        _verify_password(password, _dummy_password_hash())
        return False
    try:
        return _verify_password(password, stored_hash)
    except HTTPException:
        # `_verify_password` turns backend errors into a 400; treat them as a
        # failed attempt so the caller still answers uniformly.
        return False


def _login_failure(
    db: Session,
    request: Request,
    guard: rate_limit.AttemptGuard,
    *,
    audit_account: str,
    detail: str,
) -> None:
    """Count the failure against both keys, audit it and raise the one error."""
    guard.failure()
    audit.record(
        db,
        event=audit.LOGIN,
        outcome=audit.FAILURE,
        request=request,
        account=audit_account,
        detail=detail,
    )
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_CREDENTIALS
    )


def _reject_if_throttled(
    db: Session,
    request: Request,
    guard: rate_limit.AttemptGuard,
    *,
    event: str,
    account: Optional[str],
) -> None:
    try:
        guard.check()
    except HTTPException as exc:
        audit.record(
            db,
            event=event,
            outcome=audit.DENIED,
            request=request,
            account=account,
            # A 429 is a real denial; a 503 means the shared store could not
            # decide and the request failed closed. Kept apart so an operator
            # does not read a Redis outage as an attack.
            detail=(
                "rate_limited"
                if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS
                else "rate_limit_unavailable"
            ),
        )
        raise


@router.post("/access_token")
async def get_access_token(
        request: Request,
        response: Response,
        db: Session = Depends(_get_db),
        form_data: OAuth2PasswordRequestForm = Depends(),
):
    """
    OAuth2 compatible token login, get an access token for future requests.
    The refresh token is set as an HttpOnly cookie, never returned in the body.

    The limiter runs *before* any password work: once the account or the IP is
    cooling down, no bcrypt comparison happens at all.
    """
    # si viene el client_secret como es un campo oculto que no deberia venir es que es un bot, rechazamos el login
    if form_data.client_secret:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_CREDENTIALS)

    is_admin = (
        bool(form_data.scopes)
        and len(form_data.scopes) == 1
        and form_data.scopes[0] == "admin"
    )
    # Admin usernames and investor e-mails live in different tables with
    # overlapping ids; the namespace keeps one from throttling the other.
    account = (
        f"admin:{form_data.username}" if is_admin else f"user:{form_data.username}"
    )
    guard = rate_limit.login_guard(request, account=account)
    _reject_if_throttled(
        db, request, guard, event=audit.LOGIN, account=form_data.username
    )

    if is_admin:
        # se mira si existe como usuario administrador
        admin = db.query(models_user.UserAdmin).filter(models_user.UserAdmin.user == form_data.username).first()
        if not admin:
            _password_matches(form_data.password, None)
            _login_failure(
                db, request, guard, audit_account=form_data.username, detail="unknown_account"
            )
        if not _password_matches(form_data.password, admin.hashed_password):
            _login_failure(
                db, request, guard, audit_account=form_data.username, detail="bad_password"
            )

        principal = UserCurrentLogin(
            id=admin.id,
            role=roles.ROLE_ADMIN,
            admin_role=getattr(admin, "role", None),
            username=form_data.username,
        )
        issuance = sessions.create_session(
            db, user_id=admin.id, role=roles.ROLE_ADMIN, request=request
        )
        guard.success()
        audit.record(
            db,
            event=audit.LOGIN,
            outcome=audit.SUCCESS,
            request=request,
            account=form_data.username,
            user_id=admin.id,
            detail="admin",
        )
        return _token_response(
            principal=principal,
            token_version=None,
            issuance=issuance,
            response=response,
        )

    # miramos en la parte de login de usuario
    q = db.query(models_user.User.id, models_user.User.email, models_user.User.hashed_password,
                 models_user.User.is_active, models_user.User.kyc_valid,
                 models_user.User.language, models_user.User.user_type, models_user.User.token_version,
                 models_user.User.wallet_address)
    q = q.filter(models_user.User.email == form_data.username)

    user = q.first()
    if not user:
        _password_matches(form_data.password, None)
        _login_failure(
            db, request, guard, audit_account=form_data.username, detail="unknown_account"
        )
    if not _password_matches(form_data.password, user.hashed_password):
        _login_failure(
            db, request, guard, audit_account=form_data.username, detail="bad_password"
        )
    if not user.is_active:
        # The password was right, so this is not a guessing attempt: audit it
        # but do not charge it to the backoff.
        audit.record(
            db,
            event=audit.LOGIN,
            outcome=audit.FAILURE,
            request=request,
            account=form_data.username,
            user_id=user.id,
            detail="inactive",
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="server.Inactive user")

    principal = UserCurrentLogin(
        id=user.id,
        role=roles.ROLE_USER,
        email=user.email,
        kyc_valid=int(user.kyc_valid or 0),
        language=user.language,
        user_type=user.user_type,
        wallet_address=user.wallet_address,
    )
    issuance = sessions.create_session(
        db, user_id=user.id, role=roles.ROLE_USER, request=request
    )
    guard.success()
    audit.record(
        db,
        event=audit.LOGIN,
        outcome=audit.SUCCESS,
        request=request,
        account=form_data.username,
        user_id=user.id,
        detail="user",
    )
    return _token_response(
        principal=principal,
        token_version=int(user.token_version or 0),
        issuance=issuance,
        response=response,
    )


@router.get("/access_token_refresh", response_model=Token, summary="Refresh tokens")
def get_access_token_refresh(
        request: Request,
        response: Response,
        db: Session = Depends(_get_db),
        x_csrf_token: Optional[str] = Header(None),
):
    """Rotate the refresh cookie and issue a new access token.

    The presented token is read from the `HttpOnly` cookie, never from the
    `Authorization` header, and it is rotated on every use. A null or foreign
    cookie is a 401; a missing CSRF header is a 403.
    """
    presented = request.cookies.get(sessions.refresh_cookie_name())
    if not presented:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="server.Refresh token missing",
            headers={"WWW-Authenticate": "Bearer"},
        )

    session = sessions.authenticate_refresh(
        db, presented_token=presented, csrf_token=x_csrf_token
    )
    # Current account state decides the new claims: status, role, KYC and
    # wallet are read now, never copied from the previous token.
    principal, token_version = _principal_from_db(
        db, user_id=session.user_id, role=session.role
    )
    issuance = sessions.rotate_session(db, session, request=request)
    return _token_response(
        principal=principal,
        token_version=token_version,
        issuance=issuance,
        response=response,
    )


@router.post("/logout", summary="Revoke the current session")
def logout(
        request: Request,
        response: Response,
        db: Session = Depends(_get_db),
        x_csrf_token: Optional[str] = Header(None),
):
    """Server-side logout: revoke the refresh family and clear the cookies."""
    presented = request.cookies.get(sessions.refresh_cookie_name())
    if presented:
        sessions.revoke_session(
            db,
            presented_token=presented,
            csrf_token=x_csrf_token,
            reason=sessions.LOGOUT,
        )
    sessions.clear_auth_cookies(response)
    return {"ok": True}


@router.post("/create_user", response_model=CreatedUser)
async def create_user(
        request: Request,
        db: Session = Depends(_get_db),
        email: str = Form(..., max_length=100),
        password: str = Form(..., min_length=8, max_length=50),
        language: str = Form('es'),  # idioma para el mensaje de email
):
    """
    Se crea un usuario nuevo si es que se puede por la marca blanca
    """
    limiter = rate_limit.registration_limiter()
    try:
        limiter.hit(f"ip:{rate_limit.client_ip(request)}")
        limiter.hit(f"account:{rate_limit.account_key(email)}")
    except HTTPException as exc:
        audit.record(
            db,
            event=audit.REGISTRATION,
            outcome=audit.DENIED,
            request=request,
            account=email,
            detail=(
                "rate_limited"
                if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS
                else "rate_limit_unavailable"
            ),
        )
        raise

    # error si el email existe
    db_user = db.query(models_user.User).filter(models_user.User.email == email).first()
    if db_user:
        audit.record(
            db,
            event=audit.REGISTRATION,
            outcome=audit.FAILURE,
            request=request,
            account=email,
            detail="duplicate_email",
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="server.Email already registered")

    # el usuario no existe, lo creamos
    obj_in = Object()
    obj_in.email = email
    obj_in.hashed_password = _get_password_hash(password)
    obj_in.is_active = 1
    obj_in.language = language

    created = _create(db=db, obj_in=obj_in, table='users')
    audit.record(
        db,
        event=audit.REGISTRATION,
        outcome=audit.SUCCESS,
        request=request,
        account=email,
        user_id=getattr(created, "id", None),
        detail="created",
    )
    return CreatedUser(
        id=int(created.id),
        email=str(created.email),
        is_active=bool(created.is_active),
        kyc_valid=int(created.kyc_valid or 0),
        language=str(created.language),
    )


@router.post(
    "/password_reset/request",
    summary="Request a single-use password reset token",
)
def request_password_reset(
        payload: PasswordResetRequest,
        request: Request,
        background_tasks: BackgroundTasks,
        db: Session = Depends(_get_db),
):
    """Ask for a reset link. The answer is identical for every address.

    The token is mailed out of band and only its hash is stored. Delivery is a
    background task, so an unknown account and a real one take the same time to
    answer; the per-account and per-IP budgets are charged either way.
    """
    guard = rate_limit.reset_request_guard(request, account=payload.email)
    _reject_if_throttled(
        db, request, guard, event=audit.PASSWORD_RESET_REQUEST, account=payload.email
    )

    token = password_reset.request_token(
        db, email=payload.email, requested_ip=rate_limit.client_ip(request)
    )
    # Charged for unknown addresses too: otherwise the counter itself would
    # tell an attacker which addresses exist.
    guard.failure()
    audit.record(
        db,
        event=audit.PASSWORD_RESET_REQUEST,
        outcome=audit.SUCCESS if token else audit.FAILURE,
        request=request,
        account=payload.email,
        detail="issued" if token else "unknown_account",
    )

    if token:
        background_tasks.add_task(
            emails.send_email_password_reset,
            language=payload.language,
            email=password_reset.normalize_email(payload.email),
            token=token,
            ttl_minutes=int(config.settings.AUTH_RESET_TOKEN_TTL_MINUTES),
        )
    return {"ok": True}


@router.post(
    "/password_reset/confirm",
    summary="Consume a reset token and set a new password",
)
def confirm_password_reset(
        payload: PasswordResetConfirm,
        request: Request,
        db: Session = Depends(_get_db),
):
    """Single-use confirmation. Unknown, expired and reused tokens are equal."""
    limiter = rate_limit.reset_confirm_limiter()
    try:
        limiter.hit(f"ip:{rate_limit.client_ip(request)}")
    except HTTPException as exc:
        audit.record(
            db,
            event=audit.PASSWORD_RESET_CONFIRM,
            outcome=audit.DENIED,
            request=request,
            detail=(
                "rate_limited"
                if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS
                else "rate_limit_unavailable"
            ),
        )
        raise

    try:
        user_id = password_reset.confirm(
            db, token=payload.token, new_password=payload.new_password
        )
    except password_reset.ResetTokenInvalid as exc:
        audit.record(
            db,
            event=audit.PASSWORD_RESET_CONFIRM,
            outcome=audit.FAILURE,
            request=request,
            detail=exc.reason,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_RESET_TOKEN
        )

    audit.record(
        db,
        event=audit.PASSWORD_RESET_CONFIRM,
        outcome=audit.SUCCESS,
        request=request,
        user_id=user_id,
        detail="changed",
    )
    return {"ok": True}
