"""DITANS (wzml1sa6, 2026-12-18): "Admin credential - once logged in its
showing recruiter, this credential we required to approve organization".

Anyone may sign up as a Candidate, an Organisation Admin (an employer's own
admin) or an Agency User. `admin_role` set aside only `security.signupRole`
(Candidate), so the ranking made admin@example.com an Organisation Admin: it
landed on the recruiter home, and the DITANS staff pages — the organisation
approval queue among them — refused it. Every seed put it back.

Two faults, each held here:
1. Every role a person may choose at signup is set aside, not only the
   default one.
2. With those set aside, an employer's staff role (Recruiter) still ranked
   first: it opens the employer's many pages. The pages no sign-up role opens
   — the platform's own back office — count first.
"""
from services.blueprint.account_model import admin_role

CAND, ORG, AGENCY, RECRUITER, OPS, PRICING = (f"ROLE-00{i}" for i in range(1, 7))


def _page(pid, users, access="role_restricted"):
    return {"id": pid, "route": f"/{pid.lower()}", "access": access, "users": users}


def _ditans():
    employer = [_page(f"PAGE-1{i:02d}", [ORG, RECRUITER]) for i in range(12)]
    agency = [_page(f"PAGE-2{i:02d}", [AGENCY, RECRUITER]) for i in range(3)]
    staff = [_page(f"PAGE-3{i:02d}", [OPS]) for i in range(4)] + [_page("PAGE-400", [PRICING])]
    shared = [_page("PAGE-500", [OPS, PRICING, ORG])]
    return {
        "security": {"signupRole": CAND, "signupRoles": [CAND, ORG, AGENCY]},
        "roles": [{"id": CAND, "name": "Candidate"}, {"id": ORG, "name": "Organisation Admin"},
                  {"id": AGENCY, "name": "Agency User"}, {"id": RECRUITER, "name": "Recruiter"},
                  {"id": OPS, "name": "DITANS Operations"}, {"id": PRICING, "name": "DITANS Pricing"}],
        "pages": [_page("PAGE-001", [CAND])] + employer + agency + staff + shared,
    }


def test_no_role_chosen_at_signup_is_the_admins():
    assert admin_role(_ditans()) not in ("Candidate", "Organisation Admin", "Agency User")


def test_the_back_office_outranks_an_employers_staff():
    # Recruiter opens 15 restricted pages, DITANS Operations 5; only the
    # latter's are pages no one who signs themselves up reaches.
    assert admin_role(_ditans()) == "DITANS Operations"


def test_signup_roles_may_be_named_by_name():
    doc = _ditans()
    doc["security"]["signupRoles"] = ["Candidate", "Organisation Admin", "Agency User"]
    assert admin_role(doc) == "DITANS Operations"


def test_one_signup_role_still_works_as_before():
    doc = {
        "security": {"signupRole": "ROLE-002"},
        "roles": [{"id": "ROLE-001", "name": "Manager"}, {"id": "ROLE-002", "name": "Customer"}],
        "pages": [_page("PAGE-001", ["ROLE-002"]), _page("PAGE-002", ["ROLE-002"]),
                  _page("PAGE-003", ["ROLE-001"])],
    }
    assert admin_role(doc) == "Manager"


def test_when_every_role_signs_up_one_is_still_chosen():
    doc = _ditans()
    doc["roles"] = [r for r in doc["roles"] if r["id"] in (CAND, ORG, AGENCY)]
    assert admin_role(doc) in ("Candidate", "Organisation Admin", "Agency User")


def test_a_role_called_admin_still_wins():
    doc = _ditans()
    doc["roles"].append({"id": "ROLE-009", "name": "Admin"})
    assert admin_role(doc) == "Admin"


def test_one_signup_role_that_runs_the_place_keeps_the_old_ranking():
    # FitTrackr (qpqhdugb): the gym owner signs up; the Member's own portal is
    # what the owner does not open. The Member is never the built-in admin.
    OWNER, DESK, TRAINER, MEMBER = "ROLE-001", "ROLE-002", "ROLE-003", "ROLE-004"
    doc = {
        "security": {"signupRole": OWNER},
        "roles": [{"id": OWNER, "name": "Gym Owner/Admin"}, {"id": DESK, "name": "Receptionist"},
                  {"id": TRAINER, "name": "Trainer"}, {"id": MEMBER, "name": "Member"}],
        "pages": [_page(f"PAGE-1{i:02d}", [OWNER, DESK]) for i in range(8)]
               + [_page("PAGE-200", [OWNER, DESK, TRAINER]), _page("PAGE-201", [OWNER, TRAINER])]
               + [_page(f"PAGE-3{i:02d}", [MEMBER]) for i in range(2)]
               + [_page("PAGE-400", [OWNER, DESK, MEMBER])],
    }
    assert admin_role(doc) == "Receptionist"
