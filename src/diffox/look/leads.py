"""The look's leads: places a script flags mechanically in the pull request, handed to the look as UNVERIFIED hints —
H15b's relation dossier, as the measured look read it and as the board image ported it.

Four kinds, each a generic rule naming no repository:
  R0  a path written on an added line that exists nowhere in the head tree;
  R1  a name, string or path the pull request removed that other files still use;
  R2  a configuration or environment key written on an added line that nothing else reads, or that no code outside the
      pull request uses;
  R3  a file of the same kind next to a changed one that the pull request did NOT change (another implementation left
      behind).
At most `MAX_ITEMS`, in the order R1, R0, R2 environment keys, R3, R2 other keys.

WHAT DIFFERS FROM THE MEASUREMENT: the head tree's files are walked in sorted order, where the measured runs listed them
in the measuring Mac's directory order. Only which sites a key's first `MAX_SITES` hits are can differ.

AND THE STAGE IS BOUNDED, which the measurement never needed (`lead_run`): a kind with more names to search than
`MAX_SEARCHED` is not searched, and past `DEADLINE_S` the stage stops and the look is sent no leads. Both are recorded
(`LeadRun`). Found on 2026-12-04: a pull request that deleted 329 test files had 16,712 removed names to search over
791,119 lines of its head tree, and its review reached the engine's time limit before the look sent its first request.
"""
from __future__ import annotations

import os
import pathlib
import re
import time
from typing import Callable, NamedTuple, Optional

from diffox.look.diff_blocks import CODE, split_diff

MAX_SITES = 12
MAX_ITEMS = 40
#: THE MOST NAMES ONE SEARCH LOOKS FOR: R1's names the pull request removed, and R2's keys it added. A kind with more is
#: not searched, and the run names it (`LeadRun.unsearched`). `LeadRepo.sites` matches every line of the head tree
#: against all the names at once, so its cost grows with the names times the lines. A POLICY, about twice the most any
#: stored reviewbench pull request searched — 1,896 removed names and 968 keys, measured on 2026-12-04 over its 219
#: payloads — so no measured pull request reaches it.
MAX_SEARCHED = 4000
#: THE WALL CLOCK THE STAGE MAY TAKE, from before the head tree is listed (`look.pipeline`). Past it the stage stops and the
#: look is sent no leads (`LeadRun.cut`). It bounds what `MAX_SEARCHED` cannot: a head tree large enough makes even a short
#: list slow. A POLICY: the look's review is held to a few minutes, these are hints the model can do without, and the
#: slowest of the 219 stored pull requests takes 7 s.
DEADLINE_S = 60
SKIP_DIRS = ("node_modules", ".git", "dist", "build", "vendor", "__pycache__", ".next", "target")
LOCKS = re.compile(r"(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Cargo\.lock|go\.sum|\.min\.js|\.svg|\.map)$")
KEYWORDS = set("""return import export default function const class public private static async await string number boolean
object values typeof instanceof undefined interface extends implements override readonly protected namespace package
require module exports println printf string_view nullptr""".split())
IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{4,}\b")
ENVV = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
QUOTED = re.compile(r"""["'`]([A-Za-z0-9_./:@{}\-]{4,80})["'`]""")
DOC = re.compile(r"\.(md|mdx|rst|txt|adoc)$|(^|/)(CHANGELOG|README|LICENSE|NOTICE)|(^|/)docs?/", re.I)
TEST = re.compile(r"(^|/)(tests?|__tests__|spec|specs|e2e|testdata|fixtures?)/|\.(test|spec)\.[a-z]+$|_test\.(py|go)$|"
                  r"(^|/)test_[^/]*\.py$|Tests?\.cs$", re.I)
CONFIG = re.compile(r"\.(ya?ml|json|toml|tf|tfvars|ini|env|properties|conf|cfg|xml|gradle|csproj|props|targets|sh)$|"
                    r"Dockerfile|(^|/)\.github/|Makefile$", re.I)
GENERATED = re.compile(r"(output|generated|\.min\.|snapshot|__snapshots__|\.lock$|-lock\.)", re.I)
KEYREAD = re.compile(r"""(?:\[|get\(|getenv\(|environ\[|environ\.get\(|process\.env\[)\s*["']([A-Za-z0-9_.\-]{3,60})["']""")
VARSEG = re.compile(r"^\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/")


def specific(t: str) -> bool:
    """A token specific enough to search for: not a keyword or a number, and shaped like an identifier of its own."""
    if t.lower() in KEYWORDS or t.isdigit():
        return False
    return "_" in t.strip("_") or re.search(r"[a-z][A-Z]", t) is not None or "/" in t or "." in t or "-" in t


def diff_files(diff: str) -> dict[str, dict]:
    """{path: {"status", "old", "added": [(line, text)], "removed": [text]}} from a unified diff."""
    files = {}
    for path, block in split_diff(diff):
        st, old = "modified", path
        m = re.search(r"^rename from (.*)$", block, re.M)
        if m:
            st, old = "renamed", m.group(1)
        if re.search(r"^deleted file mode", block, re.M):
            st = "deleted"
        if re.search(r"^new file mode", block, re.M):
            st = "added"
        hm = re.match(r"diff --git a/(.*?) b/(.*?)$", block, re.M)
        if hm and hm.group(1) != hm.group(2) and st == "modified":
            st, old = "renamed", hm.group(1)
        # THE FILE HEADER ENDS AT THE FIRST HUNK: a `+++`/`---` line before it is the header, after it an added `++i;` or a
        # removed `--x;`. NOT AS MEASURED: the measured parser read every `+++`/`---` line as the header, so such a line
        # left the counts and every new-side number after it one short.
        added, removed, ln, in_hunk = [], [], 0, False
        for line in block.splitlines():
            if line.startswith("@@"):
                in_hunk = True
                h = re.search(r"\+(\d+)", line)
                ln = int(h.group(1)) if h else 0
            elif not in_hunk:
                continue
            elif line.startswith("+"):
                added.append((ln, line[1:]))
                ln += 1
            elif line.startswith("-"):
                removed.append(line[1:])
            elif not line.startswith("\\"):
                ln += 1
        files[path] = {"status": st, "old": old, "added": added, "removed": removed}
    return files


def stem_tokens(path: str) -> set[str]:
    base = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    parts = re.split(r"[-_.]|(?<=[a-z])(?=[A-Z])", base)
    return {p.lower() for p in parts if len(p) >= 4} | ({base.lower()} if len(base) >= 4 else set())


class LeadRepo:
    """The head tree's files as the leads read them: no vendored, built or lock files, walked in sorted order.

    NO LINK IS FOLLOWED. The tree is the pull request's own content, so a link in it may point anywhere on the machine
    reviewing it — the box's environment file among them — and a lead quotes the lines it reads into the model's prompt.
    A link is never listed (`os.walk` does not descend into one, and a linked file is skipped), and `text` reads only a
    regular file that resolves inside the root, opened with `O_NOFOLLOW` so a link put in its place is refused."""

    def __init__(self, root: pathlib.Path):
        self.root = root.resolve()
        self.files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            rel_dir = pathlib.Path(dirpath).relative_to(self.root).as_posix()
            for name in sorted(filenames):
                rel = name if rel_dir == "." else f"{rel_dir}/{name}"
                full = os.path.join(dirpath, name)
                if not os.path.islink(full) and os.path.isfile(full) and not LOCKS.search(rel):
                    self.files.append(rel)
        self.set = set(self.files)
        self.tops = {x.split("/")[0] for x in self.files if "/" in x}
        self.by_stem: dict[str, list[str]] = {}
        for x in self.files:
            for t in stem_tokens(x):
                self.by_stem.setdefault(t, []).append(x)
        self._text: dict[str, list[str]] = {}

    def text(self, rel: str) -> list[str]:
        if rel not in self._text:
            self._text[rel] = []
            path = self.root / rel
            real = path.resolve()
            if self.root in real.parents and not path.is_symlink():
                try:
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as f:
                        b = f.read(2_000_001)
                    if b"\0" not in b[:4000] and len(b) <= 2_000_000:
                        self._text[rel] = b.decode("utf-8", "replace").splitlines()
                except OSError:
                    pass
        return self._text[rel]

    def sites(self, tokens: set[str], past: Callable[[], bool] = lambda: False) -> dict[str, list[tuple[str, int, str]]]:
        """Where each of `tokens` is written in the tree, up to `MAX_SITES` + 1 places each. NO TOKENS IS NO SEARCH: an
        empty set used to read every line of the tree to find nothing — 30 s of one stored pull request's leads, over a
        three-million-line tree with no name to search. `past()` is asked before each line,
        and raises `_Cut` once it says yes."""
        out: dict[str, list] = {}
        if not tokens:
            return out
        words = {t for t in tokens if re.fullmatch(r"\w+", t)}
        other = tokens - words
        rx = longest_first(other) if other else None
        for rel in self.files:
            for n, line in enumerate(self.text(rel), 1):
                if past():
                    raise _Cut
                found = words.intersection(re.findall(r"\w+", line)) if words else set()
                if rx is not None:
                    found |= set(rx.findall(line))
                for t in found:
                    hits = out.setdefault(t, [])
                    if len(hits) <= MAX_SITES:
                        hits.append((rel, n, line.strip()[:160]))
        return out


def longest_first(tokens: set[str]) -> "re.Pattern[str]":
    """A pattern that matches what `"|".join(map(re.escape, sorted(tokens, key=len, reverse=True)))` matches — the longest
    token that starts at each place — written as a tree of the tokens' shared beginnings.

    THE ALTERNATION TRIED EVERY TOKEN AT EVERY CHARACTER: 463 keys over a 791,119-line head tree took 26 s, and the
    tree 3 s, with the same 12,479 matches. In the tree the engine follows the one branch the next character allows.
    A token that ends where a longer one goes on makes the rest optional (`(?:…)?`, greedy: the longer is tried
    first, and the shorter is what backtracking leaves), which is the longest-first order the sorted alternation
    had. A tree too deep to write or compile is the alternation itself. `tests/look/test_the_look_leads.py` holds
    the two to the same matches."""
    tree: dict = {}
    for t in tokens:
        node = tree
        for ch in t:
            node = node.setdefault(ch, {})
        node[None] = {}

    def written(node: dict) -> str:
        branches = []
        for ch in sorted(k for k in node if k is not None):
            child, run = node[ch], [ch]
            while None not in child and len(child) == 1:  # a stretch where no token ends and none branches off
                ((ch, child),) = child.items()
                run.append(ch)
            branches.append(re.escape("".join(run)) + written(child))
        if not branches:
            return ""
        body = branches[0] if len(branches) == 1 else "(?:" + "|".join(branches) + ")"
        return f"(?:{body})?" if None in node else body

    try:
        return re.compile(written(tree))
    except RecursionError:
        return re.compile("|".join(map(re.escape, sorted(tokens, key=len, reverse=True))))


def _anchorable(repo: LeadRepo, path: str) -> bool:
    """A changed file a lead may be anchored on: not documentation, a test or generated, and at most 300,000 bytes. A
    path that is a link, or resolves outside the tree, is not one — its size is never asked of the machine."""
    if DOC.search(path) or TEST.search(path) or GENERATED.search(path):
        return False
    full = repo.root / path
    if full.is_symlink() or repo.root not in full.resolve().parents:
        return False
    try:
        return full.stat().st_size <= 300_000
    except OSError:
        return True


def _paths_in(line: str) -> list[str]:
    out = []
    for p in re.findall(r"""(?:\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/)?(?:\.{0,2}/)?(?:[A-Za-z0-9_@.\-]+/)+[A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,6}""",
                        line):
        out.append(VARSEG.sub("", p))
    return out


class LeadRun(NamedTuple):
    """What the stage sent, and what bounded it. `unsearched` names each kind that had more than `MAX_SEARCHED` names to
    search ("R1", "R2"); that kind then holds no item. `cut` is a stage that `DEADLINE_S` stopped; the look is then sent
    none of its items."""
    items: list[dict]
    unsearched: tuple[str, ...]
    cut: bool


class _Cut(Exception):
    """The stage's deadline passed (`lead_run`)."""


def lead_run(diff: str, repo: LeadRepo, *, deadline: Optional[float] = None,
             clock: Callable[[], float] = time.monotonic) -> LeadRun:
    """The dossier's items for `diff` over the head tree `repo` (see the module docstring), and what bounded them.
    `deadline` is a `clock()` reading; `None` is no deadline, as measured."""
    past = (lambda: False) if deadline is None else (lambda: clock() >= deadline)
    unsearched: list[str] = []
    try:
        items = _items(diff, repo, past, unsearched)
    except _Cut:
        return LeadRun([], tuple(unsearched), True)
    return LeadRun(items, tuple(unsearched), False)


def lead_items(diff: str, repo: LeadRepo) -> list[dict]:
    """`lead_run`'s items with no deadline."""
    return lead_run(diff, repo).items


def _removed_names(files: dict[str, dict], repo: LeadRepo, added_text: str,
                   past: Callable[[], bool]) -> Optional[set[str]]:
    """R1's names: what the pull request removed and neither wrote again nor left in that file's head. `None` as soon as
    there are more than `MAX_SEARCHED`: the set only grows, so the rest cannot change the answer.

    EACH NAME IS LOOKED FOR IN THE ADDED TEXT ONCE (`absent`). It used to be looked for again on every removed line that
    wrote it, and the answer cannot differ: the added text is one string for the whole pull request. `head` is one file's,
    so that question stays asked per line."""
    gone: set[str] = set()
    absent: dict[str, bool] = {}
    for path, f in files.items():
        head = "\n".join(repo.text(path)) if f["status"] != "deleted" else ""
        for line in f["removed"]:
            if past():
                raise _Cut
            for t in set(IDENT.findall(line)) | set(QUOTED.findall(line)) | set(_paths_in(line)):
                if not specific(t):
                    continue
                if t not in absent:
                    absent[t] = t not in added_text
                if absent[t] and t not in head:
                    gone.add(t)
            if len(gone) > MAX_SEARCHED:
                return None
        if f["status"] in ("deleted", "renamed"):
            gone.add(f["old"])
            b = f["old"].rsplit("/", 1)[-1]
            if len(b) >= 6 and "." in b:
                gone.add(b)
            if len(gone) > MAX_SEARCHED:
                return None
    return gone


def _items(diff: str, repo: LeadRepo, past: Callable[[], bool], unsearched: list[str]) -> list[dict]:
    """`lead_run`'s body: `past()` is asked as it reads and raises `_Cut` once it says yes, and each kind past
    `MAX_SEARCHED` is appended to `unsearched` and left empty."""
    files = diff_files(diff)
    changed = set(files)
    added_text = "\n".join(t for f in files.values() for _, t in f["added"])
    r0, r1, r2env, r2, r3 = [], [], [], [], []

    for path, f in files.items():  # R0 missing path
        if f["status"] == "deleted" or not _anchorable(repo, path):
            continue
        lines = list(enumerate(repo.text(path), 1)) if f["status"] == "renamed" else f["added"]
        base = path.rsplit("/", 1)[0] if "/" in path else ""
        for n, line in lines:
            if past():
                raise _Cut
            for p in _paths_in(line):
                q = p
                for _ in range(3):
                    if q.lstrip("./").split("/")[0] in repo.tops:
                        break
                    q = q.split("/", 1)[1] if "/" in q else q
                q = q.lstrip("./")
                if q.count("/") < 1 or q.startswith(("http", "www.")) or "*" in q or "{" in q or q.split("/")[0] not in repo.tops:
                    continue
                rel = str(pathlib.PurePosixPath(base, p)) if p.startswith("../") else f"{base}/{q}".lstrip("/")
                if q in repo.set or rel in repo.set or any(x.endswith("/" + q) for x in repo.files):
                    continue
                r0.append({"kind": "R0 missing path", "key": q, "at": [(path, n, line.strip()[:160])], "sites": []})

    gone = _removed_names(files, repo, added_text, past)  # R1 dangling
    if gone is None:
        unsearched.append("R1")
    else:
        s1 = repo.sites(gone, past)
        for t in sorted(gone):
            sites = [s for s in s1.get(t, []) if not DOC.search(s[0])]
            if sites and len(s1.get(t, [])) <= MAX_SITES:
                r1.append({"kind": "R1 dangling", "key": t, "at": [], "sites": sites[:8]})

    keys: dict[str, tuple[str, int, str]] = {}  # R2 flagged keys
    for path, f in files.items():
        if not _anchorable(repo, path):
            continue
        cfg = bool(CONFIG.search(path))
        for n, line in f["added"]:
            toks = {e for e in ENVV.findall(line) if len(e) >= 6} | set(KEYREAD.findall(line))
            if cfg:
                toks |= {q for q in QUOTED.findall(line) if specific(q)}
            for t in toks:
                keys.setdefault(t, (path, n, line.strip()[:160]))
    # TOO MANY KEYS IS NO R2 AT ALL, never every key "found nowhere else": that is what an unsearched key would read as.
    if len(keys) > MAX_SEARCHED:
        unsearched.append("R2")
        keys = {}
    s2 = repo.sites(set(keys), past)
    for t, at in sorted(keys.items()):
        allsites = s2.get(t, [])
        if len(allsites) > MAX_SITES:
            continue
        sites = [s for s in allsites if s[0] != at[0]]
        if sites and [s for s in sites if CODE.search(s[0]) and s[0] not in changed]:
            continue
        it = {"kind": "R2 key" + (" (found nowhere else)" if not sites else " (no code outside this PR uses it)"), "key": t,
              "at": [at], "sites": sites[:8]}
        (r2env if ENVV.fullmatch(t) else r2).append(it)

    for path in sorted(changed):  # R3 siblings left behind
        if past():
            raise _Cut
        if files[path]["status"] == "deleted" or not _anchorable(repo, path) or not (CODE.search(path) or CONFIG.search(path)):
            continue
        st = {t for t in stem_tokens(path) if len(t) >= 5}
        ext = path.rsplit(".", 1)[-1] if "." in path else ""
        sib = sorted({x for t in st for x in repo.by_stem.get(t, ()) if x != path and x not in changed
                      and x.rsplit(".", 1)[-1] == ext and x.split("/")[0] == path.split("/")[0] and _anchorable(repo, x)})
        if 1 <= len(sib) <= 4:
            r3.append({"kind": "R3 sibling not changed", "key": path, "at": [(path, 0, "")], "sites": [(x, 0, "") for x in sib]})

    seen, out = set(), []
    for it in r1 + r0 + r2env + r3 + r2:
        sig = (it["kind"][:2], it["key"])
        if sig not in seen:
            seen.add(sig)
            out.append(it)
    return out[:MAX_ITEMS]


def render_leads(items: list[dict]) -> str:
    """The items as the look's prompt shows them, one or two lines each."""
    lines = []
    for it in items:
        kind, key = it["kind"], it["key"]
        if kind.startswith("R0"):
            f, n, t = it["at"][0]
            lines.append(f"- [path that does not exist] `{key}` written at {f}:{n}: {t}")
        elif kind.startswith("R1"):
            lines.append(f"- [removed by this PR, still used elsewhere] `{key}`:")
            lines += [f"    {f}:{n}: {t}" for f, n, t in it["sites"]]
        elif kind.startswith("R2"):
            f, n, t = it["at"][0]
            lines.append(f"- [key {kind.split('(')[1].rstrip(')')}] `{key}` at {f}:{n}: {t}")
            lines += [f"    also at {f2}:{n2}: {t2}" for f2, n2, t2 in it["sites"]]
        else:
            lines.append(f"- [same kind of file, NOT changed by this PR] {key} <-> " + ", ".join(s[0] for s in it["sites"]))
    return "\n".join(lines)
