"""Auth endpoints: signup, login, refresh, logout, me, forgot/reset password."""

import logging
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from auth import (
    hash_password,
    verify_password,
    validate_password_strength,
    create_access_token,
    create_refresh_token,
    create_password_reset_token,
    decode_token,
    blacklist_token,
    check_login_attempts,
    record_failed_attempt,
    clear_failed_attempts,
    get_current_user,
    DISABLED_MESSAGE,
)
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMember, Organization
from platform_admin import record_sign_in
from schemas.auth import (
    SignupRequest,
    LoginRequest,
    TokenResponse,
    RefreshRequest,
    UserResponse,
    OrgMembership,
    ImpersonatedBy,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    ResetPasswordRequest,
    ResetPasswordResponse,
    TwoStepCode,
    TwoStepLogin,
)
from services import two_step as TS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", response_model=TokenResponse, status_code=201)
async def signup(req: SignupRequest, db: AsyncSession = Depends(get_db)):
    # Validate password strength
    password_error = validate_password_strength(req.password)
    if password_error:
        raise HTTPException(status_code=400, detail=password_error)

    # Check if email already exists
    existing = await db.execute(
        select(PlatformUser).where(PlatformUser.email == req.email)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email already registered")

    user = PlatformUser(
        email=req.email,
        name=req.name,
        password_hash=hash_password(req.password),
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    await record_sign_in(user, db)

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    # Check for account lockout
    check_login_attempts(req.email)

    result = await db.execute(
        select(PlatformUser).where(PlatformUser.email == req.email)
    )
    user = result.scalar_one_or_none()
    if not user or not verify_password(req.password, user.password_hash):
        record_failed_attempt(req.email)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    # A disabled login is refused with its own words, and the attempt is not
    # a failed one: the password was right.
    if user.disabled_at is not None:
        raise HTTPException(status_code=401, detail=DISABLED_MESSAGE)

    # Successful login — clear failed attempts
    clear_failed_attempts(req.email)
    if user.two_step_on_at is not None:
        # the password was right; the code is asked for next, on a ticket that says only that
        return TokenResponse(two_step_required=True, two_step_token=_two_step_ticket(user.id))
    await record_sign_in(user, db)

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


# --------------------------------------------------------------------------- #
# Two-step sign-in (services/two_step.py)
# --------------------------------------------------------------------------- #

TWO_STEP_TICKET_MINUTES = 5


def _two_step_ticket(user_id: uuid.UUID) -> str:
    from datetime import timedelta
    from jose import jwt
    from auth import JWT_ALGORITHM, SECRET_KEY
    return jwt.encode({"sub": str(user_id), "type": "two_step", "jti": str(uuid.uuid4()),
                       "exp": datetime.now(timezone.utc) + timedelta(minutes=TWO_STEP_TICKET_MINUTES)},
                      SECRET_KEY, algorithm=JWT_ALGORITHM)


def _spend(user: PlatformUser, code: str) -> bool:
    """True if `code` is this login's authenticator code (not used before) or one of its recovery codes; either is
    spent. Nothing is committed here."""
    secret = TS.unseal(user.two_step_secret)
    if secret:
        step = TS.check(secret, code, last_step=user.two_step_last_step)
        if step is not None:
            user.two_step_last_step = step
            return True
    left = TS.use_recovery(user.two_step_recovery, code)
    if left is not None:
        user.two_step_recovery = left
        return True
    return False


@router.post("/login/two-step", response_model=TokenResponse)
async def login_two_step(req: TwoStepLogin, db: AsyncSession = Depends(get_db)):
    """The second step: the code from the authenticator app (or a recovery code) after the right password."""
    payload = decode_token(req.two_step_token, expected_type="two_step")
    user = await db.get(PlatformUser, uuid.UUID(payload["sub"]))
    if user is None or user.two_step_on_at is None:
        raise HTTPException(status_code=401, detail="Sign in again.")
    if user.disabled_at is not None:
        raise HTTPException(status_code=401, detail=DISABLED_MESSAGE)
    key = f"two-step:{user.email}"
    check_login_attempts(key)                     # five wrong codes lock it as five wrong passwords would
    if not _spend(user, req.code):
        record_failed_attempt(key)
        raise HTTPException(status_code=401, detail="That code isn't right, or it has been used. Try the newest one.")
    clear_failed_attempts(key)
    await db.commit()
    await record_sign_in(user, db)
    return TokenResponse(access_token=create_access_token(user.id), refresh_token=create_refresh_token(user.id))


@router.get("/two-step")
async def two_step_status(current_user: PlatformUser = Depends(get_current_user)):
    return {"on": current_user.two_step_on_at is not None,
            "since": current_user.two_step_on_at.isoformat() if current_user.two_step_on_at else None,
            "recovery_left": len(current_user.two_step_recovery or []),
            # a login that signs in with Google, Microsoft or SSO has no password here: its provider asks for the
            # second step, where its organisation already sets it
            "password_sign_in": bool(current_user.password_hash)}


@router.post("/two-step/setup")
async def two_step_setup(current_user: PlatformUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """A new secret for the authenticator app. It does nothing until a code from it is given back (`/two-step/on`)."""
    if current_user.two_step_on_at is not None:
        raise HTTPException(status_code=409, detail="Two-step sign-in is already on. Turn it off first to set up another phone.")
    if not current_user.password_hash:
        raise HTTPException(status_code=422, detail="You sign in with Google, Microsoft or your organisation's SSO, "
                                                    "so the second step is set there.")
    secret = TS.new_secret()
    try:
        current_user.two_step_secret = TS.seal(secret)
    except TS.crypto.CryptoError as exc:
        logger.error("two-step setup cannot seal a secret: %s", exc)
        raise HTTPException(status_code=503, detail="Two-step sign-in can't be set up on this server yet: its "
                                                    "encryption key is missing. Ask Forge support.") from exc
    current_user.two_step_last_step = None
    await db.commit()
    return {"secret": secret, "link": TS.link(secret, current_user.email)}


@router.post("/two-step/on")
async def two_step_on(req: TwoStepCode, current_user: PlatformUser = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    """Turned on by the first code from the app: proof the phone has the secret. The recovery codes are shown once."""
    if current_user.two_step_on_at is not None:
        raise HTTPException(status_code=409, detail="Two-step sign-in is already on.")
    secret = TS.unseal(current_user.two_step_secret)
    if not secret:
        raise HTTPException(status_code=422, detail="Start the setup first.")
    step = TS.check(secret, req.code, last_step=None)
    if step is None:
        raise HTTPException(status_code=422, detail="That code isn't right. Check the phone's clock, and type the newest code.")
    codes, hashes = TS.new_recovery_codes()
    current_user.two_step_last_step, current_user.two_step_recovery = step, hashes
    current_user.two_step_on_at = datetime.now(timezone.utc)
    await db.commit()
    logger.info("two-step sign-in turned on for %s", current_user.id)
    return {"on": True, "recovery_codes": codes}


@router.post("/two-step/off")
async def two_step_off(req: TwoStepCode, current_user: PlatformUser = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """Off only with a current code or a recovery code: a session left open is not enough to take it away."""
    if current_user.two_step_on_at is None:
        return {"on": False}
    if not _spend(current_user, req.code):
        raise HTTPException(status_code=422, detail="That code isn't right, or it has been used.")
    current_user.two_step_on_at = None
    current_user.two_step_secret = current_user.two_step_recovery = current_user.two_step_last_step = None
    await db.commit()
    logger.info("two-step sign-in turned off for %s", current_user.id)
    return {"on": False}


@router.post("/two-step/recovery-codes")
async def two_step_new_recovery(req: TwoStepCode, current_user: PlatformUser = Depends(get_current_user),
                                db: AsyncSession = Depends(get_db)):
    """Ten new recovery codes for a current code; the old ones stop working."""
    if current_user.two_step_on_at is None:
        raise HTTPException(status_code=422, detail="Two-step sign-in is off.")
    if not _spend(current_user, req.code):
        raise HTTPException(status_code=422, detail="That code isn't right, or it has been used.")
    codes, current_user.two_step_recovery = TS.new_recovery_codes()
    await db.commit()
    return {"recovery_codes": codes}


@router.post("/refresh", response_model=TokenResponse)
async def refresh(req: RefreshRequest, db: AsyncSession = Depends(get_db)):
    """Exchange a refresh token for a new access + refresh token pair (rotation)."""
    payload = decode_token(req.refresh_token, expected_type="refresh")
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    # THE PERSON IS LOOKED UP AGAIN. A refresh used to mint a new pair for
    # whatever id the old token carried; a login disabled or deleted in the
    # meantime would have lived on for another week.
    user = await db.get(PlatformUser, uuid.UUID(user_id))
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")
    if user.disabled_at is not None:
        raise HTTPException(status_code=401, detail=DISABLED_MESSAGE)

    # Blacklist the old refresh token (rotation)
    blacklist_token(req.refresh_token)

    # Issue new token pair
    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/logout", status_code=204)
async def logout(
    current_user: PlatformUser = Depends(get_current_user),
):
    """Logout — blacklist is handled client-side by clearing tokens.
    If a refresh token is provided in future, it can be blacklisted here."""
    return None


@router.get("/me", response_model=UserResponse)
async def get_me(
    request: Request,
    current_user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Load org memberships — a removed organisation is not one of theirs any
    # more; a blocked one is listed with its status, so the UI can say why.
    result = await db.execute(
        select(OrgMember)
        .where(OrgMember.user_id == current_user.id)
        .where(OrgMember.invite_status == "accepted")
        .options(selectinload(OrgMember.organization))
    )
    memberships = [m for m in result.scalars().all() if not m.organization.is_removed]

    orgs = [
        OrgMembership(
            org_id=m.org_id,
            org_name=m.organization.name,
            org_slug=m.organization.slug,
            role=m.role.value,
            status=m.organization.status,
        )
        for m in memberships
    ]

    actor = getattr(request.state, "actor", None)
    impersonated = getattr(request.state, "impersonated_by", None)
    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        name=current_user.name,
        created_at=current_user.created_at,
        orgs=orgs,
        platform_role=current_user.platform_role,
        disabled=current_user.disabled_at is not None,
        two_step=current_user.two_step_on_at is not None,
        impersonated_by=ImpersonatedBy(id=actor.id, email=actor.email) if impersonated and actor else None,
    )


# --------------------------------------------------------------------------- #
# Password reset
# --------------------------------------------------------------------------- #


def _build_reset_url(request: Request, token: str) -> str:
    """Prefer FORGE_APP_BASE_URL (set in prod to the canonical frontend
    origin) over the request's own origin, so that reset links land on
    the public URL even when the request came in on a different host
    (e.g. localhost, an internal LB address)."""
    base = os.environ.get("FORGE_APP_BASE_URL", "").rstrip("/")
    if not base:
        base = str(request.base_url).rstrip("/")
    return f"{base}/reset-password?token={token}"


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
async def forgot_password(
    req: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Send a password-reset link to the account's own address.

    Always returns 200 with the same generic message — never leaks whether
    the account exists. The link goes only to the inbox: anyone can ask for
    any address, so a link in the answer was a takeover of any login,
    super admins included (audit, 2026-11-01). Where the platform sends no
    mail, a super admin issues a link from the cockpit
    (`POST /api/admin/people/{id}/reset-link`); on a development platform
    the mail, link and all, is written to the log.
    """
    generic = ForgotPasswordResponse(
        message="If an account exists for that email, a reset link has been sent to it.",
    )

    result = await db.execute(
        select(PlatformUser).where(PlatformUser.email == req.email.lower())
    )
    user = result.scalar_one_or_none()
    if not user:
        logger.info("[forgot-password] no user for email; returning generic response")
        return generic

    token = create_password_reset_token(user.id)
    reset_url = _build_reset_url(request, token)
    from services.email_service import send_email

    sent = await send_email(user.email, "password_reset", {"reset_url": reset_url, "name": user.name or ""})
    logger.info("[forgot-password] reset link for user_id=%s %s", user.id, "sent" if sent else "NOT sent (no mail provider)")

    return generic


@router.post("/reset-password", response_model=ResetPasswordResponse)
async def reset_password(
    req: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
):
    """Consume a reset token and set a new password.

    Token is single-use: on success it's added to the blacklist so the
    same link can't reset twice. Password must pass the strength gate.
    """
    # Validate strength BEFORE decode so a weak-password error doesn't
    # burn the token — the user can retry with the same link.
    strength_error = validate_password_strength(req.new_password)
    if strength_error:
        raise HTTPException(status_code=400, detail=strength_error)

    payload = decode_token(req.token, expected_type="password_reset")
    user_id_str = payload.get("sub")
    if not user_id_str:
        raise HTTPException(status_code=400, detail="Invalid reset token")
    try:
        user_id = uuid.UUID(user_id_str)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid reset token")

    result = await db.execute(select(PlatformUser).where(PlatformUser.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        # Token verified but user vanished — unlikely but treat as invalid.
        raise HTTPException(status_code=400, detail="Invalid reset token")

    user.password_hash = hash_password(req.new_password)
    await db.commit()

    # Single-use: burn the token so the same link can't reset again.
    blacklist_token(req.token)
    # Also clear any failed-attempt counter so the user isn't locked out
    # right after a successful reset.
    clear_failed_attempts(user.email)

    logger.info("[reset-password] password updated for user_id=%s", user_id)
    return ResetPasswordResponse(message="Password updated. You can now log in.")
