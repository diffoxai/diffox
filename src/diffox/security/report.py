"""One repository's scan as the report shows it: items with a kind and a severity, and what each check read.

"NONE FOUND" AND "NOT LOOKED AT" ARE NEVER ONE ROW (CLAUDE.md, records): 84 of the 217 repositories D2 read had no
lockfile at all, and "0 vulnerable dependencies" there would be a record of the wrong thing. `Report.state` answers
`found`, `none` or `not_read` per kind, from what the check READ, not from how many items it returned.

SEVERITY IS A READER'S ORDER, NOT A SECOND MEASUREMENT:
- a credential usable on its own is `critical`, half of one (an AWS key ID) `high`, and an AWS key ID alone in a test,
  example or documentation path `low` (`secret_severity`, measured in `EXPERIMENTS.md` D7);
- a dependency takes `deps.DepItem.severity`, the database's own score;
- an agent setting takes `AGENT_SEVERITY`, by what the setting lets happen. Which settings are reported at all was
  measured (D3); how loud each is, is this table's judgement.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from diffox.security.agentcfg import CHECKS, AgentHit
from diffox.security.deps import DepItem, DepScan
from diffox.security.secrets import SecretHit, SecretScan, in_test_path

#: The report's sections, in the order it shows them (keys, then agent and CI, then dependencies).
KINDS = ("secret", "agent", "dependency")
SEVERITIES = ("critical", "high", "medium", "low", "info", "unknown")
_RANK = {s: n for n, s in enumerate(SEVERITIES)}

AGENT_SEVERITY = {
    # an agent anyone can start, or one started by an outside pull request with this repository's secrets
    "W1_ai_on_pull_request_target": "high", "W3_ai_unsafe_agent_flag": "high",
    # an agent that may run any command, or runs without asking; a task that runs when the folder opens
    "S3_allow_broad": "medium", "S4_defaultMode": "medium", "V1_tasks_runOn_folderOpen": "medium",
    "V2_settings_agent_autoapprove_or_trust": "medium",
    # narrower widenings: one interpreter allowed, every project server enabled, an unpinned server package
    "S3b_allow_exec_equivalent": "low", "S6_enableAllProjectMcpServers": "low", "M1_unpinned_runner": "low",
    # a server reached over the network: worth knowing, not a fault
    "M2_remote_server": "info",
}
assert set(AGENT_SEVERITY) == set(CHECKS), "every kept agent check has a severity, and only those"


@dataclass(frozen=True)
class Item:
    """One thing the report lists. `shown` is masked text (a line, or empty for a dependency); the package fields are
    set for dependencies only."""

    kind: str
    rule: str
    severity: str
    path: str
    line: Optional[int]
    shown: str = ""
    ecosystem: Optional[str] = None
    package: Optional[str] = None
    version: Optional[str] = None
    fixed: Optional[str] = None
    advisories: tuple = ()
    dev: bool = False


@dataclass(frozen=True)
class Report:
    """The items, heaviest first within each kind, and what was read: text files and lines (credentials), lockfiles,
    packages and ecosystems (dependencies), configuration files (agent and CI), and the package list a rematch needs."""

    items: tuple
    files: int
    lines: int
    lockfiles: tuple
    packages: int
    ecosystems: tuple
    package_list: tuple
    config_files: int
    env_files: tuple

    def of(self, kind: str) -> tuple:
        return tuple(i for i in self.items if i.kind == kind)

    def state(self, kind: str) -> str:
        """`found`, `none` (read, nothing in it) or `not_read` (nothing of that kind to read)."""
        read = {"secret": self.files, "agent": self.config_files, "dependency": len(self.lockfiles)}[kind]
        if self.of(kind):
            return "found"
        return "none" if read else "not_read"

    def worst(self, kind: str) -> Optional[str]:
        items = self.of(kind)
        return min((i.severity for i in items), key=_RANK.__getitem__) if items else None


def dependency_item(item: DepItem) -> Item:
    """A dependency as a report item (the scan and the daily rematch write the same row)."""
    return Item(kind="dependency", rule="osv", severity=item.severity, path=(item.sources or ("",))[0], line=None,
                ecosystem=item.ecosystem, package=item.name, version=item.version, fixed=item.fixed,
                advisories=item.advisories, dev=item.dev)


def secret_severity(hit: SecretHit) -> str:
    """How loud a key hit is. Usable alone: `critical`. Half of one: `high`. Only an AWS key ID, on a line no other rule
    holds, in a test, example or documentation path: `low`. D7's two blind judges called 54 of 54 of those test or
    example data, and 6 of 56 elsewhere. The remedy sentence stays the same: if the key is real, it is still to be
    deactivated."""
    if hit.usable_alone:
        return "critical"
    if hit.rules == ("aws-access-key-id",) and in_test_path(hit.path):
        return "low"
    return "high"


def assemble(secrets: SecretScan, deps: DepScan, agent: "list[AgentHit]", config_files: int) -> Report:
    """The three checks' answers as one `Report`."""
    def by_weight(items: list) -> list:
        return sorted(items, key=lambda i: (_RANK[i.severity], i.path, i.line or 0))
    keys = by_weight([Item(kind="secret", rule=",".join(h.rules), severity=secret_severity(h), path=h.path, line=h.line,
                           shown=h.masked) for h in secrets.hits])
    settings = by_weight([Item(kind="agent", rule=h.check, severity=AGENT_SEVERITY[h.check], path=h.path,
                               line=h.line or None, shown=h.shown) for h in agent])
    # DEPENDENCIES KEEP `deps.summarise`'s ORDER, which already puts the heaviest first by score and advisory count.
    items = keys + settings + [dependency_item(i) for i in deps.items]
    return Report(items=tuple(items), files=secrets.files, lines=secrets.lines, lockfiles=deps.lockfiles,
                  packages=deps.packages, ecosystems=deps.ecosystems, package_list=deps.package_list, config_files=config_files,
                  env_files=secrets.env_files)
