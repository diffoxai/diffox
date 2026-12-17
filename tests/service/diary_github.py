"""GitHub's answer to "which repositories can this person see", for the test stubs that would otherwise fail on it.

Every default-tab GET of the console now reads the viewer's visible repositories (`diary_access`), which asks
`GET /user/installations/{id}/repositories`. A stub that ends in `raise AssertionError(path)` fails on it, and one that
answers every `/user/installations*` path with the installations body answers it with the wrong document. `diary_access`
re-raises a programming error and never reads it as "no repositories", so that tripwire is not loosened: a test hands its
stub to `with_repositories` instead, which answers the one exact path BEFORE the stub's own branches (a prefix branch such
as `startswith("/user/installations")` would otherwise take it) and passes everything else through untouched.
"""
from __future__ import annotations

import re
from typing import Callable, Collection, Optional, Sequence

from tests.service import proto_seed

#: The exact path, and nothing wider: the installations list lives at `/user/installations`.
_LISTING = re.compile(r"/user/installations/\d+/repositories")

#: What a stub lists when the test names no repositories: the two the prototype world's acme holds a diary of.
DEFAULT_REPOS = ("acme/web", "acme/api")


def with_repositories(request: Callable, repos: Sequence[str] = DEFAULT_REPOS, *, default_branch: str = "main",
                      only: Optional[Collection[int]] = None) -> Callable:
    """`request` that also answers the visible-repositories listing with `repos`, each with its `id`, `full_name`,
    `private` and `default_branch`. Ids are `proto_seed.repo_id`'s, so a stub and a seeded diary agree on a repository.

    `only` NARROWS WHICH INSTALLATIONS IT ANSWERS FOR: a stub that already answers the listing for the installations it
    knows (`proto_seed.github`) is wrapped for the ones it does not, and its own answer for the others is left alone."""
    items = [{"id": proto_seed.repo_id(name), "full_name": name, "private": False, "default_branch": default_branch}
             for name in repos]

    def wrapped(method, path, **kw):
        if method == "GET" and _LISTING.fullmatch(path.split("?")[0]) and (
                only is None or int(path.split("/")[3]) in only):
            query = dict(part.partition("=")[::2] for part in path.partition("?")[2].split("&") if part)
            per, number = int(query.get("per_page", "30")), int(query.get("page", "1"))
            return 200, {"total_count": len(items), "repositories": items[(number - 1) * per:number * per]}
        return request(method, path, **kw)

    return wrapped
