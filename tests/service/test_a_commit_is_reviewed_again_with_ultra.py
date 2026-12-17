"""A commit reviewed again with diffox ultra: `@diffoxai ultra review` on a commit that already carries its
review: the same commit may be reviewed again with ultra.

A second review of one head is a second `reviews` row, which `reviews_one_per_head_sha` exists to refuse — so
the key learns one column, and everything keyed by `review_id` works for the second review as it stands.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import products

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

pytestmark = pytest.mark.usefixtures("_database_gate", "operator_key")


# --- the schema ---------------------------------------------------------------------------------

def _file(db, review_id, *, upgrade=None, head="abc123"):
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, upgrade)"
        " VALUES (%s, 7, 'acme/widgets', 12, %s, %s, %s)",
        (review_id, head, json.dumps({"queued": True}), upgrade))


def test_the_heads_own_review_is_still_one_row(db):
    """THE GUARANTEE THE COLUMN COULD HAVE REMOVED IN SILENCE: a plain `UNIQUE (…, upgrade)` reads two NULLs as
    two keys, and every review there is has a NULL here."""
    _file(db, "own-1")
    with pytest.raises(psycopg.errors.UniqueViolation):
        with db.transaction():
            _file(db, "own-2")
    _file(db, "own-3", head="def456")          # POSITIVE CONTROL: another head is another review


def test_one_second_review_beside_it_and_never_two(db):
    _file(db, "own-1")
    _file(db, "again-1", upgrade="ultra")
    with pytest.raises(psycopg.errors.UniqueViolation):
        with db.transaction():
            _file(db, "again-2", upgrade="ultra")


def test_the_column_takes_what_a_command_can_name_and_nothing_else(db):
    assert products.ARM_OF, "POSITIVE CONTROL: there is a product to name"
    for n, product in enumerate(products.ARM_OF):
        _file(db, f"again-{n}", upgrade=product, head=f"head-{n}")
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():
            _file(db, "again-x", upgrade="pro", head="head-x")


def test_the_key_is_the_five_columns_and_two_nulls_are_one(db):
    definition = db.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'reviews_one_per_head_sha'"
    ).fetchone()[0]
    assert definition == "UNIQUE NULLS NOT DISTINCT (installation_id, repo, pr, head_sha, upgrade)"


def test_a_writer_from_before_the_column_still_meets_the_key(db):
    """A ROLLBACK RUNS OLDER CODE ON THIS SCHEMA: its four-column INSERT writes NULL and must collide as it did."""
    statement = ("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
                 " VALUES (%s, 7, 'acme/widgets', 12, 'abc123', '{}') ON CONFLICT DO NOTHING")
    assert db.execute(statement, ("old-1",)).rowcount == 1
    assert db.execute(statement, ("old-2",)).rowcount == 0


# --- the identity -------------------------------------------------------------------------------

import dataclasses  # noqa: E402

from diffox import pricing  # noqa: E402
from diffox.service import records  # noqa: E402
from diffox.service.records import _ReviewKey, review_id_for_delivery  # noqa: E402

_KEY = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123")
_AGAIN = dataclasses.replace(_KEY, upgrade="ultra")
#: What `review_id_for_delivery(_KEY)` answered before the key had a fifth column. Typed, not computed here:
#: four tables point at ids like it, and a hash that moved would orphan every one of them.
_TODAY = "275324d68bd594a12432cceb67759f2cbdcb267f1a6f5f471776ca2c07ca9522"


def test_every_id_there_is_stays_what_it_was():
    assert review_id_for_delivery(_KEY) == _TODAY
    assert review_id_for_delivery(_ReviewKey(7, "acme/widgets", 12, "abc123")) == _TODAY, "positionally too"


def test_the_second_review_has_an_id_of_its_own_and_always_the_same_one():
    again = review_id_for_delivery(_AGAIN)
    assert again != _TODAY and len(again) == 64
    assert again == review_id_for_delivery(dataclasses.replace(_KEY, upgrade="ultra"))


def test_filing_the_second_review_leaves_the_first_alone(db):
    assert records.file_review(db, _KEY) is True
    assert records.file_review(db, _AGAIN) is True
    assert records.file_review(db, _AGAIN) is False, "and it is filed once"
    rows = db.execute("SELECT review_id, upgrade FROM reviews WHERE installation_id = 7"
                      " ORDER BY upgrade NULLS FIRST").fetchall()
    assert rows == [(_TODAY, None), (review_id_for_delivery(_AGAIN), "ultra")]
    assert records.remember_review(db, _AGAIN) == review_id_for_delivery(_AGAIN)


def test_the_heads_own_review_is_filed_by_a_statement_that_does_not_name_the_column(db):
    """THE WHEEL IS INSTALLED BEFORE THE MIGRATION RUNS (`db.main`). In the window where that migration has
    failed there is no such column, and that must cost the command — never every review."""
    seen = []
    real = db.execute

    class _Spy:
        def execute(self, sql, params=None):
            seen.append(sql)
            return real(sql, params)

    records.file_review(_Spy(), _KEY)
    assert seen and "upgrade" not in seen[0]
    records.file_review(_Spy(), _AGAIN)
    assert "upgrade" in seen[1], "POSITIVE CONTROL: the second review's statement does name it"


def _publish(db, review_id, *, comment_id, book):
    """A row as a published review leaves it: completed, priced by `book`, its summary marked up."""
    db.execute("UPDATE reviews SET completed = true, dollars = 0.1, price_version = %s WHERE review_id = %s",
               (book.tag, review_id))
    records.record_published(db, review_id, comment_id)


def test_what_the_heads_own_row_says(db):
    assert records.head_review(db, _KEY) is None, "no row is its own answer, not an unpublished review"
    records.file_review(db, _KEY)
    assert records.head_review(db, _KEY) == records.HeadReview(None, None)
    # A PLACEHOLDER'S ID IS ON THE ROW BEFORE THE ENGINE RUNS (`record_comment_id`), and it is not a published
    # summary: a reader that answered the column alone would call a review that is still running "published".
    assert records.record_comment_id(db, _TODAY, 31)
    assert records.head_review(db, _KEY) == records.HeadReview(None, None)
    _publish(db, _TODAY, comment_id=4242, book=pricing.NORMAL)
    assert records.head_review(db, _KEY) == records.HeadReview(4242, pricing.NORMAL.mode)
    assert records.head_review(db, _AGAIN) == records.HeadReview(4242, pricing.NORMAL.mode), \
        "asked with the second review's key, it still answers about the head's own"
    assert records.published_comment(db, _TODAY) == 4242, "POSITIVE CONTROL: the two agree on `published`"


@pytest.mark.parametrize("ending", ["abandoned", "already_paid"])
def test_a_row_that_ended_without_publishing_is_published_for_neither_reader(db, ending):
    """ONE PREDICATE, TWO READERS (`records._PUBLISHED`). A row can carry the `posted` mark and then end in an
    ending that published nothing — a later attempt abandoned, or given up after a paid run — and the clause
    that says so was held by no test while `published_comment` typed it alone (the mutant that survived this
    task's first run). A command that read such a head as reviewed would be told there is nothing to do."""
    records.file_review(db, _KEY)
    _publish(db, _TODAY, comment_id=4242, book=pricing.NORMAL)
    assert records.published_comment(db, _TODAY) == 4242, "POSITIVE CONTROL: before the ending it is published"
    db.execute("UPDATE reviews SET funnel = funnel || %s::jsonb WHERE review_id = %s",
               (json.dumps({"settled": ending}), _TODAY))
    assert records.published_comment(db, _TODAY) is None
    assert records.head_review(db, _KEY) == records.HeadReview(None, pricing.NORMAL.mode)


def test_a_published_ultra_review_says_so_by_its_book(db):
    records.file_review(db, _KEY)
    _publish(db, _TODAY, comment_id=7, book=pricing.ULTRA)
    assert records.head_review(db, _KEY) == records.HeadReview(7, pricing.ULTRA.mode)
    assert pricing.ULTRA.mode != pricing.NORMAL.mode, "POSITIVE CONTROL: the two modes are two words"


def test_a_commit_reviewed_twice_is_one_reviewed_commit(db):
    """THE CEILING'S LABEL SAYS "COMMITS", and the incremental base is asked for the LAST head — two rows for
    one head must be neither two commits nor two candidates."""
    first = dataclasses.replace(_KEY, head_sha="h1")
    second = dataclasses.replace(_KEY, head_sha="h2")
    for n, key in enumerate((first, second, dataclasses.replace(second, upgrade="ultra"))):
        records.file_review(db, key)
        rid = review_id_for_delivery(key)
        db.execute("UPDATE reviews SET created_at = now() - make_interval(mins => %s) WHERE review_id = %s",
                   (10 - n, rid))
        _publish(db, rid, comment_id=100 + n, book=pricing.NORMAL)
    for published_only in (False, True):
        assert records.reviewed_heads(db, installation_id=7, repo="acme/widgets", pr=12,
                                      published_only=published_only) == ["h1", "h2"]


def test_the_commits_one_product_reviewed_can_be_asked_for_apart(db):
    """WHAT A COMMANDED REVIEW IS BASED AT: the last commit ITS product published a review of. Three commits,
    the middle one reviewed with ultra — as a second review of it, so that commit is in both answers."""
    keys = [(dataclasses.replace(_KEY, head_sha="h1"), pricing.NORMAL),
            (dataclasses.replace(_KEY, head_sha="h2"), pricing.NORMAL),
            (dataclasses.replace(_KEY, head_sha="h2", upgrade="ultra"), pricing.ULTRA),
            (dataclasses.replace(_KEY, head_sha="h3"), pricing.NORMAL)]
    for n, (key, book) in enumerate(keys):
        records.file_review(db, key)
        rid = review_id_for_delivery(key)
        db.execute("UPDATE reviews SET created_at = now() - make_interval(mins => %s) WHERE review_id = %s",
                   (10 - n, rid))
        _publish(db, rid, comment_id=200 + n, book=book)

    def heads(mode):
        return records.reviewed_heads(db, installation_id=7, repo="acme/widgets", pr=12,
                                      published_only=True, mode=mode)

    assert heads(None) == ["h1", "h2", "h3"], "POSITIVE CONTROL: unasked, every reviewed commit"
    assert heads(pricing.ULTRA.mode) == ["h2"]
    assert heads(pricing.NORMAL.mode) == ["h1", "h2", "h3"]


# --- the stamp ----------------------------------------------------------------------------------

from diffox.comment import summary  # noqa: E402
from diffox.comment import untrusted  # noqa: E402
from diffox.service import comment  # noqa: E402
from diffox.service.identity import ReviewTarget  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"


def _summary(*, upgrade=None, sha=SHA, **report):
    if upgrade is not None:
        report["upgrade"] = upgrade
    return summary.render(report, n_comments=0, sha=sha, lang="en", mention="@diffoxai")


def test_a_second_reviews_summary_says_which_review_it_is_and_no_other_does():
    assert summary.upgrade_of(_summary(upgrade="ultra")) == "ultra"
    own = _summary()
    assert summary.upgrade_of(own) is None and summary.head_sha_of(own) == SHA, "POSITIVE CONTROL: it is stamped with its sha"
    assert comment.is_ours(_summary(upgrade="ultra")), "and `MARKER` is whole beside the new stamp"


def test_the_stamp_cannot_close_its_own_comment():
    for odd in ("ultra -->", "ultra--><b>", "ULTRA", "", None, "u" * 17):
        assert summary.upgrade_marker(odd) == "", odd
    assert summary.upgrade_marker("ultra") == "<!-- diffox:upgrade=ultra -->"
    assert untrusted.MARKER_RE.search(summary.upgrade_marker("ultra")), \
        "a finding's text that carried the stamp is neutralised like every other marker of ours"


def test_a_folded_second_review_is_still_the_second_review():
    folded = summary.superseded_body(_summary(upgrade="ultra"), lang="en", url=None)
    assert summary.upgrade_of(folded) == "ultra" and summary.head_sha_of(folded) == SHA
    assert summary.SUPERSEDED_MARKER in folded
    assert summary.upgrade_of(summary.superseded_body(_summary(), lang="en", url=None)) is None, "POSITIVE CONTROL"


# --- the duplicate check ------------------------------------------------------------------------

def _row(comment_id, body, *, bot=99):
    return {"id": comment_id, "user": {"id": bot}, "body": body}


@pytest.mark.parametrize("on_the_page, asked_as, found", [
    ("own",   None,    True),      # a head's own review finds its own summary
    ("again", "ultra", True),      # the second review finds ITS summary
    ("own",   "ultra", False),     # … and is not "already posted" because the first one is — the review a
                                   #   command bought would otherwise be charged and never appear
    ("again", None,    False),     # and the head's own review is not the second one's either
    ("again-folded", "ultra", True),
])
def test_already_posted_is_asked_about_one_review_of_the_commit(on_the_page, asked_as, found):
    body = {"own": _summary(), "again": _summary(upgrade="ultra"),
            "again-folded": summary.superseded_body(_summary(upgrade="ultra"), lang="en")}[on_the_page]
    assert comment._covers(_row(1, body), SHA, asked_as) is found
    assert comment._covers(_row(1, body), "f" * 40, asked_as) is False, "another commit is never this one"


def test_the_duplicate_check_is_told_which_review_is_asking():
    """THROUGH THE DOOR THE HANDLER USES (`existing_comment`), on a page that carries both summaries of one
    commit: each review finds its own, and only its own."""
    rows = [_row(1, _summary()), _row(2, _summary(upgrade="ultra"))]

    def listing(method, path, *, token, body=None):
        return 200, {"items": rows}

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=SHA)
    assert comment.existing_comment(target, token="t", bot_id=99, request=listing) == 1
    assert comment.existing_comment(target, token="t", bot_id=99, request=listing, upgrade="ultra") == 2
    rows.pop()
    assert comment.existing_comment(target, token="t", bot_id=99, request=listing, upgrade="ultra") is None, \
        "and the second review is not `already posted` because the first is"


# --- the checks list ----------------------------------------------------------------------------

def test_the_second_review_writes_a_row_of_its_own_in_the_checks_list():
    assert comment.status_context() == comment.STATUS_CONTEXT == "diffox"
    assert comment.status_context("ultra") == "diffox ultra"
    sent = []
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=SHA)
    for context in (None, "ultra"):
        comment.post_status(target, token="t", description="reviewing…", state="pending",
                            request=lambda method, path, *, token, body=None: sent.append(body) or (201, {}),
                            **({} if context is None else {"context": comment.status_context(context)}))
    assert [body["context"] for body in sent] == ["diffox", "diffox ultra"]


# --- what a reader sees -------------------------------------------------------------------------

def test_the_cost_line_names_the_product_when_it_has_a_name():
    """THE MONEY LINE IS IN THE FOOTER since 2026-10-08 (the comment from scratch, K3) and OPENS IT since 2026-10-11
    (every state of the surface, Y14) — the price until cleanup 8d of the own-key program, what the review cost since; the
    product's name still comes before it."""
    foot = _summary(cost_usd=1.41, seconds=65, product="diffox ultra").splitlines()[-1]
    assert foot.startswith("<sub>**diffox ultra · $1.41 · "), foot
    plain = _summary(cost_usd=0.33, seconds=65).splitlines()[-1]
    assert plain.startswith("<sub>**$0.33 · "), "POSITIVE CONTROL: a review with no name opens on its cost"
    assert "** · " in plain and f"`{SHA[:7]}`" in plain.split("** · ", 1)[1], plain


def test_the_footer_teaches_the_command_only_where_it_can_be_asked():
    assert "`@diffoxai ultra review`" in _summary(ultra_hint=True).splitlines()[-1]
    assert "ultra review" not in _summary().splitlines()[-1]
    assert "ultra review" not in _summary(ultra_hint=None).splitlines()[-1], "`None` is not an answer"
    nameless = summary.render({"ultra_hint": True}, n_comments=0, sha=SHA, lang="en", mention=None)
    assert "ultra review" not in nameless, "and with no handle there is no command to print"
    assert "`@diffoxai review`" in _summary(ultra_hint=True).splitlines()[-1], "POSITIVE CONTROL: beside the plain one"


# --- the worker ---------------------------------------------------------------------------------

from diffox.service.states import KIND_MENTION, KIND_MENTION_ULTRA  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402
from tests.service import test_handler as th  # noqa: E402
from tests.service.test_a_mention_can_name_the_product import ARM, BOX, BOX_BOOK, HEAD, KEY, _World  # noqa: E402
from tests.service.test_the_default_product_is_the_installations import _product  # noqa: E402

#: `seeded` is `test_handler`'s fixture — installation 7, pull request 12 of `acme/widgets` — taken by assignment,
#: as the other files that borrow it do: imported by name it is "redefined" by every test that asks for it.
seeded = th.seeded

#: THE EDITION AS A BOX THAT NAMES NO ARM FOR IT RUNS IT (`products.ARM_OF`, `Settings.ultra_arm`'s default): its arm, and the
#: book that prices a review on it — ultra-lean's since 2026-10-23, when the edition stopped running `ultra`. Read and not
#: typed: what this file holds is which review of a commit a delivery is, whichever arm the edition runs.
EDITION_ARM = products.ARM_OF[products.ULTRA]
EDITION_BOOK = pricing.book_for_arm(EDITION_ARM)


def _ids(head=HEAD):
    own = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head)
    return review_id_for_delivery(own), review_id_for_delivery(dataclasses.replace(own, upgrade="ultra"))


def _reviews(conn):
    """Both reviews of the head, its own first: `(upgrade, price_version, comment_id)`."""
    return conn.execute("SELECT upgrade, price_version, comment_id FROM reviews WHERE installation_id = 7"
                        "   AND head_sha = %s ORDER BY upgrade NULLS FIRST", (HEAD,)).fetchall()


def _first_review(conn, work, monkeypatch, **settings):
    """The head's own review, published at comment 4242 — by a plain mention, as an automatic one would be."""
    _World().run(conn, work, monkeypatch, kind=KIND_MENTION, comment_id=4242, **settings)
    records.record_published(conn, _ids()[0], 4242)
    assert records.published_comment(conn, _ids()[0]) == 4242, "POSITIVE CONTROL: the commit carries its review"


def test_the_command_on_a_reviewed_commit_buys_a_second_review_with_ultra(seeded, tmp_path, monkeypatch):
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    world = _World()
    posted = world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2",
                       comment_id=5151, ultra_selectable=True)
    assert posted == 5151
    assert world.engine and world.engine[0][ARM] == EDITION_ARM
    assert _reviews(seeded) == [(None, BOX_BOOK.tag, 4242), ("ultra", EDITION_BOOK.tag, 5151)], \
        "two rows, each its own review, and the first exactly as it was"
    assert world.reports[0].get("upgrade") == "ultra", "the summary is told it is the commit's second"
    assert world.reports[0].get("product") == "diffox ultra", "and which product reviewed"
    assert world.existing_calls and all(call.get("upgrade") == "ultra" for call in world.existing_calls)
    assert world.statuses and all(call.get("context") == "diffox ultra" for call in world.statuses), \
        "every row it wrote in the checks list is its own"


def test_the_first_review_of_a_commit_says_nothing_about_being_a_second(seeded, tmp_path, monkeypatch):
    """POSITIVE CONTROL for the four assertions above, on the review every push gets: no stamp, the plain
    duplicate check, the commit's own row in the checks list — and, on a box that serves ultra, the hint."""
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, ultra_selectable=True)
    report = world.reports[0]
    assert "upgrade" not in report and "product" not in report
    assert report.get("ultra_hint") is True, "and its footer teaches the command that buys the other product"
    assert world.existing_calls and all("upgrade" not in call for call in world.existing_calls)
    assert world.statuses and all("context" not in call for call in world.statuses)


@pytest.mark.parametrize("settings", [
    {"ultra_selectable": False},
    {"ultra_selectable": True, "arm_repos": (("acme/widgets", BOX),)},
])
def test_the_command_is_not_taught_where_it_would_be_refused(seeded, tmp_path, monkeypatch, settings):
    """ONE ANSWER TO "CAN IT BE ASKED HERE" (`products.refusal`), read by the refusal and by the hint: a footer
    that taught the command on a box that answers it "unavailable" would be an invitation to a refusal."""
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, **settings)
    assert world.reports, "POSITIVE CONTROL: a review ran and its comment was rendered from this report"
    assert "ultra_hint" not in world.reports[0]


def test_two_reviews_of_one_commit_are_two_engine_runs(seeded, tmp_path, monkeypatch):
    seeded.execute("INSERT INTO installations (installation_id, account_login, status)"
                   " VALUES (7, 'acme', 'allowed') ON CONFLICT (installation_id) DO NOTHING")
    seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 20, 'credit')")
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
                 ultra_selectable=True)
    assert sorted(_charged(seeded)) == sorted(_ids()), "one run each, under its own review"


def test_typing_it_twice_buys_it_once(seeded, tmp_path, monkeypatch):
    """REVIEW FOCUS 2."""
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
                 ultra_selectable=True)
    records.record_published(seeded, _ids()[1], 5151)
    again = _World()
    assert again.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d3",
                     ultra_selectable=True) == 5151
    assert again.envs == [] and again.statuses == [], "no clone, no engine, and no row in the checks list touched"
    assert len(_reviews(seeded)) == 2


def test_a_commit_ultra_already_reviewed_is_never_reviewed_by_it_again(seeded, tmp_path, monkeypatch):
    """REVIEW FOCUS 3. The installation's default is ultra, so the head's own review WAS the ultra review."""
    _product(seeded, "ultra")
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    assert _reviews(seeded) == [(None, EDITION_BOOK.tag, 4242)], "POSITIVE CONTROL: it ran as ultra"
    again = _World()
    assert again.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2",
                     ultra_selectable=True) == 4242
    assert again.envs == [] and len(_reviews(seeded)) == 1


def test_where_the_default_flow_is_ultra_an_unpublished_head_keeps_one_identity(seeded, tmp_path, monkeypatch):
    _product(seeded, "ultra")
    records.file_review(seeded, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=HEAD))
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=True)
    assert [row[0] for row in _reviews(seeded)] == [None], "the command is the head's own review: one row"
    assert world.engine[0][ARM] == EDITION_ARM


def test_a_filed_but_unpublished_head_does_not_make_the_command_wait_for_it(seeded, tmp_path, monkeypatch):
    """REVIEW FOCUS 1, the half a unit test can hold: the automatic review of this commit is filed and has not
    published — queued, running, paused, refused or dead, which this row cannot tell apart. The command's
    review runs under its own row either way."""
    records.file_review(seeded, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=HEAD))
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, comment_id=5151, ultra_selectable=True)
    assert _reviews(seeded) == [(None, None, None), ("ultra", EDITION_BOOK.tag, 5151)]


def test_a_command_on_a_commit_nothing_has_reviewed_is_one_row_and_it_is_the_commands(
        seeded, tmp_path, monkeypatch):
    """PR 3a's first test, asked here of the ROW. A draft nobody has reviewed, and the command: ONE review, under
    the row a command's review always has where the default flow is another product — and no row filed for
    the commit's own review, which nothing asked for (`_upgrade_for` says why "no row yet" is not a case)."""
    _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=True)
    assert _reviews(seeded) == [("ultra", EDITION_BOOK.tag, 4242)]


def _attempt(conn, work, monkeypatch, *, attempts, posted):
    """One handout of ONE commanded delivery (`d-retry`), on a box that serves ultra."""
    return th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE, event="issue_comment",
                      body=th._mention_body(), kind=KIND_MENTION_ULTRA, delivery_id="d-retry",
                      attempts=attempts, settings=th._Settings(default_arm=BOX, ultra_selectable=True),
                      anthropic_api_key=KEY, posted=posted, status=lambda *a, **k: None)


def test_a_retry_is_the_same_review_its_first_attempt_was(seeded, tmp_path, monkeypatch):
    """🔴 WHICH REVIEW A COMMAND IS MUST NOT DEPEND ON WHAT ITS OWN FIRST ATTEMPT LEFT BEHIND. The rule first
    read "no row for this commit → the command is the commit's own review": the first attempt then FILED that
    row, ran the engine and — when the post fell over — left it completed and unpublished; the retry read
    "a row, not published", called itself the SECOND review, ran the engine again under another row, and the
    customer was charged twice for one comment. The questions are now asked of things an attempt does not
    change: what this installation's reviews run as, and whether the head's own review is PUBLISHED."""
    seeded.execute("INSERT INTO installations (installation_id, account_login, status)"
                   " VALUES (7, 'acme', 'allowed') ON CONFLICT (installation_id) DO NOTHING")
    seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 20, 'credit')")

    def _the_post_falls_over(*_a, **_k):
        raise RuntimeError("GitHub answered 502 to the summary")

    with pytest.raises(RuntimeError, match="502"):
        _attempt(seeded, tmp_path, monkeypatch, attempts=1, posted=_the_post_falls_over)
    after_one = _reviews(seeded)
    assert len(after_one) == 1 and after_one[0][1] == EDITION_BOOK.tag, \
        f"POSITIVE CONTROL: the first attempt ran and was priced, and published nothing: {after_one}"

    assert _attempt(seeded, tmp_path, monkeypatch, attempts=2, posted=lambda *a, **k: 5151) == 5151
    assert [row[0] for row in _reviews(seeded)] == [after_one[0][0]], \
        "one row, the first attempt's: the retry did not become another review of the commit"
    assert len(_charged(seeded)) == 1, "and one comment is one review run"


def test_a_second_review_that_fails_leaves_the_first_reviews_row_in_the_checks_list_alone(
        seeded, tmp_path, monkeypatch):
    """REVIEW FOCUS 4. The engine exits non-zero; the label that says so goes to the second review's own row."""
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    world = _World()
    with pytest.raises(WorkerError):
        world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2",
                  ultra_selectable=True, engine={"review_exit": 1})
    assert len(world.statuses) >= 2, "POSITIVE CONTROL: `reviewing…` and then the failure label"
    assert all(call.get("context") == "diffox ultra" for call in world.statuses), world.statuses


# --- what the command reads ---------------------------------------------------------------------

def _earlier(conn, head, book, *, minutes_ago):
    """An EARLIER commit of the pull request with its review published, priced by `book`."""
    key = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head)
    records.file_review(conn, key)
    rid = review_id_for_delivery(key)
    conn.execute("UPDATE reviews SET created_at = now() - make_interval(mins => %s) WHERE review_id = %s",
                 (minutes_ago, rid))
    _publish(conn, rid, comment_id=300 + minutes_ago, book=book)


def test_the_first_command_on_a_pull_request_reads_all_of_it(seeded, tmp_path, monkeypatch):
    """THE FIRST COMMAND READS EVERYTHING ULTRA HAS NOT LOOKED AT. diffox reviewed this pull request push
    by push; based where the last of those reviews was, ultra would be sold the latest push alone."""
    _earlier(seeded, "older-sha", pricing.NORMAL, minutes_ago=30)
    plain = _World()
    plain.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, ultra_selectable=True)
    assert plain.base == "older-sha", "POSITIVE CONTROL: a plain review reads what came since the last one"
    records.record_published(seeded, _ids()[0], 4242)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
              ultra_selectable=True)
    assert world.base == "origin/resolved-base", "the whole pull request: ultra has read none of it"


def test_the_next_command_reads_only_what_ultra_has_not(seeded, tmp_path, monkeypatch):
    _earlier(seeded, "ultra-read-this", pricing.ULTRA, minutes_ago=40)
    _earlier(seeded, "diffox-read-this", pricing.NORMAL, minutes_ago=20)
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
              ultra_selectable=True)
    assert world.base == "ultra-read-this", "since ultra's own last review, not since diffox's"


@pytest.mark.parametrize("recorded, based_at", [(th._RESOLVED_BASE, "ultra-read-this"),
                                                ("main", f"origin/{th._RESOLVED_BASE}")],
                         ids=["against-this-branch", "against-another-branch"])
def test_the_next_command_reads_only_what_ultra_has_not_read_against_this_base_branch(seeded, tmp_path, monkeypatch,
                                                                                       recorded, based_at):
    """THE COMMAND'S BASE IS ASKED THE BASE BRANCH TOO (`records.reviewed_heads`' `base_ref`): ultra's last review read
    against `main` says nothing about the change as the branch the pull request now merges into sees it, so a command
    after a retarget reads the whole pull request from that branch, as an automatic round does. Against the same
    branch it is the base it always was. The rows are named, never left NULL: a row with no base would match either
    way, and the case would hold nothing."""
    _earlier(seeded, "ultra-read-this", pricing.ULTRA, minutes_ago=40)
    records.record_base_ref(seeded, _ids("ultra-read-this")[0], recorded)
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
              ultra_selectable=True)
    assert world.base == based_at


def test_a_push_is_still_based_at_the_last_reviewed_commit_whoever_reviewed_it(seeded, tmp_path, monkeypatch):
    """THE RULE IS THE COMMAND'S AND NOBODY ELSE'S: an automatic review after an ultra one reads what came
    since it, and after a diffox one what came since that."""
    _earlier(seeded, "diffox-read-this", pricing.NORMAL, minutes_ago=40)
    _earlier(seeded, "ultra-read-this", pricing.ULTRA, minutes_ago=20)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, ultra_selectable=True)
    assert world.base == "ultra-read-this"


# --- after the whole-branch review ----------------------------------------------------------------

from diffox.comment import i18n  # noqa: E402
from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW  # noqa: E402
from diffox.service import handler  # noqa: E402

_OWN = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=HEAD)


def _metered(conn) -> None:
    """Installation 7 on the meter: without a balance no review of it writes a ledger line at all."""
    conn.execute("INSERT INTO installations (installation_id, account_login, status)"
                 " VALUES (7, 'acme', 'allowed') ON CONFLICT (installation_id) DO NOTHING")
    conn.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 20, 'credit')")


def _charged(conn) -> list:
    """The reviews whose engine installation 7 paid for, each once, in the order each first ran (`engine_runs`). It read
    the ledger's charges until nothing was charged (cleanup 8d of the own-key program), which were one a review however
    often its engine ran; a review whose engine ran is what a charge followed."""
    return [row[0] for row in conn.execute(
        "SELECT review_id FROM engine_runs WHERE installation_id = 7 GROUP BY review_id ORDER BY min(at)")]


def _ending(conn, review_id) -> "str | None":
    row = conn.execute("SELECT funnel->>'settled' FROM reviews WHERE review_id = %s", (review_id,)).fetchone()
    return row[0] if row else None


def _the_post_falls_over(*_a, **_k):
    raise RuntimeError("GitHub answered 502 to the summary")


def _given_up(capsys) -> str:
    """The one journal line `_give_up` writes for a paid delivery it ends."""
    lines = [ln for ln in capsys.readouterr().err.splitlines() if "that will not be published" in ln]
    assert len(lines) == 1, lines
    return lines[0]


def _said_last(world) -> tuple:
    """The last label a delivery wrote in the checks list: `(state, description, context)`, and `None` for
    the context is the commit's own row."""
    last = world.statuses[-1]
    return last.get("state"), last.get("description"), last.get("context")


@pytest.mark.parametrize("before, after", [(None, "ultra"), ("ultra", None)])
def test_the_default_changing_between_two_attempts_does_not_move_the_delivery_to_another_review(
        seeded, tmp_path, monkeypatch, before, after):
    """WHICH REVIEW A DELIVERY IS, IT WAS ON ITS FIRST ATTEMPT. Both questions `_upgrade_for` asks have answers
    a customer can change between two handouts of one delivery — Settings is one save away — and either
    direction moved a retry onto the commit's OTHER row: the engine ran again there and was charged again,
    and the first attempt's charge stood beside it with nothing published under it. `engine_runs.delivery_id`
    says which review this delivery already bought a run for, and that one is the answer."""
    _metered(seeded)
    _product(seeded, before)
    with pytest.raises(RuntimeError, match="502"):
        _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d-retry",
                     post=_the_post_falls_over, ultra_selectable=True)
    after_one = _reviews(seeded)
    assert len(after_one) == 1 and after_one[0][1] == EDITION_BOOK.tag and len(_charged(seeded)) == 1, \
        f"POSITIVE CONTROL: the first attempt ran, was charged, and published nothing: {after_one}"
    _product(seeded, after)
    assert _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d-retry",
                        attempts=2, comment_id=5151, ultra_selectable=True) == 5151
    assert [row[0] for row in _reviews(seeded)] == [after_one[0][0]], "one row, the first attempt's"
    assert len(_charged(seeded)) == 1, "and one comment is one charge"


#: AN ULTRA ARM BY ANOTHER NAME, registered by the test that needs one: `ultra-bench` was the box's until it was deleted
#: on 2026-11-23, and no arm left is priced as ultra under a name that is not the edition's.
_ANOTHER_ULTRA = "look-ultra-by-another-name"


def test_what_the_installations_reviews_run_as_is_asked_of_the_book_and_not_of_the_arms_name(seeded, monkeypatch):
    """An ultra arm by another name (`pricing.book_for_arm`'s one list): where it is what reviews run as, a command on a
    commit nothing has published is that commit's own review."""
    from diffox import arms

    monkeypatch.setitem(arms.ARMS, _ANOTHER_ULTRA, dict(arms.ARMS[products.ARM_OF["ultra"]]))
    monkeypatch.setitem(pricing.ARM_BOOKS, _ANOTHER_ULTRA, pricing.ULTRA.mode)
    assert pricing.book_for_arm(_ANOTHER_ULTRA) is pricing.ULTRA and _ANOTHER_ULTRA != products.ARM_OF["ultra"]

    def which(arm):
        return handler._upgrade_for(seeded, _OWN, command="ultra", default=products.Choice(arm),
                                    settings=th._Settings(), delivery_id="d1")
    assert which(_ANOTHER_ULTRA) is None
    assert which(BOX) == "ultra", "POSITIVE CONTROL: where they run as another product, a row of its own"


def test_where_the_default_is_ultra_a_commit_diffox_published_can_still_be_reviewed_with_ultra(
        seeded, tmp_path, monkeypatch):
    """The installation chose ultra AFTER diffox reviewed this commit. The published review is diffox's, so the
    command is not "nothing to buy" — it is the second review, as it is for everybody else."""
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    _product(seeded, "ultra")
    world = _World()
    assert world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
                     ultra_selectable=True) == 5151
    assert _reviews(seeded) == [(None, BOX_BOOK.tag, 4242), ("ultra", EDITION_BOOK.tag, 5151)]


def test_an_ultra_review_does_not_teach_the_command_that_would_buy_it_again(seeded, tmp_path, monkeypatch):
    """The footer's hint is for a reader who has not got the other product's review of this commit. Under an
    ultra review — a command's, or the commit's own where ultra is the default — it would sell what is there."""
    _first_review(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    asked = _World()
    asked.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
              ultra_selectable=True)
    assert asked.reports and "ultra_hint" not in asked.reports[0]


def test_the_commits_own_ultra_review_does_not_teach_it_either(seeded, tmp_path, monkeypatch):
    _product(seeded, "ultra")
    own = _World()
    own.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, ultra_selectable=True)
    assert _reviews(seeded) == [(None, EDITION_BOOK.tag, 4242)], "POSITIVE CONTROL: it ran as ultra"
    assert own.reports and "ultra_hint" not in own.reports[0]


def test_a_command_that_is_the_commits_own_review_still_reads_what_ultra_has_not(seeded, tmp_path, monkeypatch):
    """"Whichever of the two it is" (the plan's rule for what a commanded review reads): where ultra is the
    default the command is the commit's own review, and it is based where ULTRA last published — not where the
    last review of any product did."""
    _product(seeded, "ultra")
    _earlier(seeded, "ultra-read-this", pricing.ULTRA, minutes_ago=40)
    _earlier(seeded, "diffox-read-this", pricing.NORMAL, minutes_ago=20)
    world = _World()
    world.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, ultra_selectable=True)
    assert [row[0] for row in _reviews(seeded)] == [None], "POSITIVE CONTROL: the commit's own review"
    assert world.base == "ultra-read-this"


# --- a commit the command reviewed first --------------------------------------------------------

def _the_command_reviews_it_first(conn, work, monkeypatch):
    """A commit nothing has reviewed — a draft — and the command: ultra's review of it, published, alone."""
    asked = _World()
    assert asked.run(conn, work, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d-asked", comment_id=5151,
                     ultra_selectable=True) == 5151
    assert _reviews(conn) == [("ultra", EDITION_BOOK.tag, 5151)] and _charged(conn) == [_ids()[1]], \
        "POSITIVE CONTROL: one review, the command's, charged once"


@pytest.mark.parametrize("kind, event", [("review", "pull_request"), (KIND_MENTION, "issue_comment")])
def test_a_commit_the_command_reviewed_has_nothing_left_for_its_own_review(seeded, tmp_path, monkeypatch,
                                                                           kind, event):
    """🔴 THE DECISION TABLE, FIRST ROW: "nothing has reviewed this commit … every later delivery for it is a
    duplicate for free". A draft, the command, then "Ready for review" with no new commit — or the footer's own
    `@diffoxai review` typed under ultra's summary — bought a full diffox review of the WHOLE pull request, a
    second charge, and a summary that folded itself on arrival (the whole-branch review's I-2, measured).

    The commit's own review is based at the last commit ANOTHER review published, and that commit is this
    one: `prepare` finds nothing between a commit and itself and the delivery ends by the name that has
    always meant it — nothing to review — on the commit's own row of the checks list, with no engine run and
    no charge."""
    _metered(seeded)
    _the_command_reviews_it_first(seeded, tmp_path, monkeypatch)
    if kind == "review":
        assert records.file_review(seeded, _OWN) is True, "the front door files the commit's own row and queues it"
    later = _World()
    assert later.run(seeded, tmp_path, monkeypatch, kind=kind, event=event, delivery_id="d-later",
                     comment_id=6262, ultra_selectable=True) is None
    assert later.base == HEAD, "based at the commit itself: ultra has read everything up to it"
    assert not later.reviewed and later.reports == [], "no engine run and no summary"
    assert _charged(seeded) == [_ids()[1]], "and no second charge"
    assert _ending(seeded, _ids()[0]) == "empty"
    assert _said_last(later) == ("success", i18n.t("d.nothing", "en"), None), \
        "said on the commit's OWN row of the checks list — no context — as any review with nothing to read is"
    assert _reviews(seeded) == [(None, None, None), ("ultra", EDITION_BOOK.tag, 5151)]


def test_the_fold_is_told_which_review_of_the_commit_it_was_handed(seeded, tmp_path, monkeypatch):
    """`comment.supersede_summaries` decides which summary stands by which review the one just posted is, and
    the handler is the one that knows: it rendered the stamp from the same value."""
    told = []

    def _fold(target, *, keep_id, **kw):
        told.append((keep_id, kw.get("upgrade", "not told")))
        return 0

    _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, comment_id=4242, ultra_selectable=True,
                 supersede=_fold)
    records.record_published(seeded, _ids()[0], 4242)
    _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d2", comment_id=5151,
                 ultra_selectable=True, supersede=_fold)
    assert told == [(4242, None), (5151, "ultra")], told


def test_ultra_does_not_review_a_commit_twice_because_the_default_changed(seeded, tmp_path, monkeypatch):
    """REVIEW FOCUS 3, the row the rule did not have: the command bought ultra's review of this commit while
    the installation's reviews were diffox's; the installation then chose ultra and the command is typed
    again. It is the commit's own review now — and ultra has already read the commit."""
    _metered(seeded)
    _the_command_reviews_it_first(seeded, tmp_path, monkeypatch)
    _product(seeded, "ultra")
    again = _World()
    assert again.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d-again",
                     comment_id=6262, ultra_selectable=True) is None
    assert again.base == HEAD and not again.reviewed
    assert _charged(seeded) == [_ids()[1]], "one ultra review of one commit, one charge"


def test_the_incremental_base_of_a_retry_is_still_the_commit_before_it(seeded, tmp_path, monkeypatch):
    """THE CONTROL for basing a review at "the last commit ANOTHER review published": a retry's own first
    attempt has stamped this commit completed, and that is not another review. Based at itself it would find
    nothing to read and publish nothing."""
    _earlier(seeded, "older-sha", pricing.NORMAL, minutes_ago=30)
    with pytest.raises(RuntimeError, match="502"):
        _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, delivery_id="d-retry",
                     post=_the_post_falls_over, ultra_selectable=True)
    assert seeded.execute("SELECT completed FROM reviews WHERE review_id = %s", (_ids()[0],)).fetchone()[0], \
        "POSITIVE CONTROL: the first attempt completed this commit's row"
    retry = _World()
    assert retry.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, delivery_id="d-retry", attempts=2,
                     comment_id=5151, ultra_selectable=True) == 5151
    assert retry.base == "older-sha" and retry.reviewed


def test_a_paid_retry_that_finds_nothing_left_to_read_is_ended_as_paid(seeded, tmp_path, monkeypatch,
                                                                            capsys):
    """🔴 EVERY GATE THAT CAN END A PAID DELIVERY NEEDS THE PAID ENDING, and "nothing to review" could not end
    one until a commit could carry another review. The commit's own review ran, was charged and fell over at
    the post; while its retry waited, the command's review of the same commit published. The retry is then
    based at this commit and has nothing to read — and it is holding a charge for a review nobody will see."""
    _metered(seeded)
    with pytest.raises(RuntimeError, match="502"):
        _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, delivery_id="d-own",
                     post=_the_post_falls_over, ultra_selectable=True)
    assert _charged(seeded) == [_ids()[0]], "POSITIVE CONTROL: the commit's own review was charged"
    asked = _World()
    assert asked.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION_ULTRA, delivery_id="d-asked",
                     comment_id=5151, ultra_selectable=True) == 5151
    capsys.readouterr()
    retry = _World()
    assert retry.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, delivery_id="d-own", attempts=2,
                     comment_id=6262, ultra_selectable=True) is None
    assert retry.base == HEAD and not retry.reviewed
    lines = seeded.execute("SELECT kind FROM balance_events WHERE review_id = %s ORDER BY seq",
                           (_ids()[0],)).fetchall()
    assert lines == [], "no ledger line: nothing is charged, so nothing goes back (cleanup 8d)"
    assert _ending(seeded, _ids()[0]) == "already_paid"
    assert _said_last(retry) == ("success", i18n.t("d.failed", "en"), None)
    assert "another review of this commit published" in _given_up(capsys), \
        "the journal says why there was nothing left: the base is the commit itself"


def test_the_journal_names_another_review_only_when_one_is_why(seeded, tmp_path, monkeypatch, capsys):
    """THE SAME ENDING, REACHED ANOTHER WAY: a paid retry whose diff since its ordinary base is empty. It ends as
    paid all the same — and the journal's reason is what is known, not the one case this ending was written for."""
    _metered(seeded)
    with pytest.raises(RuntimeError, match="502"):
        _World().run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, delivery_id="d-own",
                     post=_the_post_falls_over, ultra_selectable=True)
    assert _charged(seeded) == [_ids()[0]], "POSITIVE CONTROL: the review was charged"
    capsys.readouterr()
    retry = _World()
    assert retry.run(seeded, tmp_path, monkeypatch, kind=KIND_MENTION, delivery_id="d-own", attempts=2,
                     engine={"prepare_exit": EXIT_NOTHING_TO_REVIEW}, ultra_selectable=True) is None
    assert retry.base == "origin/resolved-base", "POSITIVE CONTROL: no other review of the commit is why"
    lines = seeded.execute("SELECT kind FROM balance_events WHERE review_id = %s ORDER BY seq",
                           (_ids()[0],)).fetchall()
    assert lines == [] and _ending(seeded, _ids()[0]) == "already_paid", lines
    said = _given_up(capsys)
    assert "nothing is left to review since origin/resolved-base" in said and "another review" not in said, said

