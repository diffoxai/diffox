"""`@diffoxai ultra review`: a mention that names the product.

The ultra product line's design, §3: the first word after the
mention is `ultra`. Every trigger here is a PAID review and this one is the dearer of the two, so the rule is the
strict one and an ambiguous comment reads as the cheaper request.
"""
from __future__ import annotations

import pytest

from diffox.service import publish
from diffox.service.webhook import _mentions_us

MENTION = "@diffox-ai"


def _asks(text, mention=MENTION) -> bool:
    return publish.asks_for_ultra(text, mention=mention)


@pytest.mark.parametrize("text", [
    "@diffox-ai ultra review",
    "@diffox-ai ultra",                       # what follows the word is not read
    "@diffox-ai **ultra** review",            # Markdown emphasis is not prose
    "@diffox-ai\r\nultra review",             # GitHub's textarea sends \r\n
    "@diffox-ai: ultra review",
    "@diffox-ai /ultra review",               # a slash, as `/publish` taught
    "@DIFFOX-AI Ultra Review",
    "could you @diffox-ai ultra review",      # prose BEFORE the mention is not between the two
    "@diffox-ai ultra, please.",
])
def test_the_first_word_after_the_mention_is_ultra(text):
    assert _asks(text) is True


@pytest.mark.parametrize("text", [
    "@diffox-ai review this, not ultra-urgent",
    "@diffox-ai review ultra",                # the word must LEAD
    "@diffox-ai is ultra any good?",
    "@diffox-ai ultra-fast please",           # another word
    "@diffox-ai ultrasound",
    "@diffox-ai ultra_review",
    "@diffox-ai `ultra` review",              # a code span is prose here, as it is for `publish`
    "@diffox-ai _ultra_ review",
    "@diffox-ai ultra-review",                # one hyphenated word, and the cheaper reading of it
    "@diffox-ai thanks!\n@diffox-ai ultra review",                # the FIRST mention decides, as for `publish`
    "@diffox-ai review this\n\n> @diffox-ai ultra review",        # … and a quote below it decides nothing
    "@diffox-ai ultra?",                      # a question ABOUT the product is not a request for it
    "@diffox-ai ultra? what is that and what does it cost",
    "@diffox-ai ultra ?",                     # … with the space French puts before the mark
])
def test_ultra_anywhere_else_in_a_mention_is_a_plain_review_request(text):
    """Each of these IS a mention — the positive control — so it still asks for a review: the cheaper one."""
    assert _mentions_us({"comment": {"body": text}}, MENTION), "POSITIVE CONTROL: it is a mention"
    assert _asks(text) is False


@pytest.mark.parametrize("text", [
    "> @diffox-ai ultra review\n\nThanks, fixed in the last commit.",    # GitHub's "Quote reply"
    "> @diffox-ai ultra review\r\n\r\nThanks, fixed.",                   # … as its textarea sends it
    "   > @diffox-ai ultra review",                                      # a quote may be indented
    ">@diffox-ai ultra review",                                          # … and needs no space after the mark
    "The command is `@diffox-ai ultra review`, try it on the next PR",   # shown as code
    "``@diffox-ai ultra review``",                                       # a longer code span
    "``a ` in it, then @diffox-ai ultra review``",                       # … which may hold a shorter run
    "```\n@diffox-ai ultra review\n```",                                 # a fenced block
    "```text\n@diffox-ai ultra review\n```\nsee above",
    "~~~\n@diffox-ai ultra review\n~~~",
    "```\n@diffox-ai ultra review",                                      # an unclosed fence runs to the end
    "````\n```\n@diffox-ai ultra review\n````",                          # a shorter run does not close a fence
    "```\n~~~\n@diffox-ai ultra review\n```",                            # … and neither does the other mark
    "```\n```python\n@diffox-ai ultra review\n```",                      # … nor a run with words after it
    "  ```\n@diffox-ai ultra review\n  ```",                             # a fence may be indented, as a quote may
    "`@diffox-ai` ultra review",                                         # the HANDLE shown as code is not typed
    "An example:\n\n    @diffox-ai ultra review",                         # an indented code block
    "    @diffox-ai ultra review",                                       # … which may be the whole comment
    "\t@diffox-ai ultra review",                                         # … and may be indented by a tab
    "  \t@diffox-ai ultra review",                                       # … which reaches the fourth column
    "## Usage\n    @diffox-ai ultra review",                              # … after a heading, an indented line is code
    "1. a list\n\n        @diffox-ai ultra review",                       # … or sit deeper, under a list item
])
def test_a_command_that_is_quoted_or_shown_as_code_was_not_typed(text):
    """The dearer review is asked for in the commenter's OWN WORDS. A quote is somebody else's comment and a
    code span is a command being talked about, and each of these bought ultra before this test: the first is
    what GitHub's "Quote reply" writes above a "thanks". They stayed mentions, and bought a plain review, until
    a mention was read the same way (`tests/service/test_a_quoted_mention_asks_for_nothing.py`): now they ask
    for nothing at all."""
    assert MENTION in text.lower(), "POSITIVE CONTROL: the handle is in the comment"
    assert _asks(text) is False
    assert _mentions_us({"comment": {"body": text}}, MENTION) is False


def test_a_quoted_command_above_a_typed_plain_request_is_the_plain_request():
    """Quoting the dearer command and typing the cheaper one: the commenter's own words are the request."""
    text = "> @diffox-ai ultra review\n\n@diffox-ai review"
    assert _asks(text) is False, "the quoted command is not the commenter's"
    assert _mentions_us({"comment": {"body": text}}, MENTION) is True, "the typed request is"


@pytest.mark.parametrize("text", [
    "> @diffox-ai review\n\n@diffox-ai ultra review",                    # quotes a plain request, types the command
    "> an earlier comment\n@diffox-ai ultra review",                     # no blank line after the quote
    "`@diffox-ai review` did nothing, so: @diffox-ai ultra review",
    "```\na log line\n```\n@diffox-ai ultra review",                     # after a fence that closed
    "```\na log line\n```` \n@diffox-ai ultra review",                   # … closed by a LONGER run, spaces after it
    "@diffox-ai ultra review `please`",
    "@diffox-ai ultra review ` — one backtick closes nothing",
    "a ``` in a sentence opens nothing: @diffox-ai ultra review",
    "a `` and a ` are not a pair, so @diffox-ai ultra review",
    "``x`` at the start of a line is a span and no fence; @diffox-ai ultra review",
    "@diffox-ai ultra review?",                                          # the mark belongs to a later word
    "@diffox-ai, ultra review",                                          # a comma, a dash and a tab between the
    "@diffox-ai - ultra review",                                         #   handle and the word are not prose
    "@diffox-ai – ultra review",
    "@diffox-ai — ultra review",
    "@diffox-ai\tultra review",
    "   @diffox-ai ultra review",                                        # three spaces indent nothing
    "- @diffox-ai ultra review",                                         # a list item is somebody typing
    "    an indented example\n\n@diffox-ai ultra review",                 # after an indented block, not in it
    "- please\n    @diffox-ai ultra review",                              # right under text, an indented line
    "Thanks!\n    @diffox-ai ultra review",                               #   continues it: Markdown shows text
])
def test_what_the_commenter_typed_themselves_is_read_past_what_they_quoted(text):
    assert _asks(text) is True


@pytest.mark.parametrize("text", [
    "ultra review please",                    # no mention at all
    "@other-bot ultra review",                # somebody else's bot
    "@diffox-ai-staging ultra review",        # another handle that starts like ours
    "@diffox-ai- ultra review",               # … and the shortest of them: a hyphen CONTINUES a login, and it
                                              #   is also a separator the word may follow — so only the handle's
                                              #   own boundary keeps this from reading as the command
    "mail me at x@diffox-ai.test ultra",
    "mail x@diffox-ai ultra review",          # our handle as the tail of somebody's address
    "", None, 7,
])
def test_without_our_mention_nothing_asks(text):
    assert _asks(text) is False


def test_with_no_handle_configured_nothing_asks():
    """FAILS CLOSED, as `parse_command` and `_mentions_us` do: an unset handle that matched would turn every
    comment containing the word into the dearer review — and a comment that BEGINS with the word is the one
    that shows it, because with no mention to find, "what follows the mention" must not become the comment."""
    assert _asks("@diffox-ai ultra review") is True, "POSITIVE CONTROL: with the handle it asks"
    for handle in (None, "", "@"):
        assert _asks("@diffox-ai ultra review", mention=handle) is False
        assert _asks("ultra review", mention=handle) is False


def test_the_publish_command_still_reads_as_it_did():
    """The two share one normalisation (`_after_mention`, `_leading`), so the command that was there first is
    held here against the refactor that made room for the second."""
    assert publish.parse_command("@diffox-ai publish 2 5", mention=MENTION) == publish.Command(numbers=[2, 5])
    assert publish.parse_command("@diffox-ai **publish** 2", mention=MENTION) == publish.Command(numbers=[2])
    assert publish.parse_command("@diffox-ai\r\npublish all", mention=MENTION) == publish.Command(everything=True)
    assert publish.parse_command("@diffox-ai please publish 2", mention=MENTION) is None
    assert publish.parse_command("@diffox-ai ultra review", mention=MENTION) is None


# --- the route ----------------------------------------------------------------------------------

from diffox.service.states import KIND_MENTION, KIND_MENTION_ULTRA, KIND_PUBLISH  # noqa: E402
from diffox.service.webhook import route_of  # noqa: E402


def _comment(body, *, association="OWNER", action="created"):
    return {"action": action,
            "issue": {"number": 7, "pull_request": {"url": "https://x"}},
            "comment": {"body": body, "author_association": association}}


def _thread(body, *, association="OWNER", action="created"):
    """A reply under a finding: `pull_request_review_comment` carries the pull request, not an issue."""
    return {"action": action,
            "pull_request": {"number": 7, "head": {"sha": "0123456789abcdef"}, "base": {"ref": "main"}},
            "comment": {"body": body, "author_association": association}}


_DOORS = [("issue_comment", _comment), ("pull_request_review_comment", _thread)]


@pytest.mark.parametrize("event, make", _DOORS)
def test_the_command_is_its_own_kind_at_both_doors(event, make):
    route = route_of(make("@diffox-ai ultra review"), event, our_mention=MENTION)
    assert route.queue and route.kind == KIND_MENTION_ULTRA and route.review is None, route
    plain = route_of(make("@diffox-ai review"), event, our_mention=MENTION)
    assert plain.queue and plain.kind == KIND_MENTION, "POSITIVE CONTROL: a plain mention is still a mention"


@pytest.mark.parametrize("event, make", _DOORS)
def test_somebody_outside_the_repository_cannot_ask_for_the_dearer_review(event, make):
    for association in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", None):
        route = route_of(make("@diffox-ai ultra review", association=association), event, our_mention=MENTION)
        assert not route.queue, (association, route)
    assert route_of(make("@diffox-ai ultra review", association="MEMBER"), event,
                    our_mention=MENTION).kind == KIND_MENTION_ULTRA, "POSITIVE CONTROL: a member can"


@pytest.mark.parametrize("event, make", _DOORS)
def test_an_edited_comment_asks_for_nothing(event, make):
    assert not route_of(make("@diffox-ai ultra review", action="edited"), event, our_mention=MENTION).queue
    assert route_of(make("@diffox-ai ultra review"), event, our_mention=MENTION).queue, \
        "POSITIVE CONTROL: the same comment, when it is CREATED, asks"


@pytest.mark.parametrize("event, make", _DOORS)
def test_a_publish_command_that_also_says_ultra_is_still_the_publish_command(event, make):
    """`@diffox publish …` mentions us too, and read as anything else it buys a review — the dearer one, if
    the comment also says `ultra`.

    THE RETIRED DOOR IS ASKED FIRST, AND ONE COMMENT SHOWS IT: the publish parser reads the first mention of
    the whole comment, the product's reads the first one the commenter typed themselves, so a comment that
    QUOTES a publish command above its own `ultra review` satisfies both. It is answered as what it was before
    the product had a command — the free reply — and not as the dearer review."""
    route = route_of(make("@diffox-ai publish ultra"), event, our_mention=MENTION)
    assert route.kind == KIND_PUBLISH, route
    assert route_of(make("@diffox-ai ultra publish"), event, our_mention=MENTION).kind == KIND_MENTION_ULTRA, \
        "and the other way round it is the product that leads"
    both = "> @diffox-ai publish 2\n\n@diffox-ai ultra review"
    assert publish.parse_command(both, mention=MENTION) is not None and _asks(both), \
        "POSITIVE CONTROL: each parser, asked alone, says yes to this comment"
    assert route_of(make(both), event, our_mention=MENTION).kind == KIND_PUBLISH


@pytest.mark.parametrize("event, make", _DOORS)
def test_with_no_handle_the_front_door_queues_nothing(event, make):
    assert not route_of(make("@diffox-ai ultra review"), event, our_mention=None).queue


# --- the worker ---------------------------------------------------------------------------------

import json  # noqa: E402
import subprocess  # noqa: E402

from diffox import arms, naming, pricing  # noqa: E402
from diffox.comment import i18n  # noqa: E402
from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW  # noqa: E402
from diffox.service import products, records  # noqa: E402
from tests.service import test_handler as th  # noqa: E402

#: `seeded` is `test_handler`'s fixture — installation 7, `acme/widgets` pull request 12.
seeded = th.seeded

ARM = naming.name("ARM")
KEY = "sk-ant-not-a-real-key"
#: THE BOX'S DEFAULT ARM, diffox's own (`arms.DEFAULT`), and the book that prices it. `sonnet-5.5-board`, priced by
#: `pricing.NORMAL`, stood here until the lens arms were deleted on 2026-11-24.
BOX = arms.DEFAULT
BOX_BOOK = pricing.book_for_arm(BOX)
#: THE ARM THE COMMAND RUNS ON A BOX THAT NAMES NONE (`products.ARM_OF`), and the book that prices it — ultra-lean's since
#: 2026-10-23, when the edition stopped running `ultra`. Read and not typed: what this file holds is the command's door.
EDITION_ARM = products.ARM_OF[products.ULTRA]
EDITION_BOOK = pricing.book_for_arm(EDITION_ARM)
#: The head `th._review`'s `resolved` stub gives a comment in the conversation, which names no commit of its
#: own. `seeded` files a row for `abc123` only, so this head has NO row until a review files one.
HEAD = th._RESOLVED_HEAD


def _rows(conn, head=HEAD):
    """Every `reviews` row of that head, as `(price_version,)`."""
    return conn.execute("SELECT price_version FROM reviews WHERE installation_id = 7 AND head_sha = %s",
                        (head,)).fetchall()


def _metered(conn) -> None:
    """Put installation 7 on the meter. Without a balance it is not metered and NO review of it writes a
    ledger line, so "nothing was charged" asked of that ledger could not come out any other way."""
    conn.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, reference) "
                 "VALUES (7, 5, 'credit', 'test')")


def _charges(conn) -> int:
    """How many reviews of installation 7 ran their engine (`engine_runs`): what a charge followed until nothing was charged
    (cleanup 8d of the own-key program), one a review."""
    return conn.execute("SELECT count(DISTINCT review_id) FROM engine_runs WHERE installation_id = 7").fetchone()[0]


class _World:
    """One delivery through `handler.review`, with everything it did to the outside written down."""

    def __init__(self):
        self.envs, self.cmds, self.statuses, self.said, self.reports, self.existing_calls = [], [], [], [], [], []
        self.seen = []

    def run(self, conn, work, monkeypatch, *, kind, text="@diffox-ai bir daha bak", event="issue_comment",
            delivery_id="d1", comment_id=4242, engine=None, mention_for=lambda: "@diffox-ai", attempts=1,
            post=None, supersede=None, **settings):
        """`attempts` counts this handout, so a retry is 2; `post` stands in for GitHub taking the summary,
        for a test whose subject is the post falling over; `supersede` for the fold, for a test whose subject
        is what the fold is told."""
        def _run(cmd, *, cwd, env, stdin=None, timeout=None):
            self.envs.append(env)
            self.cmds.append(cmd)
            if cmd[:2] == ["diffox", "prepare"] and cmd[cmd.index("--base") + 1] == cmd[cmd.index("--head") + 1]:
                # WHAT THE REAL `prepare` ANSWERS TO A COMMIT HANDED TO IT AS ITS OWN BASE, which `th._runner`
                # cannot know — it answers every `prepare` alike. Asked of the installed command in a scratch
                # repository on 2026-10-06: no changes, no payload, and the exit code that ends a delivery by name.
                return subprocess.CompletedProcess(
                    cmd, EXIT_NOTHING_TO_REVIEW, "", "diffox prepare: no changes between the base and the head\n")
            return th._runner(work, usage=th._USAGE, **(engine or {}))(
                cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

        def _post(target, *, report, **_kw):
            self.reports.append(report)
            return comment_id if post is None else post(target, report=report, **_kw)

        def _existing(target, **kw):
            self.existing_calls.append(kw)
            return None

        def _say(target, replied_to, body, *, token, review_comment):
            self.said.append((replied_to, body, review_comment))
            return True

        # THE REPLY IS SEEN AT `_say`, not at GitHub's door: the placeholder and the inline review reach the
        # same endpoint on a review that runs, and a recorder there could not tell a refusal's line from them.
        # `_say`'s own POST is held by `tests/service/test_publish_command.py`.
        monkeypatch.setattr("diffox.service.handler._say", _say)
        if event == "issue_comment":
            payload = json.loads(th._mention_body())
        else:
            # ONE PULL REQUEST, ONE BASE: a push names the base the mention above resolves to, as GitHub's two
            # answers about one pull request do. Under `_body`'s own `main` the two deliveries of this world were a
            # pull request retargeted between them, which is what a later round's base is now matched against
            # (`records.reviewed_heads`' `base_ref`).
            payload = json.loads(th._body(event, sha=HEAD, base=th._RESOLVED_BASE))
        if "comment" in payload:
            payload["comment"]["body"] = text
        return th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE, event=event,
                          body=json.dumps(payload).encode(), kind=kind, delivery_id=delivery_id,
                          attempts=attempts,
                          settings=th._Settings(default_arm=BOX, **settings), anthropic_api_key=KEY,
                          mention_for=mention_for, posted=_post, existing=_existing, run_override=_run,
                          status=lambda *a, **k: self.statuses.append(k),
                          react_comment=lambda target, cid, content, **kw:
                          self.seen.append((cid, content, kw.get("review_comment"))) or 1,
                          **({} if supersede is None else {"supersede": supersede}))

    @property
    def reviewed(self) -> bool:
        """Did the engine run: `diffox review` was spawned. (`prepare` is handed the engine's environment too,
        so `engine` below cannot say.)"""
        return any(cmd[:2] == ["diffox", "review"] for cmd in self.cmds)

    @property
    def engine(self):
        return [e for e in self.envs if e and "GOOGLE_API_KEY" in e]

    @property
    def base(self):
        """What the review was prepared against: `diffox prepare --base …`, as `test_handler` reads it."""
        prepare = next(c for c in self.cmds if c[:2] == ["diffox", "prepare"])
        return prepare[prepare.index("--base") + 1]


@pytest.mark.usefixtures("operator_key")
def test_a_command_reviews_the_head_with_ultra_and_prices_it_by_ultras_book(seeded, tmp_path, monkeypatch,
                                                                            capsys):
    _metered(seeded)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=True)
    assert world.engine and world.engine[0][ARM] == EDITION_ARM and world.engine[0]["ANTHROPIC_API_KEY"] == KEY
    assert _rows(seeded) == [(EDITION_BOOK.tag,)], \
        "one row, and priced by the TAG: both books price a measured cost alike, so the amount could not say"
    assert _charges(seeded) == 1, "and run: the engine run a refused command must NOT leave"
    assert seeded.execute("SELECT count(*) FROM balance_events WHERE installation_id = 7 AND kind = 'review'"
                          ).fetchone()[0] == 0, "and no ledger line: nothing is charged (cleanup 8d)"
    assert world.said == [], "and nothing was said in reply: the review is the answer"
    assert world.seen == [(4242, "eyes", False)], "the comment that typed it is marked seen"
    assert "is reviewed with diffox ultra — its comment asked for it (delivery d1)" in capsys.readouterr().err


def test_a_plain_mention_is_untouched_by_all_of_it(seeded, tmp_path, monkeypatch, capsys):
    """POSITIVE CONTROL for the test above, and the half of Review Focus 2 that would cost a customer money:
    the WORDS `ultra review` on a job the front door queued as a plain mention do not make it the dearer one."""
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, text="@diffox-ai ultra review",
              ultra_selectable=True)
    assert world.engine and world.engine[0][ARM] == BOX
    assert _rows(seeded) == [(BOX_BOOK.tag,)] and BOX_BOOK is not EDITION_BOOK
    assert "its comment asked for it" not in capsys.readouterr().err, "and the journal does not say it was asked"


def test_a_command_on_a_paused_pull_request_is_reviewed_as_a_mention_is(seeded, tmp_path, monkeypatch):
    """A command is a person asking, and the pause is for automatic reviews: the paused row's own text tells
    the reader to ask."""
    for n in range(records.per_pr_cap(seeded, 7)):
        th._completed(seeded, head=f"sha-{n}")

    def _never(*_a, **_k):
        raise AssertionError("the pause let an automatic review run")

    assert th._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=th._USAGE, kind="review",
                      body=th._body("pull_request", sha=HEAD), delivery_id="automatic",
                      settings=th._Settings(default_arm=BOX, ultra_selectable=True), run_override=_never) is None
    assert th._settled(seeded, HEAD) == "paused", "POSITIVE CONTROL: this pull request refuses an automatic review"
    asked = _World()
    asked.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="asked", ultra_selectable=True)
    assert asked.engine and asked.engine[0][ARM] == EDITION_ARM


def test_the_worker_reads_the_kind_and_never_the_comment(seeded, tmp_path, monkeypatch):
    """The other half: a job queued as the command stays the command when its comment — read here without the
    handle the front door held — says nothing a parser would recognise."""
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, text="hello", mention_for=lambda: None,
              ultra_selectable=True)
    assert world.engine and world.engine[0][ARM] == EDITION_ARM


_MAPPED = (("acme/widgets", BOX),)
#: … and to the arm the command itself asks for. The mapping is the operator's instrument and beats the command
#: whatever it names (the design's order): the reviews there are already what the mapping says. (`sonnet-5.5` and
#: `ultra` were the two mapped arms here until they were deleted, on 2026-11-24 and 2026-11-23.)
_MAPPED_TO_ULTRA = (("acme/widgets", EDITION_ARM),)


@pytest.mark.parametrize("settings, line", [
    ({"ultra_selectable": False}, ("x.ultra_unavailable", {"mention": "@diffox-ai"})),
    ({"ultra_selectable": True, "arm_repos": _MAPPED}, ("x.ultra_mapped", {})),
    ({"ultra_selectable": False, "arm_repos": _MAPPED}, ("x.ultra_mapped", {})),
    ({"ultra_selectable": True, "arm_repos": _MAPPED_TO_ULTRA}, ("x.ultra_mapped", {})),
])
def test_a_refused_command_is_one_reply_line_and_nothing_else(seeded, tmp_path, monkeypatch, settings, line):
    _metered(seeded)
    assert _rows(seeded) == [], "the head has no row before the command, so one found below is the command's"
    world = _World()
    returned = world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, **settings)
    assert returned is None
    assert world.envs == [], "no clone, no fetch, no engine"
    assert world.statuses == [], "no commit status: there is no review for the commit's row to describe"
    assert _rows(seeded) == [], "no `reviews` row: one left here would read `running` for good"
    key, slots = line
    assert world.said == [(None, i18n.t(key, "en", **slots), False)], \
        "one line, in the conversation; `None` because `review` has already marked the comment seen"
    assert ("`@diffox-ai review`" in world.said[0][1]) is bool(slots), "the line names the command that works"
    assert world.seen == [(4242, "eyes", False)], "refused or not, the comment that typed it is marked seen"
    assert _charges(seeded) == 0, \
        "nothing charged — on a METERED installation, where a commanded review that runs leaves one line " \
        "(`test_a_command_reviews_the_head_with_ultra_and_prices_it_by_ultras_book`)"


@pytest.mark.parametrize("event, under_a_finding", [("issue_comment", False),
                                                    ("pull_request_review_comment", True)])
def test_a_refusal_is_one_comment_in_the_conversation_whichever_door_the_command_came_through(
        seeded, tmp_path, monkeypatch, event, under_a_finding):
    """REVIEW FOCUS 5, AT GITHUB'S DOOR and with the real `_say`. A command typed under a finding is answered
    in the pull request's CONVERSATION, as the retired publish command is (`_say`: a thread reply is another
    endpoint and a decision not taken); what the door changes is the table the 👀 goes to."""
    sent, seen = [], []
    monkeypatch.setattr("diffox.service.github.request",
                        lambda method, path, *, token, body=None, **kw: sent.append((method, path, body)) or (201, {}))
    body = th._mention_body() if event == "issue_comment" else th._body(event, sha=HEAD)
    assert th._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=th._USAGE, event=event, body=body,
                      kind=KIND_MENTION_ULTRA, settings=th._Settings(default_arm=BOX, ultra_selectable=False),
                      react_comment=lambda target, cid, content, **kw:
                      seen.append((content, kw.get("review_comment"))) or 1) is None
    line = i18n.t("x.ultra_unavailable", "en", mention="@diffox-ai")
    assert sent == [("POST", "/repos/acme/widgets/issues/12/comments", {"body": line})]
    assert seen == [("eyes", under_a_finding)]


@pytest.mark.parametrize("landed, word", [(True, "answered with x.ultra_unavailable"),
                                          (False, "NOT answered (x.ultra_unavailable)")])
def test_the_journal_says_whether_the_refusal_reached_the_pull_request(seeded, tmp_path, monkeypatch, capsys,
                                                                       landed, word):
    """`_say` absorbs a reply GitHub refused and reports it (its own rule: a retry that posted twice is worse
    than one reply missing), so the delivery ends `done` either way and this line is what tells them apart."""
    monkeypatch.setattr("diffox.service.handler._say", lambda *a, **k: landed)
    assert th._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=th._USAGE, event="issue_comment",
                      body=th._mention_body(), kind=KIND_MENTION_ULTRA,
                      settings=th._Settings(default_arm=BOX, ultra_selectable=False)) is None
    refused = [ln for ln in capsys.readouterr().err.splitlines() if "ultra command refused" in ln]
    assert len(refused) == 1 and word in refused[0], refused


def test_the_refusal_speaks_the_installations_language_and_the_boxs_when_it_chose_none(
        seeded, tmp_path, monkeypatch):
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=False, default_lang="de")
    assert world.said[0][1] == i18n.t("x.ultra_unavailable", "de", mention="@diffox-ai"), "the box's, unset"
    seeded.execute("INSERT INTO installations (installation_id, account_login, status, lang)"
                   " VALUES (7, 'acme', 'allowed', 'tr') ON CONFLICT (installation_id)"
                   " DO UPDATE SET lang = EXCLUDED.lang")
    again = _World()
    again.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=False, default_lang="de")
    assert again.said[0][1] == i18n.t("x.ultra_unavailable", "tr", mention="@diffox-ai"), "its own, chosen"
    assert "şu an kullanılamıyor" in again.said[0][1], "POSITIVE CONTROL: and that is Turkish"


def test_a_refusal_with_no_handle_names_no_command(seeded, tmp_path, monkeypatch):
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, mention_for=lambda: None,
              ultra_selectable=False)
    assert world.said == [(None, i18n.t("x.ultra_unavailable_anon", "en"), False)]
    assert "review`" not in world.said[0][1]


def test_the_handle_cannot_end_the_code_span_the_refusal_prints_it_in(seeded, tmp_path, monkeypatch):
    """The line prints the handle inside backticks, so it goes through `md_code` like every handle a comment
    of ours prints (`summary._footer`). Ours cannot hold a backtick; what is held is that this line does not
    depend on that."""
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, mention_for=lambda: "@diff`ox",
              ultra_selectable=False)
    assert world.said[0][1].count("`") == i18n.t("x.ultra_unavailable", "en", mention="@x").count("`") == 2

