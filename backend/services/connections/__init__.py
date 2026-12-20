"""Connections: one record per organisation and system, with Test and Live keys; apps point at them per side.

THE CATALOGUE LOADS FIRST, WHICHEVER MODULE IS ASKED FOR. `connectors` builds its built-in list from `builtin`,
and `builtin` is written in `connectors`' terms, so the two must load in that order: `connectors` first, which
then reads `builtin` once the names it needs exist. Importing `builtin` (or anything that reaches it) before
`connectors` would otherwise stop on a half-loaded module.
"""
from services.connections import connectors as _connectors  # noqa: F401 — loaded for its order, see above
