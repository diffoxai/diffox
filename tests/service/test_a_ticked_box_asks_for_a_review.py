"""The redrawn comment's command boxes (spec 2026-11-02, R6): a person ticks one and GitHub sends the edit.

AN EDIT IS A TICK OR NOTHING. The tick is read off the edit itself: our summary comment, by our App's login, a box that
was empty in `changes.body.from` and is ticked in the new body. Every other edit of every comment asks for nothing —
the edited mention included, which was never a second ask.

THE GATE IS GITHUB'S: only a person who can edit somebody else's comment can tick a box in it, and that is a person
with write access. `author_association` in this payload is the App's own, so the mention's gate (`_may_spend`) is not
asked, and a test here says so by giving the comment the association a stranger's would have.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n, page
from diffox.comment import page as P
from tests.service.test_handler import seeded  # noqa: F401 - the fixture by name
from diffox.comment.summary import MARKER
from diffox.service import webhook

OUR_MENTION = "@testbot"


def _summary(review="[ ]", ultra="[ ]") -> str:
    return (f"{MARKER}<!-- diffox:sha={'a' * 40} -->\n### 2 açık bulgu\n\n---\n\n"
            f"- {review} Yeniden incele {page.COMMAND.format('review')}\n"
            f"- {ultra} diffox ultra ile daha derin incele {page.COMMAND.format('ultra')}")


def _edit(before: str, after: str, *, login="testbot[bot]", user_type="Bot", sender_type="User",
          pull_request=True, association="NONE") -> dict:
    issue = {"number": 7, **({"pull_request": {"url": "https://example.invalid"}} if pull_request else {})}
    return {"action": "edited", "installation": {"id": 1}, "repository": {"full_name": "acme/widgets"},
            "issue": issue, "changes": {"body": {"from": before}},
            "comment": {"id": 6579147721, "body": after, "user": {"type": user_type, "login": login},
                        "author_association": association},
            "sender": {"id": 4242, "login": "someone", "type": sender_type}}


def _route(payload):
    return webhook.route_of(payload, "issue_comment", our_mention=OUR_MENTION)


def test_ticking_review_asks_for_a_review_and_ticking_ultra_asks_for_ultra():
    assert _route(_edit(_summary(), _summary(review="[x]"))).kind == webhook.KIND_MENTION
    assert _route(_edit(_summary(), _summary(ultra="[x]"))).kind == webhook.KIND_MENTION_ULTRA
    assert _route(_edit(_summary(), _summary(review="[X]"))).queue is True


def test_two_ticks_in_one_save_are_ultra():
    assert _route(_edit(_summary(), _summary(review="[x]", ultra="[x]"))).kind == webhook.KIND_MENTION_ULTRA


@pytest.mark.parametrize("before, after", [
    (_summary(review="[x]"), _summary()),                    # unticking asks for nothing
    (_summary(review="[x]"), _summary(review="[x]")),        # a box already ticked is not ticked again
    (_summary(), _summary()),                                # an edit that ticks nothing
])
def test_only_a_box_going_from_empty_to_ticked_asks(before, after):
    assert _route(_edit(before, after)) == webhook._NO_TRIGGER


@pytest.mark.parametrize("change", [
    dict(login="someone-else[bot]"),                         # another App's comment
    dict(login="testbot", user_type="User"),                 # a person's comment that copies our boxes
    dict(sender_type="Bot"),                                 # a Bot's edit — ours redraws the boxes every round
    dict(pull_request=False),                                # an issue, not a pull request
])
def test_an_edit_that_is_not_a_person_ticking_our_summary_asks_for_nothing(change):
    assert _route(_edit(_summary(), _summary(review="[x]"), **change)) == webhook._NO_TRIGGER


def test_a_comment_without_the_summary_marker_or_without_its_old_body_asks_for_nothing():
    plain = _summary().replace(MARKER, "")
    assert _route(_edit(plain, plain.replace("- [ ] Yeniden", "- [x] Yeniden"))) == webhook._NO_TRIGGER
    no_from = _edit(_summary(), _summary(review="[x]"))
    no_from["changes"] = {}
    assert _route(no_from) == webhook._NO_TRIGGER


def test_without_our_own_name_no_box_is_read():
    payload = _edit(_summary(), _summary(review="[x]"))
    assert webhook.route_of(payload, "issue_comment", our_mention=None) == webhook._NO_TRIGGER


def test_the_mentions_gate_is_not_the_boxes_gate():
    """POSITIVE CONTROL for the docstring's claim: the association is a stranger's and the tick still asks — the
    association in this payload is the App's, about its own comment, and GitHub is what kept the stranger out."""
    assert _route(_edit(_summary(), _summary(review="[x]"), association="NONE")).queue is True


def test_an_edited_mention_is_still_no_second_ask():
    created = {"action": "edited", "installation": {"id": 1}, "repository": {"full_name": "acme/widgets"},
               "issue": {"number": 7, "pull_request": {"url": "u"}}, "changes": {"body": {"from": "hi"}},
               "comment": {"id": 1, "body": f"{OUR_MENTION} review", "user": {"type": "User", "login": "someone"},
                           "author_association": "OWNER"},
               "sender": {"id": 4242, "login": "someone", "type": "User"}}
    assert _route(created) == webhook._NO_TRIGGER


def test_the_next_searching_head_draws_the_boxes_empty_again():
    """A tick is an ask once: the round it started redraws its summary's boxes empty under its searching head."""
    found = page.render({"cost_usd": 0.3, "ultra_hint": True}, 0, root=None, lang="tr", repo="acme/widgets",
                        sha="a" * 40, pr=7, mention=OUR_MENTION)
    assert page.boxes(found) == {"review": False, "ultra": False}
    ticked = found.replace("- [ ] Yeniden", "- [x] Yeniden")
    searching = page.searching_over(ticked, old="a" * 40, lang="tr", root=None)
    assert page.boxes(ticked)["review"] is True and page.boxes(searching) == {"review": False, "ultra": False}


def test_the_ultra_box_is_drawn_only_where_ultra_can_be_asked_for_and_no_box_without_our_name():
    plain = page.render({"cost_usd": 0.3}, 0, root=None, lang="en", repo="acme/widgets", sha="a" * 40, pr=7,
                        mention=OUR_MENTION)
    assert page.boxes(plain) == {"review": False}
    nameless = page.render({"cost_usd": 0.3, "ultra_hint": True}, 0, root=None, lang="en", repo="acme/widgets",
                           sha="a" * 40, pr=7, mention=None)
    assert page.boxes(nameless) == {}


# --- the commands' heading and hint stand over the boxes, and the boxes still route -----------------------------------

def _tick(body: str, command: str) -> str:
    """`body` with the one box that carries `command` ticked, found by its hidden id — so neither the heading above the
    boxes nor their order is what picks it."""
    marker = page.COMMAND.format(command)
    lines = body.split("\n")
    (at,) = [i for i, line in enumerate(lines) if line.endswith(marker)]
    assert lines[at].startswith("- [ ] "), lines[at]
    lines[at] = "- [x] " + lines[at][len("- [ ] "):]
    return "\n".join(lines)


@pytest.mark.parametrize("code", sorted(i18n.TABLES))
def test_a_tick_on_the_page_as_it_is_drawn_asks_for_what_the_box_names_under_its_heading(code):
    """`_summary` above is built by hand: a rule, a blank line, the boxes. The page stands the commands' heading and its hint
    between the rule and the boxes, and `page._BOX` reads a box by its own line — so the route is asked of what
    `page.render` writes, in every language, and not of a layout the test imagined."""
    found = page.render({"cost_usd": 0.3, "ultra_hint": True}, 0, root=None, lang=code, repo="acme/widgets",
                        sha="a" * 40, pr=7, mention=OUR_MENTION)
    heading, hint = i18n.t("g.h_commands", code), i18n.t("g.commands_hint", code)

    assert f"\n---\n\n### {heading}\n<sub>{hint}</sub>\n\n- [ ] " in found, "positive control: heading and hint stand over the boxes"
    assert page.boxes(found) == {"review": False, "ultra": False}
    assert _route(_edit(found, _tick(found, "review"))).kind == webhook.KIND_MENTION
    assert _route(_edit(found, _tick(found, "ultra"))).kind == webhook.KIND_MENTION_ULTRA
    assert _route(_edit(found, found.replace(hint, hint + " (edited)"))) == webhook._NO_TRIGGER, (
        "the hint under the heading is no box: editing it asks for nothing")
    assert _route(_edit(found, found.replace(f"### {heading}", f"### {heading} (edited)"))) == webhook._NO_TRIGGER


# --- the round a tick starts draws the box empty first -------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_the_round_a_tick_starts_unticks_the_box_before_anything_else(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A round over the summary's own commit ends at the duplicate guard and writes nothing that would redraw the box, so
    the tick comes off as the round starts — whatever happens after."""
    import functools
    import json

    from diffox.service import comment as C
    from tests.service.test_handler import _Delivery, _Settings
    from tests.service.test_the_block_says_what_is_happening import SUMMARY_ID, _Page, _Round

    page = _Page()
    page.summary_comment(SUMMARY_ID, _summary(review="[x]"))
    monkeypatch.setattr("diffox.service.handler.rewrite_comment", functools.partial(C.rewrite_comment, request=page))
    payload = _edit(_summary(), _summary(review="[x]"))
    payload["comment"]["id"] = SUMMARY_ID
    payload["installation"] = {"id": 7}
    payload["issue"]["number"] = 12
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world(delivery=_Delivery(event="issue_comment", body=json.dumps(payload).encode(), kind=webhook.KIND_MENTION),
          settings=_Settings(comment_v2_repos=("acme/widgets",)), mention=OUR_MENTION)

    first = page.written_comment(SUMMARY_ID)[0]
    assert P.boxes(first) == {"review": False, "ultra": False}, "the tick came off first"
