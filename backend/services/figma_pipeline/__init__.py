"""Figma design -> React page, with no model in the conversion.

    Figma REST API -> Figma JSON -> React code (deterministic) -> later: a model only reviews

Milestone 1 (this package today): `figma_to_react` turns one saved frame into
a React component, the same output for the same input every time, each
element traceable to its Figma node. It reuses Forge's existing converter
(`services.drawn.tsx`) rather than writing a second one.
"""
from services.figma_pipeline.figma_to_react import (
    ReactPage,
    fetch_figma_design,
    figma_to_react,
    find_frame,
    load_figma_json,
)

__all__ = ["ReactPage", "fetch_figma_design", "figma_to_react", "find_frame", "load_figma_json"]
