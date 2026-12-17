"""A release round decides whether its brought pull requests were all reviewed, each at its final head; every release
round lists them, and keeps what it decided and why.

THE DECISION SAID WHETHER THE ROUND WAS CHARGED, until nothing was charged (cleanup 8d of the own-key program): a FREE
round's settlement took a waiver and its page said "not charged" with one fact beside it. Its words stay the record's
(`release_round.FREE`, `CHARGE`), and every round now settles as any review does — at no charge, no ledger line, its
cost on the page. THREE PARTS. The round decides once, before the clone, and carries the decision (`handler._review_in`):
the change sentence is not written, and the release list rides on the report. What decides it
asks GitHub about every brought pull request's final head (`handler._final_head_reviewed`) and reads the release's own
commits at the head the round reviews (`handler._release_commits_covered`). And every release round keeps on its row,
and says in its line, why it decided as it did (`funnel.release_why`, a word of `release_round.WHY`).

The release is real diary rows written through the diary's own writers (`diary_store`) on the round's connection, so the
round's own `release_round.of` reads them; GitHub is a fake that answers per path.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from diffox import pricing
from diffox.service import diary, diary_store, github, handler, records, release_round
from diffox.service.bill import Bill
from diffox.service.comment import summary_markdown
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget
from diffox.service.records import _ReviewKey, completion, review_id_for_delivery
from diffox.service.release_round import Brought, BroughtPull
from tests.service.test_handler import _USAGE, _Settings, _review, seeded  # noqa: F401 - the fixture by name
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")


# --- the settlement ------------------------------------------------------------------------------------------------


def _install(conn, installation_id=42, *, balance=None):
    records.remember_installation(conn, installation_id, account_login="acme", account_id=7)
    if balance is not None:
        ledger_before.credit(conn, installation_id, balance)


def _row(conn, head="abc", installation_id=42):
    return records.remember_review(
        conn, _ReviewKey(installation_id=installation_id, repo="acme/api", pr=7, head_sha=head))


def _engine_only(dollars, calls=20) -> Bill:
    bill = Bill()
    bill.add("engine", dollars, calls)
    return bill


def _settled(conn, rid):
    return conn.execute("SELECT dollars, charged_usd, price_version, funnel->>'waived', "
                        "       (SELECT count(*) FROM balance_events b WHERE b.review_id = r.review_id) "
                        "FROM reviews r WHERE review_id = %s", (rid,)).fetchone()


def test_a_release_round_is_settled_as_any_review(db):
    """No waiver to take: the settlement writes no price and no ledger line, and keeps what the review cost and which
    product ran it. CONTROL: the ledger read counts the account's own credit, so a zero is this review's."""
    _install(db, balance="5.00")
    rid = _row(db)

    got = records.settle_price(db, rid, _engine_only(0.20), book=pricing.NORMAL)

    dollars, charged, version, waived, events = _settled(db, rid)
    assert (Decimal(charged), waived, events) == (Decimal("0"), None, 0)
    assert float(dollars) == pytest.approx(0.20) and version == pricing.NORMAL.tag
    assert got == pricing.Charge(pricing.NORMAL.tag, cost=Decimal("0.20"))
    assert ledger_before.balance(db, 42) == pytest.approx(5.00) and ledger_before.lines(db, 42) == 1


def test_a_charge_an_earlier_attempt_took_stays_when_the_round_is_settled_again(db):
    """A review settled while diffox still charged has its ledger line, and a later settlement keeps that charge: the
    ledger line is the charge (`settle_price`'s own rule), and the row says it was settled again."""
    _install(db, balance="5.00")
    rid = _row(db)
    db.execute("UPDATE reviews SET charged_usd = 0.46, price_version = %s WHERE review_id = %s", (pricing.NORMAL.tag, rid))
    ledger_before.line(db, 42, "-0.46", kind="review", review_id=rid)

    again = records.settle_price(db, rid, _engine_only(0.25), book=pricing.LOOK)

    dollars, charged, version, waived, events = _settled(db, rid)
    assert (Decimal(charged), version, waived, events) == (Decimal("0.46"), pricing.NORMAL.tag, None, 1)
    assert again.tag == pricing.NORMAL.tag and float(dollars) == pytest.approx(0.25), "the cost is still written"
    assert db.execute("SELECT usage->'stages_resettled' FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0] is True


# --- why, on the row -------------------------------------------------------------------------------------------------


def _funnel(conn, rid):
    return conn.execute("SELECT funnel FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]


def test_why_a_release_round_decided_is_kept_through_the_engine_s_complete(db):
    """The reason is written before the engine runs and `complete` replaces the funnel with the engine's: it is carried,
    as the kept decision is, or a release reviewed without a charge would forget why on the row that says so."""
    rid = _row(db)
    records.record_release_why(db, rid, "free")

    records.complete(db, rid, completion(_USAGE))

    funnel = _funnel(db, rid)
    assert "queued" not in funnel, "positive control: the funnel the front door wrote was replaced"
    assert funnel["release_why"] == "free"


def test_a_reason_is_a_word_a_release_round_writes_and_is_merged_beside_the_rest(db):
    rid = _row(db)
    with pytest.raises(ValueError, match="because"):
        records.record_release_why(db, rid, "because")
    records.record_release_why(db, rid, "diary_not_ready")
    records.record_release_why(db, rid, "asked")  # a round decided again names the reason it was decided by now

    funnel = _funnel(db, rid)
    assert (funnel["release_why"], funnel["queued"]) == ("asked", True), "merged: what the front door wrote stays"
    assert "release" not in funnel, "beside the kept decision, and never one: a retry of this row decides afresh"
    with pytest.raises(records.ReviewRowMissing):
        records.record_release_why(db, "no-such-review", "free")


# --- the round -----------------------------------------------------------------------------------------------------

_RID = 6_310_001
_T = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
_HEAD = "abc123"  # the head `seeded` filed the round's row under


def _release_body(*, head_ref="dev", event="pull_request", sha=_HEAD) -> bytes:
    """`dev` into `main` inside `acme/widgets`, at `_HEAD`: a release by the diary's predicate once its branches are
    stored. A reply under a finding carries the same pull request (`MENTION_EVENTS`)."""
    pull = {"number": 12, "title": "Release", "body": None,
            "head": {"sha": sha, "ref": head_ref, "repo": {"full_name": "acme/widgets"}},
            "base": {"ref": "main", "repo": {"full_name": "acme/widgets"}}}
    payload = {"installation": {"id": 7}, "repository": {"id": _RID, "full_name": "acme/widgets"}, "pull_request": pull}
    if event == "pull_request_review_comment":
        payload["comment"] = {"id": 501, "body": "@diffox-ai bir daha bak", "in_reply_to_id": 400}
    return json.dumps(payload).encode()


def _diary(conn, *, reviewed=(True, True), recorded=True):
    """The diary of `acme/widgets`: branches stored, a release pull request merged at T, then pull requests 520 and 521
    merged into `dev` — 521's merge is the head the release names — each with its diary sentence (520's in Turkish,
    521's in English) and a review that ran or not."""
    diary_store.store_branches(conn, installation_id=7, repository_id=_RID, default_branch="main", diary_branch="dev",
                               counted=None)
    diary_store.write_release(conn, installation_id=7, repository_id=_RID, sha="release-519", released_at=_T,
                              pr_number=519, default_branch="main", merged_at=_T)
    for number, sha, at, kind, title, sentence, lang in (
            (520, "m520", _T + timedelta(hours=1), "fix", "fix: invoice date", "Fatura tarihi doğru yazılıyor.", "tr"),
            (521, _HEAD if recorded else "m521", _T + timedelta(hours=2), "feat", "feat: refund button",
             "Adds a refund button to the payment page.", "en")):
        assert diary_store.write_change(conn, diary_store.Change(
            installation_id=7, repository_id=_RID, repo="acme/widgets", sha=sha, branch="dev", kind="pr",
            state="final", source="live", pr_number=number, pending_pr=None, title=title, author_login="ana",
            author_name=None, author_is_bot=False, merged_by_login="lee", occurred_at=at, utc_offset=None,
            files_changed=None, additions=None, deletions=None, paths=None, change_kind=kind, review_id=None))
        assert diary_store.write_summary(conn, diary_store.summary_target(conn, _RID, sha, "pr"), summary=sentence,
                                         kind=kind, lang=lang, model=diary.SUMMARY_MODEL, cost_usd=None) == 1
    for number, ran in zip((520, 521), reviewed):
        # A review that ran is on the pull request, as the box writes one: its summary named and marked posted.
        conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, "
                     "repository_id, comment_id) VALUES (%s, 7, 'acme/widgets', %s, %s, %s::jsonb, %s, %s, %s)",
                     (f"rr-free-{number}", number, f"head-{number}", json.dumps({"posted": True} if ran else {}), ran,
                      _RID, 90_000 + number if ran else None))


def _commit(conn, sha, at):
    """A commit pushed straight to `dev`, as the diary records one before it learns of any pull request."""
    assert diary_store.write_change(conn, diary_store.Change(
        installation_id=7, repository_id=_RID, repo="acme/widgets", sha=sha, branch="dev", kind="commit",
        state="pending", source="live", pr_number=None, pending_pr=None, title="footer tweak", author_login="ana",
        author_name=None, author_is_bot=False, merged_by_login=None, occurred_at=at, utc_offset=None,
        files_changed=None, additions=None, deletions=None, paths=None, change_kind=None, review_id=None))


#: The question as the handler asks it, kept before `_Seen` patches it, for the tests that wire it to a faked GitHub.
_REAL_FINAL_HEAD_REVIEWED = handler._final_head_reviewed


class _Seen:
    """What the round handed the seams this file watches: the settlements (the review each settled), the change
    sentence's start, the questions about the brought pull requests' final heads and about the release's commits, and the
    summary it posted."""

    def __init__(self, monkeypatch, *, covered=True, final=None):
        self.settled: list = []
        self.started: list = []
        self.final_asked: list = []
        self.asked: list = []
        self.posted: list = []
        #: What GitHub answers about the release's commits, read when asked: a test flips it between two attempts.
        self.covered = covered
        #: The brought pull requests whose newest push a review read, `None` for every one of them.
        self.final = final
        real_settle, real_start = records.settle_price, handler._start_change_sentence

        def settle(conn, review_id, bill, *, book):
            self.settled.append(review_id)
            return real_settle(conn, review_id, bill, book=book)

        def start(*a, **k):
            self.started.append(k)
            return real_start(*a, **k)

        def final_head_reviewed(conn, target, number, *, token):
            self.final_asked.append(number)
            return self.final is None or number in self.final

        def asked(target, brought, *, token):
            self.asked.append((target.head_sha, brought))
            return self.covered

        monkeypatch.setattr(records, "settle_price", settle)
        monkeypatch.setattr(handler, "_start_change_sentence", start)
        monkeypatch.setattr(handler, "_final_head_reviewed", final_head_reviewed)
        monkeypatch.setattr(handler, "_release_commits_covered", asked)
        # THE PLACEHOLDER'S SEAMS, as `test_the_block_says_what_is_happening._Round` patches them: the real ones reach
        # GitHub, which this package refuses (`conftest._no_network`), and a refusal the handler absorbs is not a world.
        monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
        monkeypatch.setattr(handler, "delete_comment", lambda target, cid, *, token: None)
        monkeypatch.setattr(handler, "edit_comment", lambda target, cid, body, *, token: None)

    def post(self, target, **k):
        self.posted.append(k)
        self.target = target
        return 4242

    def page(self) -> str:
        """The summary the post would have written, drawn by the real renderer from what the round handed it."""
        asked = inspect.signature(summary_markdown).parameters
        (kept,) = self.posted
        return summary_markdown(self.target, **{k: v for k, v in kept.items() if k in asked})


def _round(conn, tmp_path, monkeypatch, seen, *, body=None, event="pull_request", v2=True):
    settings = _Settings(comment_v2_repos=("acme/widgets",) if v2 else ())
    _review(conn, tmp_path, monkeypatch=monkeypatch, settings=settings, posted=seen.post, event=event, usage=_USAGE,
            kind="review" if event == "pull_request" else "mention",
            body=_release_body(event=event) if body is None else body)
    (report,) = [k["report"] for k in seen.posted]
    return report


def _row_of(conn):
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    return conn.execute("SELECT charged_usd, funnel->>'waived' FROM reviews WHERE review_id = %s", (rid,)).fetchone()


def _free_of_charge(conn) -> bool:
    """The round's row as every settlement leaves it since cleanup 8d: settled at no charge, and no waiver word on it."""
    charged, waived = _row_of(conn)
    return charged is not None and Decimal(charged) == 0 and waived is None


def _decision_of(conn, head=None):
    """What the round decided, as its row keeps it (`records.recorded_release`), or `None` for a round that kept none."""
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head or _HEAD))
    kept = records.recorded_release(conn, rid)
    return None if kept is None else kept["decision"]


def _cost(report) -> str:
    """The figure the page prints for the report's cost, by the renderer's own rule (`summary._cost_figure`)."""
    from diffox.comment import summary  # noqa: PLC0415

    return summary._cost_figure(report["cost_usd"])


def _priced_nothing(report) -> bool:
    """The report a settled round hands its page: its cost, and neither a charge nor a waiver word."""
    return "charged" not in report and "waived" not in report and "cost_usd" in report


def _why_of(conn, rid=None):
    """Why the round's release was decided as it was, as its row keeps it (`funnel.release_why`), or `None`."""
    rid = rid or review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    return conn.execute("SELECT funnel->>'release_why' FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]


def test_a_release_whose_pulls_were_all_reviewed_is_decided_free_and_lists_them(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert len(seen.settled) == 1 and _decision_of(seeded) == release_round.FREE, "one settlement, the decision kept"
    assert seen.started == [], "no sentence is written about a release: its pull requests' own stand in its place"
    assert seen.final_asked == [520, 521], "every brought pull request was asked about at its final head"
    assert [head for head, _ in seen.asked] == [_HEAD], "its commits were read at the head this round reviews"
    assert _priced_nothing(report) and report["cost_usd"] is not None, report
    assert _why_of(seeded) == "free", "why is on the row, through the engine's `complete`"
    # The installation chose no language, so the page speaks the box's English: 521's English sentence, and 520's title
    # in place of its Turkish one.
    assert report["release"] == {"pulls": [{"number": 520, "type": "bugfix", "text": "fix: invoice date"},
                                           {"number": 521, "type": "feature",
                                            "text": "Adds a refund button to the payment page."}],
                                 "more": 0}
    assert report["change_line"]["why_not"] == "release"
    assert _free_of_charge(seeded)
    said = [line for line in capsys.readouterr().err.splitlines() if "is a release" in line]
    assert said == ["diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): free (why=free)"]
    # THE PAGE THE POST WRITES (the installation chose no language, so the box's English): the round's cost where every
    # round prints it, no word of a charge, and the list where what changes stood.
    body = seen.page()
    assert f"**{_cost(report)} · 48s**" in body and "Not charged" not in body and "reviewed on their own" not in body
    assert ("### In this release\n\n- **Bug fix** · #520 · fix: invoice date\n"
            "- **New feature** · #521 · Adds a refund button to the payment page.\n") in body
    assert "Fatura" not in body, "a sentence in another language is never printed"
    assert "### What changes" not in body and "$0.00" not in body


def test_a_release_the_round_decides_to_charge_still_lists_what_it_brings(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=False)

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert len(seen.settled) == 1 and _decision_of(seeded) == release_round.CHARGE and seen.started == []
    assert _priced_nothing(report) and _free_of_charge(seeded), "the decision charges nothing since cleanup 8d"
    assert [p["number"] for p in report["release"]["pulls"]] == [520, 521]
    assert _why_of(seeded) == "not_covered"
    assert ("diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): charge (why=not_covered)"
            in capsys.readouterr().err)


def test_a_round_that_is_not_a_release_is_today_s(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch)

    report = _round(seeded, tmp_path, monkeypatch, seen, body=_release_body(head_ref="feature/refunds"))

    assert len(seen.settled) == 1 and len(seen.started) == 1 and seen.asked == [] and seen.final_asked == []
    assert "release" not in report and _priced_nothing(report) and _decision_of(seeded) is None
    assert "is a release" not in capsys.readouterr().err
    assert _why_of(seeded) is None, "the common case writes nothing"
    assert seeded.execute("SELECT funnel ? 'settled' OR completed FROM reviews WHERE review_id = %s", (
        review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD)),
    )).fetchone() == (True,), "positive control: the round did end on this row"


def _github_names_heads(monkeypatch, heads: dict) -> list:
    """GitHub (faked where the handler's question reads it, `github.request`) naming each pull request's head now:
    `heads` maps a number to its sha, or to the status of a read that fails. Every path asked is kept."""
    asked: list = []

    def answering(method, path, *, token, **_):
        asked.append(path)
        number = int(path.rsplit("/", 1)[1]) if path.startswith("/repos/acme/widgets/pulls/") else None
        if number not in heads:
            raise GitHubError(f"{method} {path} is no question this test answers", status=404)
        if isinstance(heads[number], int):
            raise GitHubError(f"{method} {path} failed ({heads[number]})", status=heads[number])
        return 200, {"number": number, "head": {"sha": heads[number]}}

    monkeypatch.setattr(github, "request", answering)
    return asked


def test_a_release_whose_newest_push_on_one_pull_was_never_reviewed_is_decided_charge(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                                                       capsys):
    """An unreviewed commit inside the release makes it today's round. Both pull requests were reviewed, and 521 was
    pushed again while its automatic pause held, so no review read its final head. The real question, wired: GitHub
    (faked) names 520's reviewed head and a newer one for 521, and the rows answer for each."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    monkeypatch.setattr(handler, "_final_head_reviewed", _REAL_FINAL_HEAD_REVIEWED)
    asked = _github_names_heads(monkeypatch, {520: "head-520", 521: "f" * 40})

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert asked == ["/repos/acme/widgets/pulls/520", "/repos/acme/widgets/pulls/521"]
    assert _decision_of(seeded) == release_round.CHARGE and _priced_nothing(report)
    assert seen.asked == [], "the release's commits are not read once the answer is known"
    assert [p["number"] for p in report["release"]["pulls"]] == [520, 521], "still a release page"
    assert _why_of(seeded) == "final_head_unreviewed"
    assert ("diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): charge (why=final_head_unreviewed)"
            in capsys.readouterr().err)


def test_the_control_both_final_heads_reviewed_is_free_through_the_same_wiring(seeded, tmp_path, monkeypatch):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    monkeypatch.setattr(handler, "_final_head_reviewed", _REAL_FINAL_HEAD_REVIEWED)
    asked = _github_names_heads(monkeypatch, {520: "head-520", 521: "head-521"})

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert asked == ["/repos/acme/widgets/pulls/520", "/repos/acme/widgets/pulls/521"] and len(seen.asked) == 1
    assert _decision_of(seeded) == release_round.FREE and _priced_nothing(report) and _why_of(seeded) == "free"


def test_a_release_github_could_not_read_is_decided_charge_and_its_row_says_so(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """Pull request 521's read fails: nothing says its final head was reviewed and nothing says it was not. The round is
    decided as any, and the row tells that apart from a head that was read and found unreviewed."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    monkeypatch.setattr(handler, "_final_head_reviewed", _REAL_FINAL_HEAD_REVIEWED)
    asked = _github_names_heads(monkeypatch, {520: "head-520", 521: 502})

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert asked == ["/repos/acme/widgets/pulls/520", "/repos/acme/widgets/pulls/521"] and seen.asked == []
    assert _decision_of(seeded) == release_round.CHARGE and _priced_nothing(report)
    assert _why_of(seeded) == "github_unreadable"
    said = capsys.readouterr().err
    assert ("diffox: acme/widgets#12: the release could not be decided (GitHubError: GET /repos/acme/widgets/pulls/521 "
            "failed (502))") in said
    assert "diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): charge (why=github_unreadable)" in said


def test_a_release_that_brings_no_pull_request_is_today_s_round_and_keeps_its_change_line(seeded, tmp_path,  # noqa: F811
                                                                                          monkeypatch, capsys):
    """Direct commits alone: nothing a pull request's review read, so nothing to list. The round is today's: the change
    sentence is written, the report carries no release, and the page draws the change line."""
    diary_store.store_branches(seeded, installation_id=7, repository_id=_RID, default_branch="main", diary_branch="dev",
                               counted=None)
    diary_store.write_release(seeded, installation_id=7, repository_id=_RID, sha="release-519", released_at=_T,
                              pr_number=519, default_branch="main", merged_at=_T)
    _commit(seeded, _HEAD, _T + timedelta(hours=1))
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert len(seen.settled) == 1 and _priced_nothing(report) and "release" not in report
    assert len(seen.started) == 1, "the change sentence is written, as on any round"
    assert seen.final_asked == [] and seen.asked == []
    assert report["change_line"]["why_not"] != "release", "the line is decided as any round's"
    assert "### In this release" not in seen.page()
    assert _why_of(seeded) == "direct_commits"
    assert ("diffox: acme/widgets#12 is a release (brought=0 direct=1 reviewed=0) that brings no pull request: charge "
            "(why=direct_commits)") in capsys.readouterr().err


def test_a_round_somebody_asked_for_is_decided_charge_and_its_commits_are_not_read(seeded, tmp_path, monkeypatch):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen, event="pull_request_review_comment")

    assert _decision_of(seeded) == release_round.CHARGE and seen.asked == [] and _priced_nothing(report)
    assert [p["number"] for p in report["release"]["pulls"]] == [520, 521], "it is still a release page"


def test_one_unreviewed_pull_decides_the_release_charge_without_reading_github(seeded, tmp_path, monkeypatch):  # noqa: F811
    _diary(seeded, reviewed=(True, False))
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert _decision_of(seeded) == release_round.CHARGE and seen.asked == [] and seen.final_asked == []
    assert _priced_nothing(report) and _why_of(seeded) == "unreviewed_pull"


def test_a_release_outside_the_redrawn_page_is_today_s_round(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen, v2=False)

    assert len(seen.settled) == 1 and seen.asked == [] and seen.final_asked == [] and len(seen.started) == 1
    assert "release" not in report and _priced_nothing(report)
    assert ("diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2) on a repository outside the redrawn "
            "page: charge (why=outside_page)") in capsys.readouterr().err
    assert _why_of(seeded) == "outside_page"


def test_a_release_the_diary_cannot_place_yet_says_so_and_is_today_s_round(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _diary(seeded, recorded=False)  # the head the release names is not in the diary yet
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen)

    assert len(seen.settled) == 1 and seen.asked == [] and len(seen.started) == 1 and "release" not in report
    assert ("diffox: acme/widgets#12 is a release and the diary cannot say yet what it brings: charge "
            "(why=diary_not_ready)") in capsys.readouterr().err
    assert _why_of(seeded) == "diary_not_ready", "the reading the defer-once ruling waits on"


# --- every ending that settles ----------------------------------------------------------------------------------------


def test_a_free_round_ending_at_its_own_posted_comment_is_settled_as_the_round_is(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The comment the duplicate guard finds may be an earlier attempt of this round: the round is settled, at no charge,
    and keeps what it decided."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    _review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_Settings(comment_v2_repos=("acme/widgets",)),
            posted=seen.post, usage=_USAGE, body=_release_body(), existing=lambda *a, **k: 5150)
    assert seen.posted == [] and len(seen.settled) == 1 and _free_of_charge(seeded)
    assert _decision_of(seeded) == release_round.FREE


def test_a_free_round_that_fails_after_its_engine_is_still_settled(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The freshness check is GitHub's and it fails, after the engine and before the round's own settlement: the
    `finally` settles the bill as a floor (`stages_partial`, which only it writes), at no charge as every round."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)

    def unreachable(target, **_):
        raise GitHubError(f"GET /repos/{target.repo}/pulls/{target.pr} failed (502)", status=502)

    with pytest.raises(GitHubError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_Settings(comment_v2_repos=("acme/widgets",)),
                posted=seen.post, usage=_USAGE, body=_release_body(), moved_to=unreachable)
    assert seen.posted == [] and len(seen.settled) == 1
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    assert seeded.execute("SELECT usage->'stages_partial' FROM reviews WHERE review_id = %s",
                          (rid,)).fetchone()[0] is True, "positive control: it was the `finally` that settled"
    assert _free_of_charge(seeded)


def test_a_free_round_whose_head_moved_is_settled_as_its_ending_says(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The newer head is a round of its own, and this one is settled at the engine's cost, at no charge (`d.moved` and
    `d.moved_cost` told the reader it was charged until cleanup 8d)."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    with pytest.raises(handler.HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_Settings(comment_v2_repos=("acme/widgets",)),
                posted=seen.post, usage=_USAGE, body=_release_body(), moved_to="f" * 40)
    assert len(seen.settled) == 1 and _free_of_charge(seeded)


# --- one decision per review -----------------------------------------------------------------------------------------


def _attempt(conn, tmp_path, monkeypatch, seen, *, attempts=1, sha=_HEAD, event="pull_request", delivery_id="d1",
             **kw):
    """One handout of the real `review` of the release at `sha`, inside the redrawn page."""
    return _review(conn, tmp_path, monkeypatch=monkeypatch, settings=_Settings(comment_v2_repos=("acme/widgets",)),
                   posted=kw.pop("posted", seen.post), usage=_USAGE, attempts=attempts, event=event,
                   delivery_id=delivery_id, kind="review" if event == "pull_request" else "mention",
                   body=_release_body(event=event, sha=sha), **kw)


def _unreachable(target, **_):
    raise GitHubError(f"GET /repos/{target.repo}/pulls/{target.pr} failed (502)", status=502)


def test_a_retry_takes_the_decision_its_first_attempt_made(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """The first attempt decides free and fails after its engine; by the retry GitHub would say the release is not
    covered. The retry asks nothing and keeps the first attempt's decision: one review, one decision."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    with pytest.raises(GitHubError):
        _attempt(seeded, tmp_path, monkeypatch, seen, moved_to=_unreachable)
    assert len(seen.settled) == 1 and len(seen.asked) == 1 and _decision_of(seeded) == release_round.FREE, \
        "positive control: the first attempt decided free"
    assert seen.final_asked == [520, 521]

    seen.covered, seen.final = False, set()
    _attempt(seeded, tmp_path, monkeypatch, seen, attempts=2)

    assert len(seen.asked) == 1 and seen.final_asked == [520, 521], "the retry read nothing of GitHub"
    assert len(seen.settled) == 2 and _decision_of(seeded) == release_round.FREE and _free_of_charge(seeded)
    assert _why_of(seeded) == "free", "the first attempt's reason, kept through both engines' `complete`"
    (report,) = [k["report"] for k in seen.posted]
    assert _priced_nothing(report) and [p["number"] for p in report["release"]["pulls"]] == [520, 521]
    assert ("diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): free, as an earlier attempt of this "
            "review decided") in capsys.readouterr().err


def test_a_retry_that_finds_its_comment_up_keeps_what_its_first_attempt_decided(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The first attempt settles and its post fails; the retry finds the comment up (the duplicate guard)."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)

    def posted_and_fell_over(*_a, **_k):
        raise RuntimeError("the post fell over")

    with pytest.raises(RuntimeError, match="fell over"):
        _attempt(seeded, tmp_path, monkeypatch, seen, posted=posted_and_fell_over)
    seen.covered = False
    _attempt(seeded, tmp_path, monkeypatch, seen, attempts=2, existing=lambda *a, **k: 5150)

    assert len(seen.settled) == 2 and len(seen.asked) == 1
    assert _decision_of(seeded) == release_round.FREE and _free_of_charge(seeded)


def test_another_head_is_another_review_and_decides_afresh(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    _attempt(seeded, tmp_path, monkeypatch, seen)
    assert _decision_of(seeded) == release_round.FREE, "positive control: the first head's review decided free"
    # Pull request 522 merged into `dev` after it, and the release now names 522's merge.
    assert diary_store.write_change(seeded, diary_store.Change(
        installation_id=7, repository_id=_RID, repo="acme/widgets", sha="def456", branch="dev", kind="pr",
        state="final", source="live", pr_number=522, pending_pr=None, title="fix: totals", author_login="ana",
        author_name=None, author_is_bot=False, merged_by_login="lee", occurred_at=_T + timedelta(hours=3),
        utc_offset=None, files_changed=None, additions=None, deletions=None, paths=None, change_kind="fix",
        review_id=None))
    seeded.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, "
                   "repository_id, comment_id) VALUES ('rr-free-522', 7, 'acme/widgets', 522, 'head-522', %s::jsonb, "
                   "true, %s, 90522)", (json.dumps({"posted": True}), _RID))
    seen.covered = False

    _attempt(seeded, tmp_path, monkeypatch, seen, sha="def456", delivery_id="d2")

    assert len(seen.settled) == 2 and _decision_of(seeded, "def456") == release_round.CHARGE
    assert [head for head, _ in seen.asked] == [_HEAD, "def456"]
    assert seen.final_asked == [520, 521, 520, 521, 522], "the newer head asked about its three afresh"
    assert ("diffox: acme/widgets#12 is a release (brought=3 direct=0 reviewed=3): charge (why=not_covered)"
            in capsys.readouterr().err)


def test_somebody_asking_is_decided_charge_over_a_free_decision_the_review_kept(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A push decided free and failed after its engine; a reply under a finding then asks for the same commit. Asking is
    never decided free (the plan's constraint), so the kept decision is not taken, and the one kept now is the charge —
    a word of the record since cleanup 8d, which charges nothing."""
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)
    with pytest.raises(GitHubError):
        _attempt(seeded, tmp_path, monkeypatch, seen, moved_to=_unreachable)

    _attempt(seeded, tmp_path, monkeypatch, seen, event="pull_request_review_comment", delivery_id="d2")

    assert len(seen.settled) == 2 and len(seen.asked) == 1, "asking reads nothing of GitHub either"
    assert seen.final_asked == [520, 521], "nor about any final head"
    assert _free_of_charge(seeded)
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    assert records.recorded_release(seeded, rid)["decision"] == "charge"
    assert _why_of(seeded) == "asked", "the reason made now, over the one the first attempt kept"


# --- the customer's switch -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("notes", [True, False], ids=["change overview on", "change overview off"])
def test_the_change_overview_switch_governs_the_release_list(notes, seeded, tmp_path, monkeypatch):  # noqa: F811
    """The console's approved help for "Change overview": off, "neither is written". The list is that section's, so it is
    not drawn; the cost is not that section's, and stays."""
    seeded.execute("INSERT INTO installations (installation_id, account_login, status, change_notes) "
                   "VALUES (7, 'acme', 'allowed', %s)", (notes,))
    _diary(seeded)
    seen = _Seen(monkeypatch, covered=True)

    report = _round(seeded, tmp_path, monkeypatch, seen)
    body = seen.page()

    assert f"**{_cost(report)} · 48s**" in body and "Not charged" not in body
    if notes:
        assert [p["number"] for p in report["release"]["pulls"]] == [520, 521] and "### In this release" in body
    else:
        assert report["release"] == {"pulls": [], "more": 2} and report["change_line"]["why_not"] == "turned_off"
        assert "### In this release" not in body and "#520" not in body and "### What changes" not in body


# --- what may fail -------------------------------------------------------------------------------------------------


_RELEASE = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD, base_ref="main", head_ref="dev",
                        cross_repository=False, repository_id=_RID)


def _answer(answer):
    """A question's seam: it answers `answer`, or what a callable `answer` says of the question's last argument (the
    pull request's number, the `Brought`), or raises `answer` when it is an exception."""
    def ask(*args, **_):
        if isinstance(answer, Exception):
            raise answer
        return answer(args[-1]) if callable(answer) else answer
    return ask


def _decide(conn, monkeypatch, *, covered=True, final=True, asked_for=False, v2=True, target=_RELEASE):
    """`_release_round` on its own, for the release `_diary` writes, with the review's row filed and GitHub answering:
    `final` for each brought pull request's final head (a value, a callable of its number, or an exception it raises),
    `covered` for the release's commits."""
    rid = records.remember_review(conn, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    monkeypatch.setattr(handler, "_final_head_reviewed", _answer(final))
    monkeypatch.setattr(handler, "_release_commits_covered", _answer(covered))
    got = handler._release_round(conn, target, review_id=rid, asked_for=asked_for, token="t", lang="en",
                                 settings=_Settings(comment_v2_repos=("acme/widgets",) if v2 else ()))
    return got, rid


def _one_pull(conn):
    """A release that brings pull request 520 alone, merged into `dev` at the head the release names, its review run to
    its end."""
    diary_store.store_branches(conn, installation_id=7, repository_id=_RID, default_branch="main", diary_branch="dev",
                               counted=None)
    diary_store.write_release(conn, installation_id=7, repository_id=_RID, sha="release-519", released_at=_T,
                              pr_number=519, default_branch="main", merged_at=_T)
    assert diary_store.write_change(conn, diary_store.Change(
        installation_id=7, repository_id=_RID, repo="acme/widgets", sha=_HEAD, branch="dev", kind="pr",
        state="final", source="live", pr_number=520, pending_pr=None, title="fix: invoice date", author_login="ana",
        author_name=None, author_is_bot=False, merged_by_login="lee", occurred_at=_T + timedelta(hours=1),
        utc_offset=None, files_changed=None, additions=None, deletions=None, paths=None, change_kind="fix",
        review_id=None))
    conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, "
                 "repository_id, comment_id) VALUES ('rr-free-520', 7, 'acme/widgets', 520, 'head-520', %s::jsonb, "
                 "true, %s, 90520)", (json.dumps({"posted": True}), _RID))


def _branches_and_marker(conn, *, merged_at=_T):
    diary_store.store_branches(conn, installation_id=7, repository_id=_RID, default_branch="main", diary_branch="dev",
                               counted=None)
    diary_store.write_release(conn, installation_id=7, repository_id=_RID, sha="release-519", released_at=merged_at,
                              pr_number=519, default_branch="main", merged_at=merged_at)


def _with_a_direct_commit(conn):
    _diary(conn)
    _commit(conn, "c1", _T + timedelta(hours=3))


def _direct_commits_alone(conn):
    _branches_and_marker(conn)
    _commit(conn, _HEAD, _T + timedelta(hours=1))


def _the_head_came_before_the_last_release(conn):
    """The release names a head the diary recorded before the last release pull request merged: nothing came after."""
    _branches_and_marker(conn, merged_at=_T + timedelta(hours=2))
    _commit(conn, _HEAD, _T + timedelta(hours=1))


def _unreadable_placement(monkeypatch, conn):
    monkeypatch.setattr(handler.release_round, "placed", _failing_sql(conn))


#: Every reason a release round writes (`release_round.WHY`), each from the world that makes it: the diary as written,
#: what is decided, what GitHub answers, and what the round itself is.
_REASONS = {
    "free": dict(),
    "skip": dict(diary=_one_pull, decision="skip"),
    "asked": dict(asked_for=True, decision="charge"),
    "direct_commits": dict(diary=_with_a_direct_commit, decision="charge"),
    "unreviewed_pull": dict(diary=lambda conn: _diary(conn, reviewed=(True, False)), decision="charge"),
    "final_head_unreviewed": dict(final=lambda number: number == 520, decision="charge"),
    "not_covered": dict(covered=False, decision="charge"),
    "github_unreadable": dict(final=GitHubError("GET /repos/acme/widgets/pulls/520 failed (502)", status=502),
                              decision="charge"),
    "outside_page": dict(v2=False, listed=False),
    "diary_not_ready": dict(diary=lambda conn: _diary(conn, recorded=False), listed=False),
    "diary_unreadable": dict(broken=_unreadable_placement, listed=False),
    "nothing_brought": dict(diary=_the_head_came_before_the_last_release, listed=False),
}


def test_every_reason_is_one_a_release_round_writes():
    """The positive control of the table below: it covers every reason there is, and only those. `direct_commits` is
    also what a release of direct commits alone writes, tested after it."""
    assert set(_REASONS) == set(release_round.WHY)


@pytest.mark.parametrize("why", sorted(_REASONS))
def test_a_release_round_keeps_why_it_decided_on_its_row_and_says_it(why, db, monkeypatch, capsys):
    case = _REASONS[why]
    case.get("diary", _diary)(db)
    if "broken" in case:
        case["broken"](monkeypatch, db)

    (listed, decision), rid = _decide(db, monkeypatch, covered=case.get("covered", True),
                                      final=case.get("final", True), asked_for=case.get("asked_for", False),
                                      v2=case.get("v2", True))

    assert _why_of(db, rid) == why
    assert decision == case.get("decision", "free" if case.get("listed", True) else "charge")
    assert (listed is None) == (case.get("listed", True) is False), "a release it cannot list is today's round"
    said = capsys.readouterr().err
    assert f"(why={why})" in said and "acme/widgets#12" in said
    assert db.execute("SELECT 1").fetchone() == (1,), "the round's transaction goes on"


def test_a_release_that_brings_direct_commits_alone_keeps_its_reason_and_lists_nothing(db, monkeypatch, capsys):
    _direct_commits_alone(db)

    (listed, decision), rid = _decide(db, monkeypatch)

    assert (listed, decision, _why_of(db, rid)) == (None, "charge", "direct_commits")
    assert records.recorded_release(db, rid) is None, "nothing is kept: a retry places it afresh"
    assert ("diffox: acme/widgets#12 is a release (brought=0 direct=1 reviewed=0) that brings no pull request: charge "
            "(why=direct_commits)") in capsys.readouterr().err


def test_a_round_that_is_no_release_keeps_no_reason(db, monkeypatch, capsys):
    _diary(db)

    (listed, decision), rid = _decide(db, monkeypatch, target=dataclasses.replace(_RELEASE, head_ref="feature/refunds"))

    assert (listed, decision) == (None, "charge")
    assert db.execute("SELECT funnel ? 'release_why', funnel ? 'release' FROM reviews WHERE review_id = %s",
                      (rid,)).fetchone() == (False, False)
    assert "release" not in capsys.readouterr().err
    assert _decide(db, monkeypatch)[0][1] == "free", "the control: the same diary, at the release's own branches"


def test_a_reason_that_cannot_be_kept_is_said_and_the_round_goes_on(db, monkeypatch, capsys):
    _diary(db)
    monkeypatch.setattr(records, "record_release_why", _failing_sql(db))

    (_listed, decision), rid = _decide(db, monkeypatch)

    assert decision == "free" and db.execute("SELECT 1").fetchone() == (1,)
    assert records.recorded_release(db, rid)["decision"] == "free", "the decision is kept all the same"
    said = capsys.readouterr().err
    assert "diffox: acme/widgets#12: why the release was decided (free) could not be kept on the review" in said
    assert "acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): free (why=free)" in said


def _failing_sql(conn):
    def broken(*_a, **_k):
        conn.execute("SELECT 1/0")
    return broken


def test_a_diary_that_cannot_be_read_is_today_s_round_and_the_round_goes_on(db, monkeypatch, capsys):
    _diary(db)
    monkeypatch.setattr(handler.release_round, "placed", _failing_sql(db))

    (listed, decision), _rid = _decide(db, monkeypatch)

    assert (listed, decision) == (None, "charge")
    assert db.execute("SELECT 1").fetchone() == (1,), "the savepoint: the round's transaction is still usable"
    said = capsys.readouterr().err
    assert "diffox: acme/widgets#12: whether this round is a release could not be read (DivisionByZero" in said


def test_a_decision_that_raises_is_a_charge_and_is_said(db, monkeypatch, capsys):
    _diary(db)

    def raising(*_a, **_k):
        raise RuntimeError("no answer")

    monkeypatch.setattr(handler.release_round, "decide", raising)

    (listed, decision), rid = _decide(db, monkeypatch)

    assert decision == "charge" and [p["number"] for p in listed["pulls"]] == [520, 521], "still a release page"
    said = capsys.readouterr().err
    assert "diffox: acme/widgets#12: the release could not be decided (RuntimeError: no answer)" in said
    assert "diffox: acme/widgets#12 is a release (brought=2 direct=0 reviewed=2): charge (why=github_unreadable)" in said
    assert records.recorded_release(db, rid)["decision"] == "charge", "and the charge is what is kept"
    assert _why_of(db, rid) == "github_unreadable", "its questions are GitHub's reads, and one of them failed"


def test_a_kept_decision_that_cannot_be_read_is_made_again(db, monkeypatch, capsys):
    _diary(db)
    monkeypatch.setattr(records, "recorded_release", _failing_sql(db))

    (_listed, decision), _rid = _decide(db, monkeypatch)

    assert decision == "free" and db.execute("SELECT 1").fetchone() == (1,)
    assert "diffox: acme/widgets#12: the release decision this review kept could not be read" in capsys.readouterr().err


def test_a_kept_decision_of_a_shape_this_code_does_not_know_is_made_again(db, monkeypatch, capsys):
    _diary(db)
    rid = records.remember_review(db, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    records.record_release(db, rid, {"decision": "maybe", "pulls": []})

    (listed, decision), _rid = _decide(db, monkeypatch)

    assert decision == "free" and [p["number"] for p in listed["pulls"]] == [520, 521]
    assert "as an earlier attempt" not in capsys.readouterr().err
    assert records.recorded_release(db, rid)["decision"] == "free", "and the decision made now is the one kept"


def test_a_decision_that_cannot_be_kept_holds_for_this_attempt(db, monkeypatch, capsys):
    _diary(db)
    monkeypatch.setattr(records, "record_release", _failing_sql(db))

    (_listed, decision), rid = _decide(db, monkeypatch)

    assert decision == "free" and db.execute("SELECT 1").fetchone() == (1,)
    assert "diffox: acme/widgets#12: the release decision could not be kept on the review" in capsys.readouterr().err
    assert db.execute("SELECT funnel ? 'release' FROM reviews WHERE review_id = %s", (rid,)).fetchone() == (False,)
    assert _why_of(db, rid) == "free", "why is its own write, beside the decision and not inside it"


def test_a_release_round_reads_the_stored_branches_once(db, monkeypatch):
    _diary(db)
    real, reads = diary_store.stored_branches, []

    def counted(conn, repository_id):
        reads.append(repository_id)
        return real(conn, repository_id)

    monkeypatch.setattr(diary_store, "stored_branches", counted)

    (_listed, decision), _rid = _decide(db, monkeypatch)

    assert decision == "free" and reads == [_RID]


# --- the release's own commits -------------------------------------------------------------------------------------


_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="h" * 40, base_ref="main",
                       head_ref="dev", cross_repository=False, repository_id=_RID)
_COMPARE = f"/repos/acme/widgets/compare/main...{'h' * 40}"


def _pull(number, sha) -> BroughtPull:
    return BroughtPull(number=number, sha=sha, kind="feat", summary=None, summary_lang=None, title=None, reviewed=True)


class _GitHub:
    """GitHub answering the comparison, a page at a time, and each pull request's commits; every path asked is kept."""

    def __init__(self, compared, *, pulls=None, total=None, fail=None):
        self.compared, self.pulls, self.fail = list(compared), pulls or {}, fail
        self.total = len(self.compared) if total is None else total
        self.asked: list = []

    def __call__(self, method, path, *, token, **_):
        assert (method, token) == ("GET", "ghs-t")
        self.asked.append(path)
        base, _, query = path.partition("?")
        params = dict(part.split("=") for part in query.split("&"))
        page, per = int(params["page"]), int(params["per_page"])
        if self.fail is not None and base == self.fail:
            raise GitHubError(f"GET {base} failed (502)", status=502)
        if base == _COMPARE:
            shas = self.compared[(page - 1) * per:page * per]
            return 200, {"total_commits": self.total, "commits": [{"sha": sha} for sha in shas]}
        number = int(base.split("/")[-2])
        shas = self.pulls[number][(page - 1) * per:page * per]
        return 200, {"items": [{"sha": sha} for sha in shas]}


def _covered(gh, *pulls) -> bool:
    return handler._release_commits_covered(_TARGET, Brought(pulls=tuple(pulls), direct_commits=0), token="ghs-t",
                                            request=gh)


def test_squash_merged_pulls_are_their_own_commits_and_nothing_more_is_read():
    gh = _GitHub(["s520", "s521"])
    assert _covered(gh, _pull(520, "s520"), _pull(521, "s521")) is True
    assert gh.asked == [f"{_COMPARE}?per_page=100&page=1"], "the comparison answered it: no pull request was listed"


def test_a_merged_pulls_commits_are_its_own_and_are_read_when_they_are_in_the_release():
    gh = _GitHub(["a1", "a2", "m520", "b1", "m521"], pulls={520: ["a1", "a2"], 521: ["b1"]})
    assert _covered(gh, _pull(520, "m520"), _pull(521, "m521")) is True
    assert [p.partition("?")[0] for p in gh.asked[1:]] == ["/repos/acme/widgets/pulls/520/commits",
                                                            "/repos/acme/widgets/pulls/521/commits"]


def test_a_commit_of_the_release_that_no_pull_brought_is_not_covered():
    """A commit pushed straight to the branch, or a rebase merge's rewritten one: nobody's review read it."""
    gh = _GitHub(["s520", "x9", "s521"], pulls={520: ["a1"], 521: ["b1"]})
    assert _covered(gh, _pull(520, "s520"), _pull(521, "s521")) is False


def test_a_pull_recorded_after_this_head_is_not_in_this_release():
    """The diary records pull request 522 after the round's head: a stale round cannot be made free by a newer pull."""
    gh = _GitHub(["s520", "s521"])
    assert _covered(gh, _pull(520, "s520"), _pull(521, "s521"), _pull(522, "s522")) is False


def test_a_comparison_of_250_commits_or_more_is_not_read_as_whole():
    """GitHub lists no more than 250 commits of a comparison, so at 250 the list may be cut: refused on its total, before a
    second page, even when every page it would give is whole and every commit a brought pull request's."""
    shas = [f"s{i}" for i in range(250)]
    pulls = [_pull(i, sha) for i, sha in enumerate(shas, start=1000)]
    gh = _GitHub(shas)
    assert _covered(gh, *pulls) is False
    assert len(gh.asked) == 1
    assert _covered(_GitHub(shas[:249]), *pulls[:249]) is True, "the control: 249 commits are read whole"


def test_a_comparison_longer_than_a_page_is_read_to_its_end():
    shas = [f"s{i}" for i in range(130)]
    gh = _GitHub(shas)
    assert _covered(gh, *[_pull(i, sha) for i, sha in enumerate(shas, start=1000)]) is True
    assert gh.asked == [f"{_COMPARE}?per_page=100&page=1", f"{_COMPARE}?per_page=100&page=2"]
    short = _GitHub(shas, total=131)  # GitHub promised one more than it gave: a set that is not whole is no answer
    with pytest.raises(GitHubError, match="130 of the 131"):
        _covered(short, *[_pull(i, sha) for i, sha in enumerate(shas, start=1000)])


def test_a_pull_request_longer_than_a_page_is_read_to_its_end():
    own = [f"c{i}" for i in range(130)]
    gh = _GitHub([*own, "m520"], pulls={520: own})
    assert _covered(gh, _pull(520, "m520")) is True
    assert [p for p in gh.asked if "/pulls/" in p] == ["/repos/acme/widgets/pulls/520/commits?per_page=100&page=1",
                                                        "/repos/acme/widgets/pulls/520/commits?per_page=100&page=2"]


@pytest.mark.parametrize("fail", [_COMPARE, "/repos/acme/widgets/pulls/520/commits"])
def test_a_read_that_fails_reaches_the_round_which_says_github_could_not_be_read(fail):
    """Not `False`: "not covered" is an answer GitHub gave, and an unread release is a different reason on the row
    (`github_unreadable`, which `_release_round` writes for a question that raised)."""
    gh = _GitHub(["a1", "m520"], pulls={520: ["a1"]}, fail=fail)
    with pytest.raises(GitHubError):
        _covered(gh, _pull(520, "m520"))
    assert _covered(_GitHub(["a1", "m520"], pulls={520: ["a1"]}), _pull(520, "m520")) is True  # the control
