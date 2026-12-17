"""A code scan's finding stays until its code changes or a reader closes it. Two scans of the same code agree on a third
of what they find (measured on 2026-11-12), so the latest scan's list holds:
- what it found;
- what earlier scans found that is still in the code (`kept`);
- once, what earlier scans found whose code changed (`gone`, "Düzeltilmiş görünen").

What is tested:
- `look.scan.relocate` and `code_scan_job.keep` over a tree on disk (no database, no model);
- the store's rows, counts and closings;
- the report's three lists, and the two doors that close a finding and open it again.
"""
from __future__ import annotations

import dataclasses
import datetime as dt

import pytest

from diffox.look import scan
from diffox.look.scan_finding import FOUND, GONE, KEPT, NEW, Finding, cwe_number
from diffox.service import code_scan_job, code_scan_store

UTC = dt.timezone.utc
EARLIER = dt.datetime(2026, 8, 20, 9, 0, tzinfo=UTC)
FIRST = dt.datetime(2026, 8, 1, 9, 0, tzinfo=UTC)
#: A file's TEXT, written to a temporary tree for a finding to point at; nothing here imports or runs it.
CODE = ["import os", "", "def run(cmd):", "    os.system(cmd)", "    return True", "", "def other():", "    pass"]


def _f(rank=1, *, path="app.py", start=3, end=4, lines=None, severity="high", **over) -> Finding:
    """A finding whose excerpt is the tree's own lines `start`..`end` of `CODE` (or `lines`), as `checked` writes it."""
    shown = tuple((n, scan.excerpt_line(text)) for n, text in
                  (lines if lines is not None else [(n, CODE[n - 1]) for n in range(start, end + 1)]))
    base = dict(rank=rank, severity=severity, path=path, line_start=start, line_end=end, cwe="CWE-78", cls="command injection",
                attacker_path="in", impact="out", fix="fix", excerpt=shown, title="Command injection")
    base.update(over)
    return Finding(**base)


def _tree(tmp_path, text=CODE, name="app.py"):
    (tmp_path / name).write_text("\n".join(text) + "\n", encoding="utf-8")
    return tmp_path


def _keep(*args, **kwargs) -> list:
    """`code_scan_job.keep`'s list, for the tests that read nothing else of its answer."""
    return code_scan_job.keep(*args, **kwargs).listed


def _refused(path):
    """`look.scan._read_lines` for a file that is in the tree and cannot be read."""
    raise PermissionError(13, "Permission denied", str(path))


def _undecodable(path):
    raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")


# --- where an earlier finding is now (`look.scan.relocate`) ---------------------------------------------------------------

class TestRelocate:
    def test_code_where_it_was_is_where_it_was(self, tmp_path):
        f = _f()
        assert scan.relocate(f, _tree(tmp_path)) == f

    def test_code_moved_down_is_found_with_its_lines_moved_as_far(self, tmp_path):
        moved = scan.relocate(_f(), _tree(tmp_path, ["# a", "# b", "# c"] + CODE))
        assert (moved.line_start, moved.line_end) == (6, 7)
        assert [n for n, _text in moved.excerpt] == [6, 7]

    def test_changed_code_is_not_there(self, tmp_path):
        changed = CODE[:3] + ["    subprocess.run(cmd, shell=False)"] + CODE[4:]
        assert scan.relocate(_f(), _tree(tmp_path, changed)) is None

    def test_a_file_that_is_gone_is_code_that_is_gone(self, tmp_path):
        _tree(tmp_path, name="other.py")
        assert scan.relocate(_f(), tmp_path) is None

    @pytest.mark.parametrize("reader", [_refused, _undecodable])
    def test_a_file_that_cannot_be_read_is_unread_and_not_gone(self, tmp_path, monkeypatch, reader):
        """Called gone, a finding whose file nobody read reads "looks fixed"."""
        root = _tree(tmp_path)
        assert scan.relocate(_f(), root) == _f(), "the control: the same file, read"
        monkeypatch.setattr(scan, "_read_lines", reader)
        with pytest.raises(scan.Unread):
            scan.relocate(_f(), root)

    def test_a_file_the_fetch_left_out_is_unread_and_one_it_did_not_was_deleted(self, tmp_path):
        """Absent from the tree is not absent from the branch: a file past the fetch's blob limit is left out of the tree
        (`security.fetch.Fetched.left_out_paths`). Only a file the fetch did not leave out is gone from the branch."""
        root = _tree(tmp_path, name="other.py")
        with pytest.raises(scan.Unread):
            scan.relocate(_f(), root, left_out=("big.js", "app.py"))
        assert scan.relocate(_f(), root, left_out=("big.js",)) is None

    @pytest.mark.parametrize("way", [1, -1], ids=["down", "up"])
    def test_a_one_line_excerpt_is_followed_as_far_as_its_reach_and_no_further(self, tmp_path, way):
        """One line may be a line a file repeats, and a finding whose own line changed was once carried to a copy
        anywhere in its file. Here the old line changed, and the file's only other copy sits exactly `ONE_LINE_REACH`
        lines away (followed), then one line further (not)."""
        reach = scan.ONE_LINE_REACH
        old = reach + 10
        f = _f(start=old, end=old, lines=[(old, "    return True")])
        for away, followed in ((reach, True), (reach + 1, False)):
            text = ["# pad"] * (old + reach + 10)
            text[old + way * away - 1] = "    return True"
            moved = scan.relocate(f, _tree(tmp_path, text))
            assert (moved and moved.line_start) == (old + way * away if followed else None), (away, followed)

    def test_an_excerpt_of_several_lines_is_followed_anywhere_in_its_file(self, tmp_path):
        """A run of several lines is specific: no stored finding's file repeats one, so it keeps the whole file."""
        far = 3 * scan.ONE_LINE_REACH
        moved = scan.relocate(_f(), _tree(tmp_path, ["# pad"] * far + CODE))
        assert (moved.line_start, moved.line_end) == (3 + far, 4 + far)

    def test_of_two_copies_the_nearest_to_the_old_place_wins(self, tmp_path):
        twice = CODE + ["# pad"] * 20 + CODE
        near = scan.relocate(_f(), _tree(tmp_path, twice))
        assert near.line_start == 3, "the copy at its old place, not the one 28 lines down"
        far = scan.relocate(_f(start=30, end=31, lines=[(30, CODE[2]), (31, CODE[3])]), _tree(tmp_path, twice))
        assert far.line_start == 31, "the copy nearest line 30 is the second one"

    def test_a_secret_files_finding_stays_while_its_file_reaches_its_line(self, tmp_path):
        """A file whose text is the secret stores no line to compare (`look.scan._shows_no_line`), so its finding is checked
        by its file alone. It errs toward staying open: called fixed, a secret still in the file would be a miss, and
        missing nothing comes first."""
        blind = _f(start=5, end=6, lines=[])
        assert scan.relocate(blind, _tree(tmp_path)) == blind
        assert scan.relocate(blind, _tree(tmp_path, CODE[:5])) is None, "the file no longer reaches its last line"


# --- the latest scan's whole list (`code_scan_job.keep`) -----------------------------------------------------------------

class TestKeep:
    def test_a_finding_found_again_keeps_its_first_day_and_its_closing(self, tmp_path):
        closed_at = dt.datetime(2026, 8, 25, tzinfo=UTC)
        earlier = [dataclasses.replace(_f(), first_seen=FIRST, closed_at=closed_at, finding_id=91)]
        listed = _keep(earlier, [_f(start=4, end=5)], _tree(tmp_path), earlier_at=EARLIER, had_scan=True)
        assert [(f.state, f.first_seen, f.closed_at, f.line_start) for f in listed] == [(FOUND, FIRST, closed_at, 4)]
        assert listed[0].finding_id is None, "a row is the store's to number"

    def test_a_finding_no_earlier_scan_had_is_new_and_on_a_first_scan_found(self, tmp_path):
        root = _tree(tmp_path)
        assert [f.state for f in _keep([], [_f()], root, earlier_at=EARLIER, had_scan=True)] == [NEW]
        assert [f.state for f in _keep([], [_f()], root, earlier_at=None, had_scan=False)] == [FOUND]
        assert _keep([], [_f()], root, earlier_at=None, had_scan=False)[0].first_seen is None, \
            "the store writes a first sighting as now"

    def test_an_earlier_finding_not_reported_again_stays_while_its_code_is_there(self, tmp_path):
        earlier = [dataclasses.replace(_f(), first_seen=FIRST)]
        root = _tree(tmp_path, ["# moved"] + CODE)
        (kept,) = _keep(earlier, [], root, earlier_at=EARLIER, had_scan=True)
        assert (kept.state, kept.first_seen, kept.line_start, kept.line_end) == (KEPT, FIRST, 4, 5)

    def test_an_earlier_finding_whose_file_was_not_read_stays_where_it_was_and_is_counted_apart(self, tmp_path, monkeypatch):
        """Kept, and not gone, and counted apart from the kept ones whose code
        was found, so the journal can tell "still in the code" from "not looked at"."""
        earlier = [dataclasses.replace(_f(), first_seen=FIRST)]
        root = _tree(tmp_path, ["# moved"] + CODE)
        found = code_scan_job.keep(earlier, [], root, earlier_at=EARLIER, had_scan=True)
        assert ([(f.state, f.line_start) for f in found.listed], found.unread) == ([(KEPT, 4)], 0), \
            "the control: its file read, and its code found one line down"
        monkeypatch.setattr(scan, "_read_lines", _refused)
        unread = code_scan_job.keep(earlier, [], root, earlier_at=EARLIER, had_scan=True)
        assert ([(f.state, f.line_start, f.first_seen) for f in unread.listed], unread.unread) == ([(KEPT, 3, FIRST)], 1), \
            "kept at its old place: nothing says where its code is now"

    def test_an_earlier_finding_in_a_file_the_fetch_left_out_stays_and_one_in_a_deleted_file_goes(self, tmp_path):
        earlier = [dataclasses.replace(_f(), first_seen=FIRST)]
        root = _tree(tmp_path, name="other.py")
        left = code_scan_job.keep(earlier, [], root, earlier_at=EARLIER, had_scan=True, left_out=("app.py",))
        assert ([f.state for f in left.listed], left.unread) == ([KEPT], 1)
        deleted = code_scan_job.keep(earlier, [], root, earlier_at=EARLIER, had_scan=True)
        assert ([f.state for f in deleted.listed], deleted.unread) == ([GONE], 0)

    def test_a_row_with_no_first_day_takes_the_earlier_scans(self, tmp_path):
        (kept,) = _keep([_f()], [], _tree(tmp_path), earlier_at=EARLIER, had_scan=True)
        assert kept.first_seen == EARLIER

    def test_an_earlier_finding_whose_code_changed_is_gone_and_said_once(self, tmp_path):
        changed = _tree(tmp_path, CODE[:3] + ["    subprocess.run(cmd)"] + CODE[4:])
        earlier = [dataclasses.replace(_f(), first_seen=FIRST, closed_at=EARLIER)]
        (gone,) = _keep(earlier, [], changed, earlier_at=EARLIER, had_scan=True)
        assert (gone.state, gone.first_seen, gone.closed_at) == (GONE, FIRST, None)
        assert _keep([gone], [], changed, earlier_at=EARLIER, had_scan=True) == [], \
            "a gone row of the last scan is not carried again"

    def test_this_scans_findings_come_first_then_the_kept_by_severity_then_the_gone(self, tmp_path):
        root = _tree(tmp_path, CODE + ["# end"])
        low = _f(1, start=7, end=8, severity="low", title="low")
        critical = _f(2, start=1, end=1, severity="critical", title="critical")
        changed = _f(3, start=1, end=1, lines=[(1, "import sys")], severity="critical", title="changed")
        mine = _f(start=3, end=4, severity="medium", title="mine")
        listed = _keep([low, critical, changed], [mine], root, earlier_at=EARLIER, had_scan=True)
        assert [(f.rank, f.title, f.state) for f in listed] == [
            (1, "mine", NEW), (2, "critical", KEPT), (3, "low", KEPT), (4, "changed", GONE)]

    def test_a_new_secret_in_a_file_whose_other_finding_was_closed_arrives_open(self, tmp_path):
        """A secret file's findings show no line, and matched by an equal fingerprint
        of the file alone, a new one would have taken the closed one's closing."""
        _tree(tmp_path, ["A=1", "B=2", "C=3", "D=4"], name=".env")
        closed = dataclasses.replace(_f(path=".env", start=1, end=1, lines=[]), first_seen=FIRST, closed_at=EARLIER)
        fresh = _f(path=".env", start=4, end=4, lines=[])
        listed = _keep([closed], [fresh], tmp_path, earlier_at=EARLIER, had_scan=True)
        assert [(f.line_start, f.state, f.closed_at) for f in listed] == [(4, NEW, None), (1, KEPT, EARLIER)]

    def test_one_issue_named_by_a_related_cwe_on_the_same_lines_is_the_same_issue(self, tmp_path):
        """Measured on 2026-11-12: 8 of 28 same-place pairs across two scans differed in CWE and each was one issue (78
        and 88 among them). Split by CWE, a quarter of them would show twice."""
        earlier = [dataclasses.replace(_f(cwe="CWE-78"), first_seen=FIRST)]
        listed = _keep(earlier, [_f(start=4, end=5, cwe="CWE-88")], _tree(tmp_path), earlier_at=EARLIER,
                                    had_scan=True)
        assert [(f.state, f.first_seen) for f in listed] == [(FOUND, FIRST)]

    def test_a_closing_does_not_cross_to_another_cwe_on_overlapping_lines(self, tmp_path):
        """A closed CWE-78 on line 4, missed by this scan, and a CWE-79 reported on lines
        4-5. The place makes them one issue; the reader's closing was said of the injection, so the XSS arrives open."""
        injection = _f(start=4, end=4, cwe="CWE-78", title="Command injection")
        earlier = [dataclasses.replace(injection, first_seen=FIRST, closed_at=EARLIER)]
        xss = _f(start=4, end=5, cwe="CWE-79", title="XSS")
        listed = _keep(earlier, [xss], _tree(tmp_path), earlier_at=EARLIER, had_scan=True)
        assert [(f.title, f.state, f.closed_at) for f in listed] == [("XSS", FOUND, None)]

    def test_the_same_code_moved_and_relabelled_is_still_the_same_issue(self, tmp_path):
        """Matching compares the code without its CWE (`_same_issue`, `cwe=""`): moved down three lines and named CWE-88
        instead of CWE-78, it is one issue, and shows once."""
        moved = ["# a", "# b", "# c"] + CODE
        earlier = [dataclasses.replace(_f(cwe="CWE-78"), first_seen=FIRST)]
        again = _f(start=6, end=7, lines=[(6, CODE[2]), (7, CODE[3])], cwe="CWE-88")
        listed = _keep(earlier, [again], _tree(tmp_path, moved), earlier_at=EARLIER, had_scan=True)
        assert [(f.state, f.first_seen, f.line_start) for f in listed] == [(FOUND, FIRST, 6)]

    def test_two_unnumbered_cwes_are_one_only_when_they_say_the_same(self, tmp_path):
        """Read as two `None`s, any two unnumbered findings were one CWE."""
        earlier = [dataclasses.replace(_f(cwe="injection"), first_seen=FIRST, closed_at=EARLIER)]
        other = _keep(earlier, [_f(start=4, end=5, cwe="scripting")], _tree(tmp_path), earlier_at=EARLIER,
                                   had_scan=True)
        same = _keep(earlier, [_f(start=4, end=5, cwe="Injection ")], _tree(tmp_path), earlier_at=EARLIER,
                                  had_scan=True)
        assert [f.closed_at for f in other] == [None] and [f.closed_at for f in same] == [EARLIER]

    def test_one_earlier_finding_matches_one_finding_of_this_scan(self, tmp_path):
        earlier = [dataclasses.replace(_f(), first_seen=FIRST)]
        listed = _keep(earlier, [_f(1), _f(2, start=4, end=4)], _tree(tmp_path), earlier_at=EARLIER,
                                    had_scan=True)
        assert [f.state for f in listed] == [FOUND, NEW]


class TestCweNumber:
    @pytest.mark.parametrize(("text", "number"), [("CWE-89", 89), ("cwe 79", 79), ("CWE: 1333", 1333),
                                                  ("SQL injection", None), ("", None), (None, None)])
    def test_the_number_is_read_out_of_what_the_model_wrote(self, text, number):
        assert cwe_number(text) == number


class TestFingerprint:
    def test_the_same_code_moved_is_the_same_finding_and_changed_code_is_another(self):
        here = code_scan_store.fingerprint("app.py", ((3, "a"), (4, "b")), lines=(3, 4), cwe="CWE-89")
        assert code_scan_store.fingerprint("app.py", ((30, "a"), (31, "b  ")), lines=(30, 31), cwe="CWE-89") == here, \
            "line numbers and trailing blanks"
        assert code_scan_store.fingerprint("app.py", ((3, "a"), (4, "c")), lines=(3, 4), cwe="CWE-89") != here
        assert code_scan_store.fingerprint("lib.py", ((3, "a"), (4, "b")), lines=(3, 4), cwe="CWE-89") != here

    def test_a_different_cwe_on_the_same_code_is_another_closing_and_unnumbered_ones_compare_their_words(self):
        """A closing is said of the issue the CWE names."""
        here = code_scan_store.fingerprint("app.py", ((3, "a"),), lines=(3, 3), cwe="CWE-78")
        assert code_scan_store.fingerprint("app.py", ((3, "a"),), lines=(3, 3), cwe="cwe 78") == here
        assert code_scan_store.fingerprint("app.py", ((3, "a"),), lines=(3, 3), cwe="CWE-79") != here
        words = code_scan_store.fingerprint("app.py", ((3, "a"),), lines=(3, 3), cwe="Command  injection")
        assert code_scan_store.fingerprint("app.py", ((3, "a"),), lines=(3, 3), cwe="command injection") == words
        assert code_scan_store.fingerprint("app.py", ((3, "a"),), lines=(3, 3), cwe="Cross-site scripting") != words

    def test_a_finding_that_shows_no_line_is_keyed_by_its_lines_and_not_by_its_file_alone(self):
        """Keyed by its path alone, closing one finding of an `.env` closed them all."""
        first = code_scan_store.fingerprint(".env", (), lines=(3, 3), cwe="CWE-89")
        assert code_scan_store.fingerprint(".env", (), lines=(3, 3), cwe="CWE-89") == first
        assert code_scan_store.fingerprint(".env", (), lines=(7, 7), cwe="CWE-89") != first
        assert code_scan_store.fingerprint("other.env", (), lines=(3, 3), cwe="CWE-89") != first


# --- the store and the report (a database) ---------------------------------------------------------------------------

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service.code_scan_seeds import (  # noqa: E402 - after the importorskip, on purpose
    IID, RID, _account, _finding, _scanned,
)
from tests.service.test_the_code_scan_job import I as JOB_I  # noqa: E402
from tests.service.test_the_code_scan_job import R as JOB_R  # noqa: E402
from tests.service.test_the_code_scan_job import TURKISH, _queue, _run, _submitted, _written  # noqa: E402
from tests.service.test_the_code_scan_job import _finding as _item  # noqa: E402
from tests.service.test_the_code_scan_job import _install as _job_install  # noqa: E402
from tests.service.test_the_code_scan_job import local_fetch  # noqa: E402, F401 - a fixture, asked for by name
from tests.service.test_the_security_report import served  # noqa: E402, F401 - a fixture, asked for by name

#: THE DATABASE'S TESTS ONLY: the classes above need none, and the gate would skip them where no test database is set.
_needs_db = pytest.mark.usefixtures("_database_gate")


def _list(db):
    return code_scan_store.report(db, IID, RID)[1]


def _other(start):
    """An excerpt whose code differs from `_finding`'s own ("first line", "second line"), so the two are two fingerprints."""
    return ((start, f"other code at {start}"), (start + 1, "and its next line"))


@_needs_db
class TestTheStore:
    def test_each_row_keeps_its_state_and_first_day_and_the_scan_counts_what_it_reported(self, db):
        _account(db)
        sid = _scanned(db, _finding(1, state=NEW), _finding(2, start=20, end=21, state=KEPT, first_seen=FIRST),
                       _finding(3, start=30, end=31, state=GONE, first_seen=FIRST))
        listed = _list(db)
        assert [(f.state, f.first_seen == FIRST) for f in listed] == [(NEW, False), (KEPT, True), (GONE, True)]
        assert listed[0].first_seen is not None, "a first sighting is written as now"
        assert all(f.finding_id for f in listed)
        assert code_scan_store.get(db, sid).findings == 1, "the scan's own count says what it reported, not what it carried"

    def test_a_state_it_does_not_know_is_refused(self, db):
        _account(db)
        with pytest.raises(ValueError):
            _scanned(db, _finding(1, state="maybe"))

    def test_the_overview_counts_the_open_ones_only(self, db):
        _account(db)
        _scanned(db, _finding(1, severity="critical", state=GONE), _finding(2, start=20, end=21, severity="low", excerpt=_other(20)),
                 _finding(3, start=30, end=31, severity="high", excerpt=_other(30)))
        open_high = next(f for f in _list(db) if f.rank == 3)
        assert code_scan_store.latest(db, IID, [RID])[RID].counts == (2, "high"), "the gone row is not counted"
        assert code_scan_store.close(db, IID, RID, open_high.finding_id, closed_by=7)
        assert code_scan_store.latest(db, IID, [RID])[RID].counts == (1, "low"), "nor the closed one"

    def test_closing_names_an_open_finding_of_this_repositorys_latest_scan_only(self, db):
        _account(db)
        _scanned(db, _finding(1), _finding(2, start=20, end=21, state=GONE))
        open_one, gone = _list(db)
        assert code_scan_store.close(db, IID, RID, open_one.finding_id, closed_by=7)
        assert code_scan_store.close(db, IID, RID, open_one.finding_id, closed_by=7), "a second press changes nothing"
        assert db.execute("SELECT count(*), max(closed_by) FROM code_finding_closures WHERE installation_id = %s "
                          "AND repository_id = %s", (IID, RID)).fetchone() == (1, 7)
        assert not code_scan_store.close(db, IID, RID, gone.finding_id, closed_by=7), "a gone row cannot be closed"
        assert not code_scan_store.close(db, IID, RID + 1, open_one.finding_id, closed_by=7), "nor from another repository"
        assert not code_scan_store.close(db, IID + 1, RID, open_one.finding_id, closed_by=7), "nor from another account"
        assert _list(db)[0].closed_at is not None
        assert code_scan_store.reopen(db, IID, RID, open_one.finding_id)
        assert _list(db)[0].closed_at is None

    def test_a_closed_finding_stays_closed_on_a_later_scan_that_names_its_lines_otherwise(self, db):
        _account(db)
        _scanned(db, _finding(1))
        first = _list(db)[0]
        code_scan_store.close(db, IID, RID, first.finding_id, closed_by=7)
        # THE NEXT SCAN REPORTS THE SAME ISSUE ON A WIDER RANGE: another fingerprint, which `keep` hands in closed.
        wider = _finding(1, start=9, end=12, excerpt=((9, "zeroth line"), (10, "first line"), (11, "second line")),
                         state=FOUND, closed_at=_list(db)[0].closed_at)
        _scanned(db, wider)
        assert _list(db)[0].closed_at is not None

    def test_a_closing_does_not_cross_to_another_cwe_on_the_very_same_lines(self, db):
        """On the same lines and the same code, the closing's fingerprint used to match a
        different issue the next scan put there. The CWE is part of it now: a CWE-79 there arrives open, a CWE-78 closed."""
        _account(db)
        _scanned(db, _finding(1, cwe="CWE-78"))
        code_scan_store.close(db, IID, RID, _list(db)[0].finding_id, closed_by=7)
        _scanned(db, _finding(1, cwe="CWE-79", state=FOUND))
        assert _list(db)[0].closed_at is None, "another issue on those lines is open"
        _scanned(db, _finding(1, cwe="CWE-78", state=FOUND))
        assert _list(db)[0].closed_at is not None, "the issue the reader closed stays closed"

    def test_two_findings_on_identical_lines_of_one_file_are_closed_together(self, db):
        """`fingerprint` holds no line number, so a closing survives a line added above; this is its price, said."""
        _account(db)
        _scanned(db, _finding(1), _finding(2, start=40, end=41, excerpt=((40, "first line"), (41, "second line"))),
                 _finding(3, start=60, end=61, excerpt=_other(60)))
        one, twin, other = _list(db)
        code_scan_store.close(db, IID, RID, one.finding_id, closed_by=7)
        assert [f.closed_at is not None for f in _list(db)] == [True, True, False]

    def test_two_findings_of_one_secret_file_are_closed_one_by_one(self, db):
        _account(db)
        _scanned(db, _finding(1, path=".env", start=2, end=2, excerpt=()), _finding(2, path=".env", start=5, end=5, excerpt=()))
        first, _second = _list(db)
        code_scan_store.close(db, IID, RID, first.finding_id, closed_by=7)
        assert [f.closed_at is not None for f in _list(db)] == [True, False]

    def test_a_repository_left_with_no_scan_forgets_its_closings(self, db):
        _account(db)
        sid = _scanned(db, _finding(1))
        code_scan_store.close(db, IID, RID, _list(db)[0].finding_id, closed_by=7)
        db.execute("UPDATE code_scans SET queued_at = now() - interval '40 days' WHERE scan_id = %s", (sid,))
        code_scan_store.forget_old(db)
        assert db.execute("SELECT count(*) FROM code_finding_closures WHERE installation_id = %s AND repository_id = %s",
                          (IID, RID)).fetchone() == (0,)


@_needs_db
class TestTheJob:
    """The job end to end, over a real repository served from disk (`test_the_code_scan_job`'s world): `src/pay.py` is
    `x = 1` and a live-shaped key on line 2."""

    def test_a_carry_that_fails_fails_the_scan_as_carry_and_charges_nothing(self, db, local_fetch, monkeypatch):  # noqa: F811 - the imported fixture
        """An absorbed error must reach the caller (CLAUDE.md): settled with this scan's
        findings alone, the earlier ones would have gone with nothing on the row to say so."""
        _job_install(db)
        _run(db, _queue(db), [*_submitted(_item()), _written(TURKISH)])
        def broken(*args, **kwargs):
            raise OSError("the tree went away")
        monkeypatch.setattr(code_scan_job, "keep", broken)
        sid = _queue(db)
        _run(db, sid, [*_submitted()])
        row = code_scan_store.get(db, sid)
        assert (row.state, row.error) == ("failed", "carry") and row.charged_usd is None
        assert db.execute("SELECT count(*) FROM balance_events WHERE reference = %s",
                          (f"code-scan:{sid}",)).fetchone() == (0,)
        assert [f.state for f in code_scan_store.report(db, JOB_I, JOB_R)[1]] == [FOUND], "the earlier list is untouched"
