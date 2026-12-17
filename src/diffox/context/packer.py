"""Context packer — assembles the deterministic context bundle a review reads the change through.

``build_context_pack`` wires the deterministic context builders together (diff -> ranges -> symbols -> blast radius ->
git) into a ``ContextPack``: the look's intent sentence (`understand/intent`) and risk score (`understand/risk`) read
it, and the manifest and the review id hash its git context (`govern/manifest._git_payload`).

IT RENDERS NOTHING SINCE 2026-11-25 (step 8 of the one-engine removal). ``render_prefix`` serialized the pack into the
shared, cache-stable prefix of every lens call, with its section order, budgets and windows; the look sends no prefix,
and the lens engine that did was deleted on 2026-11-24, so the rendering, its helpers and the pack's
``rendered_prefix`` went. They are at ``b738e4430db134e40c4e56e5abeccb5fa58e961c``.

Determinism is still a requirement, for governance: the pack is what an audit replay has to re-derive, so the same
input must build the same pack. Nothing here reads the wall clock, a uuid, ``id()``, or the iteration order of a set.
"""

from __future__ import annotations

from diffox.models import GitContext, ReviewInput, ContextPack
from diffox.context.diff import parse_diff, changed_ranges
from diffox.context.symbols import symbol_diff, blast_radius
from diffox.context.git_context import git_context
from diffox.context.graph import (
    CodeGraph,
    build_graph,
    build_graph_from_repo,
    merge_sources,
)


def build_context_pack(
    review_input: ReviewInput,
    *,
    use_repo_graph: bool = False,
    max_graph_files: int = 400,
    use_git_context: bool = True,
) -> ContextPack:
    """Wire the deterministic builders together.

    Keyword-only extras default to the old behaviour: `use_repo_graph` is off, `use_git_context` is on (a pack built
    from a `repo_root` carries its history). `use_repo_graph` lets the blast radius find callers in files the change
    does not touch; `use_git_context=False` leaves the pack's git context empty whatever `repo_root` says, which is the
    pack built without a checkout. The rendering budgets this also took (`max_context_chars`, `max_dependency_chars`,
    `max_graph_callers`, `window_radius`) went with the rendering on 2026-11-25 (the module docstring).
    """
    hunks = parse_diff(review_input.diff)
    ranges = changed_ranges(hunks)
    symbols = symbol_diff(review_input, ranges)
    graph = _resolve_graph(
        review_input, use_repo_graph=use_repo_graph, max_graph_files=max_graph_files,
    )
    blast = blast_radius(review_input, symbols, graph=graph)
    git = git_context(review_input, ranges) if use_git_context else GitContext()

    return ContextPack(
        review_input=review_input,
        hunks=hunks,
        changed_ranges=ranges,
        changed_symbols=symbols,
        blast=blast,
        git=git,
    )


def _resolve_graph(
    review_input: ReviewInput,
    *,
    use_repo_graph: bool,
    max_graph_files: int,
) -> CodeGraph | None:
    if not use_repo_graph:
        return None
    root = review_input.repo_root
    if root:
        # The files under review are pinned into the index before the walk spends
        # the cap. Without this, a repo with more supported source files than
        # `max_graph_files` indexed `sorted(paths)[:400]` — so on any repo where
        # the changed paths sort after the cap, the graph held no definition of a
        # single changed symbol, every `callers()` query returned [], and the lens
        # prefix's GRAPH CALLERS section (rendered until 2026-11-25) was silently
        # omitted after a ~20s walk.
        return build_graph_from_repo(
            root,
            max_files=max_graph_files,
            must_include=review_input.file_context,
        )
    # No checkout: index whatever source we already hold (changed + imported).
    sources = merge_sources(
        review_input.file_context, review_input.dependency_context,
    )
    if not sources:
        return None
    return build_graph(sources)
