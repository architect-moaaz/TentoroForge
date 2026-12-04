"""The design benchmark: the same briefs built on two versions of Forge, every
page judged again by the same critic in one sitting, and the two compared
(docs/plans/2026-12-04-design-and-smith-ux.md, Phase 0).

From the MAIN checkout's backend (a worktree has no registry dist), with its
.env loaded, one build at a time:

    python -m scripts.design_bench.build   <label> [brief ...]
    python -m scripts.design_bench.judge   <label> [<label> ...]
    python -m scripts.design_bench.compare <base label> <new label>

Why a benchmark at all: the 2026-12-03 Claimsdesk A/B built its baseline and
then ran out of credit, and every earlier measurement lived in a session
scratchpad. A design change nobody measured is a guess.
"""
