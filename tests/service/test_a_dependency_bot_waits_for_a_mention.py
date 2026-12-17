# tests/service/test_a_dependency_bot_waits_for_a_mention.py
"""A version bump a dependency bot opened is not reviewed on its own; a maintainer who
wants it read says so.

🔴 THE FRONT DOOR ASKED WHERE THE BRANCH LIVES AND NEVER WHO OPENED THE PULL REQUEST.
Dependabot and Renovate push their branches INTO the repository, so every one of their
pull requests passed the fork test, was reviewed, and was paid for like a person's — and
each rebase the bot does afterwards was another review, up to the per-pull-request
ceiling. Dependabot opens up to five at once by default. A new account starts with a
credit that covers a handful of reviews, so the first Monday's batch can spend it before
anybody on the team has opened a pull request of their own.

WHAT IS NOT THE RULE, AND IT IS THE HALF THAT MATTERS: `user.type == "Bot"`. That type is
also what GitHub gives a CODING AGENT — GitHub's own, Devin's — and a pull request an agent
wrote is the one a team most wants read. So the rule names the two accounts whose pull
requests are version bumps, by login, and every other author is reviewed as before.

🔴 THE AUTHORS BELOW ARE REAL ACCOUNTS, read from api.github.com on 2026-10-12 rather than
imagined: `login`, `id` and `type` exactly as GitHub returned them for a public pull request
each account opened. They are apps' accounts, not people's: Dependabot's (whose head lives in
the repository), Renovate's, GitHub's coding agent's and Devin's.

A login ending in `[bot]` cannot be a person's: GitHub refuses brackets in a username, so
the two names cannot be taken by somebody who wants to hide a pull request from review.
"""
from __future__ import annotations

import pytest

from diffox.service import webhook
from diffox.service.webhook import KIND_MENTION, KIND_REVIEW, STATE_NO_TRIGGER, route_of

_MENTION = "@diffox-ai"

DEPENDABOT = {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"}
RENOVATE = {"login": "renovate[bot]", "id": 29139614, "type": "Bot"}
COPILOT = {"login": "Copilot", "id": 198982749, "type": "Bot"}
DEVIN = {"login": "devin-ai-integration[bot]", "id": 158243242, "type": "Bot"}
A_PERSON = {"login": "a-human", "id": 4242, "type": "User"}


def _pr(author, *, action="opened"):
    """A `pull_request` payload whose branch lives in the repository itself, which is
    where both bots push theirs — so nothing here is decided by the fork test."""
    pull = {"number": 7, "draft": False,
            "head": {"sha": "0123456789abcdef", "repo": {"full_name": "acme/widgets"}}}
    if author is not None:
        pull["user"] = author
    return {"action": action, "installation": {"id": 11_001},
            "repository": {"full_name": "acme/widgets"}, "pull_request": pull}


def _routed(author, *, action="opened"):
    return route_of(_pr(author, action=action), "pull_request", our_mention=_MENTION)


@pytest.mark.parametrize("bot", [DEPENDABOT, RENOVATE], ids=lambda a: a["login"])
@pytest.mark.parametrize("action", webhook.TRIGGERING_PR_ACTIONS)
def test_a_dependency_bots_pull_request_is_not_reviewed_on_its_own(bot, action):
    """Every action that would start a review, so that the bot's own rebase
    (`synchronize`) is covered and not only the opening."""
    # POSITIVE CONTROL FIRST: the same payload from a person IS a review. Without it this
    # test passes on a payload `route_of` refuses for any other reason.
    control = _routed(A_PERSON, action=action)
    assert control.queue and control.kind == KIND_REVIEW, (action, control)

    route = _routed(bot, action=action)
    assert not route.queue, (bot["login"], action, route)
    assert route.state == STATE_NO_TRIGGER, route


@pytest.mark.parametrize("agent", [COPILOT, DEVIN], ids=lambda a: a["login"])
def test_a_coding_agent_is_a_bot_too_and_ITS_pull_request_is_reviewed(agent):
    """The half a `type == "Bot"` rule would have got wrong."""
    assert agent["type"] == "Bot"
    route = _routed(agent)
    assert route.queue and route.kind == KIND_REVIEW, (agent["login"], route)


def test_the_rule_reads_the_whole_login_and_nothing_else():
    """A name that merely looks like one of the two is a person, or somebody else's App."""
    for login in ("dependabot", "renovate", "renovate-bot", "my-dependabot[bot]",
                  "dependabot[bot]-fan", "DEPENDABOT[BOT]"):
        route = _routed({"login": login, "id": 1, "type": "User"})
        assert route.queue and route.kind == KIND_REVIEW, (login, route)


@pytest.mark.parametrize("author", [None, {}, {"login": None}, {"login": ["dependabot[bot]"]},
                                    {"login": {"dependabot[bot]": 1}}, "dependabot[bot]"])
def test_an_author_the_payload_does_not_name_is_reviewed(author):
    """An absent or malformed author is NOT a dependency bot: the direction that reviews
    a pull request by mistake rather than reviewing nothing, which is `draft`'s direction
    too. And a login that is not text must not raise — a list is unhashable, and the
    front door answering 500 would have GitHub redeliver the same body."""
    route = _routed(author)
    assert route.queue and route.kind == KIND_REVIEW, (author, route)


def test_a_maintainer_who_asks_gets_the_bots_pull_request_reviewed():
    """The way out, and it is the one the product already has: the mention path never
    reads who opened the pull request, only who is asking."""
    comment = {"action": "created",
               "installation": {"id": 11_001},
               "repository": {"full_name": "acme/widgets"},
               "issue": {"number": 7, "user": DEPENDABOT, "pull_request": {"url": "https://x"}},
               "comment": {"body": f"{_MENTION} review", "author_association": "MEMBER",
                           "user": A_PERSON}}
    route = route_of(comment, "issue_comment", our_mention=_MENTION)
    assert route.queue and route.kind == KIND_MENTION, route


@pytest.mark.parametrize("association", [["OWNER"], {"OWNER": 1}, 7, None])
def test_a_relationship_that_is_not_text_is_a_stranger_and_never_an_exception(association):
    """The fork test reads `author_association` against a frozenset, and a list in that
    field is unhashable: `route_of` raised `TypeError` where it meant "not one of us".
    It matters more than it did, because a PENDING installation's refused delivery is now
    routed too (the greeting asks the router) — a body that used to settle `not_allowed`
    untouched would have answered 500, and GitHub redelivers a 500."""
    fork = _pr(A_PERSON)
    fork["pull_request"]["head"]["repo"]["full_name"] = "a-stranger/widgets"
    fork["pull_request"]["author_association"] = "MEMBER"
    inside = route_of(fork, "pull_request", our_mention=_MENTION)
    assert inside.queue and inside.kind == KIND_REVIEW, "the positive control: a member's fork is reviewed"

    fork["pull_request"]["author_association"] = association
    route = route_of(fork, "pull_request", our_mention=_MENTION)
    assert not route.queue and route.state == webhook.STATE_OUTSIDER, (association, route)


@pytest.mark.parametrize("association", [["OWNER"], {"OWNER": 1}, 7, None])
def test_a_mention_from_a_relationship_that_is_not_text_asks_for_nothing(association):
    comment = {"action": "created", "installation": {"id": 11_001},
               "repository": {"full_name": "acme/widgets"},
               "issue": {"number": 7, "pull_request": {"url": "https://x"}},
               "comment": {"body": f"{_MENTION} review", "author_association": "OWNER", "user": A_PERSON}}
    asked = route_of(comment, "issue_comment", our_mention=_MENTION)
    assert asked.queue and asked.kind == KIND_MENTION, "the positive control"

    comment["comment"]["author_association"] = association
    route = route_of(comment, "issue_comment", our_mention=_MENTION)
    assert not route.queue, (association, route)
