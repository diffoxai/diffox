"""The readers design "E" draws its new figures from (plan 2, Task 2).

Each one is asserted against rows this file writes, and beside every row that must be
counted sits one that must NOT be — another installation, a row outside the window, the
wrong kind of actor, a finding that does not qualify. A reader that counts everything
passes every test that only seeds what it should count.

WHAT EACH ONE IS WRITTEN FOR, per the design's gap tables: `actions_for` and
`latest_action_for` for an operator's audit feed and a "set by" line on the installations
ledger; `review_counts_by_status` for a count per ending of the Reviews table; `votes_by_lens_fleet`
for a per-agent table of the fleet; the `held` column of `search_reviews` for a search hit's
ending; `pull_title` for a single review's heading.
"""
from __future__ import annotations

import http.client
import io
import json
import urllib.error
import urllib.parse
import urllib.request

import pytest

from diffox.service import console as console_mod
from diffox.service import github, metrics, records
from diffox.service.github import GitHubError, RateLimited
from tests.service import proto_seed
from tests.service.proto_seed import ACME
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest


#: Installations no other test in this suite writes. Several tests COMMIT rows, and a fleet-wide reader cannot be
#: scoped by an installation clause it does not have — so its assertions are scoped to
#: these ids, to lens names and to repository names only this file uses.
A, B, C = 8731, 8732, 8733


def _install(db, iid, login="acme"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, %s, 'allowed')", (iid, login))


def _review(db, rid, iid, *, repo="acme/api", pr=1, completed=True, partial=False,
            days_ago=0):
    """A `reviews` row in the shape the worker leaves it. A review still running has
    `completed = false` and `partial` NULL — nothing measured yet."""
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, "
        "                     partial, created_at) "
        "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s, %s, now() - make_interval(days => %s))",
        (rid, iid, repo, pr, f"sha-{rid}", completed, partial if completed else None, days_ago))


def _finding(db, rid, *, published, claim=None, lens="security", at_merge=None,
             comment_id=None, up=None, down=None, fp=None) -> int:
    return int(db.execute(
        "INSERT INTO findings (review_id, fingerprint, published, claim, lens, at_merge, "
        "                      comment_id, reaction_up, reaction_down) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING seq",
        (rid, fp or f"fp-{rid}", published, claim, lens, at_merge, comment_id, up, down)
    ).fetchone()[0])


def _table_count(db, iid, days, repo="", status=""):
    """What the Reviews table says it holds under a filter — the count query it runs for its total."""
    where, args = records.reviews_where(iid, days, repo, status)
    return int(db.execute("SELECT count(*) FROM reviews r " + where, args).fetchone()[0])


def _table_ids(db, iid, days, repo="", status=""):
    """The review ids the Reviews table lists under a filter, through the same predicate."""
    where, args = records.reviews_where(iid, days, repo, status)
    return {r[0] for r in db.execute("SELECT r.review_id FROM reviews r " + where, args)}


# ---- the reviews table's endings: one definition, read by the console and by records ------

def test_the_endings_are_one_definition_that_the_console_reads_rather_than_a_copy():
    """`records` cannot import `console` (the import runs the other way), so a count per ending
    written in `records` could only have read a COPY of the console's predicates — a gate and
    the value it selects searching two sets the day one copy is edited. So the definition
    moved, and everything that filters by an ending reads the one in `records`."""
    assert console_mod.REVIEW_STATUSES is records.REVIEW_STATUSES
    # The list the chips offer IS the predicate map's keys, so the two cannot come apart.
    assert records.REVIEW_STATUSES == tuple(records.REVIEW_STATUS_WHERE)
    # İNCELEMELER'S TWO (premium panels S2, Task 7) JOIN AT THE END: `done` and `stopped` are its chips; `clean` and
    # `held` stay so an old bookmark still filters.
    assert records.REVIEW_STATUSES == ("running", "partial", "clean", "held", "done", "stopped"), (
        "the endings in this order; a reorder is a visible change and belongs in its own diff")
    for gone in ("STATUSES_FILTER", "_STATUS_WHERE", "_reviews_where"):
        assert not hasattr(console_mod, gone), f"console still carries its own {gone}"


def test_an_ending_is_a_filter_and_not_a_partition(db):
    """The claim `REVIEW_STATUS_WHERE`'s comment makes, asserted rather than restated: a
    review can sit under two endings (partial AND holding a finding) or under only the one that says it finished
    (finished, posted a finding, holds nothing: `done`, none of the four older ones) — so nothing may treat the
    endings' counts as parts of the window's whole."""
    _install(db, A)
    _review(db, "np-both", A, partial=True)
    _finding(db, "np-both", published=False, claim="a claim a manager could publish")
    _review(db, "np-none", A)
    _finding(db, "np-none", published=True)

    under = {st: _table_ids(db, A, 30, status=st) for st in records.REVIEW_STATUSES}
    assert _table_ids(db, A, 30) == {"np-both", "np-none"}, "positive control: both are in the window"
    assert [st for st, ids in under.items() if "np-both" in ids] == ["partial", "held"]
    assert [st for st, ids in under.items() if "np-none" in ids] == ["done"]


# ---- review_counts_by_status: a count per ending --------------------------------------------

def test_the_ending_counts_add_up_to_the_windows_reviews_when_each_review_has_one_ending(db):
    """Every review seeded here has exactly ONE ending, so the counts must add up to the
    window's reviews as `metrics.totals` counts them — and each must equal what the table
    shows under that ending's filter. The rows that must not be counted are all PARTIAL, so a
    lifted installation clause or window shows up as a `partial` count the totals do not have."""
    _install(db, A)
    _install(db, B)
    _review(db, "rc-run", A, pr=1, completed=False)
    _review(db, "rc-part", A, pr=2, partial=True)
    _review(db, "rc-clean", A, pr=3)
    # Held back with its text already gone: nothing a manager could publish, so NOT `held`.
    _finding(db, "rc-clean", published=False, claim=None, fp="rc-c1")
    _review(db, "rc-held", A, pr=4)
    _finding(db, "rc-held", published=True, fp="rc-h1")        # it posted, so it is not `clean`
    _finding(db, "rc-held", published=False, claim="a claim a manager could publish", fp="rc-h2")
    _review(db, "rc-web", A, repo="acme/web", pr=5, partial=True)
    _review(db, "rc-other-installation", B, pr=6, partial=True)
    _review(db, "rc-outside-the-window", A, pr=7, partial=True, days_ago=40)
    # ENDED WITHOUT RUNNING (`records.settle`): `stopped`, and none of the four older endings.
    _review(db, "rc-stop", A, pr=8, completed=False)
    records.settle(db, "rc-stop", "timed_out")

    counts = records.review_counts_by_status(db, A, 30)
    assert tuple(counts) == records.REVIEW_STATUSES
    assert all(n >= 1 for n in counts.values()), f"floor: every ending holds a review here, {counts}"
    # ONE ENDING EACH AMONG THE OLDER FOUR AND `stopped`; `done` is every finished whole review besides.
    one_each = ("running", "partial", "clean", "held", "stopped")
    assert sum(counts[st] for st in one_each) == metrics.totals(db, installation_id=A, days=30)["reviews"]
    assert counts.everything == metrics.totals(db, installation_id=A, days=30)["reviews"]
    assert counts["done"] == counts["clean"] + counts["held"], "here every finished whole review is clean or held"
    for status, n in counts.items():
        assert n == _table_count(db, A, 30, status=status), status

    api = records.review_counts_by_status(db, A, 30, repo="acme/api")
    assert sum(api[st] for st in one_each) == _table_count(db, A, 30, repo="acme/api")
    assert api["partial"] == counts["partial"] - 1, "the other repository's partial review is not this one's"


def test_a_window_that_is_not_a_positive_number_of_days_is_refused_by_name(db):
    for bad in (0, -7, None, True, "30"):
        with pytest.raises(ValueError, match="positive number of days"):
            records.review_counts_by_status(db, A, bad)
        if bad is not None:          # `None` is `actions_for`'s explicit "all time"
            with pytest.raises(ValueError, match="positive number of days"):
                records.actions_for(db, installation_id=A, since_days=bad)


# ---- actions_for / latest_action_for: the audit table, read ---------------------------------

_KEYS = {"action", "actor_kind", "actor_login", "actor_github_id", "target", "before", "after",
         "at", "installation_id"}


def _act(db, iid, action, *, kind="customer", target=None, before=None, after=None,
         days_ago=0, login=None, github_id=None) -> int:
    """One row through the REAL writer, `records.record_action`. A customer is always a
    person, so one is named when the caller names nobody. `days_ago` moves the row's `at`
    back afterwards: inside one test transaction `now()` is a single instant."""
    if kind == "customer" and login is None:
        login, github_id = "mina", 4411
    seq = records.record_action(db, actor_kind=kind, actor_login=login, actor_github_id=github_id,
                                installation_id=iid, action=action, target=target,
                                before=before, after=after)
    if days_ago:
        db.execute("UPDATE actions SET at = at - make_interval(days => %s) WHERE seq = %s",
                   (days_ago, seq))
    return seq


_PUBLISHED = {"before": {"published": False}, "after": {"published": True}}


def test_the_feed_reads_every_column_newest_first_and_an_uncaptured_before_stays_none(db):
    _act(db, A, "status", kind="operator", login="mert", github_id=77,
         before={"status": "pending"}, after={"status": "allowed"}, days_ago=2)
    _act(db, A, "credit", kind="operator", after={"amount_usd": "20.00"})
    _act(db, A, "publish", target="rv-1#5", **_PUBLISHED)
    # WRITTEN LAST, DATED EARLIER: the feed is ordered by when it happened, not by the seq.
    _act(db, A, "top_up", target="txn_01", after={"amount_usd": "10", "payment": "created"},
         days_ago=1)

    rows = records.actions_for(db, installation_id=A)
    # `publish` and `credit` share one `at` (one transaction); the later write goes first.
    assert [r["action"] for r in rows] == ["publish", "credit", "top_up", "status"]
    assert all(set(r) == _KEYS for r in rows)
    publish, credit, top_up, status = rows
    assert {k: v for k, v in publish.items() if k != "at"} == {
        "action": "publish", "actor_kind": "customer", "actor_login": "mina",
        "actor_github_id": 4411, "target": "rv-1#5", "before": {"published": False},
        "after": {"published": True}, "installation_id": A}
    assert (credit["before"], credit["actor_login"], credit["actor_github_id"]) == (None, None, None), (
        "the password door and an uncaptured `before` read back as None — never {} or a word")
    assert (status["actor_login"], status["actor_github_id"]) == ("mert", 77)
    assert publish["at"] == credit["at"] > top_up["at"] > status["at"]
    assert records.actions_for(db, installation_id=A, limit=2) == rows[:2]


def test_each_filter_narrows_to_its_own_rows_and_lifting_one_lets_back_only_what_it_kept_out(db):
    _act(db, A, "publish", target="keep", **_PUBLISHED)
    _act(db, B, "publish", target="another-installation", **_PUBLISHED)
    _act(db, A, "publish", kind="operator", target="an-operator", **_PUBLISHED)
    _act(db, A, "settings", target="another-verb", before={"lang": "en"}, after={"lang": "tr"})
    _act(db, A, "publish", target="outside-the-window", days_ago=40, **_PUBLISHED)

    def targets(**filters):
        return sorted(r["target"] for r in records.actions_for(db, **filters)
                      if r["installation_id"] in (A, B))

    every = dict(installation_id=A, actions=("publish",), actor_kind="customer", since_days=30)
    assert targets(**every) == ["keep"]
    assert targets(**{**every, "installation_id": None}) == ["another-installation", "keep"]
    assert targets(**{**every, "actor_kind": None}) == ["an-operator", "keep"]
    assert targets(**{**every, "actions": ()}) == ["another-verb", "keep"]
    assert targets(**{**every, "actions": ("publish", "settings")}) == ["another-verb", "keep"]
    assert targets(**{**every, "since_days": None}) == ["keep", "outside-the-window"]


def test_a_filter_the_table_cannot_hold_is_refused_by_name_rather_than_read_as_nothing(db):
    """The writer refuses a verb outside `ACTIONS`; a reader filtering on a misspelt one
    would print "nothing happened" for ever, which is a different and worse answer."""
    _act(db, A, "publish", target="there", **_PUBLISHED)
    assert records.actions_for(db, installation_id=A, actions=("publish",), actor_kind="customer"), (
        "positive control: the spelled-right filter reads the row")
    with pytest.raises(ValueError, match="not an action: 'publsh'"):
        records.actions_for(db, installation_id=A, actions=("publsh",))
    with pytest.raises(ValueError, match="not an actor: 'robot'"):
        records.actions_for(db, installation_id=A, actor_kind="robot")
    with pytest.raises(ValueError, match="one installation"):
        records.latest_action_for(db, None, ("status",))
    # An EMPTY verb list is refused by the one-installation reader, and is still "no filter"
    # for `actions_for` — both halves asserted, each beside its positive control.
    assert records.latest_action_for(db, A, ("publish",))["target"] == "there"
    with pytest.raises(ValueError, match="which acts"):
        records.latest_action_for(db, A, ())
    assert [r["target"] for r in records.actions_for(db, installation_id=A, actions=())] == ["there"]


def test_the_latest_action_is_the_newest_of_the_named_verbs_for_that_installation_alone(db):
    assert records.latest_action_for(db, A, ("status", "approve")) is None, (
        "no act recorded is None — an absence, never an empty act")
    _act(db, A, "approve", kind="operator", login="mert", github_id=77, days_ago=3,
         after={"status": "allowed", "amount_usd": "0", "signup_grant_usd": "5"})
    _act(db, A, "status", kind="operator", days_ago=1,
         before={"status": "allowed"}, after={"status": "blocked"})
    _act(db, A, "credit", kind="operator", after={"amount_usd": "5"})          # newer, not a standing verb
    _act(db, B, "status", kind="operator", login="mert", github_id=77,       # newer, another installation
         before={"status": "pending"}, after={"status": "allowed"})

    got = records.latest_action_for(db, A, ("status", "approve"))
    assert set(got) == _KEYS
    assert (got["action"], got["after"], got["actor_login"], got["installation_id"]) == (
        "status", {"status": "blocked"}, None, A)


@pytest.mark.parametrize("order", [("approve", "status"), ("status", "approve")])
def test_two_actions_in_one_instant_are_read_in_the_order_they_were_written(db, order):
    """A TIE ON `at` IS THE ORDINARY CASE, not an edge: every write in one transaction shares
    `now()`. Both orders are asserted, so a tie left to the heap cannot pass by luck."""
    bodies = {"approve": {"after": {"status": "allowed", "amount_usd": "0", "signup_grant_usd": None}},
              "status": {"before": {"status": "allowed"}, "after": {"status": "blocked"}}}
    for verb in order:
        _act(db, C, verb, kind="operator", **bodies[verb])
    assert records.latest_action_for(db, C, ("status", "approve"))["action"] == order[-1]


# ---- votes_by_lens_fleet: which agent earns a 👎, across the fleet --------------------------

def test_the_fleet_table_counts_comments_on_both_sides_and_every_installation_inside_the_window(db):
    """ONE POPULATION: `published` and the votes both count COMMENTS. A re-review hangs its
    row on the standing comment, so a column of rows would count that comment once per push
    while its thumbs count once."""
    # Lens names only this test writes.
    alpha, beta, gamma, delta = ("e2-lens-alpha", "e2-lens-beta", "e2-lens-gamma", "e2-lens-delta")
    _install(db, A)
    _install(db, B)
    rows_before = metrics.totals(db, days=30)["published"]
    _review(db, "vf-a1", A, pr=1)
    _finding(db, "vf-a1", published=True, lens=alpha, comment_id=9100001, up=2, down=1, fp="vf-1")
    _finding(db, "vf-a1", published=True, lens=beta, comment_id=9100002, up=0, down=3, fp="vf-2")
    # Posted with no line comment of its own, and not scanned: one published unit, no vote.
    _finding(db, "vf-a1", published=True, lens=beta, fp="vf-3")
    _finding(db, "vf-a1", published=False, lens=alpha, fp="vf-4")      # held back: in neither column
    # A RE-REVIEW HANGS ITS ROW ON THE STANDING COMMENT: one comment and one thumb, not two —
    # and when it refiles the fingerprint under another agent, the FIRST row still names it.
    _review(db, "vf-a2", A, pr=1)
    _finding(db, "vf-a2", published=True, lens=beta, comment_id=9100001, up=2, down=1, fp="vf-1")
    _review(db, "vf-b1", B, pr=2)
    _finding(db, "vf-b1", published=True, lens=alpha, comment_id=9100003, up=1, down=0, fp="vf-5")
    # Published on a comment the scan has not read yet: no vote is `None`, not a zero.
    _finding(db, "vf-b1", published=True, lens=gamma, comment_id=9100005, fp="vf-7")
    # Scanned, and nobody reacted: a real zero.
    _finding(db, "vf-b1", published=True, lens=delta, comment_id=9100006, up=0, down=0, fp="vf-8")
    _review(db, "vf-outside-the-window", A, pr=3, days_ago=40)
    _finding(db, "vf-outside-the-window", published=True, lens=alpha, comment_id=9100004,
             up=5, down=5, fp="vf-6")

    rows = [r for r in metrics.votes_by_lens_fleet(db, 30) if r[0] in (alpha, beta, gamma, delta)]
    assert rows == [(alpha, 2, 3, 1), (beta, 2, 0, 3), (delta, 1, 0, 0), (gamma, 1, None, None)]
    # THE INSTALLATION CLAUSE, AND NOTHING ELSE, IS WHAT IS GONE: the same query narrowed to one
    # installation, summed over both, gives the same votes — and has no row at all for the agent
    # nobody has scanned.
    window = " AND r.installation_id = %s AND r.created_at >= now() - make_interval(days => %s)"
    per_installation = [{lens: (int(up), int(down)) for lens, up, down
                         in db.execute(records.one_vote_per_comment_sql(window), (iid, 30)).fetchall()}
                        for iid in (A, B)]
    for lens, _published, up, down in rows:
        scanned = [votes[lens] for votes in per_installation if lens in votes]
        if lens == gamma:
            assert scanned == [] and (up, down) == (None, None)
        else:
            assert scanned, f"positive control: {lens} was scanned somewhere"
            assert (up, down) == (sum(s[0] for s in scanned), sum(s[1] for s in scanned)), lens
    # The published ROWS in the window are one more than the comments: the re-review's row.
    assert metrics.totals(db, days=30)["published"] - rows_before - sum(r[1] for r in rows) == 1


# ---- search_reviews: the `held` column ------------------------------------------------------

def test_a_search_hit_says_held_by_the_reviews_tabs_own_predicate(db):
    repo = "e2-search/held"                             # a repository only this test writes
    _install(db, A)
    _review(db, "sh-held", A, repo=repo, pr=11)
    _finding(db, "sh-held", published=False, claim="a claim a manager could publish", fp="sh-1")
    _review(db, "sh-text-gone", A, repo=repo, pr=12)
    _finding(db, "sh-text-gone", published=False, claim=None, fp="sh-2")
    _review(db, "sh-posted", A, repo=repo, pr=13)
    _finding(db, "sh-posted", published=True, claim="already on the pull request", fp="sh-3")
    _review(db, "sh-nothing-found", A, repo=repo, pr=14)

    expected = {"sh-held": True, "sh-text-gone": False, "sh-posted": False, "sh-nothing-found": False}
    for scope in ([A], None):                                # the customer's scope, the operator's
        rows = metrics.search_reviews(db, scope, repo)
        # ELEVEN SINCE the charge that stood before `held` left (cleanup 8d of the own-key program): `held` is still the last.
        assert all(len(row) == 11 for row in rows), "`held` is APPENDED; the ten before it keep their places"
        assert {row[1]: row[10] for row in rows} == expected, scope
    assert {rid for rid, held in expected.items() if held} == _table_ids(db, A, 30, status="held"), (
        "a search hit's `held` and the Reviews tab's `held` filter select one set")


# ---- github.pull_title: the pull request's title --------------------------------------------

class _Stub:
    """`github.request` as the console's seam takes it, plus the `timeout` `pull_title`
    passes. It answers one thing, or raises one thing, and records what it was asked."""

    def __init__(self, answer=None, raises=None):
        self.answer, self.raises, self.calls = answer, raises, []

    def __call__(self, method, path, *, token, body=None, accept=None, timeout=None):
        self.calls.append((method, path, token, timeout))
        if self.raises is not None:
            raise self.raises
        return self.answer


def test_a_pull_requests_title_is_read_with_the_persons_token_and_a_short_timeout():
    stub = _Stub(answer=(200, {"title": "Charge the ledger before the write, not after",
                               "number": 1471}))
    assert github.pull_title("ghu_person", "acme/api", 1471, request=stub) == (
        "Charge the ledger before the write, not after")
    assert stub.calls == [("GET", "/repos/acme/api/pulls/1471", "ghu_person",
                           github.PULL_TITLE_TIMEOUT_S)]
    assert 0 < github.PULL_TITLE_TIMEOUT_S < github.TIMEOUT_S


@pytest.mark.parametrize("answer", [
    (404, {"message": "Not Found"}), (500, {}), (201, {"title": "not a 200"}),
    (200, {}), (200, {"title": None}), (200, {"title": 1471}), (200, {"title": "   "}),
])
def test_any_answer_but_a_200_carrying_a_title_is_no_title(answer):
    assert github.pull_title("ghu_person", "acme/api", 1471, request=_Stub(answer=answer)) is None


@pytest.mark.parametrize("error", [
    GitHubError("GET /repos/acme/api/pulls/1471 failed (404)", status=404),
    GitHubError("GET /repos/acme/api/pulls/1471 failed (500)", status=500),
    RateLimited("GET /repos/acme/api/pulls/1471 refused for rate reasons (429)", status=429,
                retry_after_s=60),
    GitHubError("GET /repos/acme/api/pulls/1471 did not reach GitHub (timeout)"),
    TimeoutError("The read operation timed out"),
    ConnectionResetError(54, "Connection reset by peer"),
])
def test_github_failing_is_no_title_and_never_an_exception(error):
    assert github.pull_title("ghu_person", "acme/api", 1471, request=_Stub(raises=error)) is None


@pytest.mark.parametrize("error, said_part", [
    # GitHub was never reached: `request` raises these without a status.
    (GitHubError("GET /repos/acme/api/pulls/7 did not reach GitHub (ConnectionRefusedError)"),
     "did not reach GitHub (ConnectionRefusedError)"),
    (GitHubError("GET /repos/acme/api/pulls/7 failed (503)", status=503), "failed (503)"),
    (GitHubError("GET /repos/acme/api/pulls/7 failed (500)", status=500), "failed (500)"),
    # A message that carries the token all the same is quoted without it.
    (GitHubError("GET /repos/acme/api/pulls/7 did not reach GitHub as ghu_person"),
     "did not reach GitHub as"),
    # Not classified by `request`: journalled by its class, never by its message.
    (TimeoutError("ghu_person: the read timed out"), "TimeoutError"),
])
def test_a_failure_to_reach_github_or_a_5xx_is_journalled_without_the_token(capsys, error, said_part):
    assert github.pull_title("ghu_person", "acme/api", 7, request=_Stub(raises=error)) is None
    said = capsys.readouterr().err
    assert said_part in said, said
    assert "ghu_person" not in said, said


@pytest.mark.parametrize("error", [
    GitHubError("GET /repos/acme/api/pulls/7 failed (404)", status=404),
    GitHubError("GET /repos/acme/api/pulls/7 failed (401)", status=401),
    RateLimited("GET /repos/acme/api/pulls/7 refused for rate reasons (429)", status=429,
                retry_after_s=60),
    RateLimited("GET /repos/acme/api/pulls/7 refused for rate reasons (403)", status=403,
                retry_after_s=None),
])
def test_githubs_own_answer_about_the_pull_request_is_not_journalled(capsys, error):
    """A 4xx and a rate refusal are GitHub answering about this person and this pull request;
    on every read they would bury the lines that are faults."""
    assert github.pull_title("ghu_person", "acme/api", 7, request=_Stub(raises=error)) is None
    assert capsys.readouterr().err == ""
    github.pull_title("ghu_person", "acme/api", 7, request=_Stub(
        raises=GitHubError("GET /repos/acme/api/pulls/7 failed (503)", status=503)))
    assert capsys.readouterr().err, "positive control: this capture does hear a journalled failure"


@pytest.mark.parametrize("failure, said_part", [
    (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
     "did not reach GitHub (ConnectionRefusedError)"),
    (urllib.error.HTTPError("https://api.github.com/repos/acme/api/pulls/7", 503,
                            "Service Unavailable", {}, io.BytesIO(b"{}")), "failed (503)"),
    (urllib.error.HTTPError("https://api.github.com/repos/acme/api/pulls/7", 404,
                            "Not Found", {}, io.BytesIO(b"{}")), None),
])
def test_through_the_real_client_a_refused_connection_and_a_5xx_are_journalled_a_404_is_not(
        monkeypatch, capsys, failure, said_part):
    """Through `request` itself, with only `urlopen` replaced by what it raises for a port
    nobody listens on (`URLError` around `ConnectionRefusedError`) and for an HTTP status."""
    def _urlopen(req, timeout=None):
        raise failure

    monkeypatch.setattr(urllib.request, "urlopen", _urlopen)
    assert github.pull_title("ghu_person", "acme/api", 7) is None
    said = capsys.readouterr().err
    if said_part is None:
        assert said == ""
    else:
        assert said_part in said and "ghu_person" not in said, said


def test_a_tests_tripwire_is_not_swallowed_by_pull_title():
    """An `AssertionError` is how a test's guard speaks — this package's network refusal
    raises one — and a reader that absorbed it would let a test reach GitHub and still pass."""
    with pytest.raises(AssertionError, match="a tripwire"):
        github.pull_title("ghu_person", "acme/api", 7, request=_Stub(raises=AssertionError("a tripwire")))
    with pytest.raises(AssertionError, match="reached the network"):
        github.pull_title("ghu_person", "acme/api", 7)          # the real client, behind the refusal
    # POSITIVE CONTROL: a genuine network failure (`ValueError` used to stand in here too,
    # but it is not one, and no longer stands in for one; see
    # `test_a_programming_error_the_allowlist_does_not_name_is_not_swallowed`).
    assert github.pull_title("ghu_person", "acme/api", 7,
                             request=_Stub(raises=OSError("not a tripwire"))) is None, (
        "positive control: a genuine network failure is still no title")


@pytest.mark.parametrize("error", [
    OSError("generic os-level failure"),
    TimeoutError("timed out mid-read"),
    ConnectionResetError(54, "Connection reset by peer"),
    json.JSONDecodeError("Expecting value", "not json", 0),
    # `http.client`'s TRANSPORT half:
    # neither is an `OSError`, so both escaped the second round's allowlist uncaught,
    # and both are a fact about the server or the wire, never about this code —
    # `IncompleteRead` (`HTTPResponse.read()`, a body shorter than its own
    # `Content-Length`) and `LineTooLong` (`_read_status()`, a status/header line
    # longer than `http.client._MAXLINE`).
    http.client.IncompleteRead(partial=b"x", expected=100),
    http.client.LineTooLong("status line"),
])
def test_every_class_requests_own_call_chain_can_raise_unclassified_is_still_absorbed(error):
    """`OSError` (`TimeoutError` and `ConnectionResetError` are both subclasses),
    `json.JSONDecodeError`, and the transport half of `http.client`'s exceptions are
    what `request`'s own call chain can raise unclassified — see `pull_title`'s
    docstring for the full, named list and the rule that sorts it, never the whole
    `http.client.HTTPException` base class — and this is the allowlist its `except`
    clause was inverted to."""
    assert github.pull_title("ghu_person", "acme/api", 7, request=_Stub(raises=error)) is None


@pytest.mark.parametrize("error", [
    http.client.InvalidURL("bad url"),
    http.client.ImproperConnectionState("response not ready"),
])
def test_an_http_client_misuse_exception_is_not_swallowed_either(error):
    """`http.client.HTTPException` splits into a transport half (the server or the wire
    misbehaved — absorbed above) and a client-misuse half (THIS CODE drove
    `http.client` wrong, which must raise, same as `TypeError`). The third round's fix
    caught the WHOLE base class, so both of these — along with the transport half —
    silently came back as `None`, which re-hid exactly the class of bug the second
    round exists to surface. Neither is GitHub or the wire misbehaving: `InvalidURL` is
    a URL only this code could have built wrong, `ImproperConnectionState` is
    `http.client`'s own call sequence violated."""
    with pytest.raises(type(error)):
        github.pull_title("ghu_person", "acme/api", 7, request=_Stub(raises=error))


@pytest.mark.parametrize("error", [
    ValueError("anything else at all"),
    KeyError("missing"),
    ZeroDivisionError("division by zero"),
    IndexError("list index out of range"),
])
def test_a_programming_error_the_allowlist_does_not_name_is_not_swallowed(error):
    """None of these four is an `OSError` or a `json.JSONDecodeError`, so none is a fact
    about GitHub or the network. The previous shape here was a BLACKLIST of three
    specific programming-error types (`TypeError`, `AttributeError`, `NameError`) with a
    bare `except Exception` behind it — which left exactly these four (and anything else
    unnamed) falling through to that catch-all and a silent "no title". This
    repository's own rule: a guard is as partial as its selector list; not a blacklist,
    invert it."""
    with pytest.raises(type(error)):
        github.pull_title("ghu_person", "acme/api", 7, request=_Stub(raises=error))


def _http_client_exception_family() -> set:
    """Every concrete `http.client.HTTPException` subclass that exists in the running
    Python's `http.client` right now, discovered from the module itself rather than
    hand-listed — the same shape the classification below is pinned against, so neither
    side of it is a guess."""
    return {obj for obj in vars(http.client).values()
            if isinstance(obj, type) and issubclass(obj, http.client.HTTPException)
            and obj is not http.client.HTTPException}


def test_the_http_client_exception_family_splits_into_exactly_these_two_named_sides():
    """The behavioural tests above name two members of
    the transport side and two of the misuse side — enough to prove each side raises or
    is absorbed correctly, but a regression that drops a THIRD, untested member (say
    `http.client.BadStatusLine`) from `github.ABSORBED_EXCEPTIONS` would pass every one
    of them, because nothing in those tests exercises that specific member. This test
    enumerates `http.client`'s own exception family instead of hand-listing it,
    classifies every member against `github.ABSORBED_EXCEPTIONS` — the SAME tuple the
    `except` clause reads, never a copy of it — and asserts every member lands on
    exactly the side named here. If a future Python ever adds a member to this family,
    it is on neither named side below and this test fails until it is placed there
    deliberately, by someone applying the rule in `pull_title`'s docstring rather than by
    this test silently accepting whichever side the allowlist happens to sort it into."""
    transport = {
        http.client.IncompleteRead, http.client.BadStatusLine, http.client.LineTooLong,
        http.client.UnknownProtocol, http.client.UnknownTransferEncoding,
        # `RemoteDisconnected(ConnectionResetError, BadStatusLine)`: covered twice over,
        # by `OSError` (via `ConnectionResetError`) and by `BadStatusLine` alike.
        http.client.RemoteDisconnected,
    }
    misuse = {
        http.client.InvalidURL, http.client.NotConnected,
        http.client.ImproperConnectionState, http.client.CannotSendRequest,
        http.client.CannotSendHeader, http.client.ResponseNotReady,
        http.client.UnimplementedFileMode,
    }
    family = _http_client_exception_family()
    assert family == transport | misuse, ("a member is named on neither side", family - (transport | misuse))
    covered = {cls for cls in family if issubclass(cls, github.ABSORBED_EXCEPTIONS)}
    assert covered == transport, ("the allowlist's transport side differs", covered ^ transport)
    assert family - covered == misuse, ("the allowlist's misuse side differs", (family - covered) ^ misuse)


class _NoTimeoutSeam:
    """`github.request`'s seam, built exactly as task 16's regression was: no `timeout=`
    in its signature. `pull_title` always passes one, so calling this raises a real
    `TypeError` before the body below ever runs — a bug in THIS CODE, never a GitHub or
    network failure, and unlike those it must not come back as `None`."""

    def __call__(self, method, path, *, token, body=None, accept=None):
        return (200, {"title": "must not be reached"})


def test_a_programming_error_in_the_seam_is_not_swallowed_by_pull_title(capsys):
    """Task 16: a stub that did not accept `timeout=` raised a `TypeError` the old broad
    `except Exception` folded into the same silent "no title" a real GitHub failure gets
    — every review's heading quietly dropped to its number, caught only when a human
    noticed. The bug is in this code, not GitHub, and must now raise instead."""
    with pytest.raises(TypeError):
        github.pull_title("ghu_person", "acme/api", 7, request=_NoTimeoutSeam())
    assert capsys.readouterr().err == "", "a programming error is raised, never journalled as a fallback"
    # POSITIVE CONTROL: a real GitHub/network failure is still absorbed, exactly as before.
    assert github.pull_title("ghu_person", "acme/api", 7, request=_Stub(
        raises=GitHubError("GET /repos/acme/api/pulls/7 did not reach GitHub (timeout)"))) is None


@pytest.mark.parametrize("repo, pr", [
    ("acme", 1), ("acme/api/extra", 1), ("", 1), ("acme/api?per_page=1", 1), ("acme/api#1", 1),
    ("../..", 1), (None, 1), ("acme/api", 0), ("acme/api", -3), ("acme/api", True),
    ("acme/api", "1471"),
])
def test_an_identity_that_is_not_owner_name_and_a_positive_number_asks_github_nothing(repo, pr):
    stub = _Stub(answer=(200, {"title": "must not be read"}))
    assert github.pull_title("ghu_person", repo, pr, request=stub) is None
    assert stub.calls == []


def test_the_short_timeout_reaches_the_socket_and_every_other_call_keeps_the_long_one(monkeypatch):
    """Through the REAL client, with only `urlopen` replaced: the seam above could pass a
    timeout that `request` then dropped on the floor."""
    seen = []

    class _Response:
        status = 200
        headers: dict = {}

        def __init__(self, body):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def _urlopen(req, timeout=None):
        seen.append((req.full_url, req.get_header("Authorization"), timeout))
        return _Response(b'{"title": "Read through the real client"}')

    monkeypatch.setattr(urllib.request, "urlopen", _urlopen)
    assert github.pull_title("ghu_person", "acme/api", 7) == "Read through the real client"
    github.request("GET", "/user", token="ghu_person")
    assert seen == [
        ("https://api.github.com/repos/acme/api/pulls/7", "Bearer ghu_person", github.PULL_TITLE_TIMEOUT_S),
        ("https://api.github.com/user", "Bearer ghu_person", github.TIMEOUT_S),
    ]


def test_a_refuted_finding_does_not_make_a_review_held(proto):
    """`HELD_FINDING_WHERE` and the `held` ending are one set: a refuted finding a review still holds the text of does not
    make it held, and the same row not refuted does. The review the plant lands on holds nothing else first: its other
    waiting findings' text is forgotten, as the purge forgets it (`records.forget_held_text` wipes by age, so it cannot be
    aimed at one review). Moved here from İncelemeler's page tests when that page left (2026-12-11); the row's own held
    count was the page's, and left with it."""
    rid = proto.db.execute("SELECT review_id FROM reviews WHERE installation_id = %s ORDER BY created_at DESC LIMIT 1",
                           (ACME,)).fetchone()[0]
    proto.db.execute("UPDATE findings SET claim = NULL, failure_scenario = NULL, fix = NULL "
                     "WHERE review_id = %s AND NOT published", (rid,))

    def held() -> set:
        where, args = records.reviews_where(ACME, 30, status="held")
        return {r[0] for r in proto.db.execute("SELECT r.review_id FROM reviews r " + where, args)}
    assert rid not in held(), "fixture: the review holds nothing with its text"
    assert proto_seed._plant_a_refuted_held_finding(proto.db, ACME)[0] == rid, "fixture: the plant lands on the newest review"
    assert rid not in held()
    proto.db.execute("UPDATE findings SET held_by = 'duplicate' WHERE review_id = %s AND fingerprint = 'pf-9001'", (rid,))
    assert rid in held(), "positive control: the same row, not refuted, makes the review held"
