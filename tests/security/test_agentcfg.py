"""The agent and CI checks: the ten D3 kept, each on a file that holds its setting and on one that does not."""
from __future__ import annotations

import json
import os
import pathlib

import pytest

from diffox.security import agentcfg

#: D3's result: the checks whose false alarms stayed at or under 10% under two blind judges. A check is added here
#: only with a measurement of its own.
KEPT = {"M1_unpinned_runner", "M2_remote_server", "S3_allow_broad", "S3b_allow_exec_equivalent", "S4_defaultMode",
        "S6_enableAllProjectMcpServers", "V1_tasks_runOn_folderOpen", "V2_settings_agent_autoapprove_or_trust",
        "W1_ai_on_pull_request_target", "W3_ai_unsafe_agent_flag"}


def _tree(tmp_path: pathlib.Path, files: dict) -> str:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if isinstance(text, str) else json.dumps(text, indent=2), encoding="utf-8")
    return str(tmp_path)


def _checks(root: str) -> list:
    return [h.check for h in agentcfg.scan(root)[0]]


def test_the_checks_are_the_ten_d3_kept_and_none_it_dropped():
    assert set(agentcfg.CHECKS) == KEPT and len(agentcfg.CHECKS) == len(KEPT)
    for dropped in ("S1_hooks_present", "S2_hook_net_or_download", "W2_ai_untrusted_interpolation", "I3_remote_script_pipe_to_shell"):
        assert dropped not in agentcfg.CHECKS


def test_claude_settings_broad_and_exec_allows_a_bypass_mode_and_every_project_server(tmp_path):
    root = _tree(tmp_path, {".claude/settings.json": {
        "permissions": {"allow": ["Bash(*)", "Bash(python:*)", "Read", "Bash(npm test)"], "defaultMode": "bypassPermissions"},
        "enableAllProjectMcpServers": True}})
    hits, read = agentcfg.scan(root)
    assert read == 1
    assert sorted(h.check for h in hits) == sorted(["S3_allow_broad", "S3b_allow_exec_equivalent", "S4_defaultMode",
                                                    "S6_enableAllProjectMcpServers"])
    broad = next(h for h in hits if h.check == "S3_allow_broad")
    assert broad.line > 0 and "Bash(*)" in broad.shown


def test_narrow_claude_settings_raise_nothing(tmp_path):
    root = _tree(tmp_path, {".claude/settings.json": {"permissions": {"allow": ["Bash(npm test)", "Read"],
                                                                      "defaultMode": "default"}}})
    assert _checks(root) == []


@pytest.mark.parametrize("files", [
    {".claude/settings.json": {"permissions": {"allow": 5}}},
    {".claude/settings.json": {"permissions": {"allow": True}}},
    {".claude/settings.json": {"permissions": {"allow": "Bash(*)"}}},
    {".mcp.json": {"mcpServers": {"x": {"command": "npx", "args": 5}}}},
    {".mcp.json": {"mcpServers": {"x": {"command": "npx", "args": "some-mcp-server"}}}},
    {".mcp.json": {"mcpServers": {"x": {"command": "npx", "args": {"-y": "some-mcp-server"}}}}},
], ids=["allow-number", "allow-true", "allow-string", "args-number", "args-string", "args-object"])
def test_a_value_of_the_wrong_type_is_read_as_nothing_and_does_not_stop_the_scan(tmp_path, files):
    # A stranger's JSON, valid but not the shape the checks read: no error and no hit. Iterated, the two strings were
    # their characters, and `*` alone is a broad permission while `s` alone is an unpinned package.
    assert agentcfg.scan(_tree(tmp_path, files)) == ([], 1)


def test_mcp_an_unpinned_runner_and_a_remote_server_but_not_a_pinned_or_local_one(tmp_path):
    root = _tree(tmp_path, {".mcp.json": {"mcpServers": {
        "loose": {"command": "npx", "args": ["-y", "some-mcp-server"]},
        "pinned": {"command": "npx", "args": ["other-mcp-server@1.2.3"]},
        "remote": {"type": "http", "url": "https://mcp.example.com/sse"},
        "local": {"type": "http", "url": "http://localhost:3000/mcp"}}}})
    hits = agentcfg.scan(root)[0]
    assert [(h.check, "some-mcp-server" in h.shown or "mcp.example.com" in h.shown) for h in hits] == [
        ("M1_unpinned_runner", True), ("M2_remote_server", True)]


def test_vscode_a_task_on_folder_open_and_auto_approve_but_not_trust_left_on(tmp_path):
    root = _tree(tmp_path, {
        ".vscode/tasks.json": '{"version": "2.0.0", "tasks": [{"label": "dev", "command": "npm run dev",\n'
                              ' "runOptions": {"runOn": "folderOpen"}}]}',
        ".vscode/settings.json": '{\n  "chat.tools.terminal.autoApprove": {"rm": false},\n  "workspace.trust.enabled": true\n}'})
    assert sorted(_checks(root)) == ["V1_tasks_runOn_folderOpen", "V2_settings_agent_autoapprove_or_trust"]
    trust_off = _tree(tmp_path / "off", {".vscode/settings.json": '{\n  "workspace.trust.enabled": false\n}'})
    assert _checks(trust_off) == ["V2_settings_agent_autoapprove_or_trust"]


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


def test_an_ai_workflow_on_pull_request_target_that_anyone_can_start(tmp_path):
    root = _tree(tmp_path, {".github/workflows/claude.yml": AI_WORKFLOW})
    hits = agentcfg.scan(root)[0]
    assert [h.check for h in hits] == ["W1_ai_on_pull_request_target", "W3_ai_unsafe_agent_flag"]
    assert hits[0].line == 3 and hits[1].line == 11


def test_a_workflow_without_an_agent_is_not_read_as_one(tmp_path):
    root = _tree(tmp_path, {".github/workflows/ci.yml": AI_WORKFLOW.replace("anthropics/claude-code-action@v1",
                                                                            "actions/checkout@v4")})
    assert _checks(root) == []


def test_a_credential_on_a_flagged_line_is_shown_masked(tmp_path):
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    root = _tree(tmp_path, {".mcp.json": {"mcpServers": {"remote": {"url": f"https://mcp.example.com/sse?token={token}"}}}})
    hit = agentcfg.scan(root)[0][0]
    assert hit.check == "M2_remote_server" and token not in hit.shown and "mcp.example.com" in hit.shown


def test_a_symlinked_or_oversized_config_is_not_read(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"permissions": {"allow": ["Bash(*)"]}}), encoding="utf-8")
    root = tmp_path / "repo"
    (root / ".claude").mkdir(parents=True)
    os.symlink(outside, root / ".claude" / "settings.json")
    (root / ".vscode").mkdir()
    (root / ".vscode" / "settings.json").write_text('{"chat.tools.terminal.autoApprove": true}' + " " * agentcfg.MAX_CONFIG_BYTES,
                                                   encoding="utf-8")
    assert agentcfg.scan(str(root)) == ([], 0)
    # CONTROL: the same settings as a plain file are read and flagged.
    os.unlink(root / ".claude" / "settings.json")
    (root / ".claude" / "settings.json").write_text(outside.read_text(encoding="utf-8"), encoding="utf-8")
    assert _checks(str(root)) == ["S3_allow_broad"]


def test_hits_come_in_the_order_the_report_lists_the_checks(tmp_path):
    root = _tree(tmp_path, {".mcp.json": {"mcpServers": {"remote": {"url": "https://mcp.example.com/sse"}}},
                            ".github/workflows/claude.yml": AI_WORKFLOW,
                            ".claude/settings.json": {"permissions": {"allow": ["Bash(*)"]}}})
    checks = _checks(root)
    assert checks == sorted(checks, key=agentcfg.CHECKS.index) and len(checks) == 4


def _agent_workflow(trigger: str) -> str:
    return trigger + "jobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: anthropics/claude-code-action@v1\n"


#: Files built to make one pattern backtrack, each at a size the code before this change took 5 to 12 s over, every
#: one of them failing here when run against it. The bound is loose on purpose, as in the fence scan's own test:
#: what is tested is the order of growth, and each file here now takes a small part of it.
_SLOW_BEFORE = {
    "unclosed-comments": (".claude/settings.json", "/*a" * 24_000),
    "unclosed-escaped-string": (".claude/settings.json", '"' + '\\"' * 24_000),
    "unclosed-comment-lines": (".claude/settings.json", "/*a\n" * 24_000),
    "blank-lines-after-an-agent": (".github/workflows/a.yml", _agent_workflow("on: push\n") + "\n" * 3_000),
    "one-long-blank-line": (".github/workflows/a.yml", _agent_workflow("on: push\n") + " " * 48_000 + "\n"),
    "flagged-line-unclosed-key": (".github/workflows/a.yml", _agent_workflow("on: push\n") + '--yolo "' + "PAT" * 16_000),
    "unclosed-chat-tools-key": (".vscode/settings.json", '"chat.tools.' + "a" * 48_000),
    "repeated-chat-tools-key": (".vscode/settings.json", '"' + "chat.tools." * 364),
    "repeated-yolo-key": (".vscode/settings.json", '"' + "yolo" * 20_000),
    "3400-unpinned-servers": (".mcp.json", {"mcpServers": {f"s{i}": {"command": "npx", "args": [f"pkg{i}"]}
                                                            for i in range(3_400)}}),
}


@pytest.mark.parametrize("name", list(_SLOW_BEFORE))
def test_a_file_built_to_make_a_pattern_backtrack_is_read_in_linear_time(tmp_path, name):
    """A configuration file is a stranger's, a security scan reads it in a worker with no time limit of its own, and a
    file of `MAX_CONFIG_BYTES` that one of these shapes fills took minutes, or for the two that grew with the cube of its length never ended."""
    import time

    rel, text = _SLOW_BEFORE[name]
    root = _tree(tmp_path, {rel: text})
    started = time.monotonic()
    read = agentcfg.scan(root)[1]
    assert time.monotonic() - started < 2.0
    # The floor: a file over `MAX_CONFIG_BYTES` is not read, and one built too large passes here having tested nothing.
    assert read == 1


def test_a_line_longer_than_is_read_is_cut_where_no_credential_is_left_half_shown():
    """The cut moves back to the last space or quote, so a credential it would cut in two is dropped whole.

    Built so the half after the cut would land inside what the reader sees: a long `eyJ…` before it masks down to five
    characters, and a `ghp_` cut short is too short for its own mask."""
    jwt = "eyJ" + "a" * (agentcfg.READ_MOST - 40) + "." + "b" * 10 + "." + "c" * 10
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    assert len(jwt) < agentcfg.READ_MOST < len(jwt) + 1 + len(token)
    out = agentcfg.shown(f"{jwt} {token}")
    assert out.startswith("eyJa…")
    assert "A1b2" not in out
    # CONTROL: the same token, whole and inside what is read, is shown masked.
    assert agentcfg.shown(f"x {token}") == "x ghp_…"


@pytest.mark.parametrize("trigger", ["on:\n  pull_request_target:\n", "on:\n  - push\n  - pull_request_target\n",
                                     "on:\n  -\n    pull_request_target\n", "on: [push, pull_request_target]\n",
                                     "on: [push,\n  issues, pull_request_target]\n"],
                         ids=["key", "list-item", "list-item-on-the-next-line", "flow-list", "flow-list-over-lines"])
def test_every_spelling_of_the_trigger_the_old_pattern_read_is_still_read(tmp_path, trigger):
    root = _tree(tmp_path, {".github/workflows/a.yml": _agent_workflow(trigger)})
    assert _checks(root) == ["W1_ai_on_pull_request_target"]
    # CONTROL: the event named after the list has closed, in a comment, is not a trigger.
    other = _tree(tmp_path / "other", {".github/workflows/a.yml": _agent_workflow("on: [push]\n# pull_request_target\n")})
    assert _checks(other) == []


@pytest.mark.parametrize("trigger", ["on: pull_request_target\n", '"on": pull_request_target\n',
                                     "'on': \"pull_request_target\"\n", "on: pull_request_target  # forks too\n"],
                         ids=["plain", "quoted-key", "quoted-both", "trailing-comment"])
def test_the_trigger_written_as_the_on_keys_own_value_is_read(tmp_path, trigger):
    """`on: pull_request_target` on one line was the spelling none of the patterns read (the pre-publication security
    review of 2026-12-14): the line starts with `on:`, and there is no list."""
    root = _tree(tmp_path, {".github/workflows/a.yml": _agent_workflow(trigger)})
    assert _checks(root) == ["W1_ai_on_pull_request_target"]


@pytest.mark.parametrize("trigger", ["on: pull_request\n", "on: push\njobs:\n  x:\n    with:\n      on: pull_request_target\n",
                                     "on: pull_request_target_review\n"],
                         ids=["another-event", "an-input-called-on", "a-longer-name"])
def test_what_only_looks_like_the_scalar_trigger_is_not_read_as_one(tmp_path, trigger):
    """The other side of the test above: the same text that is not the trigger. Every case here holds an agent, so an
    empty answer is the pattern's and not the agent filter's (the positive control is the test above, run on the same
    `_agent_workflow`)."""
    root = _tree(tmp_path, {".github/workflows/a.yml": _agent_workflow(trigger)})
    assert _checks(root) == []
