"""`@diffox publish …` — RETIRED ON 2026-09-23, and still a door that must not cost a review.

The fold of unpublished findings left the pull request — findings that were not published
are not written in its comments — and with it the numbers this command named. In the
product's life the command was typed by no reader and the console's button pressed by
nobody (as read for the design that retired it). What stays
tested is what still runs: the grammar (a command must never fall through to a paid
mention), the records the operator reads, and the one-line answer the retired command gives.
"""
from __future__ import annotations

import datetime as dt
import json

import pytest

from diffox.comment import i18n
from diffox.service import publish as publish_mod
from diffox.service import records

_NOW = dt.datetime(2026, 9, 5, 12, 0, tzinfo=dt.timezone.utc)

pytestmark = pytest.mark.usefixtures("_database_gate")


# --------------------------------------------------------------------------- the grammar

@pytest.mark.parametrize("text, expected", [
    ("@diffox publish all", publish_mod.Command(everything=True)),
    ("@diffox /publish-all", publish_mod.Command(everything=True)),
    ("@diffox publish 2 5", publish_mod.Command(numbers=[2, 5])),
    ("@diffox publish 2, 5", publish_mod.Command(numbers=[2, 5])),
    ("@diffox publish #2 #5", publish_mod.Command(numbers=[2, 5])),
    ("@diffox yayınla hepsi", publish_mod.Command(everything=True)),
    ("@diffox pubblica tutti", publish_mod.Command(everything=True)),
    ("@diffox yayınla 3", publish_mod.Command(numbers=[3])),
    ("@diffox publish 5 2 5", publish_mod.Command(numbers=[5, 2])),
    ("@diffox publish", publish_mod.Command(numbers=[])),
    ("please @diffox publish all", publish_mod.Command(everything=True)),
])
def test_the_command_is_read_the_way_a_reader_writes_it(text, expected):
    """Every spelling the fold's own line taught while there was one, plus the Turkish one
    a Turkish reader would type. Each must still parse, so the retired door answers it and
    the mention rule does not; numbers keep the order typed and drop repeats, as they did
    when the reply named each one back."""
    assert publish_mod.parse_command(text, mention="@diffox") == expected


@pytest.mark.parametrize("text, expected", [
    # 🔴 THE WORD FOR "ALL" MUST FOLLOW THE VERB, and these two are why. It used to be
    # enough for one of them to appear ANYWHERE in the line, so a reader who named two
    # findings and then wrote an ordinary sentence published EVERY held one — more
    # comments than they asked for, on a pull request, where a comment cannot be taken
    # back. `todo` is the most common word in a code comment there is, and `tout` opens
    # half the French sentences a developer writes.
    ("@diffox publish 2 — tout de suite", publish_mod.Command(numbers=[2])),
    ("@diffox publish 1, 2  # todos below", publish_mod.Command(numbers=[1, 2])),
    ("@diffox publish all of them", publish_mod.Command(everything=True)),
    # 🔴 A SENTENCE ENDS IN A FULL STOP AND A ROW NUMBER IS NOT A SENTENCE. The word for
    # "all" had its punctuation stripped and a NUMBER did not, so `publish 2.` parsed as
    # no numbers at all and answered with the usage line, and `publish 2 5.` published #2
    # and dropped #5 in silence — a command that published everything it RECOGNISED says
    # nothing, so the reader was told nothing about the row that never went.
    ("@diffox publish 2.", publish_mod.Command(numbers=[2])),
    ("@diffox publish 2 5.", publish_mod.Command(numbers=[2, 5])),
    ("@diffox publish #2 #5!", publish_mod.Command(numbers=[2, 5])),
    ("@diffox publish (3)", publish_mod.Command(numbers=[3])),
    ("@diffox publish all.", publish_mod.Command(everything=True)),
])
def test_a_word_for_all_counts_only_where_the_command_puts_it(text, expected):
    assert publish_mod.parse_command(text, mention="@diffox") == expected


@pytest.mark.parametrize("text, expected", [
    # GitHub's textarea sends CRLF, and pressing Enter after the handle is how a reader
    # writes a command they had to think about.
    ("@diffox\r\npublish 2 5", publish_mod.Command(numbers=[2, 5])),
    ("@diffox\npublish 2", publish_mod.Command(numbers=[2])),
    ("@diffox **publish** 2", publish_mod.Command(numbers=[2])),
    # POSITIVE CONTROL, and the line the strip set may not swallow: prose around a
    # mention IS a review request (`@diffox review this before I publish it`), so this
    # one must stay `None` — a `publish` that answered it would post findings nobody
    # asked for.
    ("@diffox please publish 2", None),
])
def test_a_line_break_or_emphasis_between_the_handle_and_the_verb_is_not_prose(text, expected):
    """🔴 EACH OF THESE BOUGHT A PAID REVIEW. `parse_command` returned `None` for them
    while `_mentions_us` stayed true, so `route_of` fell through to `KIND_MENTION` and a
    comment that asked to publish something already paid for cloned the repository and
    ran the engine. `_publish` is deliberately still not a command: the `(?<![\\w/])`
    lookbehind refuses it, and an underscore is a word character."""
    assert publish_mod.parse_command(text, mention="@diffox") == expected


def test_the_punctuation_around_a_word_is_taken_off_ONCE_for_every_path():
    """The two paths read one normalisation, so a reader's full stop cannot mean one thing
    to the word for "all" and another to a number. Asserted over the function itself, not
    only through the parser, because the defect WAS the two spellings."""
    assert publish_mod._typed("2.") == publish_mod._typed("`2`") == "2"
    assert publish_mod._typed("all.") == publish_mod._typed("(all)") == "all"


def test_the_other_spellings_still_parse_so_none_of_them_is_a_mention():
    """The command is retired (2026-09-23) and still RECOGNISED, which is not a leftover:
    a spelling the parser dropped would not become an error, it would become a MENTION —
    a paid review for a comment that asked to publish. Advertised nowhere now."""
    for spelling in ("yayınla", "veröffentlichen", "publier", "publicar", "pubblica"):
        assert publish_mod.parse_command(f"@diffox {spelling} 3", mention="@diffox") \
            == publish_mod.Command(numbers=[3]), spelling


def test_a_superscript_digit_in_the_command_is_skipped_and_not_a_crash():
    """`"²".isdigit()` is True and `int("²")` raises, inside the webhook's route decision:
    a comment with that one character was a 500 GitHub redelivered."""
    from diffox.service.publish import parse_command

    cmd = parse_command("@diffox publish 2 ² 5", mention="@diffox")
    assert cmd is not None and cmd.numbers == [2, 5]


@pytest.mark.parametrize("text", [
    "@diffox review",
    "@diffox please publish this branch",          # prose between: a review request
    "publish all",                                  # no mention: not addressed to us
    "@diffoxbot publish all",                       # another handle entirely
    "we should publish all of these @diffox",       # the verb is before the mention
    "",
    None,
])
def test_what_is_not_a_publish_command(text):
    """A comment that is not this command must fall through to the paths that were there
    before it — a mention buys a review, and everything else is recorded and no more."""
    assert publish_mod.parse_command(text, mention="@diffox") is None


def test_with_no_handle_configured_nothing_is_a_command():
    """`webhook._mentions_us` fails closed for the same reason and the two must agree:
    with no handle there is no way to tell a command addressed to us from one addressed
    to another bot, and the direction that guesses is the one that writes to GitHub."""
    assert publish_mod.parse_command("@diffox publish all", mention=None) is None
    assert publish_mod.parse_command("@diffox publish all", mention="@") is None


# ------------------------------------------------------------------- the rows and the GitHub the tests below share

def _seed(db, *, review_id="r-p", published=False, claim="the claim", at=None):
    # ONE REVIEW PER HEAD SHA is a UNIQUE in the schema, so each seeded review gets its
    # own head — which is also true of production: a second review of one pull request
    # is a second push.
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (900, 'acme', 'allowed', 'en') ON CONFLICT (installation_id) DO NOTHING")
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
               "created_at, dollars, seconds, completed, comment_id) VALUES "
               "(%s, 900, 'acme/api', 7, %s, '{}'::jsonb, %s, 0.4, 30, true, 555)",
               (review_id, f"sha-{review_id}", at or _NOW))
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, severity, lens, "
               "published, claim, failure_scenario, fix, held_by) VALUES "
               "(%s, 'feedfacefeed', 'src/a.py', 7, 'ERROR', 'prose vs code', %s, %s, 'how', 'fix', 'budget')",
               (review_id, published, claim))
    return db.execute("SELECT max(seq) FROM findings WHERE review_id = %s",
                      (review_id,)).fetchone()[0]


class _GitHub:
    def __init__(self, *, refuse_inline=False, raise_on_post=None):
        self.refuse_inline, self.raise_on_post, self.posts = refuse_inline, raise_on_post, []

    def __call__(self, method, path, *, token, body=None, accept=None):
        if method == "POST":
            self.posts.append((path, body))
            if self.raise_on_post is not None:
                raise self.raise_on_post
            if path.endswith("/reviews") and self.refuse_inline:
                from diffox.service.github import GitHubError  # noqa: PLC0415
                raise GitHubError("line not in diff", status=422)
            return 201, {"id": 4242}
        return 200, {}


def test_a_row_the_floor_held_reads_floor_and_nothing_else_does():
    """`calibrate/publish_floor.py` stamps a failed `PUBLISH_FLOOR` step on what it held, and
    that step is the whole of the evidence: severity is not read here. A passed step of the
    name is not a hold, and the refutation and the duplicate keep their own reasons."""
    floor_step = {"stage": "PUBLISH_FLOOR", "passed": False, "reason": "", "evidence": []}
    assert records.held_reason({"published": False, "finding_id": "abc",
                                "trace": [{"stage": "K1", "passed": True}, floor_step]}) == "floor"
    assert records.held_reason({"published": False, "finding_id": "abc",
                                "trace": [dict(floor_step, passed=True)]}) == "budget"
    assert records.held_reason({"published": False, "finding": {"verdict": "refuted"},
                                "trace": [floor_step]}) == "refuted"
    assert records.held_reason({"published": False, "finding_id": "abc-dedup2",
                                "trace": [floor_step]}) == "duplicate"
    assert records.held_reason({"published": True, "trace": [floor_step]}) is None
    assert "floor" in records.HELD_REASONS
    # SEVERITY IS NOT READ: every severity is tried with and without the step, and only the step
    # decides. A rule reading severity alone gives one answer for both rows of a severity, so it
    # fails here whichever way round it reads — `minor → floor` and `blocking → floor` alike.
    for severity in ("high", "low"):
        assert records.held_reason({"published": False, "finding_id": "abc",
                                    "finding": {"severity": severity}, "trace": []}) == "budget", severity
        assert records.held_reason({"published": False, "finding_id": "abc",
                                    "finding": {"severity": severity}, "trace": [floor_step]}) == "floor", severity


def test_the_reason_a_finding_was_held_is_written_when_the_finding_is(db):
    """`records.held_reason` derives the reason (`records.HELD_REASONS`) from the capture, and
    the column carries the same answer, so the console says why a finding was held
    without re-reading a capture file the worker no longer has."""
    assert records.held_reason({"published": True}) is None
    assert records.held_reason({"published": False, "finding": {"verdict": "refuted"}}) == "refuted"
    assert records.held_reason({"published": False, "finding_id": "abc-dedup2"}) == "duplicate"
    assert records.held_reason({"published": False, "finding_id": "abc"}) == "budget"

    _seed(db, review_id="r-cols")
    records.record_findings(db, "r-cols", [
        {"fingerprint": "aaaaaaaaaaaa", "published": False, "finding_id": "x-dedup1",
         "finding": {"file": "b.py", "line": 2, "claim": "twin"}},
        {"fingerprint": "bbbbbbbbbbbb", "published": True,
         "finding": {"file": "c.py", "line": 3, "claim": "said"}},
    ])
    written = dict(db.execute(
        "SELECT fingerprint, held_by FROM findings WHERE review_id = 'r-cols' "
        "AND fingerprint IN ('aaaaaaaaaaaa', 'bbbbbbbbbbbb')").fetchall())
    assert written == {"aaaaaaaaaaaa": "duplicate", "bbbbbbbbbbbb": None}


# ------------------------------------------------------------------------------ the route

def test_a_publish_command_is_routed_as_its_own_kind_and_never_as_a_review():
    """THE ORDER IS THE POINT: `@diffox publish all` mentions us, so a mention test that
    ran first would buy a paid review for a comment that asks for no model at all."""
    from diffox.service import webhook  # noqa: PLC0415

    def payload(body_text, *, association="OWNER"):
        return {"action": "created", "installation": {"id": 900},
                "repository": {"full_name": "acme/api"},
                "issue": {"number": 7, "pull_request": {}},
                "comment": {"body": body_text, "author_association": association}}

    route = webhook.route_of(payload("@diffox publish all"), "issue_comment",
                             our_mention="@diffox")
    assert route.queue and route.kind == webhook.KIND_PUBLISH
    review = webhook.route_of(payload("@diffox review please"), "issue_comment",
                              our_mention="@diffox")
    assert review.kind == webhook.KIND_MENTION, "an ordinary mention still buys a review"
    # WRITE ACCESS IS THE SAME GATE A MENTION HAS: the answer is a comment written under
    # our App, and a reader who may not spend may not make us write either.
    reader = webhook.route_of(payload("@diffox publish all", association="NONE"),
                              "issue_comment", our_mention="@diffox")
    assert reader.kind != webhook.KIND_PUBLISH


def test_the_worker_refuses_to_review_a_publish_delivery():
    """`review` reviews; `review_delivery` routes. A publish delivery that reached the
    review path would clone a repository and pay a model for a comment that asks for
    neither — the loud floor the other three kinds already stand on."""
    from diffox.service.handler import review  # noqa: PLC0415
    from diffox.service.states import KIND_PUBLISH  # noqa: PLC0415
    from diffox.service.worker import WorkerError  # noqa: PLC0415

    class _D:
        kind = KIND_PUBLISH
        delivery_id = "d-pub"
        event = "issue_comment"
        body = json.dumps({"installation": {"id": 900},
                           "repository": {"full_name": "acme/api"},
                           "issue": {"number": 7, "pull_request": {}}}).encode()

    with pytest.raises(WorkerError, match="is a publish and `review` reviews"):
        review(None, _D(), settings=object(), google_api_key="k", token_for=lambda _i: "t")


# ------------------------------------------------------------------------- the worker, end to end


def _wire(monkeypatch, github):
    """The worker's dependencies, with GitHub replaced and no model reachable. The retired
    command needs a token and the console's address, and nothing else."""
    from diffox.service import handler  # noqa: PLC0415

    class _Tokens:
        def get(self, installation_id):
            return type("T", (), {"token": f"ghs_{installation_id}"})()

    class _Settings:
        public_url = "https://diffox.ai"

    monkeypatch.setattr(handler, "_deps", lambda: {"settings": _Settings(), "key": "k",
                                                   "tokens": _Tokens()})
    monkeypatch.setattr("diffox.service.github.request", github)
    reactions: list = []
    monkeypatch.setattr(handler, "post_comment_reaction",
                        lambda target, cid, content, *, review_comment, token:
                        reactions.append((cid, content, review_comment)))
    return reactions


def _delivery(body_text, *, delivery_id="d-pub"):
    from diffox.service.states import KIND_PUBLISH  # noqa: PLC0415

    return type("D", (), {
        "kind": KIND_PUBLISH, "delivery_id": delivery_id, "event": "issue_comment",
        "attempts": 1,
        "body": json.dumps({"installation": {"id": 900},
                            "repository": {"full_name": "acme/api"},
                            "issue": {"number": 7, "pull_request": {}},
                            "comment": {"id": 77, "body": body_text}}).encode()})()


#: What a reader might copy off a summary posted before the retirement — REVIEW FOCUS 1.
_OLD_COMMANDS = ["@diffox publish all", "@diffox publish 1 2", "@diffox yayınla hepsi",
                 "@diffox publish"]


@pytest.mark.parametrize("text", _OLD_COMMANDS)
def test_a_publish_command_is_answered_with_one_sentence_and_publishes_nothing(
        db, monkeypatch, text):
    """🔴 AN OLD SUMMARY STILL TEACHES IT. Every summary posted before 2026-09-23 prints
    `@diffoxai publish 1 2`; a reader who copies it gets one sentence on what diffox does
    (`x.pub_retired`) — no page, no URL, no word of findings it did not post — and the
    finding stays held, with its text."""
    from diffox.service import handler  # noqa: PLC0415

    seq = _seed(db, review_id="r-old")
    github = _GitHub()
    reactions = _wire(monkeypatch, github)

    assert handler.review_delivery(db, _delivery(text)) is None

    said = [body["body"] for path, body in github.posts if path.endswith("/issues/7/comments")]
    assert said == [i18n.t("x.pub_retired", "en")], said
    assert "http" not in said[0] and "/console" not in said[0], "the answer points at no page"
    assert not [p for p, _ in github.posts if p.endswith("/reviews")], "a finding was published"
    assert db.execute("SELECT published, claim FROM findings WHERE seq = %s",
                      (seq,)).fetchone() == (False, "the claim"), "the held row moved"
    assert reactions == [(77, "eyes", False)], reactions
    # AND THIS SPELLING IS ROUTED HERE, NOT TO THE MENTION RULE. The handler no longer reads
    # the body, so without this the four cases walk one path and "no paid review" rests on
    # the grammar tables alone.
    from diffox.service import webhook  # noqa: PLC0415

    route = webhook.route_of({"action": "created", "installation": {"id": 900},
                              "repository": {"full_name": "acme/api"},
                              "issue": {"number": 7, "pull_request": {}},
                              "comment": {"body": text, "author_association": "OWNER"}},
                             "issue_comment", our_mention="@diffox")
    assert route.queue and route.kind == webhook.KIND_PUBLISH, (text, route)


def test_a_pull_request_whose_only_review_never_finished_gets_the_same_sentence(
        db, monkeypatch):
    """REVIEW FOCUS 2: the reply no longer reads the pull request's reviews at all, so a
    `pending` row filed by the front door (no review a reader was shown) changes nothing.
    POSITIVE CONTROL: the sentence is posted, and it is the one a published review gets."""
    from diffox.service import handler  # noqa: PLC0415

    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (900, 'acme', 'allowed', 'en') ON CONFLICT (installation_id) DO NOTHING")
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
               "created_at, completed) VALUES ('r-pending', 900, 'acme/api', 7, 'p1', "
               "'{}'::jsonb, %s, false)", (_NOW,))
    github = _GitHub()
    _wire(monkeypatch, github)

    handler.review_delivery(db, _delivery("@diffox publish all"))

    said = [body["body"] for path, body in github.posts if path.endswith("/issues/7/comments")]
    assert said == [i18n.t("x.pub_retired", "en")], said


@pytest.mark.parametrize("seeded", [True, False])
def test_the_journal_names_the_answer_and_never_calls_a_refused_reply_answered(
        db, monkeypatch, capsys, seeded):
    """🔴 ONE LINE FOR TWO OUTCOMES, AND IT SAID "ANSWERED" AFTER GITHUB SAID NO.

    `_say` absorbs a refused reply into its own line — a retry that posted twice would be
    worse than one reply missing — and the handler then printed `publish command answered`
    beside it. The delivery settles `done` either way, so the journal is the one record the
    spec's after-release check (the command answers `x.pub_retired` and nothing else) can be
    read from: it has to name the answer, and say whether it landed. Found by the final
    review of the retirement. Run with and without a review: the answer is the same.
    """
    from diffox.service import handler  # noqa: PLC0415
    from diffox.service.github import GitHubError  # noqa: PLC0415

    answer = "x.pub_retired"
    if seeded:
        _seed(db, review_id="r-said")
    _wire(monkeypatch, _GitHub())
    handler.review_delivery(db, _delivery("@diffox publish all"))
    said = capsys.readouterr().err
    assert f"publish command answered with {answer} — " in said, said

    refused = _GitHub(raise_on_post=GitHubError("comments are locked", status=403))
    _wire(monkeypatch, refused)
    handler.review_delivery(db, _delivery("@diffox publish all", delivery_id="d-pub-2"))
    lost = capsys.readouterr().err
    assert refused.posts, "POSITIVE CONTROL: the reply was attempted and refused"
    assert "publish command answered" not in lost, lost
    assert f"publish command NOT answered ({answer}) — " in lost, lost


def test_the_retired_command_resolves_no_identity(db, monkeypatch):
    """It publishes nothing, so it records no comment id, so `_bot_id`'s two GitHub calls
    would protect nothing — and a failure in them would fail a delivery that only had to
    say one line."""
    from diffox.service import handler  # noqa: PLC0415

    _seed(db, review_id="r-id")
    github = _GitHub()
    _wire(monkeypatch, github)

    def _refuse(*_a, **_k):
        raise AssertionError("the retired command asked GitHub who we are")

    monkeypatch.setattr(handler, "_bot_id", _refuse)
    handler.review_delivery(db, _delivery("@diffox publish all"))
    assert [p for p, _ in github.posts if p.endswith("/issues/7/comments")]


def test_a_pull_request_with_no_review_gets_the_same_sentence(db, monkeypatch):
    from diffox.service import handler  # noqa: PLC0415

    github = _GitHub()
    _wire(monkeypatch, github)
    handler.review_delivery(db, _delivery("@diffox publish all"))
    said = [body["body"] for path, body in github.posts if path.endswith("/issues/7/comments")]
    assert said == [i18n.t("x.pub_retired", "en")]


def test_the_command_works_in_a_findings_thread_too_and_still_buys_no_review():
    """THE SECOND DOOR. `pull_request_review_comment` — a reply under a finding — became a
    review trigger an hour after this command shipped on `issue_comment`.
    A reader who is looking at a finding and types `@diffox publish 2` there must reach the
    command's door — retired since 2026-09-23, and still not a paid review; the rule that puts the command before the mention has to hold on
    BOTH doors, which is exactly the kind of thing two branches landing together miss."""
    from diffox.service import webhook  # noqa: PLC0415

    def payload(body_text, *, association="OWNER"):
        return {"action": "created", "installation": {"id": 900},
                "repository": {"full_name": "acme/api"},
                "pull_request": {"number": 7, "head": {"sha": "abc123"},
                                 "base": {"ref": "main"}},
                "comment": {"body": body_text, "author_association": association}}

    route = webhook.route_of(payload("@diffox publish 2"), "pull_request_review_comment",
                             our_mention="@diffox")
    assert route.queue and route.kind == webhook.KIND_PUBLISH
    # The thread's own reason for existing is untouched: a plain mention still asks for a
    # review, and a reader without write access still asks for nothing.
    assert webhook.route_of(payload("@diffox what about this?"), "pull_request_review_comment",
                            our_mention="@diffox").kind == webhook.KIND_MENTION
    assert webhook.route_of(payload("@diffox publish 2", association="NONE"),
                            "pull_request_review_comment",
                            our_mention="@diffox").kind != webhook.KIND_PUBLISH


def test_a_publish_command_in_a_thread_names_the_pull_request_it_was_typed_under():
    """A `pull_request_review_comment` payload carries the pull request WITH its head, so
    the worker resolves the same target from either door — the review it publishes from is
    found by (installation, repo, pr), and a body that named no pull request would fail the
    delivery instead."""
    from diffox.service.identity import target_from_body  # noqa: PLC0415

    body = json.dumps({"installation": {"id": 900},
                       "repository": {"full_name": "acme/api"},
                       "pull_request": {"number": 7, "head": {"sha": "abc123"},
                                        "base": {"ref": "main"}},
                       "comment": {"id": 77, "body": "@diffox publish all"}}).encode()
    target = target_from_body("pull_request_review_comment", body)
    assert target is not None and target.pr == 7 and target.repo == "acme/api"


def _thread_delivery(body_text, *, delivery_id="d-pub-thread", comment_id=501):
    """The same command, typed where the reader stands when they disagree with a finding:
    under it. GitHub delivers that as `pull_request_review_comment`, and the comment id
    belongs to the `/pulls/comments/` table."""
    from diffox.service.states import KIND_PUBLISH  # noqa: PLC0415

    return type("D", (), {
        "kind": KIND_PUBLISH, "delivery_id": delivery_id,
        "event": "pull_request_review_comment", "attempts": 1,
        "body": json.dumps({"installation": {"id": 900},
                            "repository": {"full_name": "acme/api"},
                            "pull_request": {"number": 7, "head": {"sha": "abc123"},
                                             "base": {"ref": "main"}},
                            "comment": {"id": comment_id, "body": body_text,
                                        "in_reply_to_id": 400}}).encode()})()


def test_neither_door_to_a_reaction_can_default_into_the_wrong_table():
    """`review_comment` HAS NO DEFAULT on `_say` OR on `react_to_comment`, and this asserts
    the guards rather than a call that happens to pass them.

    🔴 THE TEST BELOW CLAIMED THIS AND COULD NOT SEE IT. Every case it drives passes the
    flag explicitly, so re-adding `review_comment=False` to the signature leaves it green —
    the omission is the one shape it never builds. It is `CLAUDE.md`'s own rule: a test must
    assert the thing it names.

    BOTH FUNCTIONS, because the sentence above names both and a claim that checks one of
    them is the same defect one level down — `react_to_comment`'s own docstring has carried
    the contract since it was written ("every caller knows which event delivered the
    comment") with nothing pinning it. The wrong table answers 404 and that function
    absorbs it, so a defaulted guess goes missing instead of failing.
    """
    import inspect  # noqa: PLC0415

    from diffox.service import handler  # noqa: PLC0415
    from diffox.service.comment import react_to_comment  # noqa: PLC0415

    for door in (handler._say, react_to_comment):
        default = inspect.signature(door).parameters["review_comment"].default
        assert default is inspect.Parameter.empty, (
            f"{door.__name__}: a caller that omits it would react on the table the event "
            f"did not come from")


@pytest.mark.parametrize("case", ["no review", "a review"])
def test_every_answer_to_a_THREAD_command_marks_the_thread_comment_seen(db, monkeypatch, case):
    """The command typed under a finding: the 👀 goes to the `/pulls/comments/` table the
    comment id came from, and the one reply to the conversation — on both answers."""
    from diffox.service import handler  # noqa: PLC0415

    if case == "a review":
        _seed(db, review_id="r-thread")
    github = _GitHub()
    reactions = _wire(monkeypatch, github)

    handler.review_delivery(db, _thread_delivery("@diffox publish all"))

    said = [body["body"] for path, body in github.posts if path.endswith("/issues/7/comments")]
    assert len(said) == 1, said
    assert reactions == [(501, "eyes", True)], case


