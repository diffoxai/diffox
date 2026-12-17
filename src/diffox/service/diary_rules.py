"""The attention path rules of the repo diary: which changes ask for a person's eye.

Standard library only, on purpose, like `diary.py`: pure functions over repo-relative,
forward-slash paths, no database, no network.

The patterns are the P0 measurement's RECOMMENDED SET, copied verbatim from
the measurement's own rules script: `AGENT_CONFIG_CORE`, `SCHEMA`, `MONEY`/`MONEY_TOKENS`, `DEPLOY_INFRA`,
`DEPENDENCIES`, `LOCKFILES`, and the file classes `TEST_DIR`, `TEST_FILE`, `CODE_EXT`,
`DOC_FILE`, `CONFIG_FILE`, `NOISE_FILE`, `CONTENT`. A replay script runs
this module against that file over the measured paths and changes and must report zero
disagreements; change a pattern here and that is the check that tells you.

WHY THIS IS NOT `diary.path_class`. `path_class` answers "which area label is stored with
this path" (tests, docs, config, code) and is written to the database, so it has to stay
stable for rows already written. This module is the gate that was MEASURED: it decides
which changes the console flags, and its edges (a blog post about pricing is content, not
money code; a lockfile bump is not a feature) are the ones the measured rates were
computed with. Two classifiers, two jobs; do not merge them.

A change fires a rule when any of its paths matches, except `deps`, which is a property of
the whole change: a dependency file changed and no code or test file did (a bump, not a
feature).
"""
from __future__ import annotations

import re
from typing import Optional, Sequence

RULES = ("agent", "schema", "money", "deploy", "deps")

_I = re.IGNORECASE

# Agent configuration: root-level instruction files and the configs that grant tools or
# permissions. Skills, prompts and nested AGENTS.md stay out.
AGENT_CONFIG_CORE = re.compile(
    r"^(AGENTS|CLAUDE|GEMINI)\.md$|^\.mcp\.json$|^\.claude/(settings[^/]*\.json|hooks/|commands/|agents/)"
    r"|^\.cursor/(mcp\.json|rules/)|^\.cursorrules$|^\.codex/|^\.gemini/settings|^\.github/copilot-instructions\.md$"
    r"|^\.github/workflows/[^/]*(claude|copilot|codex|gemini|cursor|aider|openai|agent|llm)[^/]*\.ya?ml$",
    _I,
)

SCHEMA = re.compile(
    r"(^|/)migrations?/"
    r"|(^|/)alembic/"
    r"|(^|/)db/migrate/"
    r"|(^|/)(prisma|drizzle)/"
    r"|(^|/)schema\.prisma$"
    r"|(^|/)(schema|structure)\.(sql|rb)$"
    r"|(^|/)(flyway|liquibase)[^/]*/"
    r"|(^|/)(schema|migrations?|db|database)/[^/]*\.sql$"
    r"|(^|/)[^/]*(schema|migration)[^/]*\.sql$",
    _I,
)

# Tokens are matched as whole words inside a path (delimited by / _ . - or the ends).
MONEY_TOKENS = (
    "billing", "payment", "payments", "pricing", "invoice", "invoices", "checkout",
    "stripe", "paddle", "paypal", "subscription", "subscriptions", "payout", "payouts",
    "refund", "refunds",
)
MONEY = re.compile(r"(^|[/_.\-])(" + "|".join(MONEY_TOKENS) + r")([/_.\-]|$)", _I)

# Deploy: infrastructure files only. A plain GitHub Actions workflow edit does not fire; it is
# routine in two of the six measured repositories.
DEPLOY_INFRA = re.compile(
    r"(^|/)Dockerfile[^/]*$|(^|/)[^/]*\.dockerfile$|(^|/)docker-compose[^/]*\.ya?ml$|(^|/)compose\.ya?ml$"
    r"|(^|/)deploy(ment)?/|(^|/)infra(structure)?/|(^|/)(terraform|helm|k8s|kubernetes|ansible|pulumi)/|\.tf$"
    r"|(^|/)(fly\.toml|vercel\.json|netlify\.toml|render\.yaml|Procfile|app\.yaml|serverless\.ya?ml)$",
    _I,
)

DEPENDENCIES = re.compile(
    r"(^|/)(package\.json|package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?"
    r"|poetry\.lock|uv\.lock|Pipfile(\.lock)?|requirements[^/]*\.(txt|in)|pyproject\.toml|setup\.py|setup\.cfg"
    r"|go\.mod|go\.sum|Gemfile(\.lock)?|[^/]+\.gemspec|Cargo\.(toml|lock)"
    r"|pom\.xml|build\.gradle(\.kts)?|gradle\.lockfile|settings\.gradle(\.kts)?|composer\.(json|lock)"
    r"|mix\.(exs|lock)|Package\.swift|Podfile(\.lock)?|pubspec\.(yaml|lock)|[^/]+\.csproj|packages\.config)$",
    _I,
)
LOCKFILES = re.compile(
    r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|poetry\.lock|uv\.lock"
    r"|Pipfile\.lock|go\.sum|Gemfile\.lock|Cargo\.lock|gradle\.lockfile|composer\.lock|mix\.lock|Podfile\.lock|pubspec\.lock)$",
    _I,
)

TEST_DIR = re.compile(r"(^|/)(tests?|__tests__|specs?|e2e|cypress|__mocks__|testdata|fixtures)/", _I)
TEST_FILE = re.compile(
    r"(^|/)(test_[^/]*\.py|[^/]*_test\.(py|go|rb|rs|exs?)|[^/]*\.(test|spec)\.[a-z0-9]+|[^/]*_spec\.rb"
    r"|[^/]*Tests?\.(java|kt|cs|swift|scala)|conftest\.py)$",
    _I,
)
CODE_EXT = re.compile(
    r"\.(py|js|jsx|mjs|cjs|ts|tsx|go|rb|java|kt|kts|scala|rs|c|cc|cpp|cxx|h|hpp|cs|php|swift|m|mm|vue|svelte"
    r"|ex|exs|erl|dart|lua|zig|sh|bash|sql|r|jl|clj|hs|ml|nim)$",
    _I,
)
DOC_FILE = re.compile(
    r"\.(md|mdx|rst|txt|adoc)$|(^|/)(docs?|documentation)/|(^|/)(README|CHANGELOG|LICENSE|CONTRIBUTING)[^/]*$", _I
)
CONFIG_FILE = re.compile(r"\.(ya?ml|json|toml|ini|cfg|lock|conf|env|editorconfig)$|(^|/)\.[^/]+$|(^|/)\.github/", _I)
# Generated or vendored: never code, and noise for the hotspot.
NOISE_FILE = re.compile(
    r"(^|/)(node_modules|vendor|dist|build|\.next|__snapshots__|generated)/"
    r"|\.min\.(js|css)$|\.snap$|\.lock$|-lock\.json$|\.lockb?$|(^|/)go\.sum$"
    r"|(^|/)(CHANGELOG|HISTORY|RELEASES?)[^/]*$|\.svg$|\.png$|\.jpe?g$|\.gif$|\.ico$|\.woff2?$",
    _I,
)
# Content directories: a money or schema word here is prose, not code.
CONTENT = re.compile(
    r"(^|/)(docs?|documentation|blog|posts?|content|articles?|locales?|i18n|translations?|messages|legal|site|website"
    r"|public|static|assets|examples?|samples?|changelog)/"
    r"|\.(md|mdx|rst|txt|adoc|png|jpe?g|gif|svg|ico|webp|pdf|po|pot|xlf)$",
    _I,
)


def is_test(path: str) -> bool:
    return bool(TEST_DIR.search(path) or TEST_FILE.search(path))


def is_code(path: str) -> bool:
    return bool(CODE_EXT.search(path)) and not is_test(path) and not NOISE_FILE.search(path)


def hotspot_candidate(path: str) -> bool:
    """A path the hotspot may rank (H2): not noise, a document, a lockfile or a config file."""
    return not (
        NOISE_FILE.search(path) or DOC_FILE.search(path) or LOCKFILES.search(path) or CONFIG_FILE.search(path)
    )


def _prose_or_test(path: str) -> bool:
    return bool(CONTENT.search(path)) or is_test(path)


# rule -> the predicate over ONE path. `deps` is absent: it is a property of the change.
_PATH_RULES = {
    "agent": lambda p: bool(AGENT_CONFIG_CORE.search(p)),
    "schema": lambda p: bool(SCHEMA.search(p)) and not _prose_or_test(p),
    "money": lambda p: bool(MONEY.search(p)) and not _prose_or_test(p),
    "deploy": lambda p: bool(DEPLOY_INFRA.search(p)) and not _prose_or_test(p),
}


def _deps_only(paths: Sequence[str]) -> bool:
    return any(DEPENDENCIES.search(p) for p in paths) and not any(is_code(p) or is_test(p) for p in paths)


def rule_paths(rule: str, paths: Optional[Sequence[str]]) -> tuple[str, ...]:
    """The paths of one change that are the evidence for `rule`, in their order and without repeats.

    `deps` has evidence only when the whole change is a dependency-only change; its evidence
    is then the dependency files. An unknown rule raises `KeyError`: an empty answer would
    read as "nothing fired".
    """
    if rule not in RULES:
        raise KeyError(rule)
    chosen = tuple(dict.fromkeys(paths or ()))
    if rule == "deps":
        return tuple(p for p in chosen if DEPENDENCIES.search(p)) if _deps_only(chosen) else ()
    return tuple(p for p in chosen if _PATH_RULES[rule](p))


def fired(paths: Optional[Sequence[str]]) -> tuple[str, ...]:
    """The rules a change fires, in `RULES` order. A change whose paths are unknown fires none."""
    return tuple(rule for rule in RULES if rule_paths(rule, paths))
