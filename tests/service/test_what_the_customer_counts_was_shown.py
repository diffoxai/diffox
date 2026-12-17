"""One predicate for "shown on the pull request", and the customer's counts over it (held-findings-leave, Task 1).

`findings.published` is the ENGINE's word: it stays true for a finding a reader 👎'd (`records.DECLINED`) or a stood-down
round took back (`records.STOOD_DOWN`), and for any finding a later mark took off the pull request. The customer is told
what is ON the pull request, `records.SHOWN_ON_PR`, and `service/posted.py` counts that set while `metrics` keeps counting
the engine's. These tests hold the SQL fragment and its Python twin to one set, every customer count to the fragment,
the review row's two new columns to the same fragment, and the copied folds in `posted` to their originals.

THE SEED IS EVERY `(published, held_by)` PAIR, built from the marks the code knows rather than typed rows, with exactly one
shown finding (published and unmarked), so a count that leaks any other pair is off by a literal, never by a coincidence.
"""
from __future__ import annotations

from itertools import product

import pytest

from diffox.comment import badges
from diffox.service import metrics, posted, records

pytestmark = pytest.mark.usefixtures("_database_gate")

IID = 6101
ALL_SHOWN_IID = 6102
RID = "shown-1"
_MARKS = (None, records.DECLINED, records.STOOD_DOWN, "quiet:Null Path", "sensitivity", "refuted")
#: The engine's own words for a stored severity (`models.Severity`), not the customer's: `finding_row` writes these.
_CRITICAL, _SUGGESTION = "high", "low"
SEEDED: list = []     # (seq, published, held_by), filled by `seeded`


def _installation(db, iid: int) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, 'allowed')",
               (iid, f"acme{iid}"))


def _review(db, rid: str, iid: int, repo: str, *, age_days: int = 0, age_hours: int = 0) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " created_at) VALUES (%s, %s, %s, 1, %s, '{}'::jsonb, 0.04, 90, true, "
               " now() - make_interval(days => %s, hours => %s))", (rid, iid, repo, f"sha-{rid}", age_days, age_hours))


def _finding(db, rid: str, n: int, *, published: bool, held_by, severity: str, file: str, lens: str = "Performance",
             up: "int | None" = 1, down: "int | None" = 0) -> int:
    """One finding with its own comment and a scanned thumb (`up=None`: not scanned), so the vote derivation has a row to count or to refuse."""
    return db.execute(
        "INSERT INTO findings (review_id, fingerprint, file, line, category, lens, severity, confidence, published, "
        " comment_id, held_by, claim, reaction_up, reaction_down) "
        "VALUES (%s, %s, %s, 10, 'performance', %s, %s, 0.9, %s, %s, %s, 'a claim', %s, %s) RETURNING seq",
        (rid, f"{rid}-{n}", file, lens, severity, published, 9000 + n, held_by, up, down)).fetchone()[0]


@pytest.fixture
def seeded(db):
    """One review (`RID`) holding a finding for every `(published, held_by)`. Every row is critical and carries a claim
    and a 👎 except the shown one, a suggestion with a 👍 only: a count that wrongly includes any other row moves."""
    assert {"sensitivity", "refuted"} <= set(records.HELD_REASONS) and records.DECLINED not in records.HELD_REASONS
    assert badges.severity_word(_CRITICAL) == badges.BLOCKING and badges.severity_word(_SUGGESTION) == badges.SUGGESTION
    SEEDED.clear()
    _installation(db, IID)
    _review(db, RID, IID, "acme/api")
    for n, (published, mark) in enumerate(product((True, False), _MARKS)):
        shown = records.shown_on_pr(published, mark)
        seq = _finding(db, RID, n, published=published, held_by=mark, file=f"src/{'shown' if shown else f'held{n}'}.py",
                       severity=_SUGGESTION if shown else _CRITICAL, up=1, down=0 if shown else 1)
        SEEDED.append((seq, published, mark))
    return db


def test_the_sql_and_the_python_predicate_select_one_set(seeded):
    picked = {s for (s,) in seeded.execute(
        f"SELECT f.seq FROM findings f WHERE f.review_id = %s AND {records.SHOWN_ON_PR}", (RID,))}
    assert len(SEEDED) == 2 * len(_MARKS)                                   # floor
    assert picked == {seq for seq, pub, mark in SEEDED if records.shown_on_pr(pub, mark)}
    assert len(picked) == 1                                                 # positive control: published and unmarked


def test_every_customer_count_reads_the_predicate(seeded):
    """THE CONSOLE'S COUNTS OF WHAT WAS POSTED (`posted.tally`, one per comment — the opening page, İncelemeler and
    Bulgular): every one of them is the one shown finding."""
    tally = posted.tally(seeded, posted.Population(IID, 30))
    assert tally.classes[""] == tally.shown == 1 and sum(tally.classes[w] for w in badges.SEVERITY_WORDS) == 1
    assert sum(n for _key, n in tally.categories) == 1 and tally.outcomes[""] == 1
    assert posted.by_review(seeded, [RID])[RID].shown == 1 and len(posted.of_review(seeded, IID, RID)) == 1
    # the operator's figure, unchanged: it counts what the engine published
    assert metrics.totals(seeded, installation_id=IID, days=30)["published"] == len(_MARKS)


def test_the_votes_beside_a_posted_figure_search_the_same_set(seeded):
    """Every row but the shown one carries a 👍 and a 👎 on a critical finding; only the shown suggestion's 👍 is on the
    pull request."""
    tally = posted.tally(seeded, posted.Population(IID, 30))
    assert (tally.scanned, tally.positive) == (1, 1) and tally.reacted == (1, 1)
    critical = posted.tally(seeded, posted.Population(IID, 30), cls=badges.BLOCKING)
    assert (critical.shown, critical.reacted) == (0, None), "no shown critical finding: nobody was asked, never the held"
    # positive control: the same votes, unfiltered, are every row's, the shown one included
    assert metrics._finding_votes_by(seeded, "repo", " AND r.installation_id = %s", (IID,))["acme/api"][:2] == (
        len(SEEDED), len(SEEDED) - 1)


def test_a_file_only_a_held_finding_named_is_not_a_search_hit(seeded):
    hits = posted.search_files(seeded, [IID], "src/")
    assert [(h[0], h[1], h[3], h[4]) for h in hits] == [("src/shown.py", 1, RID, IID)]
    # positive control: the operator's search still finds every file the engine named
    assert len(metrics.search_files(seeded, [IID], "src/")) == len(SEEDED)


def test_on_a_seed_where_every_row_is_shown_the_customer_counts_equal_the_operators(db):
    """The copies in `posted` against their originals in `metrics`: over rows that are all shown they are one figure,
    in the same order and with the same votes. Two repositories, three classes, lite and agent lenses, one review 40 days
    old, outside the window."""
    _installation(db, ALL_SHOWN_IID)
    # DISTINCT AGES, so no ordering below rests on a tie: three reviews created in one transaction share `now()`.
    _review(db, "all-1", ALL_SHOWN_IID, "acme/api", age_hours=1)
    _review(db, "all-2", ALL_SHOWN_IID, "acme/web", age_hours=2)
    _review(db, "all-3", ALL_SHOWN_IID, "acme/web", age_hours=3)   # two reviews beat one: by count, then by name
    _review(db, "all-old", ALL_SHOWN_IID, "acme/api", age_days=40)
    # The newest file is alphabetically last (c, b, a), and `src/a.py` is named by two reviews, the newer of them `all-3`.
    rows = (("all-1", "high", "lite:security", "src/c.py"), ("all-2", "medium", "lite:bugs", "src/b.py"),
            ("all-2", "low", "Performance", "src/b.py"), ("all-3", "high", "lite:security", "src/a.py"),
            ("all-3", "low", "lite:api", "web/d.py"), ("all-old", "medium", "lite:tests", "src/a.py"))
    for n, (rid, severity, lens, file) in enumerate(rows):
        _finding(db, rid, n, published=True, held_by=None, severity=severity, lens=lens, file=file,
                 up=n % 2, down=1 if n % 3 == 0 else 0)
    kw = {"installation_id": ALL_SHOWN_IID, "days": 30}
    assert len(rows) > 3 and metrics.totals(db, **kw)["published"] == len(rows) - 1                  # floor
    # WITH ONE ROW A COMMENT, THE FOLD IS THE ENGINE'S COUNT (`posted.tally` against `metrics`): every row here hangs on
    # its own comment, so one per comment and one per row are one figure, class by class and category by category.
    tally = posted.tally(db, posted.Population(ALL_SHOWN_IID, 30))
    assert tally.classes[""] == metrics.totals(db, **kw)["published"]
    assert {cls: tally.classes[cls] for cls in badges.SEVERITY_WORDS} == metrics.published_by_class(db, **kw)
    assert sorted(tally.categories) == sorted((key, n) for key, n, *_split in metrics.proposed_categories(db, **kw))
    searched = metrics.search_files(db, [ALL_SHOWN_IID], "src/")
    assert [(r[0], r[2], *r[3:]) for r in searched] == posted.search_files(db, [ALL_SHOWN_IID], "src/")
    assert [r[0] for r in searched] == ["src/c.py", "src/b.py", "src/a.py"]                      # newest first, not by name
    assert [r[4] for r in searched] == ["all-1", "all-2", "all-3"]                                # a.py: its newer review


def test_a_population_no_scan_reached_has_no_reading_and_is_never_zero(db):
    """`None` is "nobody was asked", and a repository whose only findings are held reads it however loud their thumbs are,
    as one whose shown finding was not scanned yet does. A scanned shown finding is the control."""
    _installation(db, ALL_SHOWN_IID)
    for n, (repo, published, mark, up, down) in enumerate((
            ("acme/held", False, "sensitivity", 1, 1),      # held, and scanned: its thumbs are not on the pull request
            ("acme/unscanned", True, None, None, None),     # shown, and nobody has looked at its comment yet
            ("acme/scanned", True, None, 1, 0))):
        _review(db, f"vote-{n}", ALL_SHOWN_IID, repo, age_hours=n + 1)
        _finding(db, f"vote-{n}", n, published=published, held_by=mark, severity=_SUGGESTION, file=f"{n}.py",
                 up=up, down=down)
    read = {repo: posted.tally(db, posted.Population(ALL_SHOWN_IID, 30, repo)).reacted
            for repo in ("acme/held", "acme/unscanned", "acme/scanned")}
    assert read == {"acme/held": None, "acme/unscanned": None, "acme/scanned": (1, 1)}


def test_a_window_outside_the_clamp_reads_as_thirty_days(db):
    """`days` clamps as `metrics._days` does, so a customer page and the operator's cannot answer two windows. A review
    20 days old is outside a seven-day window and inside the thirty-day one an unknown width falls back to."""
    _installation(db, ALL_SHOWN_IID)
    _review(db, "clamp-new", ALL_SHOWN_IID, "acme/api")
    _review(db, "clamp-mid", ALL_SHOWN_IID, "acme/api", age_days=20)
    _review(db, "clamp-old", ALL_SHOWN_IID, "acme/api", age_days=40)
    for n, rid in enumerate(("clamp-new", "clamp-mid", "clamp-old")):
        _finding(db, rid, n, published=True, held_by=None, severity=_SUGGESTION, file=f"{n}.py", lens="lite:security")
    assert 17 not in metrics.WINDOWS and 7 in metrics.WINDOWS and 30 in metrics.WINDOWS and 40 < max(metrics.WINDOWS)
    def shown(days: int) -> int:
        return posted.tally(db, posted.Population(ALL_SHOWN_IID, days)).classes[""]
    assert shown(7) == 1 and shown(30) == 2                                                    # the two real windows differ
    assert shown(17) == 2
    assert len(posted.listed(db, posted.Population(ALL_SHOWN_IID, 17), limit=10)) == 2
