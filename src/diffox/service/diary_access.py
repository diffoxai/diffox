"""Which repositories a viewer may see in the diary: the ones GitHub shows THEM (spec §6.1, a security requirement).

Console access is per installation, so without this anyone who can open one repository of an organisation's installation
would read every private repository's titles, summaries, authors and paths. The list is read with the VIEWER's token
(`github.installation_repositories`, the helper the repositories page already uses) and kept ten minutes per viewer.
The answer carries each repository's current name and default branch beside its id (`Repo`), because a page names what it
shows and a backfill request needs the branch.

IT FAILS CLOSED, AND SAYS SO. `None` is the read failing (a refusal, a rate limit, a 5xx, the wire, an unusable token):
the caller shows nothing and can say the list could not be read, which an empty set (an installation GitHub shows this
person no repository of) cannot be mistaken for. A list GitHub went on past is answered with what was read, never widened,
and `Visible.cut` carries the fact so a page can say it. A failure is not cached, so the next render asks again; a
programming error in the read is raised, not read as "no repositories".

THE CACHE KEY IS A HASH OF THE TOKEN, never the token: a memory dump or a repr of the cache must not hold a bearer
credential, and one viewer's list must never be served to another.
"""
from __future__ import annotations

import hashlib
import threading
import time
from typing import Callable, NamedTuple, Optional

from diffox.service import diary, github


class Repo(NamedTuple):
    """One repository the viewer reaches, as GitHub states it NOW: the id is the key, the name the current one (a rename
    changes the second and never the first), and `default_branch` is `None` when GitHub gave no string for it."""
    id: int
    full_name: str
    default_branch: Optional[str]


class Visible(NamedTuple):
    """The repositories a viewer reaches, and whether GitHub's list went on past what was read.

    `ids` and `repos` are one fact: `repos` is sorted by name (case-folded, then id) so a page lists them the same way
    twice, and `ids` is derived from it, never read separately."""
    ids: frozenset
    cut: bool
    repos: tuple = ()


# (sha256(token), installation id) -> (expires_at, Visible)
_CACHE: dict[tuple[str, int], tuple[float, Visible]] = {}
_LOCK = threading.Lock()


def _make_room(now: float) -> None:
    """Called under `_LOCK`: drop what has expired, then the entry closest to expiry while the cache is full."""
    for key in [k for k, (expires, _) in _CACHE.items() if expires <= now]:
        del _CACHE[key]
    while len(_CACHE) >= diary.VISIBLE_CACHE_MAX:
        del _CACHE[min(_CACHE, key=lambda k: _CACHE[k][0])]


def visible_repositories(viewer_token: str, installation_id: int, *, read: Optional[Callable] = None,
                         clock: Callable[[], float] = time.monotonic) -> Optional[Visible]:
    """What `viewer_token` reaches in installation `installation_id`, or `None` when it could not be read.

    `read` defaults to `github.installation_repositories`, looked up when the call is made."""
    if not isinstance(viewer_token, str) or not viewer_token:
        return None
    key = (hashlib.sha256(viewer_token.encode("utf-8")).hexdigest(), installation_id)
    now = clock()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    got = (read or github.installation_repositories)(viewer_token, installation_id)
    if got is None:
        return None
    repositories, cut = got
    repos = tuple(sorted((Repo(r["id"], r["full_name"], r["default_branch"] if isinstance(r.get("default_branch"), str) else None)
                          for r in repositories),
                         key=lambda r: (r.full_name.casefold(), r.id)))
    seen = Visible(frozenset(r.id for r in repos), bool(cut), repos)
    with _LOCK:
        _CACHE.pop(key, None)
        _make_room(now)
        _CACHE[key] = (now + diary.VISIBLE_TTL_S, seen)
    return seen


def visible_repository_ids(viewer_token: str, installation_id: int, *, read: Optional[Callable] = None,
                           clock: Callable[[], float] = time.monotonic) -> Optional[frozenset]:
    """The repository ids alone: `None` is the read failing and shows nothing; a cut list is what was read."""
    seen = visible_repositories(viewer_token, installation_id, read=read, clock=clock)
    return None if seen is None else seen.ids
