# src/diffox/llm/envfile.py
"""Read `.env` into the environment: ONE loader, for the entry point and the tools.

One implementation, two allow-lists — the `allowed` parameter on `load_env`, which is
strict by default and widened only for the eval tools. The comment at `PROVIDER_KEYS`
and at `HARNESS_NAMES` says why the two call sites are entitled to different answers.

This lived in the eval harness and ran at its import time, which meant every
measurement this project has published loaded its provider keys and the SHIPPED CLI
never did: a review on a real branch, run under this project's old name (`vipuna`,
before the rename), died with a bare `KeyError: 'GOOGLE_API_KEY'` out of a constructor,
because `Config.mechanical_model` defaults to a `gemini-` model and `build_client`
therefore always builds that client.

Same shape as the 2026-08-04 defect one layer up — the tools build their own clients
and go around the CLI, so the CLI is the last thing anyone exercises.

`setdefault`, not assignment: a real environment (a CI secret, an exported key) must
win over a stale checkout's file — BLANK TOO, because a blank export is how CI withholds
a secret from a fork's pull request, and the `.env` beside it is that pull request's own
(`test_a_blank_ci_secret_is_not_filled_from_the_checkouts_file`). A missing file is not
an error, because a git worktree never has one — `.env` is gitignored.

The file the CLI reads is ATTACKER-AUTHORED INPUT. `cli.py` calls `load_env()` with
the default path, i.e. the current working directory, and `diffox review` is run
from inside a checkout of the code being reviewed — that is what `--format rdjson` is
for.
So both halves of a line are parsed strictly: only the names in the caller's
allow-list are ever set (`PROVIDER_KEYS` by default, which is what the CLI gets), and
a value is taken WHOLE — a quoted span entire, or the rest of the line up to a ` #`
comment — with a line whose quoting is malformed skipped rather than guessed at.

The allow-list bounds the blast radius; it does not close the threat model. An
attacker-authored `.env` can still supply `GOOGLE_API_KEY` or `ANTHROPIC_API_KEY`
when the operator has exported neither, and then the review runs — against the
genuine provider endpoint — under a credential the attacker controls and can bill,
throttle or read usage from. What that costs is a review the operator believes is
private; what it cannot do is redirect the transport. An operator with a real key in
the environment is unaffected, because `setdefault` never overwrites.

This never logs a value, and callers must not either.
"""
from __future__ import annotations

import os
import pathlib
import re
from collections.abc import Container

from diffox.textlines import split_lines

#: THE TWO ANTHROPIC KEYS, PRIMARY FIRST. Every call goes out on the first; a call its
#: organization cannot serve is sent again on the second, and the process stays there
#: (`llm/client.fails_over`). Two names for ONE seat, never two seats, so no worker is
#: spread across them. One tuple for every reader — this allow-list, the client, the
#: engine's environment, the worker's gate and the startup line — because the backup's
#: name written out by hand in five modules is five spellings to drift. The precedent
#: was the judgment seat's two credentials, preferred first, until that seat was deleted
#: on 2026-11-23.
ANTHROPIC_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY2")


def environ_key(name: str) -> "str | None":
    """`name`'s value in the environment, stripped, or `None` when it is absent OR BLANK: blank is absent,
    as everywhere a key is read (the hosted service draws that line for its settings). The one
    reading of the backup key: `LLMClient` builds its backup from this answer, the console's translation
    hands it on, and `load_env` asks it whether the operator brought one. Those used to ask `.strip()`, a
    bare `.get` and `in`, so an exported `ANTHROPIC_API_KEY2=` built no backup while it made the loader
    skip the file's first key: no pair at all, and `require_key`'s sentence."""
    return os.environ.get(name, "").strip() or None

# The default allow-list, and the one the SHIPPED CLI uses (`harness/cli.py`).
# Everything else in the file is ignored.
#
# The loader used to `setdefault` EVERY name matching `[A-Z_][A-Z0-9_]*`. The
# Anthropic SDK reads a large environment: on the installed 0.120.2, 33 distinct
# `ANTHROPIC_*` names appear as string constants, and the plain `Anthropic`
# constructor this project builds reads five of them itself — `ANTHROPIC_API_KEY`,
# `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS` and
# `ANTHROPIC_WEBHOOK_SIGNING_KEY` (`anthropic/_client.py`) — before its credential
# chain adds `ANTHROPIC_PROFILE`, `ANTHROPIC_CONFIG_DIR`, `ANTHROPIC_IDENTITY_TOKEN`,
# `ANTHROPIC_FEDERATION_RULE_ID` and `ANTHROPIC_ORGANIZATION_ID`, and the Bedrock,
# Vertex and Foundry variants add their own. `ANTHROPIC_BASE_URL` is normally unset,
# so `setdefault` did set it: a pull request that added a two-line `.env` redirected
# every request the reviewing operator made, diff included, to the author's host,
# carrying the operator's real `ANTHROPIC_API_KEY`. An allow-list, not a deny-list,
# because that count is the SDK's to change.
#
# Both names are `require_key`-ed. `GOOGLE_API_KEY` in `llm/gemini.py`, at
# construction. `ANTHROPIC_API_KEY` in `harness/cli.py`, which preflights it before
# the first paid call when the config names a `claude-` model and the SDK object
# resolved no credential of its own — a preflight that exists precisely BECAUSE no
# code here reads the name: `LLMClient.__init__` constructs
# `anthropic.Anthropic(timeout=180.0)`, the SDK reads the environment itself, and it
# constructs happily with no key and refuses only when a request is issued. So
# dropping the name from this list would break every Anthropic call the moment the
# key lived in `.env` rather than the environment.
#
# 🔴 THE BACKUP KEY IS ON THE LIST, AND THE FILE SETS IT ONLY BESIDE ITS OWN FIRST KEY
# (`load_env`). Loaded like the others, the module docstring's "an operator with a real
# key in the environment is unaffected" would be false of it: an operator who exported
# `ANTHROPIC_API_KEY` and no backup would get a backup the file's author chose, and the
# operator's own key refusing a call — a spend cap, a rate limit that outlived the SDK's
# retries — would hand that call, diff included, to the author's credential.
PROVIDER_KEYS = frozenset({
    *ANTHROPIC_KEYS, "GOOGLE_API_KEY",
    # The `flash` tier's only vendor. Absent from this set the key could sit in
    # `.env` and never reach the process, so the run would die in a constructor
    # complaining about a credential the operator can see on disk — the least
    # debuggable shape a missing key has.
    "OPENROUTER_API_KEY",
    # OpenAI's own platform (`llm/openai_platform.py`, a `gpt-` model id), `require_key`-ed when that client is built.
    "OPENAI_API_KEY",
    # `TYPESAFE_API_KEY` stood here for the judgment seat until that seat was deleted on 2026-11-23: nothing
    # reads it now, so a `.env` that still names it sets nothing.
})


class _ProviderKeysAndHarnessSwitches(Container):
    """`PROVIDER_KEYS`, plus every name in this project's own `PROOFREAD_*` space.

    A prefix rather than a list of the sixteen switches that exist today: the eval
    tools grow new ones, and a list that goes stale would narrow the harness again
    silently — which is the failure the `allowed` parameter exists to prevent.
    """

    def __contains__(self, name: object) -> bool:
        return name in PROVIDER_KEYS or (
            isinstance(name, str) and name.startswith("PROOFREAD_")
        )


# The allow-list for the EVAL TOOLS.
#
# The two call sites differ because their files have different authors. The CLI
# reads a `.env` sitting in a checkout of the code under review — attacker-authored,
# so it may set provider keys and nothing else. The tools read the OPERATOR's own
# `.env` on the operator's own machine, and two of them built their `Config` out of
# `PROOFREAD_*` switches at import time, immediately after `load_env()`. Before one
# shared loader existed the tools loaded every uppercase name, so refusing this
# namespace would have narrowed what a measured arm can be configured with as a side
# effect of a CLI security fix.
HARNESS_NAMES = _ProviderKeysAndHarnessSwitches()

# `export` optional: a `.env` that is also `source`-able is an ordinary shape, and
# `[A-Z_]` cannot match the `e` of `export`, so `export GOOGLE_API_KEY=...` did not
# match at all — the tool then said "GOOGLE_API_KEY is not set" about a file that
# sets it, which is the same class of failure this module was written to remove.
#
# The value half is captured raw to the end of the line and interpreted by
# `_value`. The old class `[^'"\s]+` ended the value at the first space OR quote,
# so `KEY="alpha beta"` loaded as `alpha` and `KEY=pa"ss` loaded as `pa`: a WRONG
# secret in the environment, with nothing printed. That is worse than loading
# none, because it surfaces as an authentication error from the provider, nowhere
# near the file that caused it.
_LINE = re.compile(r'\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)\s*=\s*(.*)$')


def _value(raw: str) -> str | None:
    """The value half of a line: a quoted span entire, or the rest of the line.

    `None` when the line is malformed and the value cannot be known — the caller
    sets nothing, so the operator gets `require_key`'s sentence about the file
    instead of a provider's authentication error about a secret they never typed.
    """
    if raw[:1] in ("'", '"'):
        # A quoted span ends at its own closing quote, so a space inside it belongs
        # to the secret. An UNTERMINATED quote is not a span, and every way of
        # salvaging one invents a secret: stopping at the quote (what the old regex
        # did) drops it, keeping the quote adds a delimiter the operator did not
        # type. Both are the WRONG-secret failure the paragraph above is about, so
        # the line is skipped instead.
        end = raw.find(raw[0], 1)
        return raw[1:end] if end != -1 else None
    # A VALUE THAT IS ONLY A COMMENT IS NO VALUE. `_LINE` takes the spaces after `=`, so `KEY= # paste it here` reached
    # this line as `# paste it here`, which no ` #` matches, and was set as the secret; `KEY=#...` was too. No key
    # begins with `#`, and a value that must is quoted, which the branch above keeps.
    if raw.startswith("#"):
        return ""
    comment = raw.find(" #")
    if comment != -1:
        raw = raw[:comment]
    return raw.rstrip()


def load_env(path: str = ".env", *, allowed: Container[str] = PROVIDER_KEYS) -> None:
    """Load allow-listed `KEY=value` lines into `os.environ` without overwriting.

    `allowed` defaults to the strict `PROVIDER_KEYS` because the default is what the
    shipped CLI gets, and the CLI is the attack surface. `HARNESS_NAMES` is the eval
    tools' wider list; the comment at both names says why the two differ.

    A BACKUP KEY IS TAKEN FROM THE FILE ONLY BESIDE THE FILE'S OWN PRIMARY: the file's
    `ANTHROPIC_API_KEY2` is set only when this same file set `ANTHROPIC_API_KEY` — never
    when the environment already held one, and never alone. A pair comes from one
    source, so a file cannot attach its author's backup to a credential the operator
    brought, whether an exported key or an `ANTHROPIC_AUTH_TOKEN` the SDK reads instead
    (the comment at `PROVIDER_KEYS` says what that would cost). A file that supplies
    both is the threat the module docstring already names, no wider. AND THE FILE'S
    PRIMARY IS NOT TAKEN BESIDE THE OPERATOR'S BACKUP: with a usable
    `ANTHROPIC_API_KEY2` already in the environment (`environ_key`: a blank one is none,
    since the client builds no backup from it), a primary from the file would pair with
    a backup from another source, and a call the file's key is refused on would go out
    on the operator's — so the file supplies neither key of the pair.
    """
    file = pathlib.Path(path)
    if not file.is_file():
        return
    primary, backup = ANTHROPIC_KEYS
    # ASKED BEFORE THE FIRST LINE IS READ: the file's own primary, set below, is a primary
    # from this source and must not count as the operator's.
    # THE PRIMARY BY `in`, which is `setdefault`'s own reading: an exported first key is never overwritten, BLANK
    # TOO (the module docstring says why), so the file never set it. THE BACKUP BY `environ_key`, the client's
    # reading: a blank one builds no backup there, so it is not the operator's backup here and the file's first key
    # is not skipped for it. Nor is the blank overwritten, so that first key runs alone, one source (the module
    # docstring is why both blanks are not filled from the file).
    exported_primary = primary in os.environ
    exported_backup = environ_key(backup) is not None
    # AN `ANTHROPIC_AUTH_TOKEN` IS A CREDENTIAL THE OPERATOR BROUGHT, which the SDK reads beside the key, so the file's
    # backup is not attached beside it, as the docstring says; earlier, only a file naming the backup alone was refused.
    # By `in`, as the primary: a blank one is the operator's word too.
    operators_token = "ANTHROPIC_AUTH_TOKEN" in os.environ
    # THE FILE'S BACKUP WAITS FOR THE END OF THE FILE, because its primary may come on a
    # later line; the first usable one is kept, as `setdefault` keeps the first of any name.
    file_backup: "str | None" = None
    set_primary = False
    # `split_lines`, not `.splitlines()`: the latter also ends a line on U+2028,
    # U+0085, form feed and five more, so a value carrying one of those was cut in
    # half and its tail re-parsed as a line of its own. `textlines` documents the
    # truncation, the off-by-one and the forgery that same disagreement produced
    # against real diffs, and asks every consumer to route through it.
    for line in split_lines(file.read_text(encoding="utf-8")):
        match = _LINE.match(line)
        if not match or match.group(1) not in allowed:
            continue
        value = _value(match.group(2))
        # One test each for the two ways a line yields no value. `KEY=` sets nothing,
        # exactly as it did before: an empty string is a present key to an SDK,
        # which then answers with an authentication error instead of the sentence
        # `require_key` exists to print. A malformed line (`None`) is skipped for
        # the same reason, and both are pinned in `tests/llm/`.
        if not value:
            continue
        if match.group(1) == backup:
            file_backup = value if file_backup is None else file_backup
            continue
        if match.group(1) == primary:
            if exported_backup:
                continue
            if not exported_primary:
                set_primary = True
        os.environ.setdefault(match.group(1), value)
    if file_backup is not None and set_primary and not operators_token:
        os.environ.setdefault(backup, file_backup)


class MissingKeyError(RuntimeError):
    """A provider key the configuration requires is not in the environment.

    Its own type, not a bare RuntimeError: the CLI has to render this as one line
    instead of a traceback, and catching RuntimeError there would swallow genuine
    bugs and label them a configuration problem.
    """


def require_key(name: str, *, setting: str, provider: str) -> str:
    """The environment variable, or a sentence explaining what asked for it.

    A `KeyError` raised inside a client constructor tells an operator the name of a
    variable and nothing about why a client for that provider was being built at all
    — which is exactly the question when the model was chosen by a default they never
    set.
    """
    value = os.environ.get(name)
    if value:
        return value
    raise MissingKeyError(
        f"{name} is not set, and it is required because Config.{setting} names a "
        f"{provider} model. Set it in the environment or in a .env file in the "
        f"working directory, or point Config.{setting} at a different provider."
    )
