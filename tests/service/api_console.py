"""A console on the API, and a fake GitHub behind it: what the API's sign-in and account tests drive.

`conftest.py` refuses the network, so GitHub's calls are a fake with the real signatures
(`login.exchange`, `login.whoami`, `github.request`), and the clock is a value each test moves. Every request goes
through the application `api.mount_api` builds, as a console's would.
"""
from __future__ import annotations

import datetime as dt
import re
import secrets
from contextlib import contextmanager
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import api as api_mod
from diffox.service import github, login
from diffox.service.settings import Settings

NOW = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.timezone.utc)
CONSOLE = "https://diffox.ai"
REDIRECT = "https://diffox.ai/auth/back"
STATE = "the-console-s-own-state-0123"
#: The life GitHub gives the user token the fake hands out, in seconds: eight hours, as GitHub's own.
GRANTED_SECONDS = 28800


class Clock:
    def __init__(self) -> None:
        self.at = NOW

    def __call__(self) -> dt.datetime:
        return self.at

    def wait(self, **delta: float) -> None:
        self.at += dt.timedelta(**delta)


class FakeGitHub:
    """GitHub's calls, with `login`'s and `github.request`'s signatures. `trade_refusal` is raised by `exchange` and
    `refusal` by `whoami` while set; `meanwhile` runs once inside the next `whoami`, for what another request does
    while GitHub is being asked.

    THE ACCOUNTS ARE `installations` (GitHub's `GET /user/installations` items, made by `install`) and `memberships`
    (`{org: (state, role)}`, an org absent from it answering 404, GitHub's "not a member"). `listing_refusal` is
    raised by every `request` while set. `requested` is every path asked through `request`, in order.

    THE REPOSITORIES ARE `app_repositories` (what the App's installation token, `app-<id>`, lists of each installation)
    and `reachable` (what the person's token lists of it), made by `repository`; `repository_refusal` is raised by the
    person's list alone while set, and `app_refusal` by the App's. `app_asked_with` is every App token the App's list was
    asked with, in order; a token is `app-<id>`, and may carry a suffix after another `-`.

    `graphql` ANSWERS `POST /graphql` while set, handed the body: the titles and sentences a test reads
    (`proto_seed`'s readers). `graphql_tokens` is every token it was asked with, in order."""

    def __init__(self) -> None:
        self.exchanged: list[dict] = []
        self.asked: list[str] = []
        self.requested: list[str] = []
        self.trade_refusal: Optional[Exception] = None
        self.refusal: Optional[Exception] = None
        self.listing_refusal: Optional[Exception] = None
        self.meanwhile: Optional[Callable[[], None]] = None
        self.user = (7, "mert")
        self.installations: list[dict] = []
        self.memberships: dict[str, tuple[str, str]] = {}
        self.app_repositories: dict[int, list[dict]] = {}
        self.reachable: dict[int, list[dict]] = {}
        self.repository_refusal: Optional[Exception] = None
        self.app_refusal: Optional[Exception] = None
        self.app_asked_with: list[str] = []
        self.graphql: Optional[Callable[[Any], tuple[int, dict]]] = None
        self.graphql_tokens: list[Optional[str]] = []

    @property
    def granted(self) -> dict:
        """What `exchange` answers besides the token, as `login.session_hours` reads it."""
        return {"expires_in": GRANTED_SECONDS}

    def exchange(self, *, client_id: str, client_secret: str, code: str, code_verifier: str,
                 redirect_uri: str) -> dict:
        if self.trade_refusal is not None:
            raise self.trade_refusal
        self.exchanged.append(dict(client_id=client_id, code=code, code_verifier=code_verifier,
                                   redirect_uri=redirect_uri))
        return {"access_token": f"ghu_{code}", **self.granted}

    def whoami(self, token: str) -> tuple[int, str]:
        self.asked.append(token)
        if self.meanwhile is not None:
            meanwhile, self.meanwhile = self.meanwhile, None
            meanwhile()
        if self.refusal is not None:
            raise self.refusal
        return self.user

    def install(self, installation_id: int, login_: str, kind: str = "Organization", *,
                role: Optional[str] = None, state: str = "active") -> None:
        """An installation GitHub lists for the token, and for an organization the person's membership in it
        (`role` `None`: no membership, GitHub's 404)."""
        self.installations.append({"id": installation_id, "account": {"login": login_, "type": kind},
                                   "permissions": {"members": "read", "pull_requests": "write"}})
        if kind == "Organization" and role is not None:
            self.memberships[login_] = (state, role)

    def repository(self, installation_id: int, repository_id: int, full_name: str, *, person: bool = True,
                   default_branch: Optional[str] = "main") -> None:
        """A repository of `installation_id` the App reaches, and the person too unless `person` is false. GitHub states its
        default branch, unless `default_branch` is `None`."""
        entry = {"id": repository_id, "full_name": full_name, "private": True,
                 **({"default_branch": default_branch} if default_branch is not None else {})}
        self.app_repositories.setdefault(installation_id, []).append(entry)
        if person:
            self.reachable.setdefault(installation_id, []).append(entry)

    @staticmethod
    def _page(repositories: list[dict], per_page: str, page: str) -> tuple[int, dict]:
        size, number = int(per_page), int(page)
        return 200, {"total_count": len(repositories),
                     "repositories": repositories[(number - 1) * size:number * size]}

    def request(self, method: str, path: str, *, token: Optional[str] = None, **kw: Any) -> tuple[int, dict]:
        self.requested.append(path)
        if self.listing_refusal is not None:
            raise self.listing_refusal
        if (method, path) == ("POST", "/graphql") and self.graphql is not None:
            self.graphql_tokens.append(token)
            return self.graphql(kw["body"])
        app = re.fullmatch(r"/installation/repositories\?per_page=(\d+)&page=(\d+)", path)
        if method == "GET" and app:
            assert token is not None and token.startswith("app-"), "the App's list is asked with the App's token"
            self.app_asked_with.append(token)
            if self.app_refusal is not None:
                raise self.app_refusal
            return self._page(self.app_repositories.get(int(token.split("-")[1]), []), *app.groups())
        mine = re.fullmatch(r"/user/installations/(\d+)/repositories\?per_page=(\d+)&page=(\d+)", path)
        if method == "GET" and mine:
            assert token is not None and token.startswith("ghu_"), "the person's list is asked with their own token"
            if self.repository_refusal is not None:
                raise self.repository_refusal
            installation_id, per_page, page = mine.groups()
            return self._page(self.reachable.get(int(installation_id), []), per_page, page)
        if method == "GET" and path == "/user/installations?per_page=100":
            return 200, {"total_count": len(self.installations), "installations": list(self.installations)}
        prefix = "/user/memberships/orgs/"
        if method == "GET" and path.startswith(prefix):
            org = path[len(prefix):]
            if org not in self.memberships:
                raise github.GitHubError(f"GET {path} answered 404", status=404)
            state, role = self.memberships[org]
            return 200, {"state": state, "role": role, "organization": {"login": org}}
        raise AssertionError(f"the fake GitHub was asked {method} {path}")


def _no_anthropic(key: str) -> Any:
    """The Anthropic check of a test that hands none: no test reaches the network, and a key such a test sends is never
    stored (`key_writes.keep` reads this raise as `unreachable`)."""
    raise AssertionError("this test asked Anthropic about a key")


def settings_for(**over) -> Settings:
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1", github_client_id="Iv1.client",
                github_client_secret="cs", session_secret="s" * 32, operator_ids=(99,))
    base.update(over)
    return Settings(**base)


class Console:
    """The console: a browser on the API, and every answer it was ever given (`seen`), to search for the GitHub
    token in."""

    def __init__(self, db: Any, *, settings: Optional[Settings] = None,
                 installation_token: Optional[Callable[[int], str]] = None,
                 confirm_key: Optional[Callable[[str], Any]] = None) -> None:
        self.github, self.clock, self.db = FakeGitHub(), Clock(), db
        app = FastAPI()

        @contextmanager
        def _open():
            yield db

        api_mod.mount_api(app, settings or settings_for(), connect=_open, mention=lambda: "@diffox-ai",
                          exchange=self.github.exchange, whoami=self.github.whoami,
                          github_request=self.github.request, now=self.clock,
                          installation_token=installation_token or (lambda installation_id: f"app-{installation_id}"),
                          confirm_key=confirm_key or _no_anthropic)
        self.client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
        self.seen: list[Any] = []

    def _keep(self, response):
        self.seen.append(response)
        return response

    def get(self, path: str, **kw):
        return self._keep(self.client.get(path, follow_redirects=False, **kw))

    def post(self, path: str, **kw):
        return self._keep(self.client.post(path, **kw))

    def patch(self, path: str, **kw):
        return self._keep(self.client.patch(path, **kw))

    def put(self, path: str, **kw):
        return self._keep(self.client.put(path, **kw))

    def delete(self, path: str, **kw):
        return self._keep(self.client.delete(path, **kw))

    def authorize(self, *, redirect: str = REDIRECT, state: str = STATE, challenge: Optional[str] = None):
        verifier = secrets.token_urlsafe(48)
        response = self.get("/api/v1/auth/authorize", params={
            "redirect_uri": redirect, "state": state, "code_challenge_method": "S256",
            "code_challenge": challenge if challenge is not None else login.pkce_challenge(verifier)})
        return response, verifier

    def sign_in(self, *, gh_code: str = "gh-code") -> tuple[str, str]:
        """Steps 1 and 2: the one-time code the console is sent back with, and its verifier."""
        went, verifier = self.authorize()
        assert went.status_code == 302, went.text
        theirs = parse_qs(urlsplit(went.headers["location"]).query)["state"][0]
        back = self.get("/api/v1/auth/callback", params={"code": gh_code, "state": theirs})
        assert back.status_code == 302, back.text
        returned = urlsplit(back.headers["location"])
        assert f"{returned.scheme}://{returned.netloc}{returned.path}" == REDIRECT
        query = parse_qs(returned.query)
        assert query["state"] == [STATE], query
        return query["code"][0], verifier

    def trade(self, code: str, verifier: str, *, redirect: str = REDIRECT):
        return self.post("/api/v1/auth/token", json={"grant_type": "authorization_code", "code": code,
                                                     "code_verifier": verifier, "redirect_uri": redirect})

    def tokens(self) -> dict:
        code, verifier = self.sign_in()
        response = self.trade(code, verifier)
        assert response.status_code == 200, response.text
        return response.json()

    def refresh(self, refresh_token: str):
        return self.post("/api/v1/auth/token", json={"grant_type": "refresh_token", "refresh_token": refresh_token})

    def me(self, access_token: str):
        return self.get("/api/v1/me", headers={"Authorization": f"Bearer {access_token}"})

    def revoke(self, access_token: str, **body):
        return self.post("/api/v1/auth/revoke", headers={"Authorization": f"Bearer {access_token}"},
                         json=body or None)

    def accounts(self, access_token: str):
        return self.get("/api/v1/installations", headers={"Authorization": f"Bearer {access_token}"})

    def account(self, access_token: str, installation_id: Any):
        return self.get(f"/api/v1/installations/{installation_id}",
                        headers={"Authorization": f"Bearer {access_token}"})

    @staticmethod
    def _as(access_token: str, if_match: Optional[str] = None) -> dict:
        return {"Authorization": f"Bearer {access_token}", **({"If-Match": if_match} if if_match is not None else {})}

    def repositories(self, access_token: str, installation_id: int):
        return self.get(f"/api/v1/installations/{installation_id}/repositories", headers=self._as(access_token))

    def save_repository(self, access_token: str, installation_id: int, repository_id: Any, body: Any, *,
                        if_match: Optional[str] = None):
        return self.patch(f"/api/v1/installations/{installation_id}/repositories/{repository_id}/settings",
                          headers=self._as(access_token, if_match), json=body)

    def save_by_name(self, access_token: str, installation_id: int, body: Any, *, if_match: Optional[str] = None):
        return self.post(f"/api/v1/installations/{installation_id}/repositories",
                         headers=self._as(access_token, if_match), json=body)

    def settings(self, access_token: str, installation_id: int):
        return self.get(f"/api/v1/installations/{installation_id}/settings", headers=self._as(access_token))

    def change(self, access_token: str, installation_id: int, body: Any, *, if_match: Optional[str] = None):
        return self.patch(f"/api/v1/installations/{installation_id}/settings", headers=self._as(access_token, if_match),
                          json=body)

    def key(self, access_token: str, installation_id: int):
        return self.get(f"/api/v1/installations/{installation_id}/key", headers=self._as(access_token))

    def keep_key(self, access_token: str, installation_id: int, body: Any, *, if_match: Optional[str] = None):
        return self.put(f"/api/v1/installations/{installation_id}/key", headers=self._as(access_token, if_match),
                        json=body)

    def remove_key(self, access_token: str, installation_id: int, *, if_match: Optional[str] = None):
        return self.delete(f"/api/v1/installations/{installation_id}/key", headers=self._as(access_token, if_match))

    def events(self) -> list[str]:
        return [row[0] for row in self.db.execute("SELECT event FROM auth_events ORDER BY seq")]

    def family(self) -> tuple:
        """The one family a test made: its reason, and whether it still holds GitHub's token."""
        rows = self.db.execute("SELECT revoked_reason, token IS NOT NULL FROM api_sessions").fetchall()
        assert len(rows) == 1, rows
        return rows[0]


def refused(response, status: int, code: str) -> None:
    assert response.status_code == status, (response.status_code, response.text)
    assert response.headers["content-type"] == api_mod.PROBLEM
    assert response.json()["code"] == code, response.json()
