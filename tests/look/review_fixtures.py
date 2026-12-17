"""What the look's tests (and the readers of its findings) share: a comment in the measured answer schema, the intent
call's answer, and a look-runnable review — a repository at a real head (`pr_on_a_head`) and the client that answers it
(`Looker`).

Moved here from the lite pipeline's tests on 2026-11-23, when that pipeline was deleted; only these two were still read.
`pr_on_a_head`, `Looker` and the helpers they stand on moved here from the look pipeline's own test file on 2026-11-24,
when the record's own tests (`tests/test_review_governance.py` and two more) moved onto the look with the lens engine
deleted: that file reads third-party fixtures and is not in the public copy, and these are what an engine test needs of
it. The configuration a look's test runs it at (`_config`) followed on 2026-12-14, for the same reason: four tests read
it from there. NO NETWORK, NO MODEL: every answer is written here or by the test.
"""
from __future__ import annotations

import os
import pathlib
import subprocess

from diffox.config import Config
from diffox.llm.client import ToolRun
from diffox.llm.schemas import INTENT_SCHEMA
from diffox.models import ReviewInput
from tests.fakes import FakeLLMClient

#: What the intent call answers: the change line's sentence (E9).
INTENT = {"summary": "Guards the amounts the ledger accepts.", "change_type": "bugfix"}

#: The model a look's test runs it on (`_config`).
HAIKU = "claude-haiku-5-5"


def comment(file: str, line: int, message: str, severity: str = "medium", category: str = "correctness",
            end: "int | None" = None) -> dict:
    """One comment in the measured answer schema (`look/tools.SCHEMA`)."""
    return {"file": file, "start_line": line, "end_line": line if end is None else end, "category": category,
            "severity": severity, "message": message}


def _diff(path: str, lines: list[str], *, new: bool = True) -> str:
    added = "".join(f"+{x}\n" for x in lines)
    head = "new file mode 100644\n--- /dev/null\n" if new else f"--- a/{path}\n"
    return f"diff --git a/{path} b/{path}\n{head}+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{added}"


def _input(files: dict[str, list[str]], **kw) -> ReviewInput:
    return ReviewInput(diff="".join(_diff(p, ls) for p, ls in files.items()),
                       pr_description=kw.pop("description", "Adds the thing.\r\nSecond line."),
                       file_context={p: "".join(f"{x}\n" for x in ls) for p, ls in files.items()}, base_file_context={},
                       commit_messages=kw.pop("commits", ["feat: add the thing\n\nbody", "fix: typo"]), **kw)


def _git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


def pr_on_a_head(tmp_path: pathlib.Path) -> ReviewInput:
    """`pr`'s repository and input, as a function."""
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    _git(r, "init", "-q")
    (r / "src" / "caller.py").write_text("from a import total\nprint(total())\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "base")
    (r / "src" / "a.py").write_text("def sum_all():\n    return 1\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "rename total")
    return _input({"src/a.py": ["def sum_all():", "    return 1"]}, repo_root=str(r), head_sha=_git(r, "rev-parse", "HEAD"))


def _config(**kw) -> Config:
    """The configuration a look's test runs it at: `HAIKU` at high effort, with `kw` over it."""
    return Config(**{"finder_model": HAIKU, "effort": "high", **kw})


class Looker(FakeLLMClient):
    """Answers the intent call, and `run_tools` with `verdict` after reading `src/caller.py` through the tool it is given —
    so the test sees the exported head exist while the look runs, and what the look was asked with."""

    def __init__(self, verdict, stop="tool_use"):
        super().__init__(Config(), handler=self._intent)
        self.verdict, self.stop, self.asked, self.read = verdict, stop, None, None

    @staticmethod
    def _intent(method, kwargs):
        assert method == "complete_structured" and kwargs["schema"] is INTENT_SCHEMA
        return dict(INTENT)

    def run_tools(self, **kw):
        self.asked = kw
        self.read = kw["run_tool"]("read_file", {"path": "src/caller.py"})
        return ToolRun(self.verdict, [], 1, self.stop)
