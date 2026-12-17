"""Repository overrides with explicit inheritance, and the arm an account's own repositories review on."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from diffox.service import records


def _repository_settings(conn, installation_id: int) -> dict:
    row = conn.execute("SELECT repository_settings FROM installations WHERE installation_id = %s",
                       (installation_id,)).fetchone()
    return dict(row[0] or {}) if row else {}


def repository_settings(conn, installation_id: int) -> dict:
    """Named choices for forms; storage uses stable ids once GitHub has verified them."""
    stored = _repository_settings(conn, installation_id)
    names = repository_names(conn, installation_id) if any(v.get("repository_id") for v in stored.values()) else {}
    return {names.get(value.get("repository_id"), value.get("repository", key)): value
            for key, value in stored.items()}


def repository_name(repo: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or any(p in (".", "..") for p in repo.split("/")):
        raise ValueError("Use a repository name in owner/name form")
    return repo.lower()


#: THE LEVEL'S FIELDS, RETIRED 2026-10-27: a POST that
#: names one — a tab opened before the deploy — is refused whole, after authorisation, at every door that took one: the
#: console's settings and repository forms and the operator's settings form. Matched on `str(name).strip().lower()`.
RETIRED_LEVEL_FIELDS = frozenset({"sensitivity", "sensitivity_auto", "sensitivity_manual"})

#: A REPOSITORY'S RETIRED CHOICES (the level, 2026-10-27): kept where an entry already stores one — unread, so a revert finds
#: them — and never offered, validated or written from a form.
_RETIRED_REPOSITORY_KEYS = ("sensitivity",)


#: A REPOSITORY'S OWN SCHEDULED CODE SCAN: `on` stores it, `inherit` is the
#: default and stores nothing, so a repository nobody switched is a repository that is not scanned on its own. It is the
#: one choice a form may leave out, because the forms that predate it (the mode, the product, "Başka bir depo ayarla") post
#: the other two and must not be made to say it.
CODE_SCAN_ON = "on"

#: A REPOSITORY'S BRANCHES TO SKIP (asked for by a team whose `develop` → `staging` →
#: `main` pull requests carried one change three times): a pull request whose BASE is one of them is not reviewed on its own
#: (`skipped_by`), and a mention still reviews it. Stored as a list of names, an empty one as nothing. Like the scheduled code
#: scan, it is optional in a form: a post that does not name it leaves it as stored.
SKIP_BRANCHES = "skip_branches"
#: How many names one repository keeps, and how long one may be: a list longer than this is not a list of branches.
MAX_SKIP_BRANCHES = 20
MAX_SKIP_BRANCH_LENGTH = 200
#: How the page writes a stored list back into its field, and so the longest text that field must take: every name at full
#: length, with one separator between each (the field once took a hard-coded 1,000 characters, so a list
#: that saves could not be typed back in).
SKIP_BRANCH_SEPARATOR = ", "
MAX_SKIP_BRANCHES_TEXT = MAX_SKIP_BRANCHES * MAX_SKIP_BRANCH_LENGTH + (MAX_SKIP_BRANCHES - 1) * len(SKIP_BRANCH_SEPARATOR)
#: ONE NAME AS IT MAY BE TYPED: no whitespace or control character, and none of what `git check-ref-format` refuses that a
#: person could still type and that would otherwise read as a pattern (`?`, `[`) or as part of a ref expression (`~ ^ : \`).
#: `*` is the one pattern character, and it stands for any run of characters (`skipped_by`). A control character is the C1
#: range as well as the ASCII one: git allows U+0080–U+009F in a ref, and none of them is a character a
#: person means to type into a list of branches.
_SKIP_BRANCH = re.compile(r"[^\s~^:?\[\\\x00-\x1f\x7f-\x9f]+")


def skip_branches_of(text: str) -> list[str]:
    """The names typed into "Branches to skip": split on commas and whitespace — a branch name holds no whitespace, and a
    comma in one is rare enough that splitting on it is what a reader typing "staging, main" means — each kept once, in the
    order typed. RAISES `ValueError` for a name that cannot be a branch (`_SKIP_BRANCH`) and for a list past the limits.

    THE COUNT STOPS THE LOOP, NOT THE CHECK AFTER IT: the console calls this on its event loop with whatever
    was posted, and a list kept growing past `MAX_SKIP_BRANCHES` made each `not in` a walk of all of it — a 270 KB paste of
    distinct names held the loop for three seconds, every request the server had waiting behind it. So the name past the
    limit is refused where it is met, and the list a name is looked up in never holds more than the limit."""
    names: list[str] = []
    for name in re.split(r"[,\s]+", text or ""):
        if name and name not in names:
            if len(names) == MAX_SKIP_BRANCHES:
                raise ValueError("Unknown repository setting")
            names.append(name)
    return _checked_branches(names)


def _checked_branches(names) -> list[str]:
    if (not isinstance(names, list) or len(names) > MAX_SKIP_BRANCHES
            or not all(isinstance(n, str) and len(n) <= MAX_SKIP_BRANCH_LENGTH and _SKIP_BRANCH.fullmatch(n)
                       for n in names)):
        raise ValueError("Unknown repository setting")
    return list(names)


def skipped_by(base: str | None, names) -> str | None:
    """`base` when one of `names` (`ReviewPreferences.skip_branches`) matches it, else `None`. A name matches the branch it
    spells, case kept, as git keeps it; `*` stands for any run of characters, `/` included, so `release/*` matches
    `release/1.2` and `release/1/hotfix`. A base nobody named (`None`, which a mention's payload carries) matches nothing."""
    if not base:
        return None
    return base if any(_spells(name, base) for name in names) else None


def _spells(name: str, base: str) -> bool:
    """Whether `name`, `*` standing for any run of characters, spells all of `base` — IN ONE PASS, WITHOUT A REGEX:
    `*a*a*…*b` as nested `.*` backtracks combinatorially against a long base it does not match, and this runs on
    every automatic review of the repository, from text a person typed. The head must open the base and the tail close it;
    each part between them is found in order, leftmost, after the one before — which is exact for a pattern whose only
    wildcard is `*`."""
    parts = name.split("*")
    if len(parts) == 1:
        return name == base
    head, *middle, tail = parts
    if len(base) < len(head) + len(tail) or not base.startswith(head) or not base.endswith(tail):
        return False
    at, end = len(head), len(base) - len(tail)
    for part in middle:
        found = base.find(part, at, end)
        if found < 0:
            return False
        at = found + len(part)
    return True


def validate_repository(choices: dict) -> dict:
    required = {"mode": {"inherit", "automatic", "manual"}, "product": {"inherit", "diffox", "ultra"}}
    allowed = {**required, "code_scan": {"inherit", CODE_SCAN_ON}}
    words = {key: value for key, value in choices.items() if key != SKIP_BRANCHES}
    if not set(required) <= set(words) <= set(allowed) or any(value not in allowed[key] for key, value in words.items()):
        raise ValueError("Unknown repository setting")
    own = {k: v for k, v in words.items() if v != "inherit"}
    # THE BRANCHES TO SKIP ARE A LIST, NOT A WORD: checked by their own rule, and an empty list stores nothing.
    if SKIP_BRANCHES in choices and _checked_branches(choices[SKIP_BRANCHES]):
        own[SKIP_BRANCHES] = list(choices[SKIP_BRANCHES])
    return own


def set_repository(conn, installation_id: int, repo: str, choices: dict, *, repository_id: int | None = None) -> bool:
    repo = repository_name(repo)
    own = validate_repository(choices)
    if repository_id is not None and (type(repository_id) is not int or repository_id <= 0):
        raise ValueError("A repository id must be a positive integer")
    if conn.execute("SELECT 1 FROM installations WHERE installation_id = %s FOR UPDATE",
                    (installation_id,)).fetchone() is None:
        return False
    all_settings = _repository_settings(conn, installation_id)
    if repository_id is None:
        previous = next((v for k, v in all_settings.items() if v.get("repository", k) == repo), {})
        repository_id = previous.get("repository_id")
    else:
        previous = next((v for v in all_settings.values() if v.get("repository_id") == repository_id),
                        next((v for k, v in all_settings.items()
                              if v.get("repository", k) == repo and v.get("repository_id") is None), {}))
    own = {**{key: previous[key] for key in _RETIRED_REPOSITORY_KEYS if key in previous}, **own}
    # A CALLER THAT DOES NOT NAME THE SCHEDULED CODE SCAN LEAVES IT AS IT WAS STORED: the mode's switch, the product's select and
    # the form for a repository GitHub does not list never move it, as the switch never moves the product.
    if "code_scan" not in choices and "code_scan" in previous:
        own["code_scan"] = previous["code_scan"]
    # AND THE BRANCHES TO SKIP THE SAME WAY: only their own field moves them.
    if SKIP_BRANCHES not in choices and SKIP_BRANCHES in previous:
        own[SKIP_BRANCHES] = previous[SKIP_BRANCHES]
    if repository_id is not None:
        all_settings = {name: value for name, value in all_settings.items()
                        if value.get("repository_id") != repository_id
                        and not (name == repo and value.get("repository_id") is None)}
    key = str(repository_id) if repository_id is not None else repo
    if own:
        if repository_id is not None:
            own.update(repository_id=repository_id, repository=repo)
        all_settings[key] = own
    else:
        all_settings.pop(key, None)
    conn.execute("UPDATE installations SET repository_settings = %s::jsonb WHERE installation_id = %s",
                 (json.dumps(all_settings), installation_id))
    return True


@dataclass(frozen=True)
class ReviewPreferences:
    product: str | None
    per_pr_cap: int
    sources: dict
    explicit_diffox: bool = False
    #: WHETHER THE REPOSITORY'S OWN SETTINGS SWITCH ITS SCHEDULED CODE SCAN ON (`CODE_SCAN_ON`), derived here and nowhere else: the
    #: page draws the switch from it and the hourly errand queues from it, so the two cannot disagree about a repository.
    code_scan: bool = False
    #: THE REPOSITORY'S BRANCHES TO SKIP (`SKIP_BRANCHES`), as stored, derived here and nowhere else: the page draws the field
    #: from it and the review asks `skipped_by` with it. A stored value that is not a list of names reads as none.
    skip_branches: tuple[str, ...] = ()


def account_row(conn, installation_id: int) -> tuple:
    """`(default_product, pr_review_cap, repository_settings)` as stored, the row `resolve_row` reads — `(None, None, None)`
    for an installation with no row. A page that resolves every repository of a long list reads it ONCE and hands it to
    `resolve_row`, which is `resolve` without its own read."""
    row = conn.execute("SELECT default_product, pr_review_cap, repository_settings "
                       "FROM installations WHERE installation_id = %s", (installation_id,)).fetchone()
    return tuple(row) if row else (None, None, None)


def resolve(conn, installation_id: int, repo: str, *, repository_id: int | None = None) -> ReviewPreferences:
    """One snapshot for the trigger and the product. No level since 2026-10-27: a stored one, the account's or a
    repository's, is not read."""
    return resolve_row(account_row(conn, installation_id), repo, repository_id=repository_id)


def resolve_row(row: tuple, repo: str, *, repository_id: int | None = None) -> ReviewPreferences:
    """`resolve`, from the account's stored row (`account_row`) instead of a read of its own: the ONE derivation, so a page that
    shows a thousand repositories' effective settings asks the database once and the review that acts on them asks it the way
    it always did."""
    product, cap, repositories = row
    cap = records.per_pr_cap_of(cap)
    name = repository_name(repo)
    own = next((value for key, value in (repositories or {}).items()
                if value.get("repository", key) == name), {})
    if repository_id is not None:
        # An id match survives a rename; a different id at the old name inherits nothing.
        matched = next((value for value in (repositories or {}).values()
                        if value.get("repository_id") == repository_id), None)
        own = matched if matched is not None else own if own.get("repository_id") is None else {}
    sources = {key: "repository" if key in own else "account" for key in ("mode", "product")}
    if "product" in own:
        product = None if own["product"] == "diffox" else own["product"]
    if own.get("mode") == "manual":
        cap = 0
    elif own.get("mode") == "automatic" and cap == 0:
        cap = records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS
    skip = own.get(SKIP_BRANCHES)
    skip_branches = tuple(n for n in skip if isinstance(n, str) and n) if isinstance(skip, list) else ()
    return ReviewPreferences(product, cap, sources, explicit_diffox=own.get("product") == "diffox",
                             code_scan=own.get("code_scan") == CODE_SCAN_ON, skip_branches=skip_branches)


def repository_names(conn, installation_id: int) -> dict:
    """Latest observed names of stable repositories, including reviews stopped by manual mode."""
    return dict(conn.execute(
        "SELECT DISTINCT ON (repository_id) repository_id, lower(repo) FROM reviews "
        "WHERE installation_id = %s AND repository_id IS NOT NULL "
        "ORDER BY repository_id, created_at DESC, review_id DESC", (installation_id,)).fetchall())


def account_choice(product: str | None, settings):
    """`products.choose` for an account's own repositories — ones the operator mapped to nothing, under no command
    (its third and fourth rules): the stored product's arm, else the box's default, and whether a stored ultra runs
    as diffox here (`ultra_off`, which Genel bakış's product column says)."""
    from diffox.service import products  # noqa: PLC0415

    return products.choose(mapped=None, default_product=product, box_default=settings.default_arm,
                           ultra_selectable=settings.ultra_selectable, ultra_arm=settings.ultra_arm)


def choose(resolved: ReviewPreferences, settings, repo: str, command: str | None = None):
    """Choose once from the resolved preference, preserving mapping and command precedence."""
    from diffox.service import products  # noqa: PLC0415
    from diffox.service.settings import mapped_arm  # noqa: PLC0415
    default = products.diffox_default(settings.default_arm) if resolved.explicit_diffox else settings.default_arm
    return products.choose(mapped=mapped_arm(settings, repo), default_product=resolved.product,
                           box_default=default, ultra_selectable=settings.ultra_selectable,
                           ultra_arm=settings.ultra_arm, command=command)
