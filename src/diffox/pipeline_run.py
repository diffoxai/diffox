"""One engine's run up to the point `review._assemble` takes over (`PipelineRun`), and the context pack every engine reads
the change through (`pack_of`).

MOVED HERE on 2026-11-23 from `review`, which then also held the lens pipeline and imported the lens engine at module
level, so the look (`look/pipeline.run_look`) builds its run without importing either (the engine that runs live is the
only engine); the lens engine was deleted on 2026-11-24. `review` re-exports both under the names its own code reads
(`_Pipeline`, `_pack_of`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from diffox.config import Config
from diffox.context.packer import build_context_pack
from diffox.models import ContextPack, Finding, Intent, ReviewInput


@dataclass
class PipelineRun:
    """THE LOOK'S COMPLETE RUN, up to the point `_assemble` takes over: what it published and what the record needs from
    the stages that built it. `pack` is the context pack the stages read (the manifest hashes the git context out of it)
    and `risk_score` the risk `understand/risk.score_risk` gave the change.

    WHAT THE LENS ENGINE FILLED IS NOT HERE SINCE 2026-11-25 (step 8 of the one-engine removal): the lists it sorted
    candidates into beside `published` (`collapsed`, `deferred`, `killed`, `dedup_absorbed`), the losses of the stages
    the look does not run (`corridor_failures`, `lens_skipped`), the detectors' yields, the judgment seat's notes, the
    redraw, the selector and the tier. The look set each to its "did not run" value, and `_assemble` writes those values
    into the record itself, where a stored row's reader expects them.
    """

    pack: ContextPack
    risk_score: float
    published: list[Finding]
    lens_failures: list[tuple[str, str]]
    finder_drops: list
    lens_yields: dict
    #: THE INTENT THIS RUN INFERRED (`infer_intent`), carried so the record holds what the change was taken to be.
    intent: Optional[Intent] = None
    #: HOW MANY UNITS THE RUN READ — the look reads one, the whole pull request — and every changed file whose change no
    #: model was shown (the files its task text named and did not show).
    units: Optional[int] = None
    unread_files: Optional[list[str]] = None
    #: THE FILES OF EACH UNIT WHOSE LOOKS FAILED, keyed by the label `lens_failures` records the unit under — `{}` when no unit
    #: died. What a reader is told a dead unit cost is these files, never its label.
    dead_unit_files: Optional[dict[str, list[str]]] = None
    #: WHAT BOUNDED THE LEADS THE LOOK WAS SENT (`look.pipeline.leads_record`): how many it was sent, each kind too large to
    #: search, and whether the stage's deadline cut it. `None` for a run that computed no leads.
    leads: Optional[dict] = None


def pack_of(review_input: ReviewInput, config: Config) -> ContextPack:
    """DETECT: the deterministic context pack (hunks, ranges, symbols, blast, git), built once per review: the intent,
    the risk score and the manifest's git payload all read this one pack, so two halves of one operation derive from one
    resolved value (`CLAUDE.md`). The git context in it costs a `git log` per file and a `git blame` per range.

    `Config`'S RENDERING BUDGETS ARE NOT PASSED SINCE 2026-11-25: `max_context_chars`, `max_dependency_chars`,
    `max_graph_callers` and `file_window_radius` sized the lens prefix the packer rendered until then (`context/packer`),
    and left `Config` on 2026-12-03 (manifest "24")."""
    return build_context_pack(
        review_input,
        # Optional repo graph: the blast radius finds callers outside the diff.
        use_repo_graph=config.use_repo_graph,
        max_graph_files=config.max_graph_files,
        # The history section is part of the recipe and not of the input: the arm decides
        # it, so a clone the service always has does not change what was measured.
        use_git_context=config.use_git_context,
    )
