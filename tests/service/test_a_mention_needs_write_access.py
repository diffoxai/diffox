# tests/service/test_a_mention_needs_write_access.py
"""Only somebody inside the repository can spend its owner's budget.

⚠️ THE FILE NAME SAYS "write access" AND THE GATE HAS NEVER MEASURED THAT. Kept as it is
for now because renaming a test file is a different edit from correcting what it claims;
what the gate really reads is written out below and in `webhook._MAY_SPEND`.

🔴 THE ROUTE ASKED WHAT THE COMMENT SAID AND NEVER WHO SAID IT. `route_of` queued a
mention on `_mentions_us(payload, our_mention)` alone. On a customer's PUBLIC repository
that is every GitHub account on the internet: a drive-by comments `@diffox-ai` on fifty
pull requests, each one queues a paid review, each one SKIPS the per-pull-request
auto-pause because a mention is an explicit request, and the only ceiling is the daily
cap — one deployment-wide integer.

TWO COSTS, AND THE SECOND IS WORSE. Ours is `daily_review_cap` full reviews a day at the
measured price. Theirs is that once an outsider has spent it, the customer's OWN pushes
meet `runs_today >= cap` and get "the day's cap is spent" instead of a review. A stranger
can deny a paying tenant the product.

WHERE THE LINE IS, AND IT IS NOT PERMISSION. Everyone still gets automatic review: a pull
request opened by an outside contributor fires on the `pull_request` event and is reviewed
like any other. What has to be INSIDE the repository is asking for it AGAIN — the manual,
unpaused, repeatable path. `author_association` carries no permission to check: `MEMBER`
is org membership at whatever base permission the org set (`read` included) and
`COLLABORATOR` covers `read` and `triage` invitations. So the set below is the trust
boundary — owner, org member, invited collaborator — and admitting a read-only member is
an accepted decision with a cost, argued where the constant lives.

`OWNER`, `MEMBER`, `COLLABORATOR` and nothing else. `CONTRIBUTOR` is somebody whose pull
request was merged once and who was never invited; `NONE` and the FIRST_TIME values are
strangers. GitHub sends `author_association` on every issue comment, so the answer is
already in the payload and costs no round trip — and the endpoint that WOULD answer for
real permission needs an `Administration` scope this App does not request.
"""
from __future__ import annotations

from diffox.service.webhook import KIND_MENTION, route_of

_MENTION = "@diffox-ai"


def _comment(association, body=f"{_MENTION} review this"):
    return {"action": "created",
            "issue": {"number": 7, "pull_request": {"url": "https://x"}},
            "comment": {"body": body, "author_association": association}}


def _routed(association):
    return route_of(_comment(association), "issue_comment", our_mention=_MENTION)


def test_a_maintainer_can_ask_for_a_review():
    for association in ("OWNER", "MEMBER", "COLLABORATOR"):
        route = _routed(association)
        assert route.queue and route.kind == KIND_MENTION, (association, route)


def test_a_STRANGER_cannot_spend_the_repositorys_budget():
    """The abuse this closes. On a public repository these are everyone."""
    for association in ("NONE", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "MANNEQUIN"):
        route = _routed(association)
        assert not route.queue, f"{association} queued a paid review: {route}"


def test_a_PAST_CONTRIBUTOR_is_not_inside_the_repository():
    """`CONTRIBUTOR` means a pull request of theirs was merged once — nobody invited them
    and no org admitted them. It is not permission to spend today, and it is the
    association a drive-by earns by getting one typo fixed."""
    assert not _routed("CONTRIBUTOR").queue


def test_an_ABSENT_association_is_refused_and_not_assumed():
    """A payload without the field is one this service does not understand. Defaulting to
    "allowed" would make every future GitHub payload change an open door."""
    payload = _comment("OWNER")
    del payload["comment"]["author_association"]

    assert not route_of(payload, "issue_comment", our_mention=_MENTION).queue


def test_a_STRANGER_TYPING_THE_OLD_GRAMMAR_BUYS_NOTHING():
    """🔄 THIS PAIR USED TO ASSERT THAT A STRANGER'S VERDICT WAS KEPT, and the reversal is
    a decision rather than a regression.

    The argument was sound while the grammar shipped: a `/fp` costs no model call, it
    writes a row, and the outcome loop was the product's only per-finding human signal —
    so it was deliberately NOT gated on who said it, and `outcomes` stored
    `author_association` so a reader could weigh it later. The grammar left the product on
    2026-09-05, and with nothing reading the marker the two branches collapse into one:
    a comment carrying `/fp` is an ordinary comment, recorded and claimed by nobody.

    WHAT IS BEING PINNED IS THE SPEND, WHICH IS THE SUBJECT OF THIS FILE. Neither shape
    below may queue work for somebody outside the repository — and the second is the one
    that could go wrong quietly, because it still mentions us.
    """
    plain = route_of(_comment("NONE", body="/fp this is wrong"), "issue_comment",
                     our_mention=_MENTION)
    assert not plain.queue, f"a retired command queued work again: {plain}"

    mentioning = route_of(_comment("NONE", body=f"{_MENTION} /fp wrong"), "issue_comment",
                          our_mention=_MENTION)
    assert not mentioning.queue, (
        f"a stranger's mention bought a review because it carried the old grammar: {mentioning}")
