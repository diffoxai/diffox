"""A retarget says, on the head it leaves standing, which base that head's review was made against — and reviews nothing.

A pull request retargeted to another base branch is reviewed whole from the new base
on its NEXT push (`records.reviewed_heads`' `base_ref`), and until that push the review made against the OLD base stood
as the pull request's `diffox` check: an author could open a pull request into a branch whose rules they wrote, take a
clean review there, and retarget to `main` without pushing. So the front door queues the retarget as work that reviews
nothing (`states.KIND_BASE_CHANGED`), and a worker puts the approved sentence on that head's `diffox` row — still
`success`, because this bot never gates a merge. Changed back to the base the review was made against, the row is the
review's own again: the one it posted, kept on its row (`records.record_status`) and never derived a second time. No
review runs, nothing is charged, no comment is posted.

Two more decisions. THE THIRD CLAUSE — "reviewed again on the next push" — is said only where
the next push will be reviewed automatically, as far as can be known when the row is written: Manual mode (kept by the
repository's id as well as its name), a pull request past its automatic pause, a draft and a dependency bot's pull
request get the first two clauses (`d.base_changed_short`), from the retarget's job and from a review that publishes
after the retarget alike. AND A REVIEW A COMMAND BOUGHT OF THE HEAD (`diffox ultra`) has its own row marked the same way,
linked to itself and decided by its own base, never by the other review's.
"""
from __future__ import annotations

import functools
import json

import pytest

from diffox.comment import i18n
from diffox.service import handler, identity, preferences, pulls, records, webhook
from diffox.service.comment import POST_RETRY_WAITS_S, status_context
from diffox.service.github import GitHubError
from diffox.service.records import _ReviewKey, review_id_for_delivery
from diffox.service.states import (
    KIND_BASE_CHANGED,
    KIND_FOLLOW_HEAD,
    KIND_MENTION,
    KIND_MENTION_ULTRA,
    KIND_REVIEW,
    STATE_NOT_ALLOWED,
    STATE_PENDING,
)
from diffox.service.worker import WorkerError
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _RESOLVED_HEAD, _USAGE, _Delivery, _Settings, _completed, _review

# A fixture, found by name: bound rather than imported, so a test's argument does not read as a redefinition.
seeded = _handler_tests.seeded

pytestmark = pytest.mark.usefixtures("_database_gate")

#: THE HEAD THE PULL REQUEST NAMES NOW, as GitHub answers one: forty hex characters.
_HEAD = "b45e0c4a" * 5
#: What the review published at `_HEAD` put in the merge box — and what `_keep_label` kept on its row.
_OWN = ("1 kritik · 1 uyarı · 1 dosya", "https://github.com/acme/widgets/pull/12#issuecomment-4242")


def _rid(head: str) -> str:
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))


def _published(conn, head: str = _HEAD, *, base_ref, kept=_OWN) -> None:
    """A review that ran and published at `head`, made against `base_ref` — `None` is a row completed before the
    column existed — with the status it posted kept on its row (`kept=None`: nothing kept)."""
    _completed(conn, head=head, published=True)
    if base_ref is not None:
        records.record_base_ref(conn, _rid(head), base_ref)
    if kept is not None:
        records.record_status(conn, _rid(head), description=kept[0], target_url=kept[1])


#: What the review a COMMAND bought of `_HEAD` put in its own row — other words and another comment than `_OWN`, so a
#: row that carried the other review's would show.
_ULTRA = ("2 kritik · 3 dosya", "https://github.com/acme/widgets/pull/12#issuecomment-5151")


def _published_ultra(conn, head: str = _HEAD, *, base_ref, kept=_ULTRA) -> None:
    """The review a command bought of `head` under a row of its own (`reviews.upgrade`), published and made against
    `base_ref` — `None` is a row completed before the column — with its own status kept on its row."""
    review_id = records.remember_review(conn, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head,
                                                         upgrade="ultra"))
    conn.execute("UPDATE reviews SET completed = true, dollars = 0.4 WHERE review_id = %s", (review_id,))
    records.record_published(conn, review_id, 5151)
    if base_ref is not None:
        records.record_base_ref(conn, review_id, base_ref)
    if kept is not None:
        records.record_status(conn, review_id, description=kept[0], target_url=kept[1])


def _retarget(*, left: str = "main", base: str = "release", head: str = _HEAD) -> bytes:
    """The body GitHub sends for a retarget: `edited`, the new base on `pull_request.base` and the one it left
    under `changes.base`."""
    return json.dumps({
        "action": "edited",
        "installation": {"id": 7},
        "repository": {"full_name": "acme/widgets"},
        "pull_request": {"number": 12, "head": {"sha": head}, "base": {"ref": base}},
        "changes": {"base": {"ref": {"from": left}, "sha": {"from": "0" * 40}}},
    }).encode()


class _Tokens:
    def get(self, installation_id):
        return type("T", (), {"token": f"ghs_for_{installation_id}"})()


def _pull_answer(*, head: str, base: str, draft: "bool | None" = None, opened_by: "str | None" = None) -> dict:
    """`GET /pulls/12` as GitHub answers it: the head and the base, and the draft flag and the author's `user.login`
    only where a test gives them — absent otherwise, as a fixture that names neither leaves them."""
    return {"head": {"sha": head}, "base": {"ref": base}, **({} if draft is None else {"draft": draft}),
            **({} if opened_by is None else {"user": {"login": opened_by, "type": "Bot"}})}


def _wire(monkeypatch, *, base: str, head: str = _HEAD, refuse_status: bool = False,
          refuse_read: bool = False, draft: "bool | None" = None, opened_by: "str | None" = None,
          refuse_context: "str | None" = None) -> list:
    """GitHub as this job meets it: the pull request NOW (`_pull_answer`) and the status POST, refused for every row
    (`refuse_status`) or for one context's. Through the real `pulls.resolved` and the real `comment.post_status`, so
    the head, the context and the body asserted are the ones a real call carries."""
    calls: list = []

    def _github(method, path, *, token=None, body=None, accept=None):
        calls.append((method, path, body))
        if method == "GET" and path == "/repos/acme/widgets/pulls/12":
            if refuse_read:
                raise GitHubError("GET /repos/acme/widgets/pulls/12 -> 502", status=502)
            return 200, _pull_answer(head=head, base=base, draft=draft, opened_by=opened_by)
        if method == "POST" and path.startswith("/repos/acme/widgets/statuses/"):
            if refuse_status or (refuse_context is not None and body["context"] == refuse_context):
                raise GitHubError("POST /repos/acme/widgets/statuses -> 502", status=502)
            return 201, {"id": 1}
        if (method, path) == ("POST", "/graphql"):
            return 200, {"data": {}}   # a list's titles (S2, D1): none, so each row stands on its number
        raise AssertionError((method, path))

    monkeypatch.setattr("diffox.service.github.request", _github)
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": _Settings(), "key": "k", "tokens": _Tokens()})
    return calls


def _statuses(calls: list) -> list:
    return [(path, body) for method, path, body in calls if method == "POST"]


def _speaks(conn, lang: str, *, cap: "int | None" = None, manual: bool = False) -> None:
    """Installation 7 speaking `lang`, with its own per-pull-request ceiling (`cap`; `None` is the deployment's) and
    this repository in Manual mode or not — every one of them written, so what an earlier test left on the row
    decides nothing here."""
    # UPSERT: another test in the same database may already have filed installation 7.
    conn.execute("INSERT INTO installations (installation_id, account_login, status, lang, pr_review_cap, "
                 "repository_settings) VALUES (7, 'acme', 'allowed', %s, %s, '{}'::jsonb) "
                 "ON CONFLICT (installation_id) DO UPDATE SET lang = EXCLUDED.lang, "
                 "pr_review_cap = EXCLUDED.pr_review_cap, repository_settings = EXCLUDED.repository_settings",
                 (lang, cap))
    if manual:
        assert preferences.set_repository(conn, 7, "acme/widgets",
                                          {"mode": "manual", "product": "inherit"})


def _spend(conn) -> tuple:
    """What a review files and what a charge writes, for installation 7: its rows, its ledger, its engine runs."""
    return (conn.execute("SELECT count(*) FROM reviews WHERE installation_id = 7").fetchone()[0],
            conn.execute("SELECT count(*) FROM balance_events WHERE installation_id = 7").fetchone()[0],
            conn.execute("SELECT count(*) FROM engine_runs WHERE installation_id = 7").fetchone()[0])


# ---- the worker ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["tr", "en"])
def test_a_head_reviewed_against_the_base_it_left_says_so_in_the_installations_language(seeded, monkeypatch, capsys,
                                                                                         lang):
    """The approved sentence, on the head GitHub names now, under the `diffox` context, still `success`, and linked
    to the review it is about — and nothing else: no review row, no charge, no comment. Each language is compared
    with its own table row, so a job that ignored the installation's language fails one of the two. And the journal
    says which ending it took, as every ending of this job does."""
    calls = _wire(monkeypatch, base="release")
    _speaks(seeded, lang)
    _published(seeded, base_ref="main")
    before = _spend(seeded)
    assert before[0] >= 1, "control: the rows a review files are counted where they are"

    got = handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    assert got is None, "the job is done: nothing owed, nothing to retry"
    assert [method for method, _, _ in calls] == ["GET", "POST"], "one read, one status, and no comment"
    [(path, body)] = _statuses(calls)
    assert path == f"/repos/acme/widgets/statuses/{_HEAD}"
    assert body == {"state": "success", "context": "diffox", "description": i18n.t("d.base_changed", lang),
                    "target_url": _OWN[1]}
    assert _spend(seeded) == before, "a retarget files no review row and charges nothing"
    assert "its review was made against main and the base is release; the status says so" in capsys.readouterr().err


def test_a_base_changed_back_puts_the_reviews_own_status_back(seeded, monkeypatch, capsys):
    """There and back. Away from `main`, the head says its review was made against the previous base; back on
    `main`, it carries the status that review posted, verbatim, from its row — not one derived again from findings
    and settings that may have moved since. The way back is the other ending that posts, and it owes what the way
    away owes: no review row, no charge, and a journal line that says which ending it was."""
    _published(seeded, base_ref="main")

    away = _wire(monkeypatch, base="release")
    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left="main", base="release")))
    back = _wire(monkeypatch, base="main")
    before = _spend(seeded)
    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left="release", base="main")))

    assert [body["description"] for _, body in _statuses(away)] == [i18n.t("d.base_changed", "en")]
    [(path, body)] = _statuses(back)
    assert path == f"/repos/acme/widgets/statuses/{_HEAD}"
    assert (body["state"], body["context"]) == ("success", "diffox")
    assert (body["description"], body["target_url"]) == _OWN
    assert _spend(seeded) == before, "the way back files no review row and charges nothing either"
    assert "the base is main again, the one its review was made against; its own status is back" in (
        capsys.readouterr().err)


def test_a_base_back_where_the_review_was_made_with_nothing_kept_leaves_the_row(seeded, monkeypatch, capsys):
    """A review published before its status was kept has nothing to put back, and the job says so rather than
    deriving a row this review may never have posted."""
    _published(seeded, base_ref="main", kept=None)
    calls = _wire(monkeypatch, base="main")

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left="release", base="main")))

    assert [method for method, _, _ in calls] == ["GET"], "asked where the pull request stands, and posted nothing"
    assert "no status of its own is kept" in capsys.readouterr().err


def test_a_pull_request_with_no_published_review_asks_github_nothing(seeded, monkeypatch, capsys):
    """Nothing published, nothing to mark: the retarget of a pull request nobody reviewed costs no GitHub call. The
    world is not empty — `seeded` filed a row for this pull request, queued and never run, and a second head's review
    RAN and published nothing (an `abandoned` or `already_paid` ending): reviewed, and still not on the pull request,
    so "published" is the question here and not "reviewed"."""
    calls = _wire(monkeypatch, base="release")
    _completed(seeded, head=_HEAD)
    assert seeded.execute("SELECT count(*) FROM reviews WHERE installation_id = 7 AND repo = 'acme/widgets' "
                          "AND pr = 12").fetchone()[0] >= 2, "control: the pull request has rows, one of them run"

    got = handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    assert got is None
    assert calls == [], "no read and no status for a pull request with nothing published"
    assert "no review of it is published" in capsys.readouterr().err


@pytest.mark.parametrize("own", ["filed", "ran"])
def test_a_head_whose_own_review_is_not_published_says_nothing(seeded, monkeypatch, capsys, own):
    """An older head's review is published, and the head the pull request names now has none of its own on the pull
    request. Either its review is still to come — pushed since, its row filed by the front door, and that review will
    say what it says — or it RAN against `main` and published nothing, so its row in the merge box is not a review's.
    The filed row is what makes "published" the question here and not "is there a row"; the run one, what makes it
    "published" and not "completed"."""
    older = "01d01d00" * 5
    _published(seeded, head=older, base_ref="main")
    if own == "filed":
        records.remember_review(seeded, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    else:
        _completed(seeded, head=_HEAD)
        records.record_base_ref(seeded, _rid(_HEAD), "main")
    calls = _wire(monkeypatch, base="release", head=_HEAD)

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(head=older)))

    assert [method for method, _, _ in calls] == ["GET"], "asked where the pull request stands, and posted nothing"
    assert "carries no published review of its own" in capsys.readouterr().err


def test_the_status_lands_on_the_head_github_names_now_and_not_on_the_one_the_retarget_named(seeded, monkeypatch):
    """The retarget's body names the head it was made on; a push since moved the pull request to `_HEAD`, whose own
    review was made against `main`. The `diffox` row a reader sees is `_HEAD`'s, so the sentence goes there — and the
    head the body named, superseded, gets nothing."""
    older = "01d01d00" * 5
    _published(seeded, base_ref="main")
    calls = _wire(monkeypatch, base="release", head=_HEAD)

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(head=older)))

    [(path, body)] = _statuses(calls)
    assert path == f"/repos/acme/widgets/statuses/{_HEAD}"
    assert body["description"] == i18n.t("d.base_changed", "en")


def test_a_read_that_does_not_reach_github_fails_the_job_so_it_is_tried_again(seeded, monkeypatch):
    """The one read before the status. Refused, the job fails — and is tried again — rather than ending `done`, which
    would leave the review made against the old base standing as the pull request's check until the next push. And
    nothing is posted on the strength of a read that did not happen."""
    _published(seeded, base_ref="main")
    calls = _wire(monkeypatch, base="release", refuse_read=True)

    with pytest.raises(GitHubError):
        handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    assert [method for method, _, _ in calls] == ["GET"], "control: the read was asked, and nothing after it"


@pytest.mark.parametrize("left, moved_to, said", [("main", "release", "base_changed"),
                                                   ("release", "main", "own")])
def test_a_row_from_before_the_base_column_is_read_against_the_base_the_retarget_left(
        seeded, monkeypatch, left, moved_to, said):
    """A row completed before `base_ref` existed names no base, and the one witness of the base it was made against
    is the retarget: the branch it LEFT (`changes.base.ref.from`). GitHub names `release` in both cases. Left `main`
    for `release` — made against `main`, and the head says so. Left `release` for `main` and handled after the pull
    request came back to `release` — made against `release`, the base it is on, and its own status stands. Read as
    the base the event moved TO, both would be wrong; read as unknown, the second would be."""
    _published(seeded, base_ref=None)
    held = seeded.execute("SELECT base_ref FROM reviews WHERE review_id = %s", (_rid(_HEAD),)).fetchone()
    assert held == (None,), "control: the row names no base, as every row from before the column"
    calls = _wire(monkeypatch, base="release")

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left=left, base=moved_to)))

    [(_, body)] = _statuses(calls)
    assert body["description"] == (i18n.t("d.base_changed", "en") if said == "base_changed" else _OWN[0])


def test_a_status_that_does_not_reach_github_fails_the_job_so_it_is_tried_again(seeded, monkeypatch, capsys):
    """The status IS this job, so a refusal is the job failing — raised, as `_say_capped` raises, so the queue tries
    it again. The cause reaches the journal, and the error that becomes `last_error` carries a sentence that was
    looked at: the pull request, never a token."""
    _published(seeded, base_ref="main")
    _wire(monkeypatch, base="release", refuse_status=True)

    with pytest.raises(WorkerError) as caught:
        handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    assert "acme/widgets#12" in str(caught.value) and "ghs_" not in str(caught.value)
    assert "502" in capsys.readouterr().err, "the cause reaches the journal"


def test_a_base_change_that_names_no_pull_request_is_a_worker_error(seeded, monkeypatch):
    """The front door routes only a body `identity.target_of` reads, so this is a row nobody should be able to
    queue — said loudly, and never answered as done."""
    _wire(monkeypatch, base="release")
    with pytest.raises(WorkerError, match="base change"):
        handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=b"{}"))


def test_review_refuses_a_base_change_before_it_spends_anything(seeded, tmp_path):
    """`review_delivery` routes the kind, and `review` is the loud floor under that: a base change that reached it
    would mint a token, clone and pay a model for a head that is already reviewed."""
    def _never(*_a, **_k):
        raise AssertionError("a base change reached a token, a clone or a model")

    with pytest.raises(WorkerError, match="review_delivery"):
        handler.review(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()), settings=_Settings(),
                       google_api_key="k", token_for=_never, workspace=str(tmp_path), run=_never)


def test_a_kind_this_code_does_not_know_is_refused_before_anything_is_spent(seeded, monkeypatch):
    """The rollback this kind taught (`states.KIND_BASE_CHANGED`): a worker meets a row of a kind added after its code,
    `review_delivery` routes it nowhere and hands it to `review()` — which, refusing by a list of the kinds it knew to
    refuse, cloned, reviewed and charged it. `review()` reviews `states.REVIEWED_KINDS` and refuses the rest: no
    GitHub call, no row, no charge, and an error that says why. THE HEAD IS PUBLISHED so that a `review()` that let
    the kind through ends at that row rather than at a clone."""
    calls = _wire(monkeypatch, base="release")
    _published(seeded, base_ref="main")
    before = _spend(seeded)

    with pytest.raises(WorkerError, match="review_delivery"):
        handler.review_delivery(seeded, _Delivery(kind="a_kind_from_a_later_release", body=_retarget()))

    assert calls == [], "nothing was asked of GitHub"
    assert _spend(seeded) == before, "no row was filed and nothing was charged"


class _PastTheGuard(Exception):
    """`review()` let the delivery through: the next thing it does is mint the installation's token."""


@pytest.mark.parametrize("event, kind", [("pull_request", None), ("pull_request", KIND_REVIEW),
                                         ("pull_request", KIND_FOLLOW_HEAD),
                                         ("issue_comment", KIND_MENTION), ("issue_comment", KIND_MENTION_ULTRA)])
def test_the_kinds_review_reviews_get_past_its_guard(seeded, tmp_path, event, kind):
    """The other half of the allowlist. NO KIND AT ALL IS ONE OF THEM: `records.release_waiting` promotes what an
    admission releases without writing a kind, so a guard that refused `None` would refuse every review a waiting
    customer was promised — and no other test sends a row with no kind through `review()`. A follow-up carries the
    id its job is queued under (`identity.follow_up_id`), the one thing `review()` reads before the token."""
    def _token(_installation_id):
        raise _PastTheGuard

    def _never(*_a, **_k):
        raise AssertionError("a clone or a model was reached before the token")

    delivery = _Delivery(event, kind=kind)
    if kind == KIND_FOLLOW_HEAD:
        delivery.delivery_id = identity.follow_up_id(identity.target_from_body(event, delivery.body))
    with pytest.raises(_PastTheGuard):
        handler.review(seeded, delivery, settings=_Settings(), google_api_key="k",
                       token_for=_token, workspace=str(tmp_path), run=_never)


# ---- the row a review keeps ------------------------------------------------------------------------------------------


def test_the_status_a_review_posts_is_the_one_kept_on_its_row(seeded, tmp_path, monkeypatch):
    """One derivation for both: what `_label` posted, from the same two values, is what a base changed back puts
    back."""
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 77,
                  status=lambda target, **kw: rows.append(kw))

    assert got == 77
    final = [row for row in rows if row["state"] == "success"][-1]
    kept = seeded.execute("SELECT status_description, status_url FROM reviews WHERE review_id = %s",
                          (_rid("abc123"),)).fetchone()
    assert kept == (final["description"], final["target_url"])
    assert kept[1].endswith("#issuecomment-77"), "control: the link names the comment the review posted"


def test_the_already_posted_ending_keeps_the_status_it_posts_too(seeded, tmp_path, monkeypatch):
    """The other place the row is written: a delivery whose engine ran and found the comment already posted labels
    the head from what it read. Kept there too, or a base changed back would have nothing to put back for a review
    that ended this way."""
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, existing=lambda *a, **k: 5150,
                  posted=lambda *a, **k: 1, status=lambda target, **kw: rows.append(kw))

    assert got == 5150, "control: this is the already-posted ending"
    final = [row for row in rows if row["state"] == "success"][-1]
    kept = seeded.execute("SELECT status_description, status_url FROM reviews WHERE review_id = %s",
                          (_rid("abc123"),)).fetchone()
    assert kept == (final["description"], final["target_url"])
    assert kept[1].endswith("#issuecomment-5150"), "control: the link names the comment that was already there"


def test_a_status_that_cannot_be_kept_costs_the_review_nothing(seeded, tmp_path, monkeypatch, capsys):
    """The keeping runs on the claim's transaction after the money is spent. A write that fails there must not abort
    it — that would take the published mark and the bill down with it — so it fails under a savepoint of its own and
    reaches the journal."""
    def _aborts(conn, review_id, **_kw):
        conn.execute("SELECT no_such_column FROM reviews")

    monkeypatch.setattr(records, "record_status", _aborts)
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 77,
                  status=lambda *a, **k: None)

    assert got == 77
    assert records.published_comment(seeded, _rid("abc123")) == 77, "the published mark stands, on a live transaction"
    assert "is not kept on review" in capsys.readouterr().err


@pytest.mark.parametrize("description", [None, ""], ids=["none", "empty"])
def test_a_status_kept_says_something(seeded, description):
    """NULL is "nothing kept", and an empty description is that absence spelled as a row — a base changed back
    would post it."""
    _completed(seeded, head=_HEAD)
    with pytest.raises(ValueError):
        records.record_status(seeded, _rid(_HEAD), description=description, target_url=None)
    # POSITIVE CONTROL: a description is kept, and a status with no link keeps none.
    records.record_status(seeded, _rid(_HEAD), description=_OWN[0], target_url=None)
    assert seeded.execute("SELECT status_description, status_url FROM reviews WHERE review_id = %s",
                          (_rid(_HEAD),)).fetchone() == (_OWN[0], None)


def test_keeping_a_status_on_a_row_that_is_not_there_is_an_error(seeded):
    """A status kept nowhere would leave the row it was meant for saying "nothing kept", and a base changed back
    would put nothing back without anybody hearing why. The review that posted it is that row's, so the error says
    the identity drifted."""
    with pytest.raises(records.ReviewRowMissing):
        records.record_status(seeded, _rid("never-filed"), description=_OWN[0], target_url=_OWN[1])
    # POSITIVE CONTROL: the same call on a row that is there keeps both halves.
    _completed(seeded, head=_HEAD)
    records.record_status(seeded, _rid(_HEAD), description=_OWN[0], target_url=_OWN[1])
    assert seeded.execute("SELECT status_description, status_url FROM reviews WHERE review_id = %s",
                          (_rid(_HEAD),)).fetchone() == _OWN


# ---- a review that publishes after its pull request left the base it was made against --------------------------------


def _github_now(*, base: str, head: str = "abc123", draft: "bool | None" = None, opened_by: "str | None" = None):
    """The freshness check before the post, through the real `pulls.moved` (`_review`'s callable `moved_to`): GitHub
    names `head` — the review's own, unmoved — and `base`, which is what the review reads its base from, and the draft
    flag and the author where they are given (`_pull_answer`)."""
    def _request(method, path, *, token=None, body=None, accept=None):
        assert (method, path) == ("GET", "/repos/acme/widgets/pulls/12"), (method, path)
        return 200, _pull_answer(head=head, base=base, draft=draft, opened_by=opened_by)
    return functools.partial(pulls.moved, request=_request)


def _own_descriptions(monkeypatch) -> list:
    """What the review's own derivation answered — the real `review_description`, watched and not replaced — so the
    row a test reads back can be compared with the review's OWN status and not with the sentence posted over it."""
    said: list = []
    real = handler.review_description

    def _watched(*a, **k):
        said.append(real(*a, **k))
        return said[-1]

    monkeypatch.setattr(handler, "review_description", _watched)
    return said


@pytest.mark.parametrize("github_base, lang, said", [("release", "tr", "base_changed"),
                                                      ("release", "en", "base_changed"),
                                                      ("main", "tr", "own")])
def test_a_review_whose_pull_request_left_its_base_before_it_published_says_so(
        seeded, tmp_path, monkeypatch, capsys, github_base, lang, said):
    """Made against `main`, the base its delivery named; by the time it publishes GitHub names `github_base`. A job for
    the retarget that ran before this review published found nothing of it to mark (`states.KIND_BASE_CHANGED`) — so
    the review says it itself, from the answer its freshness check read: the approved sentence in the installation's
    language, still `success` and linked to the comment, while its row keeps the review's OWN status for a base changed
    back, and the base it was made against. The comment is published as it was made. `main` is the control: the base
    did not move, and the row is the review's own."""
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    own = _own_descriptions(monkeypatch)
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 77,
                  status=lambda target, **kw: rows.append(kw), settings=_Settings(default_lang=lang),
                  moved_to=_github_now(base=github_base))

    assert got == 77, "the comment is published as it was made"
    [own_description] = own
    assert own_description != i18n.t("d.base_changed", lang), "control: the review's own row is another sentence"
    final = [row for row in rows if row["state"] == "success"][-1]
    assert final["description"] == (i18n.t("d.base_changed", lang) if said == "base_changed" else own_description)
    assert final["target_url"].endswith("#issuecomment-77"), "still linked to the review it is about"
    kept = seeded.execute("SELECT status_description, status_url, base_ref FROM reviews WHERE review_id = %s",
                          (_rid("abc123"),)).fetchone()
    assert kept == (own_description, final["target_url"], "main"), "its own row, against the base it was made on"
    said_so = "this review was made against main and the pull request's base is release now" in capsys.readouterr().err
    assert said_so == (said == "base_changed"), "the journal says which, and only when it is so"


def test_the_already_posted_ending_says_a_base_left_too(seeded, tmp_path, monkeypatch):
    """The other place the row is written: a delivery that finds its comment already posted labels the head from what
    it read — and a base the pull request left since is said there as well, with the review's own row kept."""
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    own = _own_descriptions(monkeypatch)
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, existing=lambda *a, **k: 5150,
                  posted=lambda *a, **k: 1, status=lambda target, **kw: rows.append(kw),
                  moved_to=_github_now(base="release"))

    assert got == 5150, "control: this is the already-posted ending"
    final = [row for row in rows if row["state"] == "success"][-1]
    assert final["description"] == i18n.t("d.base_changed", "en")
    [own_description] = own
    kept = seeded.execute("SELECT status_description, status_url FROM reviews WHERE review_id = %s",
                          (_rid("abc123"),)).fetchone()
    assert kept == (own_description, final["target_url"]) and kept[1].endswith("#issuecomment-5150")


def test_a_retarget_handled_before_the_review_it_concerns_is_said_by_that_review_and_undone_by_the_next(
        seeded, tmp_path, monkeypatch, capsys):
    """The order the job alone cannot answer: the retarget is handled FIRST — its `edited` delivered before the push it
    followed, or the push waiting out a retry, or an `opened` an admission released after it — so the job meets a pull
    request with nothing published and has nothing to mark. The review then runs against the base its payload names,
    `main`, and publishes after the job is done: it says so itself. Retargeted back to `main`, the next job puts the
    review's own row back, the one the review kept."""
    job = _wire(monkeypatch, base="release", head="abc123")
    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(head="abc123"),
                                              delivery_id="retarget-away"))
    assert job == [], "the job came first, and found nothing published to mark"
    assert "no review of it is published" in capsys.readouterr().err

    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    own = _own_descriptions(monkeypatch)
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 77,
                  status=lambda target, **kw: rows.append(kw), moved_to=_github_now(base="release"))
    assert got == 77
    final = [row for row in rows if row["state"] == "success"][-1]
    assert final["description"] == i18n.t("d.base_changed", "en"), "the review said what the job could not"
    assert job == [], "the review asked GitHub nothing through the job's door"
    [own_description] = own

    # `_review` stubs the handler's `resolved` for a review; the job reads where the pull request stands for real.
    monkeypatch.setattr(handler, "resolved", pulls.resolved)
    back = _wire(monkeypatch, base="main", head="abc123")
    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, delivery_id="retarget-back",
                                              body=_retarget(left="release", base="main", head="abc123")))
    [(path, body)] = _statuses(back)
    assert path == "/repos/acme/widgets/statuses/abc123"
    assert (body["description"], body["target_url"]) == (own_description, final["target_url"])


# ---- the third clause, only where it is so ---------------------------------------------------------------------------

#: THE AUTOMATIC PAUSE AS THE PUSH PATH READS IT: the deployment's ceiling, named and never copied.
_PAUSE = records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS


def _ran_before(conn, n: int) -> None:
    """`n` older heads of the pull request whose reviews RAN — what the ceiling counts — beside `_HEAD`'s own."""
    for i in range(n):
        _completed(conn, head=f"{i + 1:08x}" * 5)


def _reviewed_heads(conn) -> int:
    return len(records.reviewed_heads(conn, installation_id=7, repo="acme/widgets", pr=12))


#: WHO OPENED THE PULL REQUEST, as GitHub names the two kinds of bot an answer carries (the logins
#: `test_a_dependency_bot_waits_for_a_mention.py` read from api.github.com): a dependency bot, whose pushes the router
#: leaves unreviewed, and a coding agent — a `[bot]` login too, and reviewed like a person — as its control.
_BY = {"dependabot's": "dependabot[bot]", "an agent's": "devin-ai-integration[bot]"}


def test_the_two_sentences_are_two():
    """The control every test below leans on: a row compared with the one sentence cannot pass for the other."""
    assert i18n.t("d.base_changed_short", "en") != i18n.t("d.base_changed", "en")


def test_the_two_authors_are_one_bot_the_router_leaves_alone_and_one_it_reviews():
    """The control the authors' worlds below lean on: one login is a dependency bot by the router's own predicate and
    the other is not, though both are `[bot]` logins — so a rule by the suffix would read them alike."""
    assert webhook.is_a_dependency_bot(_BY["dependabot's"]) and not webhook.is_a_dependency_bot(_BY["an agent's"])


@pytest.mark.parametrize("world, short", [("ordinary", False), ("manual mode", True), ("automatic review off", True),
                                          ("one push before the pause", False), ("past the pause", True),
                                          ("draft", True), ("not a draft", False),
                                          ("dependabot's", True), ("an agent's", False)])
def test_the_retargets_row_promises_the_next_push_a_review_only_where_it_gets_one(seeded, monkeypatch, world, short):
    """Every ending of the job that says the base moved, in a world where the next push IS reviewed (the controls:
    an ordinary pull request, one push short of the pause, an answer that says it is not a draft, a pull request an
    agent opened) and in each world where it is KNOWN now that it will not be: the repository in Manual mode, the
    installation's ceiling at zero, the pull request at its pause — counted as the push path counts it, every head that
    ran — a draft, and a dependency bot's pull request, the last two read from the one answer the job already asked
    for. The job is the same in all of them: one read, one status, `success`, linked to the review, and nothing filed
    or charged."""
    _speaks(seeded, "en", manual=world == "manual mode", cap=0 if world == "automatic review off" else None)
    _published(seeded, base_ref="main")
    if world == "one push before the pause":
        _ran_before(seeded, _PAUSE - 2)
        assert _reviewed_heads(seeded) == _PAUSE - 1, "control: one review short of the pause, `_HEAD`'s included"
    if world == "past the pause":
        _ran_before(seeded, _PAUSE - 1)
        assert _reviewed_heads(seeded) == _PAUSE, "control: the pause is reached, `_HEAD`'s review included"
    calls = _wire(monkeypatch, base="release", draft={"draft": True, "not a draft": False}.get(world),
                  opened_by=_BY.get(world))
    before = _spend(seeded)

    assert handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget())) is None

    assert [method for method, _, _ in calls] == ["GET", "POST"], "one read and one status, whichever sentence"
    [(path, body)] = _statuses(calls)
    assert path == f"/repos/acme/widgets/statuses/{_HEAD}"
    assert body == {"state": "success", "context": "diffox", "target_url": _OWN[1],
                    "description": i18n.t("d.base_changed_short" if short else "d.base_changed", "en")}
    assert _spend(seeded) == before, "no review row, no charge"


def test_manual_mode_kept_by_the_repositorys_id_through_a_rename_is_read_by_that_id(seeded, monkeypatch):
    """The repository was put in Manual mode under the name it had then, `acme/old-name`, and its setting is kept by
    its id (`preferences.set_repository`); the retarget names it `acme/widgets` now, with the same id. The push path
    resolves the setting BY THAT ID (`repository_id=target.repository_id`) and refuses the next push, so the row must
    be the short one — asked by the name alone it would read "not in Manual mode" and promise a review that never
    comes. The two controls are the two readings of one setting, by id and by name."""
    _speaks(seeded, "en")
    assert preferences.set_repository(seeded, 7, "acme/old-name",
                                      {"mode": "manual", "product": "inherit"},
                                      repository_id=99)
    assert preferences.resolve(seeded, 7, "acme/widgets", repository_id=99).per_pr_cap == 0, "control: Manual by id"
    assert preferences.resolve(seeded, 7, "acme/widgets").per_pr_cap != 0, "control: not Manual by the name alone"
    _published(seeded, base_ref="main")
    calls = _wire(monkeypatch, base="release")
    body = json.loads(_retarget())
    body["repository"]["id"] = 99
    before = _spend(seeded)

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=json.dumps(body).encode()))

    [(_, posted)] = _statuses(calls)
    assert posted["description"] == i18n.t("d.base_changed_short", "en")
    assert _spend(seeded) == before


@pytest.mark.parametrize("world, short", [("ordinary", False), ("manual mode", True),
                                          ("this review reaches the pause", True), ("draft", True),
                                          ("dependabot's", True), ("an agent's", False)])
def test_a_review_that_publishes_after_its_base_moved_chooses_the_same_way(
        seeded, tmp_path, monkeypatch, world, short):
    """The other writer of the sentence: a review whose pull request left its base before it published says so on
    its own row (`_review_in`), and promises the next push a review by the same rule. In Manual mode, and on a
    dependency bot's pull request, only a mention is reviewed, so the mention is what publishes there; a draft and
    the author are read from the freshness check's own answer. THE PAUSE IS COUNTED AFTER THIS REVIEW: under a
    ceiling of one, the push it reviews is let through — the review runs — and it is that review that leaves the next
    push paused. The ordinary mention and the agent's pull request are the controls, and the row kept is the review's
    own in every world."""
    _speaks(seeded, "tr", manual=world == "manual mode", cap=1 if world == "this review reaches the pause" else None)
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    own = _own_descriptions(monkeypatch)
    rows: list = []
    pushed = world == "this review reaches the pause"
    head = "abc123" if pushed else _RESOLVED_HEAD
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 77,
                  status=lambda target, **kw: rows.append(kw), event="pull_request" if pushed else "issue_comment",
                  moved_to=_github_now(base="release", head=head, draft=True if world == "draft" else None,
                                       opened_by=_BY.get(world)))

    assert got == 77, "control: the review ran and published, so nothing before it refused this push"
    final = [row for row in rows if row["state"] == "success"][-1]
    assert final["description"] == i18n.t("d.base_changed_short" if short else "d.base_changed", "tr")
    assert final["target_url"].endswith("#issuecomment-77")
    [own_description] = own
    kept = seeded.execute("SELECT status_description FROM reviews WHERE review_id = %s", (_rid(head),)).fetchone()
    assert kept == (own_description,), "the row kept for a base changed back is the review's own"


def test_a_read_that_fails_while_the_sentence_is_chosen_costs_the_review_nothing(seeded, tmp_path, monkeypatch,
                                                                                   capsys):
    """The choice reads the database on the claim's transaction after the money is spent. A read that fails there
    must not abort it — that would take the published mark and the bill down with it — so it fails under a savepoint
    of its own, the row says the full sentence it said before the short one existed, and the journal says why."""
    def _aborts(conn, target, **_kw):
        conn.execute("SELECT no_such_column FROM reviews")

    monkeypatch.setattr(handler, "_base_changed_line", _aborts)
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    rows: list = []
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 77,
                  status=lambda target, **kw: rows.append(kw), moved_to=_github_now(base="release"))

    assert got == 77
    assert records.published_comment(seeded, _rid("abc123")) == 77, "the published mark stands, on a live transaction"
    assert [row for row in rows if row["state"] == "success"][-1]["description"] == i18n.t("d.base_changed", "en")
    assert "could not ask whether its next push is reviewed" in capsys.readouterr().err


# ---- a review a command bought of the head ---------------------------------------------------------------------------


def _rows(calls: list) -> list:
    """Each status posted, as the reader sees it beside the merge box: whose row, what it says, where it links."""
    return [(body["context"], body["description"], body.get("target_url")) for _, body in _statuses(calls)]


def test_the_commands_row_is_another_row():
    """The control the tests below lean on: a status posted on the `diffox` row cannot pass for the command's."""
    assert status_context("ultra") != status_context(None) == "diffox"


@pytest.mark.parametrize("manual", [False, True], ids=["full", "short"])
def test_a_commands_review_of_the_head_is_marked_on_its_own_row_and_linked_to_itself(seeded, monkeypatch, manual):
    """Both reviews of the head were made against `main`, and the pull request now merges into `release`. Each row says
    so — the head's own on `diffox`, the command's on its own — with the same choice of sentence, each linked to the
    review it is about, and the job still reads GitHub once and files or charges nothing."""
    _speaks(seeded, "en", manual=manual)
    _published(seeded, base_ref="main")
    _published_ultra(seeded, base_ref="main")
    calls = _wire(monkeypatch, base="release")
    before = _spend(seeded)

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    line = i18n.t("d.base_changed_short" if manual else "d.base_changed", "en")
    assert _rows(calls) == [("diffox", line, _OWN[1]), (status_context("ultra"), line, _ULTRA[1])]
    assert {path for path, _ in _statuses(calls)} == {f"/repos/acme/widgets/statuses/{_HEAD}"}
    assert {body["state"] for _, body in _statuses(calls)} == {"success"}
    assert [method for method, _, _ in calls] == ["GET", "POST", "POST"]
    assert _spend(seeded) == before, "no review row, no charge"


@pytest.mark.parametrize("own", ["no row", "filed, not published"])
def test_a_head_whose_only_published_review_is_a_commands_is_marked(seeded, monkeypatch, own):
    """The command reviewed the head and nothing else has published there — the head's own review was never asked
    for, or is filed and still to come. The command's row says the base moved; the `diffox` row is not this job's,
    because no review of its own stands on it."""
    if own == "filed, not published":
        records.remember_review(seeded, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    _published_ultra(seeded, base_ref="main")
    calls = _wire(monkeypatch, base="release")
    before = _spend(seeded)

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    assert _rows(calls) == [(status_context("ultra"), i18n.t("d.base_changed", "en"), _ULTRA[1])]
    assert _spend(seeded) == before


def test_a_base_changed_back_puts_each_reviews_own_row_back(seeded, monkeypatch):
    """There and back with both reviews: away, both rows say the base moved; back on `main`, each carries the status
    ITS review posted, verbatim, linked to itself — never the other's."""
    _published(seeded, base_ref="main")
    _published_ultra(seeded, base_ref="main")

    away = _wire(monkeypatch, base="release")
    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left="main", base="release")))
    back = _wire(monkeypatch, base="main")
    before = _spend(seeded)
    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left="release", base="main")))

    line = i18n.t("d.base_changed", "en")
    assert _rows(away) == [("diffox", line, _OWN[1]), (status_context("ultra"), line, _ULTRA[1])]
    assert _rows(back) == [("diffox", *_OWN), (status_context("ultra"), *_ULTRA)]
    assert _spend(seeded) == before


@pytest.mark.parametrize("own_base, ultra_base, left, now, own_says, ultra_says", [
    ("main", "release", "main", "release", "moved", "own"),
    ("main", "release", "release", "main", "own", "moved"),
    # A COMMAND'S ROW FROM BEFORE THE COLUMN: read against the base the retarget LEFT, its own witness, not the other's.
    ("release", None, "main", "release", "own", "moved"),
], ids=["own-moved", "command-moved", "command-from-before-the-column"])
def test_each_row_is_decided_by_its_own_reviews_base(seeded, monkeypatch, own_base, ultra_base, left, now,
                                                     own_says, ultra_says):
    """The two reviews of one head were bought apart, and can have been made against two branches: the head's own
    against one, the command's against another. Each row asks its OWN review — so one says the base moved while the
    other keeps its review's own status, whichever way round."""
    _published(seeded, base_ref=own_base)
    _published_ultra(seeded, base_ref=ultra_base)
    calls = _wire(monkeypatch, base=now)
    before = _spend(seeded)

    handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget(left=left, base=now)))

    line = i18n.t("d.base_changed", "en")
    assert _rows(calls) == [("diffox", line if own_says == "moved" else _OWN[0], _OWN[1]),
                            (status_context("ultra"), line if ultra_says == "moved" else _ULTRA[0], _ULTRA[1])]
    assert _spend(seeded) == before


def test_a_row_github_refuses_does_not_keep_the_other_from_being_said(seeded, monkeypatch, capsys):
    """The `diffox` row is refused and the command's is not: the command's row is still said, and THEN the job fails,
    naming the row that did not land, so the queue tries it again — posting the other again on the retry changes
    nothing a reader sees. The refusal is a 502, so the refused row is tried as often as a 5xx is
    (`comment.POST_RETRY_WAITS_S`) before the other is said."""
    _published(seeded, base_ref="main")
    _published_ultra(seeded, base_ref="main")
    calls = _wire(monkeypatch, base="release", refuse_context="diffox")

    with pytest.raises(WorkerError) as caught:
        handler.review_delivery(seeded, _Delivery(kind=KIND_BASE_CHANGED, body=_retarget()))

    assert [context for context, _, _ in _rows(calls)] == (
        ["diffox"] * (1 + len(POST_RETRY_WAITS_S)) + [status_context("ultra")]), "both were tried"
    assert "on diffox did not reach GitHub" in str(caught.value)
    assert f"{status_context('ultra')}: its review was made against main" in capsys.readouterr().err, (
        "the command's row landed, and the journal says so")


# ---- an admission ----------------------------------------------------------------------------------------------------

#: FILE-UNIQUE, for `test_admission_releases_what_waited.py`'s reason: the test database accumulates committed rows.
_INST = 741025


def _refused(conn, delivery_id: str, payload: dict, *, minute: int) -> None:
    conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, body, state, signature_ok, received_at) "
        "VALUES (%s, 'pull_request', %s, %s, %s, true, now() + make_interval(mins => %s))",
        (delivery_id, payload["action"], json.dumps(payload).encode(), STATE_NOT_ALLOWED, minute))


def test_an_admission_releases_the_review_and_not_the_retarget_after_it(db):
    """`release_waiting` reviews the newest delivery of each waiting pull request that the front door would have
    queued as a REVIEW (`webhook.queues_a_review`). A retarget queues work that reviews nothing, and a row released
    with no kind is reviewed — so the `opened` before it is the one released, and the retarget stays where the
    allowlist put it."""
    pull = {"number": 3, "draft": False, "head": {"sha": "c0ffee00" * 5, "repo": {"full_name": "acme/api"}},
            "base": {"ref": "release"}}
    opened = {"action": "opened", "installation": {"id": _INST}, "repository": {"full_name": "acme/api"},
              "pull_request": pull}
    retarget = dict(opened, action="edited", changes={"base": {"ref": {"from": "main"}, "sha": {"from": "0" * 40}}})
    _refused(db, "base-changed-opened", opened, minute=0)
    _refused(db, "base-changed-retarget", retarget, minute=1)

    assert records.release_waiting(db, _INST) == 1
    states = dict(db.execute("SELECT delivery_id, state FROM webhook_deliveries "
                             "WHERE delivery_id LIKE 'base-changed-%'").fetchall())
    assert states == {"base-changed-opened": STATE_PENDING, "base-changed-retarget": STATE_NOT_ALLOWED}
