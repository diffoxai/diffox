"""The change file by file (`split_diff`), and which changed files hold code (`CODE`): what the look's task text and leads,
and its findings' anchors, read the diff through.

MOVED HERE from `lite/units` on 2026-11-23, so the look reads them without importing the lite package; the lite
pipeline that also read them was deleted the same day.
"""
from __future__ import annotations

import re

#: The language extensions that make a changed file one that "holds code": the look shows those files' diffs first in its
#: task text and marks leads only in them and in configuration (`look/leads`); ultra-lean read a unit holding one with Opus.
#: A pattern on the END of a changed file's path, case-blind.
CODE = re.compile(r"\.(py|js|jsx|ts|tsx|go|rs|java|kt|kts|swift|rb|php|cs|c|cc|cpp|h|hpp|m|scala|sh|sql|vue|svelte|dart|lua|ex|exs|clj|hs|ml|r|pl)$", re.I)

_FILE_HEADER = re.compile(r"^diff --git a/(.*?) b/(.*?)$", re.M)


def split_diff(diff: str) -> list[tuple[str, str]]:
    """[(path, that file's block of the diff)] in the diff's own order."""
    marks = [m.start() for m in _FILE_HEADER.finditer(diff)]
    blocks = []
    for i, start in enumerate(marks):
        end = marks[i + 1] if i + 1 < len(marks) else len(diff)
        block = diff[start:end]
        blocks.append((_FILE_HEADER.match(block).group(2), block))
    return blocks
