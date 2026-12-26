"""Pydantic schemas for auth endpoints."""

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr


class SignupRequest(BaseModel):
    email: EmailStr
    name: str
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    #: Absent when the password was right and a second step is still asked for (`two_step_required`).
    access_token: str | None = None
    refresh_token: str | None = None
    token_type: str = "bearer"
    two_step_required: bool = False
    #: A five-minute ticket for `POST /api/auth/login/two-step`; it says the password was right, nothing more.
    two_step_token: str | None = None


class TwoStepLogin(BaseModel):
    two_step_token: str
    #: The six digits from the authenticator app, or one recovery code.
    code: str


class TwoStepCode(BaseModel):
    code: str


class RefreshRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ForgotPasswordResponse(BaseModel):
    """Response for /forgot-password.

    ``message`` is always the same regardless of whether the email exists —
    we never leak account existence, and the link itself goes only by email.
    """
    message: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


class ResetPasswordResponse(BaseModel):
    message: str


class OrgMembership(BaseModel):
    org_id: uuid.UUID
    org_name: str
    org_slug: str
    role: str
    status: str = "active"

    model_config = {"from_attributes": True}


class ImpersonatedBy(BaseModel):
    id: uuid.UUID
    email: str


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    created_at: datetime
    orgs: list[OrgMembership] = []
    platform_role: str | None = None
    disabled: bool = False
    #: Two-step sign-in is on for this login.
    two_step: bool = False
    #: Set when this session is a super admin acting as the person.
    impersonated_by: ImpersonatedBy | None = None

    model_config = {"from_attributes": True}
