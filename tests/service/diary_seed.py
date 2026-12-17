"""The repo diary's fixture: made-up merged pull requests, written through the recorder's own writers.

The data is `diary_made_up_changes.json`: made up for these tests, and shaped after two real histories, so what the diary
reads of a pull request (its timing, its counts, its author's kind and the shape of its paths) is a real history's while
every login, title, sha and project word is made up (its `source` says what was kept and how the releases were made). It
is read from the tree, never from the local run records, because CI has no corpus. Two repositories: the first one a
world names gets the first history's 150 merged pull requests (sixteen authors over twenty days, bots among them), the
second gets the second history's 100 (one person and a dependency bot over seventy-three days). A world that names more
than two repositories is refused rather than handed the same history twice.

`seed` writes with `diary_store.write_change`, `write_release`, `open_backfill` and `finish_backfill`, so a row here is
the row the recorder writes: `areas` is derived from `paths` by the writer, and the dedup is the dedup. `facts` answers
what `seed` writes from the JSON alone, with no database; both run the same derivation (`_plan`), so they cannot drift.

TIMES ARE SHIFTED, SPACING IS KEPT. Per repository the newest pull request lands one hour before `now`, the rest keep
their real distance from it, and anything that would fall outside `diary.BACKFILL_DAYS` is not written (nor is a release
made from it). `utc_offset` is `None` because the artifact has none: the working zone of a seeded world is UTC.
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, Optional, Sequence

from diffox.service import diary, diary_store

_FILE = pathlib.Path(__file__).with_name("diary_made_up_changes.json")
#: THE TWO REPOSITORIES THE PROTOTYPE WORLD'S ACME HOLDS A DIARY OF (`proto_seed.seed` writes it): both are among the
#: repositories its GitHub lists for acme, and the fixture's two sources fill them.
PROTO_REPOS = ("acme/web", "acme/api")
_NEWEST_AGO = timedelta(hours=1)
_RELEASE_AFTER = timedelta(minutes=1)


class SeedFacts(NamedTuple):
    """What a seed wrote, keyed by the repository's full name (the name the world gave it, not the source's).

    `ids` is the repository id the world gave the name. `shas` and `titles` are tuples, newest first, in the order
    `diary_views.read_rows` returns. `authors` are logins and `paths` the paths kept for the changes."""

    ids: dict
    shas: dict
    titles: dict
    authors: dict
    paths: dict


@dataclass(frozen=True)
class _Pull:
    number: int
    sha: str
    base: str
    title: Optional[str]
    author: str
    is_bot: bool
    merged_by: Optional[str]
    occurred_at: datetime
    files_changed: int
    additions: int
    deletions: int
    paths: tuple
    change_kind: str


@dataclass(frozen=True)
class _Tag:
    sha: str
    tag: str
    released_at: datetime


def _source() -> dict:
    return json.loads(_FILE.read_text(encoding="utf-8"))


def _moment(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def _plan(repos: Sequence[tuple], now: datetime) -> dict:
    """`{full_name: (pulls newest first, tags oldest first)}` for the repositories a world names, in its order."""
    if now.tzinfo is None:
        raise ValueError("the seed's clock is a moment, not a wall-clock reading: give `now` a timezone")
    data = _source()
    sources = list(data["repositories"])
    if len(repos) > len(sources):
        raise ValueError(f"the fixture holds {len(sources)} repositories and the world named {len(repos)}")
    floor = now - timedelta(days=diary.BACKFILL_DAYS)
    planned = {}
    for (_rid, name), source in zip(repos, sources):
        pulls = sorted(data["repositories"][source], key=lambda p: (p["merged_at"], p["number"]), reverse=True)
        shift = (now - _NEWEST_AGO) - _moment(pulls[0]["merged_at"])
        made = []
        for p in pulls:
            at = _moment(p["merged_at"]) + shift
            if at < floor:
                continue
            # GraphQL says `renovate` where a webhook says `renovate[bot]`; the artifact keeps GraphQL's spelling, so
            # the login is spelt the way `github._login` spells a Bot, and `is_bot` then reads the suffix as it does live.
            author = p["author"]
            if p["author_type"] == "Bot" and not author.endswith("[bot]"):
                author = f"{author}[bot]"
            is_bot = diary.is_bot(author)
            paths = diary.kept_paths(p["files"])
            title = diary.subject_of(p["title"])
            automatic = diary.is_automatic(author_login=author, author_name=None, files_changed=p["changed_files"])
            made.append(_Pull(p["number"], p["merge_oid"], p["base"], title, author, is_bot, p["merged_by"], at,
                              p["changed_files"], p["additions"], p["deletions"], paths,
                              diary.change_kind(title, paths, automatic=automatic)))
        kept = {p.sha: p for p in made}
        tags = [_Tag(t["sha"], t["tag"], kept[t["sha"]].occurred_at + _RELEASE_AFTER)
                for t in data["releases"][source] if t["sha"] in kept]
        planned[name] = (made, tags)
    return planned


def _facts(repos: Sequence[tuple], planned: dict) -> SeedFacts:
    names = [name for _rid, name in repos]
    return SeedFacts(
        ids={name: rid for rid, name in repos},
        shas={n: tuple(p.sha for p in planned[n][0]) for n in names},
        titles={n: tuple(p.title for p in planned[n][0]) for n in names},
        authors={n: frozenset(p.author for p in planned[n][0]) for n in names},
        paths={n: frozenset(path for p in planned[n][0] for path in p.paths) for n in names},
    )


def facts(repos: Sequence[tuple], now: datetime) -> SeedFacts:
    """What `seed(repos=repos, now=now)` writes, from the JSON alone: no database, no writer."""
    return _facts(repos, _plan(repos, now))


def seed(db, *, installation_id: int, repos: Sequence[tuple], now: datetime,
         reviews: Sequence[tuple] = ()) -> SeedFacts:
    """Write the world's changes, releases and `done` backfills through `diary_store`; answer what was written.

    `repos` are `(repository_id, full_name)` pairs, each world's own ids. `reviews` are `(full_name, pr_number)` pairs of
    reviews already in the world: for each pair the repository's newest not-yet-reviewed NON-AUTOMATIC change takes that
    pull request number and the review `diary_store.latest_review_id` finds for it, so a change that was reviewed exists.
    A pair whose repository is not in the world, or whose review is not in the database, is refused: a fixture that
    silently reviewed nothing would read as a world where no change was reviewed."""
    planned = _plan(repos, now)
    ids = {name: rid for rid, name in repos}
    for name, _pr in reviews:
        if name not in ids:
            raise ValueError(f"a review of {name!r}, which the world does not hold")
    asked = {name: [pr for n, pr in reviews if n == name] for name in ids}
    for rid, name in repos:
        pulls, tags = planned[name]
        reviewed = {}
        humans = [i for i, p in enumerate(pulls) if p.change_kind != "auto"]
        if len(asked[name]) > len(humans):
            raise ValueError(f"{len(asked[name])} reviews asked of {name!r}, which has {len(humans)} human changes")
        for i, pr in zip(humans, asked[name]):
            review_id = diary_store.latest_review_id(db, installation_id, name, pr)
            if review_id is None:
                raise LookupError(f"no completed review of {name}#{pr} in the database")
            reviewed[i] = (pr, review_id)
        for i, p in enumerate(pulls):
            number, review_id = reviewed.get(i, (p.number, None))
            diary_store.write_change(db, diary_store.Change(
                installation_id=installation_id, repository_id=rid, repo=name, sha=p.sha, branch=p.base, kind="pr",
                state="final", source="backfill", pr_number=number, pending_pr=None, title=p.title,
                author_login=p.author, author_name=None, author_is_bot=p.is_bot, merged_by_login=p.merged_by,
                occurred_at=p.occurred_at, utc_offset=None, files_changed=p.files_changed, additions=p.additions,
                deletions=p.deletions, paths=p.paths, change_kind=p.change_kind, review_id=review_id))
        for t in tags:
            diary_store.write_release(db, installation_id=installation_id, repository_id=rid, sha=t.sha,
                                      released_at=t.released_at, tag=t.tag)
        diary_store.open_backfill(db, installation_id=installation_id, repository_id=rid, repo=name,
                                  since=now - timedelta(days=diary.BACKFILL_DAYS))
        diary_store.finish_backfill(db, installation_id, rid, state="done", recorded=len(pulls))
    return _facts(repos, planned)
