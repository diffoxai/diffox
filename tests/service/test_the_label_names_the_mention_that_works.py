# tests/service/test_the_label_names_the_mention_that_works.py
"""The handle the paused label tells a reader to type is the handle the matcher accepts.

🔴 SHIPPED WRONG AND SPOTTED BY EYE, NOT BY A TEST. The auto-pause label read
`paused after 5 commits · say @vipuna to review` — a hard-coded string in the i18n table —
while `webhook._mentions_us` matches on `our_mention`, DERIVED from `GET /app`. The App
was renamed to `diffox.ai` on 2026-08-30, so the derived handle became `@diffox-ai` and
the label went on telling readers to type a mention the matcher now rejects. The only way
out of an auto-paused pull request was an instruction that did not work.

THE FIX IS NOT A NEW LITERAL. Replacing `@vipuna` with `@diffox-ai` would be the same
defect waiting for the next rename — two spellings of one fact with nothing comparing
them. `CLAUDE.md`: a gate and the value it selects must search the same set. So the label
is given the SAME derived handle the matcher uses, and this file asserts the relationship
rather than either string.

WHEN IT CANNOT BE DERIVED the label must not print a broken instruction: there is a second
phrasing that names no handle at all, because a wrong handle is worse than none.
"""
from __future__ import annotations

from diffox.comment.i18n import TABLES, t
from diffox.service.identity import ReviewTarget
from diffox.service.webhook import _mentions_us
from diffox.comment import i18n

_TARGET = ReviewTarget(installation_id=1, repo="acme/api", pr=7, head_sha="abc")

_LANGS = tuple(i18n.TABLES)


def _payload(text: str) -> dict:
    return {"comment": {"body": text}, "issue": {"pull_request": {}}}


def test_the_label_and_the_matcher_agree_on_ONE_derived_handle():
    """The property, asserted end to end: whatever handle the label prints, the matcher
    accepts. Run over a handle that is NOT either historical spelling, so the test cannot
    pass by coincidence of today's name."""
    handle = "@some-other-app"

    for lang in _LANGS:
        label = t("d.paused", lang, n=5, mention=handle)
        assert handle in label, f"[{lang}] the label does not name the handle: {label}"

    typed = f"{handle} review this"
    assert _mentions_us(_payload(typed), handle), (
        "the matcher rejects the very handle the label told the reader to type")


def test_NO_language_hard_codes_a_handle():
    """The defect was one literal in one table. A second table would reintroduce it in a
    language nobody reads while reviewing."""
    for lang, table in TABLES.items():
        for key in ("d.paused", "d.paused_anon"):
            assert "@vipuna" not in table.get(key, ""), (lang, key, table.get(key))
            assert "@diffox" not in table.get(key, ""), (
                f"[{lang}] {key} spells a handle instead of taking one: {table[key]}")


def test_the_LABEL_ITSELF_prints_no_handle_when_there_is_none(monkeypatch):
    """🔴 THROUGH `_label_paused`, BECAUSE THE TABLE IS NOT WHERE THE CHOICE IS MADE.
    The first version of this file asserted only that `d.paused_anon` exists and names no
    handle — true, and worthless: deleting the branch that SELECTS it left every test
    green while the label rendered `say None to review` at a customer.
    """
    from diffox.service import handler

    said = []
    handler._label_paused(_TARGET, token="t", reviewed=5, lang="en", mention=None,
                          status=lambda *a, **k: said.append(k["description"]))

    assert said and "None" not in said[0], said
    assert "@" not in said[0], said[0]
    assert "5" in said[0]

    said.clear()
    handler._label_paused(_TARGET, token="t", reviewed=5, lang="en",
                          mention="@some-other-app",
                          status=lambda *a, **k: said.append(k["description"]))
    assert "@some-other-app" in said[0], said


def test_a_handle_that_could_not_be_derived_prints_NO_handle_at_all():
    """🔴 A WRONG HANDLE IS WORSE THAN NONE. `derived_identity` answers `None` when the
    App cannot be read, and rendering that would put `say None to review` in front of a
    customer. The second phrasing names the app without naming a string to type."""
    for lang in _LANGS:
        anon = t("d.paused_anon", lang, n=5)
        assert "@" not in anon, f"[{lang}] the anonymous phrasing still names a handle: {anon}"
        assert "5" in anon, f"[{lang}] it lost the count: {anon}"
        assert "None" not in anon


def test_the_commit_status_context_is_the_products_name():
    """The check row a reader sees beside the merge box is named by the `context` we
    send, not by the App. It said `vipuna` for a day after the rename.

    🔴 READS THE CONSTANT, NOT A RESTATED LITERAL. `post_status` used to write
    `"context": "diffox"` inline; a SECOND hand-written `"diffox"` here would be the
    exact shape that let this module and `review-pr.yml`'s hand-run path disagree for a
    week — two spellings of one fact with nothing comparing them. `comment.STATUS_CONTEXT`
    is the one spelling now.

    ASKED OF WHAT IS SENT, since 2026-10-05, and of the source only for a second spelling. This read
    `'"context": STATUS_CONTEXT' in source` — a search of a function's text standing in for a claim about a
    request — and the function takes the context now (the second review of a commit writes a row of its own,
    `comment.status_context`), so that line is no longer in it while the constant is still what a review
    that names no row sends.
    """
    import inspect

    from diffox.service import comment

    assert comment.STATUS_CONTEXT == "diffox"
    sent = []
    comment.post_status(ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc1234"),
                        token="t", description="reviewing…", state="pending",
                        request=lambda method, path, *, token, body=None: sent.append(body) or (201, {}))
    assert [body["context"] for body in sent] == [comment.STATUS_CONTEXT]
    source = inspect.getsource(comment.post_status)
    assert '"context": "' not in source and '"vipuna"' not in source, \
        "a second hand-written spelling of the name beside the constant"


def test_the_WORKER_actually_resolves_a_handle(monkeypatch):
    """🔴 THE HALF A GREEN SUITE WOULD NOT NOTICE. Parameterising the label and never
    wiring the resolver leaves production on the anonymous phrasing forever — safe, and
    silently worse than what it replaced. `review_delivery` is the real entry point
    (`diffox-worker --handler diffox.service.handler:review_delivery`), so it is what
    must hand a handle down.

    RESOLVED ONCE PER PROCESS. `GET /app` answers to an App JWT and needs no installation,
    unlike `_bot_id` — so unlike that one it could be resolved at startup; it is cached
    here instead so a worker with nothing to do makes no call at all.
    """
    from diffox.service import handler

    calls = []

    def _identity(settings, **_):
        calls.append(settings)
        return ("@derived-handle", 99)

    monkeypatch.setattr(handler, "derived_identity", _identity)
    handler._MENTION.clear()

    assert handler._our_mention({"settings": object()}) == "@derived-handle"
    assert handler._our_mention({"settings": object()}) == "@derived-handle"
    assert len(calls) == 1, "the handle was resolved more than once per process"


def test_a_handle_that_CANNOT_be_resolved_does_not_cost_the_review(monkeypatch):
    """It is a label, not the review. `derived_identity` reaching GitHub can fail, and an
    exception here would land in front of `post` — where a delivery returns to `pending`
    and the whole review is paid for a second time."""
    from diffox.service import handler

    def _boom(settings, **_):
        raise RuntimeError("GitHub said no")

    monkeypatch.setattr(handler, "derived_identity", _boom)
    handler._MENTION.clear()

    assert handler._our_mention({"settings": object()}) is None


def test_REVIEW_DELIVERY_hands_the_resolver_down(monkeypatch):
    """🔴 THE WIRING, AND MUTATION PROVED THE PARTS WERE NOT ENOUGH. Deleting
    `mention_for=` from `review_delivery` left every test green: `_our_mention` still
    resolved correctly in isolation and the label still rendered correctly when GIVEN a
    handle — production just silently fell back to naming none, forever.

    So this asserts what the real entry point PASSES, the way
    `test_the_publisher_accepts_what_the_handler_sends` asserts a call rather than a
    behaviour."""
    from diffox.service import handler

    seen = {}
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": object(), "key": "k",
                                                   "tokens": None})
    monkeypatch.setattr(handler, "derived_identity", lambda s, **_: ("@derived", 9))
    monkeypatch.setattr(handler, "review", lambda *a, **kw: seen.update(kw) or 1)
    handler._MENTION.clear()

    class _D:
        kind = "review"
        event = "pull_request"
        body = None
        delivery_id = "d-1"

    handler.review_delivery(object(), _D())

    assert "mention_for" in seen, "review_delivery passes no handle resolver at all"
    assert seen["mention_for"]() == "@derived"
