"""Who may manage an account: GitHub's answer, read once — the account's own user, or an organization's admin; a member
reads. Ayarlar's writes and the key card ask it (`console.can_manage`, over what `console.readable` resolved).

These lived beside the top-up, which asked it first, until cleanup 8c of the own-key program took the checkout away.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import console as console_mod  # noqa: E402 - after the importorskip, on purpose


def test_can_manage_answers_a_USER_account_for_its_OWNER_only():
    """THE BRANCH NO ROUTE CAN REACH. `console.readable` drops somebody else's personal
    account before any route asks `can_manage`, which is why such a refusal is a 404 — and
    it leaves this branch's `False` untested through HTTP. It is still the rule that decides
    who may change a personal account's settings and key, so it is asked directly."""
    from types import SimpleNamespace  # noqa: PLC0415

    you = SimpleNamespace(login="mert", token="ghu_tok")
    accessible = {42: {"login": "mert", "type": "User"},
                  43: {"login": "someone", "type": "User"}}

    assert console_mod.can_manage(you, 42, accessible) is True
    assert console_mod.can_manage(you, 43, accessible) is False


def test_can_manage_reads_the_role_readable_resolved_and_asks_GitHub_nothing(monkeypatch):
    """ONE QUESTION, TWO HALVES. `readable` asks an organization's membership once and
    carries the role; `can_manage` reads that role and has no way to ask again. An
    organization that has not accepted "Members" is excluded when GitHub refuses the
    question. A member may read but cannot manage the account; the admin is the control.

    EACH HALF IS WATCHED: `readable`'s questions are counted, the roles it carried are
    read back, and every GitHub call `can_manage`
    could reach — the module's own `github.request` included — fails the test."""
    from types import SimpleNamespace  # noqa: PLC0415

    you = SimpleNamespace(login="mert", token="ghu_tok")
    roles = {"acme": "admin", "beta": "member"}
    asked: list = []

    def _roles(method, path, *, token, **_k):
        asked.append(path.rsplit("/", 1)[1])
        if asked[-1] == "gamma":
            raise console_mod.github.GitHubError("Members permission required", status=403)
        return 200, {"role": roles[asked[-1]], "state": "active"}

    mine = console_mod.readable(you, {
        42: {"login": "acme", "type": "Organization", "members": "read"},
        43: {"login": "beta", "type": "Organization", "members": "read"},
        44: {"login": "gamma", "type": "Organization", "members": ""},
    }, _roles)

    assert sorted(asked) == ["acme", "beta", "gamma"]
    assert set(mine) == {42, 43}
    assert mine[42]["role"] == "admin" and mine[43]["role"] == "member"

    def _no_call(*_a, **_k):
        raise AssertionError("can_manage asked GitHub")

    monkeypatch.setattr(console_mod.github, "request", _no_call)
    assert console_mod.can_manage(you, 42, mine) is True
    assert console_mod.can_manage(you, 43, mine) is False, "a member was offered the account's settings"
    assert console_mod.can_manage(you, 44, mine) is False


@pytest.mark.parametrize("kind", ["Enterprise", ""])
def test_can_manage_refuses_a_kind_readable_does_not_read_without_asking_GitHub(kind):
    """THE TWO HALVES DECIDE THE KIND ONCE. `readable` reads a person's account by that
    person and an organization's by its members, and nothing else; `can_manage` took every
    other kind down the organization path, so an enterprise installation was refused to the
    reader and — had it reached here — offered to its manager. Routes cannot hand it one
    today, because `readable` filters the set first; this pins BOTH halves to one answer so
    that stays true when a route is added.

    WITHOUT ASKING GITHUB IS ASSERTED, NOT HOPED: the refused kind meets a request that
    fails the test if it is called at all. The organization is the control, and `readable`
    is the half that asks."""
    from types import SimpleNamespace  # noqa: PLC0415

    you = SimpleNamespace(login="mert", token="ghu_tok")
    stranger = {44: {"login": "mystery", "type": kind, "members": "read", "role": "admin"}}

    def _no_call(*_a, **_k):
        raise AssertionError("a kind this console refuses was asked about on GitHub")

    def _admin_everywhere(*_a, **_k):
        return 200, {"role": "admin", "state": "active"}

    assert console_mod.readable(you, stranger, _no_call) == {}
    assert console_mod.can_manage(you, 44, stranger) is False
    # THE CONTROL: the same answer from GitHub still makes an organization's admin its manager.
    acme = {42: {"login": "acme", "type": "Organization", "members": "read"}}
    assert console_mod.can_manage(you, 42, console_mod.readable(you, acme, _admin_everywhere)) is True
