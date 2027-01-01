"""The platform's permission catalogue and what each built-in role holds.

The built-in roles are what every membership could do before roles existed;
these tests are the promise that nobody loses anything until their
organisation gives them a custom role.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from models.org import OrgMemberRole
from services import platform_permissions as P

EXPECTED = {
    "app.view", "app.create", "app.edit", "app.build", "app.publish_test", "app.publish_production",
    "app.delete", "app.settings", "app.export", "data.studio", "org.members", "org.roles",
    "org.integrations", "org.billing", "org.skills",
}


def test_the_catalogue_has_every_action_once_with_a_label_and_a_known_group():
    ids = [a.id for a in P.ACTIONS]
    assert set(ids) == EXPECTED and len(ids) == len(set(ids))
    for a in P.ACTIONS:
        assert a.label and a.description and a.group in P.GROUPS
    assert {c["id"] for c in P.catalogue()} == EXPECTED


def test_owner_and_admin_hold_everything_and_a_member_holds_what_members_always_could():
    assert P.actions_for(OrgMemberRole.owner) == P.ALL
    assert P.actions_for(OrgMemberRole.admin) == P.ALL
    member = P.actions_for(OrgMemberRole.member)
    # What any member could do before roles: build, change, publish, delete, export, Data Studio.
    assert member == {"app.view", "app.create", "app.edit", "app.build", "app.publish_test",
                      "app.publish_production", "app.delete", "app.export", "data.studio"}
    # And none of what was always the admins': settings, people, integrations, money, skills.
    assert not member & {"app.settings", "org.members", "org.roles", "org.integrations", "org.billing", "org.skills"}


def test_a_custom_role_replaces_the_built_in_set_but_never_an_owners():
    builder = SimpleNamespace(permissions={"actions": ["app.view", "app.build", "app.publish_test"]})
    assert P.actions_for(OrgMemberRole.member, builder) == {"app.view", "app.build", "app.publish_test"}
    assert P.actions_for(OrgMemberRole.admin, builder) == {"app.view", "app.build", "app.publish_test"}
    assert P.actions_for(OrgMemberRole.owner, builder) == P.ALL
    assert P.actions_for(OrgMemberRole.member, builder, super_admin=True) == P.ALL


def test_a_role_limited_to_chosen_apps_holds_its_app_actions_on_those_apps_only():
    corner_shop, acme = uuid.uuid4(), uuid.uuid4()
    scoped = SimpleNamespace(permissions={"actions": ["app.view", "app.edit", "data.studio"],
                                          "projects": [str(corner_shop)]})
    assert P.actions_for(OrgMemberRole.member, scoped, project_id=corner_shop) == {"app.view", "app.edit", "data.studio"}
    assert P.actions_for(OrgMemberRole.member, scoped, project_id=acme) == {"data.studio"}
    # Asked about no app in particular, the role says what it holds somewhere.
    assert P.actions_for(OrgMemberRole.member, scoped) == {"app.view", "app.edit", "data.studio"}


def test_an_unknown_permission_is_refused_not_dropped_and_order_follows_the_catalogue():
    assert P.clean_actions(["org.roles", "app.view", "app.view"]) == ["app.view", "org.roles"]
    with pytest.raises(HTTPException) as e:
        P.clean_actions(["app.view", "app.fly"])
    assert e.value.status_code == 400 and "app.fly" in e.value.detail


def test_the_refusal_names_the_missing_permission_in_a_sentence():
    text = P.refusal("app.publish_production")
    assert "Publish to Production" in text and "app.publish_production" in text and text.endswith(".")


def test_the_built_in_roles_are_listed_with_their_actions():
    roles = {r["id"]: r for r in P.builtin_roles()}
    assert set(roles) == {"owner", "admin", "member"}
    assert set(roles["owner"]["actions"]) == EXPECTED
    assert "app.settings" not in roles["member"]["actions"]
