"""An opacity on a token colour is never silently dropped.

Claimsdesk's sign-in subhead was `text-inverse-foreground/80` on the brand band
and came out in the page's dark ink, 1.18:1 (2026-11-06). The class was never
generated: Tailwind cannot put an alpha into `hsl(var(--x, fallback))`, so every
token written with a fallback — the inverse card's ink, the gradient's stops and
foreground, the status tints — dropped any `/NN` without a word, and the text
inherited whatever was above it. The writer's own rules recommend
`text-inverse-foreground/70` and `from-gradient-start/80`.

Every `hsl(var(...))` colour in both configs carries `<alpha-value>`.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ("templates/standalone-app/tailwind.config.ts", "templates/app-foundation/tailwind.config.ts")


@pytest.mark.parametrize("cfg", CONFIGS)
def test_every_token_colour_takes_an_opacity(cfg):
    src = (ROOT / cfg).read_text()
    colours = re.findall(r'"(hsl\(var\([^"]*\))"', src)
    assert colours, "the config defines its colours as hsl(var(...))"
    dropped = [c for c in colours if "<alpha-value>" not in c]
    assert not dropped, f"an opacity on these would compile to nothing: {dropped[:5]}"


def test_the_inverse_ink_and_the_gradient_keep_their_fallbacks():
    """The fallback is why they broke, and it is kept: a tree with no projected
    tokens still renders — only the alpha is added."""
    src = (ROOT / CONFIGS[0]).read_text()
    assert '"hsl(var(--inverse-foreground, 210 20% 98%) / <alpha-value>)"' in src
    assert '"hsl(var(--gradient-start, var(--primary)) / <alpha-value>)"' in src
