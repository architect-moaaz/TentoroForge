"""Which agents read a skill: decided per skill, for today's library and for skills added later."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services import skill_library as lib
from services import skill_router as router
from services import skills as sk

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "skill_routing.json"


def org(slug, name, category, description="Guidance for building apps well.", tags=(), **extra):
    return sk._custom(slug, {"name": name, "description": description, "category": category, "tags": list(tags),
                             "body": "x" * 400, **extra})


def test_the_routing_of_every_library_skill_is_the_one_a_person_reviewed():
    """A change in who reads a skill is a decision: it shows up as a diff of this file."""
    golden = json.loads(GOLDEN.read_text())
    now = {s.slug: list(s.build_agents) for s in lib.library().values()}
    assert now == golden, "routing changed: review it, then regenerate tests/fixtures/skill_routing.json"


def test_a_design_skill_reaches_the_design_agents_and_no_other():
    s = lib.library()["frontend-design"]
    assert set(s.build_agents) == {"ui_director", "accessibility"}


def test_native_skills_reach_only_the_native_agent_never_the_web_ones():
    for slug in ("animate-expo", "expo-router", "react-native-design", "mobile-ios-design", "eas-app-stores",
                 "expo-design-system", "expo-data-fetching", "react-native-architecture"):
        assert lib.library()[slug].build_agents == ("native_engineer",), slug


def test_skills_about_things_forge_does_not_build_are_not_read_by_build_agents():
    for slug in ("vue-expert", "astro", "fastapi-expert", "workers-best-practices", "firebase-expert", "supabase"):
        assert lib.library()[slug].build_agents == (), slug


def test_work_done_outside_the_app_is_applied_by_smith_alone():
    for slug in ("ads", "ad-creative", "aso", "attribution", "social", "pr-writer", "shipping-and-launch",
                 "ci-cd-and-automation", "multi-stage-dockerfile", "systematic-debugging", "documentation-writer"):
        assert lib.library()[slug].build_agents == (), slug


def test_no_skill_reaches_more_agents_than_it_should():
    """No skill is read by a crowd: at most five build agents, and most by one to three."""
    sizes = [len(s.build_agents) for s in lib.library().values()]
    assert max(sizes) <= 5
    assert sum(1 for n in sizes if n <= 3) >= 0.85 * len(sizes)


def test_every_category_default_is_a_real_agent():
    for cat, agents in router.CATEGORY_DEFAULT.items():
        assert cat in lib.CATEGORIES
        assert set(agents) <= set(router.AGENTS)
    assert set(lib.CATEGORIES) <= set(router.CATEGORY_DEFAULT), "a category with no default"


def test_every_rule_names_real_agents_and_real_categories():
    for r in router.RULES:
        assert set(r.agents) <= set(router.AGENTS), r.why
        assert r.categories <= set(lib.CATEGORIES), r.why


# ---- skills that will be added later ------------------------------------------------------------------

@pytest.mark.parametrize("slug,name,category,tags,expect", [
    # a new web-framework skill filed as frontend is read by the page and kit engineers
    ("remix-patterns", "Remix patterns", "frontend", ["react", "routing"], {"ui_engineer", "kit_engineer"}),
    # a new stack Forge does not build: nobody on the build
    ("svelte-kit-guide", "SvelteKit guide", "frontend", ["svelte"], set()),
    ("angular-signals", "Angular signals", "frontend", [], set()),
    # a native skill filed under design still goes to the native agent only
    ("expo-notifications", "Expo notifications", "engineering", ["expo"], {"native_engineer"}),
    ("react-native-skia", "React Native Skia", "design", [], {"native_engineer"}),
    # colour and type
    ("colour-theory", "Colour theory for interfaces", "design", ["colour", "palette"], {"ui_director", "accessibility"}),
    # new copy skill
    ("brand-voice", "Brand voice", "content", [], {"page_design"}),
    # data
    ("sql-window-functions", "SQL window functions", "engineering", ["sql"], {"data_model"}),
    ("funnel-charts", "Funnel charts", "data", [], {"analytics"}),
    # nothing matches and the category has no build reader: Smith alone
    ("kubernetes-ops", "Kubernetes operations", "engineering", [], set()),
    ("legal-templates", "Legal templates", "documents", [], set()),
    # security
    ("oauth-pitfalls", "OAuth pitfalls", "security", [], {"security"}),
])
def test_a_new_skill_finds_its_agents_from_what_it_is(slug, name, category, tags, expect):
    s = org(slug, name, category, tags=tags)
    assert set(s.build_agents) == expect, (s.agents, s.routed_by)
    assert s.agents[-1] == "smith"


def test_a_long_description_that_mentions_everything_does_not_widen_the_routing():
    wide = "Covers design, SQL, payments, security, animation, SEO, Expo, workflows and databases."
    s = org("plain-notes", "Plain notes", "engineering", description=wide)
    assert s.build_agents == ()


def test_an_unknown_category_is_not_a_reason_to_guess_an_agent():
    s = sk._custom("odd-one", {"name": "Odd", "description": "d", "category": "nonsense", "body": "x" * 400})
    assert s.category == "engineering" and s.build_agents == ()


def test_naming_agents_on_a_skill_wins_and_is_checked():
    s = org("hand-picked", "Hand picked", "marketing", agents=["ui_director"])
    assert s.build_agents == ("ui_director",) and s.routed_by == "named on the skill"
    with pytest.raises(router.RouteError, match="unknown agents"):
        router.route(slug="x", declared=["no_such_agent"])
    with pytest.raises(router.RouteError, match="runs no model"):
        router.route(slug="x", declared=["backend"])
    # an org row with a bad declaration is not lost: it falls back to the rules
    assert org("bad-agents", "Bad", "design", agents=["backend"]).build_agents


def test_a_library_folder_naming_a_bad_agent_is_left_out_not_loaded(tmp_path):
    src = lib.LIBRARY_DIR / "ab-testing"
    dst = tmp_path / "ab-testing"
    import shutil
    shutil.copytree(src, dst)
    info = json.loads((dst / "skill.json").read_text())
    info["agents"] = ["frontend"]
    (dst / "skill.json").write_text(json.dumps(info))
    with pytest.raises(lib.LibraryError, match="runs no model"):
        lib.load_one(dst)
    info["agents"] = ["analytics"]
    (dst / "skill.json").write_text(json.dumps(info))
    assert lib.load_one(dst).build_agents == ("analytics",)


def test_the_api_says_which_stages_read_a_skill():
    from routers.skills import _out
    out = _out(lib.library()["animate"])
    assert out.agents == ["ui_director", "ui_engineer"] and len(out.applies_to) == 2
    assert _out(lib.library()["ads"]).agents == []


def test_an_empty_list_of_agents_means_smith_alone_not_undecided():
    assert router.route(slug="x", category="design", declared=[]).agents == ("smith",)
    assert org("nobody", "Nobody", "design", agents=[]).build_agents == ()      # rules would have said design agents
    assert org("undecided", "Undecided", "design").build_agents != ()            # None = the rules decide


def test_the_org_row_keeps_an_empty_choice_through_the_snapshot(tmp_path):
    class Row:
        slug, name, description, summary, category, tags = "r", "R", "d", "s", "design", []
        agents, body, author, license, source_url, source_ref, enabled = [], "x" * 300, "", "", "", "", True
    (tmp_path / ".forge").mkdir()
    sk.write_org_snapshot(tmp_path, [], [Row])
    assert sk.read_org(tmp_path)["custom"]["r"]["agents"] == []
    assert sk.from_row(Row).build_agents == ()
    assert sk.catalogue(tmp_path)["org:r"].build_agents == ()
