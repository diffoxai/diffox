"""What Güvenlik's tests wrote their repositories and findings with, kept for the API's tests when the page this server drew left (2026-12-11)."""
from __future__ import annotations
import pathlib
import secrets as stdlib_secrets
import string
from diffox.look.scan_finding import Finding  # noqa: E402 - after the importorskip, on purpose


OSV = pathlib.Path(__file__).parents[1] / "security" / "fixtures" / "osv_uvlock_pyasn1.json"

#: `tests/security/test_agentcfg.py`'s workflow: an AI agent on `pull_request_target` (line 3) that anyone may start (11).
AI_WORKFLOW = """name: claude
on:
  pull_request_target:
    types: [opened]
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: anthropics/claude-code-action@v1
        with:
          allowed_non_write_users: '*'
"""

def _stripe() -> str:
    """A live-format Stripe key, BUILT AT RUN TIME as `tests/security/test_secrets.py` builds it: a key shape in the source
    is what push protection refuses."""
    return "sk_" + "live_" + "".join(stdlib_secrets.choice(string.ascii_letters + string.digits) for _ in range(32))

def _tree(root: pathlib.Path, files: dict) -> str:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return str(root)

def _finding(rank=1, *, severity="high", path="src/app.py", start=10, end=11, cwe="CWE-89", title="A finding", lang="en",
             **over) -> Finding:
    base = dict(rank=rank, severity=severity, path=path, line_start=start, line_end=end, cwe=cwe, cls="a class",
                attacker_path="the way in, in words", impact="what it costs, in words", fix="what to change, in words",
                excerpt=((start - 1, "before"), (start, "first line"), (end, "second line")), title=title, lang=lang)
    base.update(over)
    return Finding(**base)
