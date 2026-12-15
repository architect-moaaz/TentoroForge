"""A drawn design's look is laid over the agent's key by key; what the agent
added that the drawing does not state stays. Any other design source is laid
over as before (whole groups)."""
from types import SimpleNamespace

from services.figma import projection, store

AGENT = {"colors": {"primary": "#c05a2b", "danger": "#c13d3d", "success": "#1a8a5f"},
         "typography": {"fontFamilyBase": "Lora", "headingWeight": "600", "titleSize": "32px"},
         "accessibilityRules": ["keyboard"]}
DRAWN = {"derivedFromFigma": True, "colors": {"primary": "#0443fa", "background": "#f7fafb"},
         "typography": {"fontFamilyBase": "Inter", "baseSize": "14px"}}


def run(monkeypatch, treat_as):
    svc = SimpleNamespace(doc={"designSources": [{"id": "F", "treatAs": treat_as}],
                               "designSystem": {k: (dict(v) if isinstance(v, dict) else v) for k, v in AGENT.items()}},
                          output_dir="out", save=lambda: None)
    monkeypatch.setattr(store, "load", lambda sid, out: object())
    monkeypatch.setattr(projection, "design_system_from", lambda ref: DRAWN)
    projection.apply_design_reference(svc)
    return svc.doc["designSystem"]


def test_the_drawing_wins_and_the_agents_extras_stay(monkeypatch):
    ds = run(monkeypatch, "specification")
    assert ds["colors"] == {"primary": "#0443fa", "background": "#f7fafb", "danger": "#c13d3d", "success": "#1a8a5f"}
    assert ds["typography"] == {"fontFamilyBase": "Inter", "baseSize": "14px", "headingWeight": "600", "titleSize": "32px"}
    assert ds["accessibilityRules"] == ["keyboard"]


def test_a_design_only_shown_as_a_reference_is_laid_over_as_before(monkeypatch):
    ds = run(monkeypatch, "reference")
    assert ds["colors"] == DRAWN["colors"] and ds["typography"] == DRAWN["typography"]
