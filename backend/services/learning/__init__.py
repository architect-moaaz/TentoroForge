"""Forge learning: what every build, change, error and model call teaches.

The plan is `docs/plans/2026-12-28-enterprise-information-system.md`. In short:
every signal becomes an event, events group into patterns, a pattern becomes a
lesson held at the lowest layer that can hold it and scoped to where it applies,
a lesson is proven and reviewed before it takes effect, and each build pins the
knowledge release it used.

This package starts with `measures`: the three numbers that say whether Forge is
getting better (iterations to yes, Smith's fix rate, runtime errors), plus
repairs per build and cost per app. Everything later is judged against them.
"""
