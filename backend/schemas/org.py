"""Pydantic schemas for org management endpoints."""

import uuid
from datetime import datetime

from typing import Annotated

from pydantic import BaseModel, EmailStr, StringConstraints

#: A name somebody typed: trimmed, never blank.
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
EmployeeId = Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)]


# ---------------------------------------------------------------------------
# Organization
# ---------------------------------------------------------------------------

class OrgCreate(BaseModel):
    name: str
    slug: str
    logo_url: str | None = None


class OrgUpdate(BaseModel):
    name: str | None = None
    slug: str | None = None
    logo_url: str | None = None
    settings: dict | None = None


class OrgResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    logo_url: str | None
    settings: dict | None
    status: str = "active"
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Invite
# ---------------------------------------------------------------------------

class InviteRequest(BaseModel):
    email: EmailStr
    role: str = "member"


class InviteResponse(BaseModel):
    id: uuid.UUID
    invite_email: str | None
    role: str
    invite_status: str
    #: True when the person already had an account and is a member now.
    joined: bool = False
    #: True when the platform's mail service took the invitation.
    emailed: bool = False
    #: Where the invitee signs up; "" when the platform address is unknown.
    invite_url: str = ""

    model_config = {"from_attributes": True}


class MemberRow(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    email: str | None
    name: str | None
    role: str
    invite_status: str
    joined_at: datetime | None
    created_at: datetime | None


# ---------------------------------------------------------------------------
# Department
# ---------------------------------------------------------------------------

class DepartmentCreate(BaseModel):
    name: Name
    description: str | None = None
    parent_id: uuid.UUID | None = None
    head_person_id: uuid.UUID | None = None


class DepartmentUpdate(BaseModel):
    name: Name | None = None
    description: str | None = None
    parent_id: uuid.UUID | None = None
    head_person_id: uuid.UUID | None = None


class DepartmentResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    parent_id: uuid.UUID | None
    head_person_id: uuid.UUID | None
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Team
# ---------------------------------------------------------------------------

class TeamCreate(BaseModel):
    name: Name
    description: str | None = None
    department_id: uuid.UUID | None = None
    lead_person_id: uuid.UUID | None = None


class TeamUpdate(BaseModel):
    name: Name | None = None
    description: str | None = None
    department_id: uuid.UUID | None = None
    lead_person_id: uuid.UUID | None = None


class TeamResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    department_id: uuid.UUID | None
    lead_person_id: uuid.UUID | None
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Person
# ---------------------------------------------------------------------------

class PersonCreate(BaseModel):
    email: EmailStr
    first_name: ShortName
    last_name: ShortName
    #: The organisation's own ID for the person; no two share one.
    employee_id: EmployeeId | None = None
    #: The roles they hold (`org_roles`).
    role_ids: list[uuid.UUID] | None = None
    title: str | None = None
    department_id: uuid.UUID | None = None
    #: The home team; also the first of `team_ids` when only those are given.
    team_id: uuid.UUID | None = None
    #: Every team the person is in (a person may be in more than one).
    team_ids: list[uuid.UUID] | None = None
    manager_id: uuid.UUID | None = None


class PersonUpdate(BaseModel):
    email: EmailStr | None = None
    first_name: ShortName | None = None
    last_name: ShortName | None = None
    employee_id: EmployeeId | None = None
    role_ids: list[uuid.UUID] | None = None
    title: str | None = None
    department_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    team_ids: list[uuid.UUID] | None = None
    manager_id: uuid.UUID | None = None
    is_active: bool | None = None


class PersonResponse(BaseModel):
    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    employee_id: str | None = None
    title: str | None
    department_id: uuid.UUID | None
    team_id: uuid.UUID | None
    team_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    manager_id: uuid.UUID | None
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class TeamMemberAdd(BaseModel):
    person_id: uuid.UUID


# ---------------------------------------------------------------------------
# Role
# ---------------------------------------------------------------------------

class RoleCreate(BaseModel):
    name: ShortName
    description: str | None = None
    permissions: dict | None = None


class RoleUpdate(BaseModel):
    name: ShortName | None = None
    description: str | None = None
    permissions: dict | None = None


class RoleResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    is_default: bool
    permissions: dict | None
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Group
# ---------------------------------------------------------------------------

class GroupCreate(BaseModel):
    name: Name
    description: str | None = None


class GroupUpdate(BaseModel):
    name: Name | None = None
    description: str | None = None


class GroupMemberAdd(BaseModel):
    person_id: uuid.UUID


class GroupMemberRow(BaseModel):
    id: uuid.UUID
    person_id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    title: str | None


class GroupMembersUpdate(BaseModel):
    person_ids: list[uuid.UUID]


class GroupResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    member_count: int = 0
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Bulk Import
# ---------------------------------------------------------------------------

class ImportColumnMapping(BaseModel):
    """Maps CSV/JSON source columns to person fields.

    Defaults assume column names match field names.
    Set a field to null to skip that column.
    """
    email: str = "email"
    first_name: str = "first_name"
    last_name: str = "last_name"
    title: str = "title"
    department: str = "department"
    team: str = "team"
    manager_email: str = "manager_email"


class ImportRowError(BaseModel):
    row: int
    field: str
    message: str
    value: str | None = None


class ImportResult(BaseModel):
    total_rows: int
    imported: int
    skipped: int
    errors: list[ImportRowError]
