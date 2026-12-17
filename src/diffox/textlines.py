"""One line-splitter for everything that has to agree with git.

`str.splitlines()` terminates on U+000B, U+000C, U+001C, U+001D, U+001E, U+0085,
U+2028 and U+2029 in addition to LF/CRLF. Git terminates on LF alone. Anything
that numbers lines with `splitlines()` therefore disagrees with git the moment a
file contains one of those characters — and form feeds are ordinary in
GNU/Emacs-convention C, Lisp and Python sources, while U+2028 appears in JS
string literals.

Three failures were measured against real `git diff` output before this existed:

* **Truncation** — a diff content line carrying one of those characters split in
  two; the tail had no `+`/`-`/space prefix, so the parser treated the hunk as
  finished and discarded every remaining line of it.
* **Off-by-one** — a lone form feed in a context line split into `" "` and `""`,
  and the empty fragment was counted as another context line, advancing the
  new-file cursor one step too far. Every anchor below it then missed by one.
* **Forgery** — parsing restarts at column 0 on attacker-chosen text, so an added
  line whose *content* contained `<U+2028>+++ b/victim.py<U+2028>@@ -1,1 +900,3 @@`
  produced a `ChangedRange` for a file the PR never touched. A finding on that
  file then passed K0 and the audit manifest recorded
  `K0 True anchor overlaps changed range victim.py:900-900` — the governance
  record asserting an untouched file was in scope.

`git_context` already documents this trust boundary and `spec/ledger` already
implements it; this is the same rule for everyone else. Route every consumer
through here in one change: a partial fix only relocates the disagreement.
"""
from __future__ import annotations


def split_lines(text: str) -> list[str]:
    """Split on LF only, tolerating CRLF, exactly as git delimits records.

    A trailing newline does not produce a final empty element, matching
    `str.splitlines()` so callers that count lines keep their arithmetic.
    """
    if not text:
        return []
    out = text.split("\n")
    if out and out[-1] == "":
        out.pop()
    return [line[:-1] if line.endswith("\r") else line for line in out]
