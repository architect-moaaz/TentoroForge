"""Shapes for who may open an app, and asking to."""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class MyPlace(BaseModel):
    """The signed-in person in one organisation."""
    role: str
    is_admin: bool
    #: Waiting for an admin's answer; only told to admins.
    waiting: int = 0


class Named(BaseModel):
    id: uuid.UUID
    name: str


class AppRule(BaseModel):
    project_id: uuid.UUID
    name: str
    description: str | None
    status: str
    mode: Literal["auto", "everyone", "restricted"]
    #: The whole organisation, as things stand.
    open_to_all: bool
    allow_outsiders: bool
    #: The departments that open it as things stand (chosen, or worked out), without those under them.
    departments: list[Named]
    groups: list[Named]
    roles: list[Named]
    people: list[Named]
    #: In automatic: what the app was taken for, and the words that said so.
    guess: str
    because: list[str]
    for_public: bool
    #: Plainly some department's, and the organisation has no such department.
    no_match: bool
    #: People an admin let in one by one.
    let_in: int


class AppRules(BaseModel):
    apps: list[AppRule]
    #: A published app can reach this platform to ask (FORGE_PUBLIC_URL).
    live_checks: bool


class AppRuleSet(BaseModel):
    mode: Literal["auto", "everyone", "restricted"]
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    group_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    role_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    allow_outsiders: bool = False


class AskIn(BaseModel):
    #: What the list of apps gave as its id.
    app: uuid.UUID
    note: str = Field(default="", max_length=500)


class GrantIn(BaseModel):
    project_id: uuid.UUID
    email: EmailStr


class AnswerIn(BaseModel):
    note: str = Field(default="", max_length=500)


class RequestRow(BaseModel):
    id: uuid.UUID
    app_name: str
    #: Empty for the person who asked, until they may open it.
    project_id: uuid.UUID | None
    email: str
    name: str | None
    department: str | None
    title: str | None
    #: In People, or a member here; False for somebody from outside.
    known: bool
    source: str
    email_proved: bool
    note: str | None
    status: str
    asked_at: datetime
    decided_at: datetime | None
    decided_by: str | None
    decision_note: str | None


class SignInCheck(BaseModel):
    email: EmailStr
    proved: bool = False


class SignInAsk(BaseModel):
    email: EmailStr
    name: str = Field(default="", max_length=255)
    proved: bool = False
    note: str = Field(default="", max_length=500)
