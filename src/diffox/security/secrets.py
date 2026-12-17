"""Live-format credentials anywhere in one tree: `security.credentials`' rules, unchanged, on every text line.

THE RULES ARE THE PULL REQUEST ENGINE'S, NOT A SECOND SET. They were measured on 1,246 pull requests before they shipped
(`security/credentials.py`), and on 217 whole trees for this module (`EXPERIMENTS.md`, D1): 0 hits in 126,691 files, and
both synthetic positive controls found. A rule added there is a rule here.

WHAT IS READ: every file under the root except `.git`, symlinks, files over `MAX_FILE` and binary files (a NUL in the
first 8 KB). `MAX_FILE` is also the fetch's blob limit (`fetch.BLOB_LIMIT`), which is why leaving the large files out
of the fetch changed nothing D1 measured (D4b: 183 of 183 identical).

ONLY MASKED TEXT LEAVES THIS MODULE: a hit carries its rule keys, path and line, the line as `masked_line` masks it, and
a short digest of the matched values, so one key seen twice is counted once. The value itself is read here and stored
nowhere.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass

from diffox.security.credentials import RULES, masked_line, scan_line

MAX_FILE = 1_000_000
SHOWN_MOST = 400

#: A SPEED-UP THAT CANNOT CHANGE A RESULT, in two steps. First a literal every match of a rule must contain, looked up
#: with `in` (C speed); then every rule's pattern in one alternation over the whole file. No rule's classes contain a
#: newline and its edge assertions treat "\n" as a line's edge, so a line `scan_line` would report always passes both;
#: a file that passes neither is not read line by line. Measured: this repository's tree went from 66 s to 16.5 s.
#: Written by hand, so it is tied to the rule set it was written for: `tests/security/test_secrets.py` fails when a rule
#: is added or renamed in `credentials.RULES` without a literal here.
LITERALS = {
    "github-token": ("ghp_", "gho_", "ghu_", "ghs_", "ghr_"), "github-fine-grained-pat": ("github_pat_",),
    "aws-access-key-id": ("AKIA", "ASIA", "ABIA", "ACCA"), "slack-token": ("xox",),
    "slack-webhook": ("hooks.slack.com/services/",), "stripe-live-key": ("sk_live_", "rk_live_"),
    "openai-api-key": ("T3BlbkFJ",), "anthropic-api-key": ("sk-ant-",), "npm-token": ("npm_",),
    "pypi-token": ("pypi-AgEIcHlwaS5vcmc",), "gitlab-pat": ("glpat-",), "huggingface-token": ("hf_",),
    "sendgrid-api-key": ("SG.",), "shopify-token": ("shp",), "digitalocean-token": ("dop_v1_", "doo_v1_", "dor_v1_"),
}
_ALL_LITERALS = tuple(lit for lits in LITERALS.values() for lit in lits)
_ANY_RULE = re.compile("|".join(re.sub(r"\(\?P<[a-z]+>", "(?:", rule.pattern.pattern) for rule in RULES))
_ENV_FILE = re.compile(r"(^|/)\.env(\.[^/]*)?$|[^/]\.env$", re.I)
#: A TEST, EXAMPLE OR DOCUMENTATION PATH, as `EXPERIMENTS.md` D7 fixed it before measuring: a directory named for tests,
#: fixtures, mocks, examples, samples or docs, or a file named like a test. In public repositories, both blind judges
#: agreed that 54 of 54 AWS key IDs in such a path were test or example data. Elsewhere it was 6 of 56, and the other
#: 50 looked real. `test_` counts only at the start of a file name, so `latest_config.json` and `pytest_plugin.py` are
#: not tests. That narrows the set D7 measured; no D7 hit changed side.
TEST_PATH = re.compile(r"(^|/)(tests?|testing|spec|specs|__tests__|__mocks__|fixtures?|mocks?|examples?|samples?|docs?|"
                       r"testdata|test-data)(/|$)|(^|/)[^/]*(_test\.|\.test\.|_spec\.|\.spec\.)[^/]*$|(^|/)test_[^/]*$",
                       re.I)


def in_test_path(path: str) -> bool:
    """Whether a repository-relative `path` is a test, example or documentation path (`TEST_PATH`)."""
    return bool(TEST_PATH.search(path))


@dataclass(frozen=True)
class SecretHit:
    """One line that holds a credential: its rule keys (`credentials.RULES`), whether one of them is usable alone (an
    AWS key ID is half of a credential), the masked line and a digest of the values on it."""

    path: str
    line: int
    rules: tuple
    usable_alone: bool
    masked: str
    digest: str


@dataclass(frozen=True)
class SecretScan:
    """What one tree held: the hits, how many files and lines were read, and the committed `.env`-like files with
    whether any credential sat in them (D1 counted 60 such files in 25 repositories, none with a credential)."""

    hits: tuple
    files: int
    lines: int
    env_files: tuple


def scan(root: str) -> SecretScan:
    """Every rule on every text line of the tree at `root` (see the module's docstring for what is read)."""
    hits: list[SecretHit] = []
    env_files: list[tuple[str, bool]] = []
    files = lines = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            rel = os.path.relpath(path, root)
            try:
                if os.path.getsize(path) > MAX_FILE:
                    continue
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            if b"\0" in data[:8192]:
                continue
            whole = data.decode("utf-8", "replace")
            text = whole.splitlines()
            files += 1
            lines += len(text)
            is_env = bool(_ENV_FILE.search(rel))
            if not any(lit in whole for lit in _ALL_LITERALS) or not _ANY_RULE.search(whole):
                if is_env:
                    env_files.append((rel, False))
                continue
            env_hit = False
            for n, line in enumerate(text, 1):
                found = scan_line(line)
                if not found:
                    continue
                env_hit = env_hit or is_env
                values = "".join(m.group(0) for _rule, matches in found for m in matches)
                hits.append(SecretHit(
                    path=rel, line=n, rules=tuple(rule.key for rule, _matches in found),
                    usable_alone=any(rule.usable_alone for rule, _matches in found),
                    masked=masked_line(line)[:SHOWN_MOST],
                    digest=hashlib.sha256(values.encode()).hexdigest()[:12]))
            if is_env:
                env_files.append((rel, env_hit))
    return SecretScan(hits=tuple(hits), files=files, lines=lines, env_files=tuple(env_files))
