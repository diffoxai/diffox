"""A release that brings one pull request, reviewed at its final head, is not reviewed again.

THE RELEASE IS THAT REVIEW'S CODE (`service/release_round.SKIP`): one pull request merged into the diary branch since the last
release, whose own review ran to its end at the head GitHub names for it now, and no commit beside it. The round ends right
after its decision — before the balance gate, before anything is cloned — with a short page in the pull request's summary,
the status `Daha önce incelendi: …` naming pull request 518, the settlement `already_reviewed`, and no price.

FOUR HALVES. The round (`handler._review_in`, `_release_seen`), through the real `review` with the release as real diary rows
and the page drawn by the real publisher, whose transport alone is faked. The question about the brought pull request's final
head (`handler._final_head_reviewed`), against real rows and a fake GitHub. The page (`comment/page.release_seen`). And the
settlement's word where the console reads the closed vocabulary.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from diffox.comment import i18n, images, page, summary
from diffox.comment.summary import MARKER, head_sha_of
from diffox.service import console_reviews, diary, diary_store, github, handler, language, records
from diffox.service.comment import Living, post_review
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service.test_handler import _USAGE, _Settings, _review, seeded  # noqa: F401 - the fixture by name

pytestmark = pytest.mark.usefixtures("_database_gate", "operator_key")

_RID = 6_310_003
_T = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
_HEAD = "abc123"  # the head `seeded` filed the round's row under
_FINAL = "f518" * 10  # the head GitHub names for pull request 518 now, and the one its review ran at
ROOT = "https://diffox.example"


def _release_body(*, event="pull_request", sha=_HEAD) -> bytes:
    """`dev` into `main` inside `acme/widgets`, at `_HEAD`: a release by the diary's predicate once its branches are
    stored. A reply under a finding carries the same pull request (`MENTION_EVENTS`): somebody asking."""
    pull = {"number": 12, "title": "Release", "body": None,
            "head": {"sha": sha, "ref": "dev", "repo": {"full_name": "acme/widgets"}},
            "base": {"ref": "main", "repo": {"full_name": "acme/widgets"}}}
    payload = {"installation": {"id": 7}, "repository": {"id": _RID, "full_name": "acme/widgets"}, "pull_request": pull}
    if event == "pull_request_review_comment":
        payload["comment"] = {"id": 501, "body": "@diffox-ai bir daha bak", "in_reply_to_id": 400}
    return json.dumps(payload).encode()


def _diary(conn, *, reviewed=True):
    """The diary of `acme/widgets`: branches stored, a release pull request merged at T, then pull request 518 merged
    into `dev` — its merge is the head the release names — with its Turkish sentence, and a review of 518 at `_FINAL`
    that ran to its end, or did not."""
    diary_store.store_branches(conn, installation_id=7, repository_id=_RID, default_branch="main", diary_branch="dev",
                               counted=None)
    diary_store.write_release(conn, installation_id=7, repository_id=_RID, sha="release-517", released_at=_T,
                              pr_number=517, default_branch="main", merged_at=_T)
    assert diary_store.write_change(conn, diary_store.Change(
        installation_id=7, repository_id=_RID, repo="acme/widgets", sha=_HEAD, branch="dev", kind="pr", state="final",
        source="live", pr_number=518, pending_pr=None, title="fix: invoice date", author_login="ana", author_name=None,
        author_is_bot=False, merged_by_login="lee", occurred_at=_T + timedelta(hours=1), utc_offset=None,
        files_changed=None, additions=None, deletions=None, paths=None, change_kind="fix", review_id=None))
    assert diary_store.write_summary(conn, diary_store.summary_target(conn, _RID, _HEAD, "pr"),
                                     summary="Fatura tarihi doğru yazılıyor.", kind="fix", lang="tr",
                                     model=diary.SUMMARY_MODEL, cost_usd=None) == 1
    # A review that ran is on the pull request, as the box writes one: its summary named and marked posted.
    conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, repository_id, "
                 "comment_id) VALUES ('rr-seen-518', 7, 'acme/widgets', 518, %s, %s::jsonb, %s, %s, %s)",
                 (_FINAL, json.dumps({"posted": True} if reviewed else {}), reviewed, _RID,
                  90_518 if reviewed else None))


def _installed(conn, *, status="allowed", notes=None):
    """A Turkish installation, on the round's own connection so `seeded`'s rollback removes it."""
    conn.execute("INSERT INTO installations (installation_id, account_login, status, lang, change_notes) "
                 "VALUES (7, 'acme', %s, 'tr', %s)", (status, notes))


class _Watch:
    """What the round handed the seams this file watches: every review it settled, the questions about pull request
    518's final head, the status rows, the folds, and the page it posted — drawn by the REAL publisher (`post_review`),
    whose transport alone is faked, so a keyword it does not take fails here as it would on the box."""

    def __init__(self, monkeypatch, *, final=True, covered=True):
        self.priced: list = []
        self.final_asked: list = []
        self.statuses: list = []
        self.posted: list = []
        self.sent: list = []
        self.folded: list = []
        #: What the questions answer, read when asked: a test flips them between two attempts.
        self.final, self.covered = final, covered
        real_settle_price = records.settle_price

        def settle_price(conn, review_id, bill, *, book):
            self.priced.append(review_id)
            return real_settle_price(conn, review_id, bill, book=book)

        def final_head_reviewed(conn, target, number, *, token):
            self.final_asked.append(number)
            return self.final

        monkeypatch.setattr(records, "settle_price", settle_price)
        monkeypatch.setattr(handler, "_final_head_reviewed", final_head_reviewed)
        monkeypatch.setattr(handler, "_release_commits_covered", lambda target, brought, *, token: self.covered)
        # THE PLACEHOLDER'S SEAMS, as `test_release_round_is_free._Seen` patches them, for the rounds that do run.
        monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
        monkeypatch.setattr(handler, "delete_comment", lambda target, cid, *, token: None)
        monkeypatch.setattr(handler, "edit_comment", lambda target, cid, body, *, token: None)
        monkeypatch.setattr(handler, "retire_placeholder", lambda target, placeholder, living, *, token: living)
        monkeypatch.setattr(handler, "_start_change_sentence", lambda *a, **k: None)

    def post(self, target, **k):
        self.posted.append(k)

        def request(method, path, *, token, body=None, **_):
            self.sent.append((method, path, body["body"]))
            return 201, {"id": 4242}

        return post_review(target, request=request, **k)

    def status(self, target, **k):
        self.statuses.append(k)

    def supersede(self, target, **k):
        self.folded.append(k)
        return 0

    def page(self) -> str:
        (sent,) = self.sent
        return sent[2]


def _round(conn, tmp_path, monkeypatch, watch, *, event="pull_request", v2=True, ultra=False, order=None, sha=_HEAD,
           **kw):
    settings = _Settings(comment_v2_repos=("acme/widgets",) if v2 else (), ultra_selectable=ultra)
    return _review(conn, tmp_path, monkeypatch=monkeypatch, settings=settings, posted=watch.post, status=watch.status,
                   supersede=watch.supersede, event=event, usage=_USAGE,
                   kind="review" if event == "pull_request" else "mention", body=_release_body(event=event, sha=sha),
                   order=order, **kw)


def _rid(head=_HEAD):
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))


def _row(conn, head=_HEAD):
    return conn.execute("SELECT funnel->>'settled', completed, charged_usd, comment_id, funnel->'release'->>'decision', "
                        "       (SELECT count(*) FROM balance_events b WHERE b.review_id = r.review_id) "
                        "FROM reviews r WHERE review_id = %s", (_rid(head),)).fetchone()


def _confirms(*ids):
    """`comment.living_summary` as the page answers it for comments of ours: confirmed for `ids`, `None` for any other."""
    return lambda target, named, **_: Living(named, stand_down=False) if named in ids else None


_SENTENCE = ("Bu sürüm tek bir değişiklik getiriyor: #518. O değişiklik kendi PR'ında incelendi; aynı kod yeniden "
             "incelenmedi.")


# --- the round -------------------------------------------------------------------------------------------------------


def test_a_release_that_brings_one_reviewed_pull_request_is_not_reviewed_again(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []

    posted = _round(seeded, tmp_path, monkeypatch, watch, order=order)

    assert order == [], "nothing was cloned, prepared or reviewed"
    assert watch.priced == [], "no price is settled: nothing ran"
    assert watch.final_asked == [518], "the one pull request's final head was asked about"
    settled, completed, charged, comment_id, decision, events = _row(seeded)
    assert (settled, completed, charged, events) == ("already_reviewed", False, None, 0)
    assert decision == "skip", "the decision is kept on the row, so a retry takes it"
    assert seeded.execute("SELECT funnel->>'release_why' FROM reviews WHERE review_id = %s",
                          (_rid(),)).fetchone() == ("skip",), "and why, beside it"
    assert comment_id is None, "`comment_id` is a later attempt's placeholder: a round asked for on this commit takes its own"
    assert records.release_page(seeded, _rid()) == 4242, "the page is named beside the decision, as the summary"
    # THE PAGE, written by the summary's own path: no summary on the pull request yet, so a comment of its own.
    assert posted == 4242 and [(m, p) for m, p, _ in watch.sent] == [("POST", "/repos/acme/widgets/issues/12/comments")]
    (sent,) = watch.posted
    assert sent["edit_id"] is None and sent["report"]["release_seen"] == 518
    body = watch.page()
    assert body.startswith(MARKER) and "\n### Daha önce incelendi\n" in body and f"\n{_SENTENCE}\n" in body
    assert "Ücret alınmadı" not in body, "nothing is charged, so the page says nothing of it (cleanup 8d)"
    assert "### Bu sürümde\n\n- **Hata düzeltmesi** · #518 · Fatura tarihi doğru yazılıyor.\n" in body
    assert "### Komutlar" in body and "<!-- diffox:cmd=review -->" in body
    assert "<!-- diffox:cmd=ultra -->" not in body, "this box serves no ultra, so no round offers it"
    assert "$" not in body and "İnceleme bilgisi" not in body
    # THE STATUS, linked to the page, and the folds beneath it.
    assert watch.statuses[-1] == {"token": "ghs_for_7", "state": "success", "description": "Daha önce incelendi: #518",
                                  "target_url": "https://github.com/acme/widgets/pull/12#issuecomment-4242"}
    assert [k["keep_id"] for k in watch.folded] == [4242]
    # ONE JOURNAL LINE names the pull request and the one it brings.
    said = [line for line in capsys.readouterr().err.splitlines() if "acme/widgets#12" in line and "#518" in line]
    assert len(said) == 1, said


def test_the_page_is_written_into_the_pull_requests_summary_when_it_has_one(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """An earlier round of the release published its summary in comment 5150 and the page confirms it: the skip writes
    there, as a later round does, and never a second comment beside it."""
    _installed(seeded)
    _diary(seeded)
    seeded.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, comment_id, "
                   "repository_id) VALUES ('rr-seen-before', 7, 'acme/widgets', 12, 'f00d', '{\"posted\": true}'::jsonb, "
                   "true, 5150, %s)", (_RID,))
    watch = _Watch(monkeypatch)

    posted = _round(seeded, tmp_path, monkeypatch, watch,
                    living=lambda target, named, **_: Living(named, stand_down=False) if named == 5150 else None)

    assert posted == 5150 and [(m, p) for m, p, _ in watch.sent] == [("PATCH", "/repos/acme/widgets/issues/comments/5150")]
    assert watch.statuses[-1]["target_url"] == "https://github.com/acme/widgets/pull/12#issuecomment-5150"
    assert _row(seeded)[3] is None and records.release_page(seeded, _rid()) == 5150, "the page is where it went"
    assert "summary comment 5150" in capsys.readouterr().err


def test_the_page_stands_down_over_the_review_a_command_bought_of_this_commit(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """`@diffoxai ultra review` bought a review of this very commit and its summary stands (`Living.stand_down`): the
    commit's own round writes nothing over it, as a reviewed round does not — and still ends as not reviewed again."""
    _installed(seeded)
    _diary(seeded)
    seeded.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, comment_id, "
                   "repository_id, upgrade) VALUES ('rr-seen-ultra', 7, 'acme/widgets', 12, %s, "
                   "'{\"posted\": true}'::jsonb, true, 5150, %s, 'ultra')", (_HEAD, _RID))
    watch = _Watch(monkeypatch)

    posted = _round(seeded, tmp_path, monkeypatch, watch,
                    living=lambda target, named, **_: Living(named, stand_down=True) if named == 5150 else None)

    assert posted == 5150 and watch.posted == [] and watch.sent == [], "nothing written over the command's review"
    assert records.release_page(seeded, _rid()) is None, "no page of this review's is on the pull request"
    assert watch.statuses[-1]["description"] == "Daha önce incelendi: #518"
    assert watch.statuses[-1]["target_url"] == "https://github.com/acme/widgets/pull/12#issuecomment-5150"
    assert _row(seeded)[0] == "already_reviewed" and watch.priced == []
    assert "stands in the pull request's summary comment 5150" in capsys.readouterr().err


def test_the_page_offers_ultra_where_a_round_would(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The commands are every round's: on a box that serves ultra, the box that buys it stands under the review's."""
    _installed(seeded)
    _diary(seeded)
    watch = _Watch(monkeypatch)

    _round(seeded, tmp_path, monkeypatch, watch, ultra=True)

    assert watch.posted[0]["report"]["ultra_hint"] is True
    assert "<!-- diffox:cmd=review -->" in watch.page() and "<!-- diffox:cmd=ultra -->" in watch.page()


def test_a_round_somebody_asked_for_runs_the_engine_and_is_settled(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A reply under a finding (`asked_for`): never skipped, whatever the release brings — the engine runs and the round
    is settled as any (at no charge since cleanup 8d of the own-key program)."""
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []

    _round(seeded, tmp_path, monkeypatch, watch, event="pull_request_review_comment", order=order)

    assert "review" in order, "the engine ran"
    assert len(watch.priced) == 1 and watch.final_asked == [], "settled as ever, and nothing about #518 asked"
    (sent,) = watch.posted
    assert "release_seen" not in sent["report"] and [p["number"] for p in sent["report"]["release"]["pulls"]] == [518]
    settled, completed, charged, _comment, decision, _events = _row(seeded)
    assert settled is None and completed is True and charged == 0 and decision == "charge"


def test_a_box_ticked_on_the_page_reviews_the_release_in_full_and_charges_it(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The page's way out: "Yeniden incele" is a person asking about this very commit (`asked_for`). The skip the push kept
    is not taken, the engine runs and is charged, and the review is written INTO the page — the pull request's one
    summary — with its own placeholder only the fallback (`post_review`'s `fallback_id`), as on any later round. The
    page is never that round's placeholder: its failure would rewrite the summary."""
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []
    assert _round(seeded, tmp_path, monkeypatch, watch, living=_confirms(4242)) == 4242
    assert _row(seeded)[0] == "already_reviewed", "positive control: the push was not reviewed again"
    asked = tmp_path / "asked"
    asked.mkdir()

    _round(seeded, asked, monkeypatch, watch, event="pull_request_review_comment", order=order, delivery_id="d2",
           living=_confirms(4242))

    assert "review" in order and len(watch.priced) == 1 and watch.final_asked == [518], "asked: reviewed, settled"
    review = watch.posted[1]
    assert (review["edit_id"], review["fallback_id"]) == (4242, 7788), "into the page; its own placeholder the fallback"
    assert "release_seen" not in review["report"] and [p for _m, p, _b in watch.sent][1].endswith("/comments/4242")
    settled, completed, charged, comment_id, decision, _events = _row(seeded)
    assert settled is None and completed is True and charged == 0 and decision == "charge"
    assert comment_id == 4242 and records.release_page(seeded, _rid()) == 4242, "published into the page it named"


def test_the_next_head_writes_its_summary_into_the_page(seeded, tmp_path, monkeypatch):  # noqa: F811
    """One summary for the pull request's life: the release's first round was not reviewed again and its page is a comment
    of its own; the next head's round — reviewed and charged — writes into that page, as it writes into any summary,
    and folds nothing beside it."""
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []
    assert _round(seeded, tmp_path, monkeypatch, watch, living=_confirms(4242)) == 4242
    later = tmp_path / "later"
    later.mkdir()

    _round(seeded, later, monkeypatch, watch, order=order, sha="def456", delivery_id="d2", living=_confirms(4242))

    assert "review" in order and len(watch.priced) == 1, "the next head is reviewed, and settled"
    review = watch.posted[1]
    assert (review["edit_id"], review["fallback_id"]) == (4242, 7788), "into the page, the placeholder its fallback"
    assert [(m, p) for m, p, _b in watch.sent] == [("POST", "/repos/acme/widgets/issues/12/comments"),
                                                   ("PATCH", "/repos/acme/widgets/issues/comments/4242")]
    assert [k["keep_id"] for k in watch.folded] == [4242, 4242], "the page stands; nothing beside it to fold"


@pytest.mark.parametrize("confirmed", [True, False], ids=["the page confirmed", "the page not confirmed"])
def test_a_redelivery_of_the_skipped_head_writes_the_same_page_again(confirmed, seeded, tmp_path, monkeypatch):  # noqa: F811
    """Reopened, ready for review, `reconcile`: the same head again takes its kept skip and writes the page it already
    put up, never a second one — by the record (`living_comment` names this review's own page), and where the page
    could not be confirmed, by the page its row names, as a round's later attempt writes into its own placeholder."""
    _installed(seeded)
    _diary(seeded)
    watch = _Watch(monkeypatch)
    assert _round(seeded, tmp_path, monkeypatch, watch, living=_confirms(4242)) == 4242
    again = tmp_path / "again"
    again.mkdir()

    posted = _round(seeded, again, monkeypatch, watch, delivery_id="d2",
                    living=_confirms(4242) if confirmed else (lambda *a, **k: None))

    assert posted == 4242 and watch.final_asked == [518], "the kept skip, asked nothing"
    assert [(m, p) for m, p, _b in watch.sent] == [("POST", "/repos/acme/widgets/issues/12/comments"),
                                                   ("PATCH", "/repos/acme/widgets/issues/comments/4242")]
    assert watch.posted[1]["edit_id"] == 4242 and watch.priced == []
    assert _row(seeded)[0] == "already_reviewed" and records.release_page(seeded, _rid()) == 4242


def test_an_old_head_with_nothing_newer_queued_writes_no_page(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """`reconcile` redelivers an old head and nothing newer is queued, so `_superseded` lets it through: the skip asks GitHub
    for the head first and, named another one, stands down as a head that moved before its review started — no page over
    the newer head's summary, `d.moved_free`, `moved` on the row with the head that replaced it, and that head handed on."""
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []

    assert _round(seeded, tmp_path, monkeypatch, watch, order=order, moved_to="f" * 40) is None

    assert watch.posted == [] and watch.sent == [] and order == [] and watch.priced == []
    assert watch.statuses[-1]["state"] == "success"
    assert watch.statuses[-1]["description"] == i18n.t("d.moved_free_own_key", "tr")
    assert seeded.execute("SELECT funnel->>'settled', funnel->>'overtaken_by' FROM reviews WHERE review_id = %s",
                          (_rid(),)).fetchone() == ("moved", "f" * 40)
    said = capsys.readouterr().err
    assert "acme/widgets#12 @ abc123 is not reviewed again and writes no page" in said and "ffffffffffff" in said
    assert "who reviews the head that replaced abc123" in said, "the head that replaced it is handed on"


def test_a_kept_skip_on_a_repository_taken_off_the_redrawn_page_is_reviewed(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The skip was decided on the redrawn page and its post fell over; by the retry the repository is off it. The page is
    the redrawn comment's, so the kept skip is not taken there: the round is reviewed and charged as any round."""
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []

    def fell_over(*_a, **_k):
        raise RuntimeError("the post fell over")

    with pytest.raises(RuntimeError, match="fell over"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_Settings(comment_v2_repos=("acme/widgets",)),
                posted=fell_over, status=watch.status, supersede=watch.supersede, usage=_USAGE, body=_release_body())
    assert _row(seeded)[4] == "skip", "positive control: the skip is kept"
    retry = tmp_path / "retry"
    retry.mkdir()

    _round(seeded, retry, monkeypatch, watch, v2=False, order=order, attempts=2)

    assert "review" in order and len(watch.priced) == 1 and "release_seen" not in watch.posted[0]["report"]
    assert _row(seeded)[0] is None


def test_a_review_whose_engine_already_ran_is_never_skipped(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A skip the row keeps, on a row whose engine already ran (`records.already_paid_for`: an earlier attempt that decided
    otherwise, whose decision was lost): that review was paid for and is owed, so it runs — never a page that says
    nothing was charged."""
    _installed(seeded)
    _diary(seeded)
    records.record_release(seeded, _rid(), {"decision": "skip", "direct": 0, "reviewed": 1, "more": 0,
                                            "pulls": [{"number": 518, "type": "bugfix", "text": "fix: invoice date"}]})
    seeded.execute("UPDATE reviews SET completed = true WHERE review_id = %s", (_rid(),))
    assert records.already_paid_for(seeded, _rid()), "the arm is set up: the engine ran"
    watch, order = _Watch(monkeypatch), []

    _round(seeded, tmp_path, monkeypatch, watch, order=order)

    assert "review" in order and len(watch.priced) == 1 and watch.final_asked == []
    assert "release_seen" not in watch.posted[0]["report"] and _row(seeded)[0] is None


def test_a_pull_request_pushed_after_its_last_review_is_reviewed_in_the_release(seeded, tmp_path, monkeypatch):  # noqa: F811
    """Pull request 518's final head was never reviewed, so the release is the code nobody read."""
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch, final=False), []

    _round(seeded, tmp_path, monkeypatch, watch, order=order)

    assert "review" in order and watch.final_asked == [518] and len(watch.priced) == 1
    assert _row(seeded)[0] is None and "release_seen" not in watch.posted[0]["report"]


def test_a_release_outside_the_redrawn_page_is_reviewed_as_today(seeded, tmp_path, monkeypatch):  # noqa: F811
    _installed(seeded)
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []

    _round(seeded, tmp_path, monkeypatch, watch, v2=False, order=order)

    assert "review" in order and watch.final_asked == [] and len(watch.priced) == 1
    assert _row(seeded)[0] is None and "release_seen" not in watch.posted[0]["report"]


def test_an_installation_we_shut_off_is_written_nothing(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The standing is not a balance gate: a blocked account's pull request gets no page, as it gets no review."""
    _installed(seeded, status="blocked")
    _diary(seeded)
    watch, order = _Watch(monkeypatch), []

    assert _round(seeded, tmp_path, monkeypatch, watch, order=order) is None
    assert watch.posted == [] and order == [] and _row(seeded)[0] == "not_allowed"


@pytest.mark.parametrize("notes", [None, False], ids=["change overview on", "change overview off"])
def test_the_change_overview_switch_governs_the_list_on_the_page(notes, seeded, tmp_path, monkeypatch):  # noqa: F811
    """The list is that section's (Task 2's ruling): off, it is not drawn. The sentence is the head's, and stays."""
    _installed(seeded, notes=notes)
    _diary(seeded)
    watch = _Watch(monkeypatch)

    _round(seeded, tmp_path, monkeypatch, watch)
    body = watch.page()

    assert f"\n{_SENTENCE}\n" in body and "Ücret alınmadı" not in body
    if notes is None:
        assert "### Bu sürümde" in body and "· #518 ·" in body
    else:
        assert "### Bu sürümde" not in body and "· #518 ·" not in body and "Fatura" not in body
        assert watch.posted[0]["report"]["release"] == {"pulls": [], "more": 1}


def test_a_retry_of_a_skipped_review_takes_the_skip_and_asks_nothing(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The first attempt decides skip and its post falls over; by the retry GitHub would say pull request 518 moved on.
    The retry asks nothing and skips: the decision was made once, for this review."""
    _installed(seeded)
    _diary(seeded)
    watch = _Watch(monkeypatch)

    def fell_over(*_a, **_k):
        raise RuntimeError("the post fell over")

    with pytest.raises(RuntimeError, match="fell over"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_Settings(comment_v2_repos=("acme/widgets",)),
                posted=fell_over, status=watch.status, supersede=watch.supersede, usage=_USAGE, body=_release_body())
    assert watch.final_asked == [518] and _row(seeded)[0] is None, "positive control: decided, and not settled"

    watch.final = False
    assert _round(seeded, tmp_path, monkeypatch, watch, attempts=2) == 4242

    assert watch.final_asked == [518], "the retry read nothing of GitHub"
    assert _row(seeded)[0] == "already_reviewed" and watch.priced == []


_RELEASE = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD, base_ref="main", head_ref="dev",
                        cross_repository=False, repository_id=_RID)


def test_a_kept_skip_that_names_no_one_pull_request_is_decided_again(db, monkeypatch, capsys):
    _diary(db)
    rid = records.remember_review(db, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=_HEAD))
    records.record_release(db, rid, {"decision": "skip", "pulls": [], "more": 0, "direct": 0, "reviewed": 0})
    monkeypatch.setattr(handler, "_final_head_reviewed", lambda conn, target, number, *, token: True)
    monkeypatch.setattr(handler, "_release_commits_covered", lambda target, brought, *, token: True)

    listed, decision = handler._release_round(db, _RELEASE, review_id=rid, asked_for=False, token="t", lang="tr",
                                              settings=_Settings(comment_v2_repos=("acme/widgets",)))

    assert decision == "skip" and [p["number"] for p in listed["pulls"]] == [518]
    assert "as an earlier attempt" not in capsys.readouterr().err
    assert [p["number"] for p in records.recorded_release(db, rid)["pulls"]] == [518], "the decision made now is kept"


# --- the page is the pull request's summary, by the record -----------------------------------------------------------


def _filed(conn, review_id, head, *, minutes_ago, page=None, comment_id=None, published=False):
    """A review row of pull request 12: a skipped release whose page is `page`, or a published round's, filed
    `minutes_ago`."""
    funnel = {"release": {"decision": "skip", "page": page}} if page is not None else {}
    if published:
        funnel["posted"] = True
    conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id, completed, funnel, "
                 "created_at) VALUES (%s, 7, 'acme/widgets', 12, %s, %s, %s, %s, "
                 "clock_timestamp() - make_interval(mins => %s))",
                 (review_id, head, comment_id, published, json.dumps(funnel), minutes_ago))


def _living(conn, review_id):
    return records.living_comment(conn, installation_id=7, repo="acme/widgets", pr=12, review_id=review_id)


def test_the_record_names_a_page_a_skipped_release_put_up_as_the_summary(db):
    _filed(db, "w-published", "a" * 40, minutes_ago=30, comment_id=501, published=True)
    assert _living(db, "next") == 501, "positive control: a published round's comment, as ever"
    _filed(db, "x-skipped", "b" * 40, minutes_ago=20, page=4242)

    assert _living(db, "next") == 4242, "the next head's round finds the page"
    assert _living(db, "x-skipped") == 4242, "and so do this review's own later rounds"
    assert _living(db, "w-published") == 4242
    _filed(db, "y-published", "c" * 40, minutes_ago=10, comment_id=777, published=True)
    assert _living(db, "next") == 777 and _living(db, "x-skipped") == 777, "the newest summary, as ever"


def test_a_release_decision_without_a_page_names_nothing(db):
    """The controls: a decision with no page (a free or charged release, a stand-down) is no summary, and neither is a
    published round's row read by itself."""
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, completed, funnel) VALUES "
               "('x-free', 7, 'acme/widgets', 12, %s, false, %s)", ("b" * 40, json.dumps({"release": {"decision": "free"}})))
    _filed(db, "mine", "a" * 40, minutes_ago=5, comment_id=900, published=True)
    assert _living(db, "x-free") == 900 and _living(db, "mine") is None


def test_deciding_again_keeps_the_page_named(db):
    """A round somebody asks for on the commit decides again (`charge`); the page its skip put up stays named, so that
    round writes its review into it."""
    rid = records.remember_review(db, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="d" * 40))
    records.record_release(db, rid, {"decision": "skip", "pulls": [], "more": 0, "direct": 0, "reviewed": 1})
    records.record_release_page(db, rid, 4242)

    records.record_release(db, rid, {"decision": "charge", "pulls": [], "more": 0, "direct": 0, "reviewed": 1})

    assert records.recorded_release(db, rid)["decision"] == "charge" and records.release_page(db, rid) == 4242
    assert records.recorded_release(db, rid).keys() == {"decision", "pulls", "more", "direct", "reviewed", "page"}


# --- the brought pull request's final head ---------------------------------------------------------------------------


def _github_names(head):
    """GitHub answering one pull request's read with `head` as its head; every path asked is kept."""
    asked: list = []

    def request(method, path, *, token, **_):
        asked.append((method, path, token))
        return 200, {"number": 518, "head": {"sha": head}}

    return request, asked


def _reviewed_518(conn, head, *, completed=True, repository_id=_RID):
    """Pull request 518's review at `head`, its summary on the pull request as the box writes one (named and marked
    posted), so the tests below vary only `completed` and the repository."""
    conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, repository_id, "
                 "comment_id) VALUES ('rr-final-518', 7, 'acme/widgets', 518, %s, %s::jsonb, %s, %s, 90618)",
                 (head, json.dumps({"posted": True}), completed, repository_id))


def test_the_final_head_in_a_review_that_ran_to_its_end_is_reviewed(db):
    _reviewed_518(db, _FINAL)
    request, asked = _github_names(_FINAL)

    assert handler._final_head_reviewed(db, _RELEASE, 518, token="ghs-t", request=request) is True
    assert asked == [("GET", "/repos/acme/widgets/pulls/518", "ghs-t")]


def test_a_head_newer_than_its_last_review_is_not_reviewed(db):
    _reviewed_518(db, _FINAL)
    request, _asked = _github_names("b" * 40)

    assert handler._final_head_reviewed(db, _RELEASE, 518, token="ghs-t", request=request) is False


@pytest.mark.parametrize("row", [dict(completed=False), dict(repository_id=_RID + 1)],
                         ids=["a review that did not run to its end", "a review in another repository"])
def test_only_a_review_of_this_repository_that_ran_to_its_end_counts(db, row):
    _reviewed_518(db, _FINAL, **row)
    request, _asked = _github_names(_FINAL)

    assert handler._final_head_reviewed(db, _RELEASE, 518, token="ghs-t", request=request) is False
    db.execute("UPDATE reviews SET completed = true, repository_id = %s WHERE review_id = 'rr-final-518'", (_RID,))
    assert handler._final_head_reviewed(db, _RELEASE, 518, token="ghs-t", request=request) is True, (
        "the control: the same row, run to its end in this repository")


def test_a_read_that_fails_reaches_the_round_which_says_github_could_not_be_read(db):
    """Not `False`: "not reviewed at its final head" is an answer, and an unread head is a different reason on the row
    (`github_unreadable`, which `_release_round` writes for a question that raised and charges as any round)."""
    _reviewed_518(db, _FINAL)

    def unreachable(method, path, *, token, **_):
        raise GitHubError(f"{method} {path} failed (502)", status=502)

    with pytest.raises(GitHubError, match="/pulls/518 failed"):
        handler._final_head_reviewed(db, _RELEASE, 518, token="ghs-t", request=unreachable)
    assert db.execute("SELECT 1").fetchone() == (1,), "the round's transaction goes on"


def test_a_read_of_the_rows_that_fails_raises_and_leaves_the_round_s_transaction_usable(db, monkeypatch):
    _reviewed_518(db, _FINAL)
    request, _asked = _github_names(_FINAL)

    def broken(conn, *_a, **_k):
        conn.execute("SELECT 1/0")

    monkeypatch.setattr(handler.release_round, "reviewed_at", broken)

    with pytest.raises(Exception, match="division by zero"):
        handler._final_head_reviewed(db, _RELEASE, 518, token="ghs-t", request=request)
    assert db.execute("SELECT 1").fetchone() == (1,), "the savepoint: the round's transaction goes on"


def test_the_round_asks_github_for_the_final_head(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The real question, wired: the round's `_final_head_reviewed` reads pull request 518 from GitHub
    (`github.request`, faked)."""
    _installed(seeded)
    _diary(seeded)
    real = handler._final_head_reviewed
    watch = _Watch(monkeypatch)
    monkeypatch.setattr(handler, "_final_head_reviewed", real)
    asked: list = []

    def answering(method, path, *, token, **_):
        asked.append(path)
        assert (method, path) == ("GET", "/repos/acme/widgets/pulls/518"), path
        return 200, {"head": {"sha": _FINAL}}

    monkeypatch.setattr(github, "request", answering)

    assert _round(seeded, tmp_path, monkeypatch, watch) == 4242 and asked == ["/repos/acme/widgets/pulls/518"]
    assert _row(seeded)[0] == "already_reviewed"


# --- the page --------------------------------------------------------------------------------------------------------

_ONE = {"pulls": [{"number": 518, "type": "bugfix", "text": "Fatura tarihi doğru yazılıyor."}], "more": 0}


def _seen(**kw) -> str:
    args = dict(pr=518, release=_ONE, lang="tr", root=ROOT, details_url=f"{ROOT}/console/r/1", mention="@diffoxai")
    args.update(kw)
    return page.release_seen(**args)


def _head_of(body: str) -> str:
    return body[body.index(page.HEAD_OPEN):body.index(page.HEAD_CLOSE)]


def test_the_page_says_it_was_reviewed_before_and_charges_nothing():
    body = _seen()
    head = _head_of(body)

    assert body.startswith(MARKER) and images.fox(ROOT, "done") in head
    assert "\n### Daha önce incelendi\n" in head and f"\n{_SENTENCE}\n" in head
    assert "Ücret alınmadı" not in head, "the bare word that stood in the slot left with the charge (cleanup 8d)"
    lines = body.split("\n")
    at = lines.index("### Bu sürümde")
    assert lines[at + 1:at + 4] == ["", "- **Hata düzeltmesi** · #518 · Fatura tarihi doğru yazılıyor.", ""]
    assert "### Komutlar" in lines and lines.index("### Komutlar") > at
    assert f'href="{ROOT}/console/r/1"' in body, "the details button"
    # NOTHING OF A REVIEW: no price, no duration, no info fold, no commit.
    assert "$" not in body and "<details>" not in body and "İnceleme bilgisi" not in body
    assert head_sha_of(body) is None and _HEAD not in body, (
        "no stamp: a round asked for on this commit would read the page as its own review already posted")


def test_the_commands_are_the_ones_every_round_draws():
    def commands(body: str) -> str:
        return body[body.index("---\n"):]

    drawn = page.render({"cost_usd": 0.30, "seconds": 85}, 0, root=ROOT, lang="tr", mention="@diffoxai")
    assert commands(_seen()) == commands(drawn) and "- [ ] Yeniden incele <!-- diffox:cmd=review -->" in commands(drawn)
    with_ultra = page.render({"cost_usd": 0.30, "seconds": 85, "ultra_hint": True}, 0, root=ROOT, lang="tr", mention="@diffoxai")
    assert commands(_seen(ultra=True)) == commands(with_ultra) and "<!-- diffox:cmd=ultra -->" in commands(with_ultra)
    assert "Komutlar" not in _seen(mention=None), "no box the webhook could not answer"


def test_a_list_the_switch_kept_off_draws_no_section_and_keeps_the_sentence():
    body = _seen(release={"pulls": [], "more": 1})
    assert "### Bu sürümde" not in body and "· #518 ·" not in body and f"\n{_SENTENCE}\n" in body


def test_the_page_in_english_and_without_a_public_root():
    body = _seen(lang="en", root=None)
    assert "\n### Already reviewed\n" in body and "Not charged" not in body
    assert ("\nThis release brings one change, #518. It was reviewed in its own pull request, so the same code was not "
            "reviewed again.\n") in body
    assert "### In this release" in body and "### Commands" in body
    assert "<img" not in body and "<picture" not in body, "no root, no pictures"


def test_the_summary_draws_this_page_for_a_round_that_skipped():
    """`page.render` is what the publisher calls: a report naming the pull request seen is this page, and nothing else —
    not the price, the duration or the account's line a report could carry beside it (a skipped round has no price
    line and no account's line)."""
    report = {"release_seen": 518, "release": _ONE, "ultra_hint": True, "cost_usd": 0.30, "seconds": 85,
              "ultra_off": True}
    drawn = page.render(report, 0, root=ROOT, lang="tr", mention="@diffoxai",
                        details_url=f"{ROOT}/console/r/1", sha=_HEAD)
    assert drawn == _seen(ultra=True)
    assert summary.t("c.ultra_off", "tr") not in drawn and "$0.30" not in drawn and "1dk 25sn" not in drawn
    # The control: the same report without the pull request seen is a round's page, which says all three.
    report.pop("release_seen")
    plain = page.render(report, 0, root=ROOT, lang="tr", mention="@diffoxai",
                        details_url=f"{ROOT}/console/r/1", sha=_HEAD)
    assert "$0.30 · 1dk 25sn" in plain and summary.t("c.ultra_off", "tr") in plain


def test_the_words_are_the_approved_ones_and_the_status_fits_its_row():
    tr, en = i18n.TABLES["tr"], i18n.TABLES["en"]
    assert (tr["g.release_seen"], en["g.release_seen"]) == ("Daha önce incelendi", "Already reviewed")
    assert tr["g.release_one"] == ("Bu sürüm tek bir değişiklik getiriyor: #{pr}. O değişiklik kendi PR'ında incelendi; "
                                   "aynı kod yeniden incelenmedi.")
    assert en["g.release_one"] == ("This release brings one change, #{pr}. It was reviewed in its own pull request, so "
                                   "the same code was not reviewed again.")
    assert (tr["d.release_seen"], en["d.release_seen"]) == ("Daha önce incelendi: #{pr}", "Already reviewed in #{pr}")
    for code in i18n.TABLES:
        assert len(i18n.t("d.release_seen", code, pr=999999)) < 140, code


# --- the console -----------------------------------------------------------------------------------------------------

#: The settlement's word in each console language: the customer's, never the key.
_ALREADY = {"en": "already reviewed", "tr": "daha önce incelendi", "de": "bereits geprüft", "fr": "déjà passé en review",
            "es": "ya revisado", "it": "già esaminato"}


def test_the_console_names_a_release_that_was_not_reviewed_again_in_every_language():
    assert set(_ALREADY) == set(language.AVAILABLE), "every console language, and only those"
    assert "already_reviewed" in records.SETTLEMENTS
    for code, word in _ALREADY.items():
        with language.speaking(code):
            assert console_reviews.settled_word("already_reviewed") == word, code
            assert word != console_reviews.settled_word("a key nobody wrote"), code


def _ended(settled) -> console_reviews.ReviewRow:
    """A review row that ended without running, `settled` its stored ending, as `records.REVIEW_COLUMNS` selects it."""
    return console_reviews.ReviewRow(
        repo="acme/widgets", pr=12, created_at=_T, dollars=None, seconds=None, completed=False, partial=False,
        lens_failures=0, reaction_up=None, reaction_down=None, settled=settled, found=0, published=0,
        usage_lens_failures=None, review_id="r-12", merged_at=None, charged=None, price_version=None,
        blocking_published=0, held_text=0, funnel=None, shown=0, shown_blocking=0)


def test_the_console_pill_for_it_is_neutral_and_the_other_endings_still_call_for_attention():
    """Nobody has to act on a release that was not reviewed again: its pill wears no tone (`console_reviews.settled_tone`),
    on the customer's row and on the operator's, which carries the stored key on its tooltip. It still ended without
    running, so it is still a settled ending — the "Stopped" filter's. The endings a reader may act on keep the attention
    tone."""
    with language.speaking("en"):
        assert console_reviews.ending(_ended("already_reviewed")) == '<span class="pill">already reviewed</span>'
        assert console_reviews.ending(_ended("already_reviewed"), key_tip=True) == (
            '<span class="pill" data-tip="already_reviewed">already reviewed</span>')
        assert console_reviews.ending(_ended("timed_out")) == '<span class="pill pill-attn">did not finish</span>'
    assert records.review_ending(settled="already_reviewed", completed=False, partial=False, held=0,
                                 published=0) == "settled"
    assert [console_reviews.settled_tone(key) for key in records.SETTLEMENTS if key != "already_reviewed"] == (
        ["attn"] * (len(records.SETTLEMENTS) - 1)), "every other ending keeps the attention tone"


def test_the_settlement_is_a_word_this_service_writes(db):
    rid = records.remember_review(db, _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="d" * 40))
    records.settle(db, rid, "already_reviewed")
    assert db.execute("SELECT funnel->>'settled', completed FROM reviews WHERE review_id = %s",
                      (rid,)).fetchone() == ("already_reviewed", False)
