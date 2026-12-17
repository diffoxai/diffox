"""Agent and CI configuration settings that widen what an agent may do: the ten checks D3 kept.

PORTED, NOT REDESIGNED. Each check is the 2026-10-31 agent-config scan's own code, because that code is what
two blind judges measured (D3: false alarms 3 of 69 on these settings under both). A check that is "improved"
here is a check nobody measured.

WHAT IS LEFT OUT, each for its measured reason:
- S1, a hooks file existing at all: information, not a risk; the scan's own totals leave it out.
- S2, a hook that reaches the network: 1 of its 2 flags was a false alarm under both judges.
- W2, untrusted pull request or issue text interpolated into an agent's prompt: 2 of 10 false alarms (20%), over the
  10% rule, although it is the check behind four of the five "suspicious" labels. W3 still catches one of the two
  suspicious workflows. A narrower W2 is a measurement of its own, not an edit here.
- M3 and S5, inline secrets and base URLs in agent settings: they fired 0 times, so they were never measured. A live
  credential in those files is found by `secrets` anyway.
- I1–I3 and U1, instruction-text checks: 20 of 32 false alarms in the first measurement (`EXPERIMENTS.md`, D3).

The files read are the scan's: `.claude/settings.json` and `.claude/settings.local.json`; `.mcp.json`,
`.cursor/mcp.json` and `.vscode/mcp.json`; `.vscode/settings.json` and `.vscode/tasks.json`; `.github/workflows/*.yml`
that run an AI agent. Nothing is executed; JSON is parsed, everything else is read as text.
"""
from __future__ import annotations

import bisect
import functools
import json
import os
import re
from dataclasses import dataclass
from typing import Callable, Optional

from diffox.security.credentials import masked_line


@dataclass(frozen=True)
class AgentHit:
    """One setting one check flagged: `check` (the scan's id, such as `M1_unpinned_runner`), the file, its 1-based line
    (0 when the setting could not be placed on one), and that line as a reader may see it (`shown`, every credential
    shape masked)."""

    check: str
    path: str
    line: int
    shown: str


#: The checks this module runs, in the order a report lists them. `tests/security/test_agentcfg.py` holds this to the
#: D3 result, so a check cannot come back without a measurement.
CHECKS = ("W1_ai_on_pull_request_target", "W3_ai_unsafe_agent_flag", "S3_allow_broad", "S4_defaultMode",
          "V1_tasks_runOn_folderOpen", "V2_settings_agent_autoapprove_or_trust", "S3b_allow_exec_equivalent",
          "S6_enableAllProjectMcpServers", "M1_unpinned_runner", "M2_remote_server")

# ---------------------------------------------------------------- the scan's redaction, for the line a reader sees
_SECRET_RX = re.compile(
    r"(sk-ant-[A-Za-z0-9_\-]{8,}|sk-(?:proj-)?[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}|glpat-[A-Za-z0-9_\-]{16,}"
    r"|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}|hf_[A-Za-z0-9]{20,}|figd_[A-Za-z0-9_\-]{20,}|ntn_[A-Za-z0-9]{20,}"
    r"|pplx-[A-Za-z0-9]{20,}|tvly-[A-Za-z0-9\-]{16,}|fc-[a-f0-9]{24,}|ctx7sk[-_][A-Za-z0-9\-]{10,}|lin_api_[A-Za-z0-9]{20,}"
    r"|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|(?<=Bearer )[A-Za-z0-9_\-\.]{16,})")
_GENERIC_KEYVAL = re.compile(
    r'"([A-Za-z0-9_\-]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PAT|AUTH|CREDENTIAL)[A-Za-z0-9_\-]*)"\s*:\s*"([^"]{12,})"', re.I)
_PLACEHOLDER = re.compile(r"\$\{|\{\{|<|your|xxx|\*\*\*|example|placeholder|changeme|replace|here|dummy|insert|redacted|"
                          r"env:|input:|process\.env", re.I)
SHOWN_MOST = 300

#: 🔴 THE MOST OF A LINE `shown` READS, AND WHAT IT BOUNDS IS TIME. Two of the patterns above backtrack quadratically on a
#: line built for them, an unclosed `"PATPAT…` key and a run of `eyJeyJ…`: 0.75 s and 0.11 s at 24,000 characters and four
#: times that per doubling, and a configuration file of `MAX_CONFIG_BYTES` can be a single line. A reader sees
#: `SHOWN_MOST` characters, so four times that is read. The cut moves back to the last space or quote before it, so it
#: cannot leave the first half of a credential that no mask would recognise.
READ_MOST = 4 * SHOWN_MOST


def shown(line: str) -> str:
    """`line` as the report shows it: `security.credentials`' masks first, then the scan's own redaction of anything shaped
    like a token or a `"…KEY": "…"` value, cut to `SHOWN_MOST` characters. Only the first `READ_MOST` are read."""
    line = line.strip()
    cut = len(line) > READ_MOST
    if cut:
        head = line[:READ_MOST]
        at = max(head.rfind(c) for c in " \t\"'")
        line = head[:at].rstrip() if at > 0 else ""
    line = _SECRET_RX.sub(lambda m: m.group(0)[:4] + "…", masked_line(line))

    def generic(m: re.Match) -> str:
        value = m.group(2)
        if _PLACEHOLDER.search(value) or not re.fullmatch(r"[A-Za-z0-9_\-\.\+/=:]{12,}", value):
            return m.group(0)
        if not (re.search(r"[0-9]", value) and re.search(r"[A-Za-z]", value)):
            return m.group(0)
        return m.group(0).replace(value, value[:4] + "…")
    line = _GENERIC_KEYVAL.sub(generic, line)
    if len(line) > SHOWN_MOST:
        return line[:SHOWN_MOST] + "…"
    return line + "…" if cut else line


# ---------------------------------------------------------------- the scan's helpers
#: A string, kept; a line comment; a block comment. 🔴 AN UNCLOSED STRING OR BLOCK COMMENT IS TAKEN TO THE END IN ONE
#: MATCH, because left unmatched it made every later position scan to the end again: `/*a/*a…` and `"\\"\\"…` grew four
#: times per doubling, 0.18 s and 0.85 s at 12,000 characters. Either one leaves text `json.loads` refuses, kept here as
#: it was kept before, so the answer is the `None` it always was.
_LENIENT_RX = re.compile(r'("(?:[^"\\]|\\.?)*(?:"|\Z))|//[^\n]*|/\*.*?\*/|(/\*.*\Z)', re.S)


def _loads_lenient(text: str):
    try:
        return json.loads(text)
    except ValueError:
        pass
    stripped = _LENIENT_RX.sub(lambda m: m.group(1) or m.group(2) or "", text)
    stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
    try:
        return json.loads(stripped)
    except ValueError:
        return None


@functools.lru_cache(maxsize=1)
def _indexed(text: str) -> "tuple[list[str], str, list[int]]":
    """`text`'s lines, the lines joined by `\\n`, and where each one starts in that join: built once per file.

    🔴 IT WAS BUILT ONCE PER HIT. Every setting a check flagged split the whole file again and walked it line by line, so
    a 282 KB `.mcp.json` of 4,000 unpinned servers took 6.0 s."""
    lines = text.splitlines()
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1
    return lines, "\n".join(lines), starts


def _find_line(text: str, needle: str) -> tuple[int, str]:
    """The first line holding `needle`, or one of its spellings, and that line; `(0, needle)` when none does.

    Found in the joined lines, which is the same answer as asking line by line: a spelling with no line break in it can
    only be found inside one line, and a spelling with one is in no line at all."""
    if not needle:
        return 0, ""
    lines, joined, starts = _indexed(text)
    for cand in (needle, json.dumps(needle)[1:-1], needle[:40], json.dumps(needle)[1:-1][:40]):
        if not cand or cand.splitlines() != [cand]:
            continue
        pos = joined.find(cand)
        if pos >= 0:
            i = bisect.bisect_right(starts, pos) - 1
            return i + 1, lines[i]
    return 0, needle


def _unpinned_npx(args: list) -> tuple[Optional[str], bool]:
    """(the package after `npx`, whether its version is unpinned)."""
    pos, skip_next = None, False
    for a in args:
        if skip_next:
            skip_next = False
            continue
        if a in ("-p", "--package"):
            skip_next = True
            continue
        if a.startswith("-"):
            continue
        pos = a
        break
    if pos is None:
        return None, False
    if pos.startswith(("./", "/", ".")) or pos.endswith((".js", ".ts", ".mjs")):
        return pos, False
    body = pos[1:] if pos.startswith("@") else pos
    if "@" in body:
        version = body.split("@", 1)[1]
        return pos, version in ("latest", "next", "") or version.startswith(("^", "~"))
    return pos, True


def _unpinned_uvx(args: list) -> tuple[Optional[str], bool]:
    from_pkg = None
    for i, a in enumerate(args):
        if a == "--from" and i + 1 < len(args):
            from_pkg = args[i + 1]
        if a.startswith("--from="):
            from_pkg = a.split("=", 1)[1]
    pos = from_pkg
    if pos is None:
        skip = False
        for a in args:
            if skip:
                skip = False
                continue
            if a in ("--python", "-p", "--with", "--index-url", "--extra-index-url", "--directory", "--refresh-package"):
                skip = True
                continue
            if a.startswith("-"):
                continue
            pos = a
            break
    if pos is None:
        return None, False
    if pos.startswith(("git+", "./", "/")):
        return pos, "@" not in pos.split("/")[-1]
    return pos, not re.search(r"==|@\d|@v\d", pos)


def _tokens(cmd, args) -> list:
    """`command` and `args` as one list of words. A configuration file is a stranger's JSON: a value of the wrong type
    (`"args": 5`, `"args": "x"`) is read as no arguments, never iterated."""
    out = cmd.split() if isinstance(cmd, str) else []
    return out + [a for a in (args if isinstance(args, list) else []) if isinstance(a, str)]


_BROAD = {"Bash", "Bash(*)", "Bash(*:*)", "Bash(:*)", "Bash(**)", "*", "Bash( *)"}
_EXEC_EQ = re.compile(r"^Bash\((sudo|bash|sh|zsh|python3?|node|npx|uvx|bunx|curl|wget|eval|pwsh|powershell|perl|ruby|deno|"
                      r"bun|env|xargs)(\s*:\s*\*|\s+\*|:\*|\s*\*)\)$")
_LOCAL_RX = re.compile(r"^https?://(localhost|127\.|0\.0\.0\.0|\[::1\]|host\.docker\.internal)", re.I)
#: A `"key": value` pair at ANY quote of a line, overlapping, then the key word looked for inside the key.
#: 🔴 IT WAS ONE PATTERN THAT LOOKED FOR THE WORD INSIDE THE QUOTES, `"([^"]*(…|chat\.tools\.[^"]*)[^"]*)"`, and three
#: nested runs of `[^"]*` made it grow with the cube of the length: an unclosed `"chat.tools.chat.tools.…` of 3,000 characters took 1.9 s and one
#: of 6,000 did not finish in 15. Finding the pair first reads each character once, and the first pair whose key holds
#: a word is the match the old pattern found.
_VS_PAIR_RX = re.compile(r'(?="([^"]*)"\s*:\s*(.{0,120}))')
_VS_KEY_WORD = re.compile(r"autoApprove|autoapprove|AutoApprove|yolo|alwaysAllow|allowedCommands|allowAutomaticTasks|"
                          r"workspace\.trust\.enabled|enableAutoApprove|chat\.tools\.")
_AI_RX = re.compile(r"uses:\s*['\"]?(anthropics/claude-code-action|anthropics/claude-code-base-action|openai/codex-action|"
                    r"google-github-actions/run-gemini-cli|google-gemini/gemini-cli-action|sst/opencode/github|"
                    r"anomalyco/opencode/github|cursor/[\w-]+action|warpdotdev/[\w-]+|qodo-ai/pr-agent|Codium-ai/pr-agent|"
                    r"coderabbitai/ai-pr-reviewer|github/copilot[\w-]*|mistralai/[\w-]*|anthropics/[\w-]+)"
                    r"|npx\s+(-y\s+)?@anthropic-ai/claude-code|npm\s+(i|install)\s+(-g\s+)?@anthropic-ai/claude-code|"
                    r"@openai/codex\b|@google/gemini-cli|\bclaude\s+(-p|--print)\b|\bcodex\s+exec\b|\bgemini\s+(-p|--prompt)\b|"
                    r"\bcursor-agent\b|\baider\b\s+--", re.I)
_UNSAFE_AGENT_RX = re.compile(r"dangerously-skip-permissions|allowed_non_write_users|--yolo\b|danger-full-access|--full-auto|"
                              r"allowed_bots:\s*['\"]?\*|bypassPermissions|--approval-mode[= ]yolo", re.I)


def _hit(found: list, check: str, path: str, text: str, needle: str) -> None:
    line, raw = _find_line(text, needle)
    found.append(AgentHit(check, path, line, shown(raw)))


# ---------------------------------------------------------------- the checks, by file
def _settings(path: str, text: str, found: list) -> None:
    doc = _loads_lenient(text)
    if not isinstance(doc, dict):
        return
    perms = doc.get("permissions") if isinstance(doc.get("permissions"), dict) else {}
    # A STRING IS NOT A LIST HERE: iterated, `"allow": "Bash(*)"` is its characters, and the character `*` is broad.
    allows = perms.get("allow")
    for allow in allows if isinstance(allows, list) else []:
        if not isinstance(allow, str):
            continue
        if allow.strip() in _BROAD:
            _hit(found, "S3_allow_broad", path, text, allow)
        elif _EXEC_EQ.match(allow.strip()):
            _hit(found, "S3b_allow_exec_equivalent", path, text, allow)
    mode = perms.get("defaultMode") or doc.get("defaultMode")
    if mode in ("bypassPermissions", "acceptEdits"):
        _hit(found, "S4_defaultMode", path, text, mode)
    if doc.get("enableAllProjectMcpServers") is True:
        _hit(found, "S6_enableAllProjectMcpServers", path, text, "enableAllProjectMcpServers")


def _servers(doc) -> dict:
    if not isinstance(doc, dict):
        return {}
    for key in ("mcpServers", "servers"):
        if isinstance(doc.get(key), dict):
            return doc[key]
    if isinstance(doc.get("mcp"), dict):
        return _servers(doc["mcp"])
    return {}


def _mcp(path: str, text: str, found: list) -> None:
    for name, server in _servers(_loads_lenient(text)).items():
        if not isinstance(server, dict):
            continue
        toks = _tokens(server.get("command"), server.get("args") or [])
        base = os.path.basename(toks[0]) if toks else ""
        if base in ("npx", "npx.cmd", "bunx", "pnpx") or (base in ("pnpm", "yarn") and len(toks) > 1 and toks[1] == "dlx"):
            pkg, unpinned = _unpinned_npx(toks[2:] if base in ("pnpm", "yarn") else toks[1:])
            if unpinned:
                _hit(found, "M1_unpinned_runner", path, text, pkg or name)
        elif base in ("uvx", "uvx.exe") or (base == "uv" and len(toks) > 2 and toks[1] == "tool" and toks[2] == "run"):
            pkg, unpinned = _unpinned_uvx(toks[1:] if base.startswith("uvx") else toks[3:])
            if unpinned:
                _hit(found, "M1_unpinned_runner", path, text, pkg or name)
        url = server.get("url") or server.get("serverUrl") or server.get("httpUrl")
        remote = [a for a in toks if re.match(r"^https?://", a) and not _LOCAL_RX.match(a)]
        if isinstance(url, str) and not _LOCAL_RX.match(url) and re.match(r"^https?://", url):
            _hit(found, "M2_remote_server", path, text, url)
        elif remote and any("mcp-remote" in t for t in toks):
            _hit(found, "M2_remote_server", path, text, remote[0])


def _vscode_tasks(path: str, text: str, found: list) -> None:
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r'"runOn"\s*:\s*"folderOpen"', line):
            found.append(AgentHit("V1_tasks_runOn_folderOpen", path, i, shown(line)))


def _vscode_settings(path: str, text: str, found: list) -> None:
    for i, line in enumerate(text.splitlines(), 1):
        m = next((pair for pair in _VS_PAIR_RX.finditer(line) if _VS_KEY_WORD.search(pair.group(1))), None)
        if not m:
            continue
        key, value = m.group(1), m.group(2)
        if key == "chat.tools.terminal.blockDetectedFileWrites" or key.startswith("chat.tools.terminal.ignore"):
            continue
        if "workspace.trust.enabled" in key and "false" not in value:
            continue
        if "allowAutomaticTasks" in key and '"on"' not in value:
            continue
        found.append(AgentHit("V2_settings_agent_autoapprove_or_trust", path, i, shown(line)))


#: A line that names the event after its indentation and an optional `-`. 🔴 IT WAS `(^|\n)\s*-?\s*pull_request_target`
#: OVER THE WHOLE FILE, where `\s` runs across newlines from every newline and each run of whitespace splits two ways:
#: 3,000 blank lines in a workflow that runs an agent took 8.0 s and 6,000 did not finish in 15. Whitespace that is not
#: a newline matches the same files: a match that crossed newlines also matches from the last newline it crossed.
_TRIGGER_LINE = re.compile(r"^[^\S\n]*(?:-[^\S\n]*)?pull_request_target", re.M)
#: The event as the `on:` key's own value, `on: pull_request_target`, which neither the line above (the line starts with
#: `on:`) nor the list below (there is no `[`) reads: the one spelling that was missed until 2026-12-17. At column 0,
#: where a workflow's `on` stands, so a step input that happens to be called `on` is not read as the trigger; the key
#: may be quoted, and YAML needs a space after its colon. Each run of blanks is bounded by a literal on both sides, so
#: a long line costs one pass from its start.
_TRIGGER_SCALAR = re.compile(r"^[\"']?on[\"']?[^\S\n]*:[^\S\n]+[\"']?pull_request_target\b", re.M)
_FLOW_ON = re.compile(r"on:\s*\[")
#: A step's condition, whose text may name a flag without setting it. `(?:-\s*)?` and not `-?\s*`: the two runs of
#: whitespace on either side of an optional `-` split each blank line two ways, which is quadratic on a long one.
_CONDITION = re.compile(r"\s*(?:-\s*)?if\s*:")


def _on_pull_request_target(text: str) -> bool:
    r"""Does the workflow start on `pull_request_target`: on a line of its own, as the `on:` key's value, or inside an
    `on: [...]` list.

    The list is `on:\s*\[[^\]]*pull_request_target` read once: every `on: [` before the same `]` looks through the same
    end of the text, and the first of them looks through all of it, so the later ones are skipped."""
    if _TRIGGER_LINE.search(text) or _TRIGGER_SCALAR.search(text):
        return True
    searched_to = -1
    for m in _FLOW_ON.finditer(text):
        if m.end() <= searched_to:
            continue
        close = text.find("]", m.end())
        searched_to = len(text) if close < 0 else close
        if "pull_request_target" in text[m.end():searched_to]:
            return True
    return False


def _workflow(path: str, text: str, found: list) -> None:
    if not _AI_RX.search(text):
        return
    lines = text.splitlines()
    if _on_pull_request_target(text):
        at = next((i for i, line in enumerate(lines, 1) if "pull_request_target" in line), 0)
        found.append(AgentHit("W1_ai_on_pull_request_target", path, at, shown(lines[at - 1]) if at else ""))
    for i, line in enumerate(lines, 1):
        if _CONDITION.match(line):
            continue
        if _UNSAFE_AGENT_RX.search(line):
            found.append(AgentHit("W3_ai_unsafe_agent_flag", path, i, shown(line)))


#: Which reader a path goes to: the 2026-10-31 scan's own categories (`select_and_fetch.category`), limited to the files
#: the kept checks read.
_READERS: "dict[str, Callable[[str, str, list], None]]" = {
    ".claude/settings.json": _settings, ".claude/settings.local.json": _settings,
    ".mcp.json": _mcp, ".cursor/mcp.json": _mcp, ".vscode/mcp.json": _mcp,
    ".vscode/settings.json": _vscode_settings, ".vscode/tasks.json": _vscode_tasks,
}
_WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
#: A configuration file larger than this is not read: the 2026-10-31 scan skipped one file over 300 KB.
MAX_CONFIG_BYTES = 300_000


def reader(path: str) -> "Optional[Callable[[str, str, list], None]]":
    """The reader for a repository-relative `path`, or None when no kept check reads it."""
    if path in _READERS:
        return _READERS[path]
    return _workflow if _WORKFLOW.match(path) else None


def scan(root: str) -> "tuple[list[AgentHit], int]":
    """Every kept check over the configuration files of the tree at `root`: (hits in `CHECKS` order, then path and line;
    how many configuration files were read). A file that is missing, unreadable, a symlink or too large is not read."""
    found: list[AgentHit] = []
    read = 0
    candidates = list(_READERS)
    workflows = os.path.join(root, ".github", "workflows")
    if os.path.isdir(workflows) and not os.path.islink(workflows):
        candidates += sorted(f".github/workflows/{n}" for n in os.listdir(workflows) if _WORKFLOW.match(f".github/workflows/{n}"))
    for rel in candidates:
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        try:
            if os.path.getsize(full) > MAX_CONFIG_BYTES:
                continue
            with open(full, "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        read += 1
        reader(rel)(rel, text, found)
    order = {check: n for n, check in enumerate(CHECKS)}
    found.sort(key=lambda h: (order[h.check], h.path, h.line))
    return found, read
