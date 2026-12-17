"""The capture rows must survive the clone that produced them.

🔴 THE DEFECT THIS PACKAGE EXISTS TO STOP: `--capture` wrote a review's fingerprinted
findings into the clone, and `review`'s `finally` deleted the clone. Twenty-two hosted
reviews and $3.556 later, `select count(*) from findings` answered 0 — the table had been
designed, its insertion order argued for at length in `schema.sql`, and never written to.

The fixture in `capture_rows.json` is not imagined. It was cut from a real capture file
and trimmed to the fields `finding_row` reads, keeping
one row of each shape that file actually contains: published-and-anchored,
never-anchored (`fingerprint: None`), and absorbed-by-a-gate.
"""
from __future__ import annotations

import json
import pathlib

import pytest

from diffox.service import records

ROWS = json.loads((pathlib.Path(__file__).parent / "capture_rows.json").read_text())


def test_the_review_id_is_the_SERVICE_S_AND_NEVER_THE_ROW_S():
    """🔴 The one mistake that would fail every insert, and it reads as correct.

    A capture row carries the ENGINE's review id — a hash of the diff — while
    `findings.review_id` is a foreign key to `reviews`, whose id the front door derives
    from the delivery. They are different hashes of different things. This repository
    already paid for that confusion once in a fixture where both sides said `'rid-1'`
    and therefore agreed; here the two ids are shown to be UNEQUAL first, so the
    assertion cannot pass by coincidence.
    """
    row = ROWS["published"]
    assert row["review_id"] != "svc-review-1", "fixture no longer proves anything"
    assert records.finding_row(row, review_id="svc-review-1")[
        # `fingerprint` is column 0; the review id is not in the tuple at all — it is
        # prepended by `record_findings` from the caller's argument.
        0
    ] == row["fingerprint"]
    assert row["review_id"] not in records.finding_row(row, review_id="svc-review-1")


def test_a_never_anchored_finding_keeps_a_NULL_fingerprint():
    """Not an invented one. An invented identity attaches one finding's history to another."""
    assert ROWS["unanchored"]["fingerprint"] is None
    assert records.finding_row(ROWS["unanchored"], review_id="r")[0] is None


def test_the_quotation_survives_as_a_HASH_and_the_prose_does_not():
    row = ROWS["published"]
    quote = row["finding"]["anchor"]["existing_code"]
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(row, review_id="r")))
    assert columns["anchor_quote_sha"] and len(columns["anchor_quote_sha"]) == 64
    # The evidence itself is nowhere in the row that reaches the database.
    assert all(quote not in str(value) for value in columns.values())


def test_a_trace_becomes_stage_passed_pairs_and_carries_NO_prose():
    """🔴 NEITHER OF THE TWO ASSERTIONS THIS REPLACES EVER READ A `passed` VALUE. One
    compared stage NAMES, the other compared KEY SETS — so hard-coding `"passed": True`
    in `records.py` shipped with the whole suite green, and every finding then landed in
    the database claiming it passed every gate. DEDUP/K0/FLOOR absorption, which is the
    only reason this column exists, became unrecoverable. Found by an adversarial audit
    that made that exact edit and measured 3654 green.

    Dict equality subsumes the old key-set check — a `reason` or an `evidence` key still
    fails it — and adds the values the old form ignored.
    """
    row = ROWS["absorbed"]
    # THE FIXTURE HAS TO CARRY A FALSE, or the assertion below holds for a constant `True`.
    # `capture_rows.json` is regenerated preferring a row absorbed by a gate for exactly
    # this reason; the check is here so a future regeneration cannot silently drop it.
    assert any(s["passed"] is False for s in row["trace"]), "fixture proves nothing"
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(row, review_id="r")))
    stages = json.loads(columns["trace_stages"])
    assert stages == [{"stage": s["stage"], "passed": s["passed"]} for s in row["trace"]], \
        "a `reason` or an `evidence` list here is the prose the schema refuses to store"


def test_the_lens_column_holds_the_TITLE_the_service_names_agents_by():
    """`findings.lens` feeds the reactions tally (`refresh_agent_standing`), the held
    worklist's chips and the console's agent rows, and every one of them is keyed by the
    lens TITLE (`comment/badges.AGENTS`). The capture carries both names, and several
    finder lenses share the key `correctness` (`learn/capture.py` says why the title is
    the one to group by) — a column holding the key tallied those agents as one and left
    all but the first with no standing at all.
    """
    row = ROWS["published"]
    title, key = row["finding"]["lens_title"], row["finding"]["lens"]
    assert title and title != key, "fixture proves nothing"
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(row, review_id="r")))
    assert columns["lens"] == title


def test_a_row_written_before_titles_existed_keeps_its_lens_key():
    row = json.loads(json.dumps(ROWS["published"]))
    del row["finding"]["lens_title"]
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(row, review_id="r")))
    assert columns["lens"] == row["finding"]["lens"]


def test_an_ABSENT_field_is_None_and_never_a_default():
    """Rule 3. A confidence of 0.0 is a model saying "certainly not"; an absent one is
    nobody having asked, and a `.get(x) or 0.0` prints the second when the first is true.

    Measured on the stored artifacts: 3997 of 4001 rows carry `self_confidence`, so the
    four that do not are a real case rather than a hypothetical one.
    """
    row = json.loads(json.dumps(ROWS["published"]))
    del row["finding"]["self_confidence"]
    row["finding"]["confidence"] = 0.0
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(row, review_id="r")))
    assert columns["self_confidence"] is None
    assert columns["confidence"] == 0.0, "a measured zero must not become a NULL either"


def test_a_row_with_no_finding_at_all_still_lands():
    """A capture must never drop a row: the negatives are the whole point of the file."""
    columns = dict(zip(records._FINDING_COLUMNS,
                       records.finding_row({"published": True}, review_id="r")))
    assert columns["published"] is True
    assert columns["file"] is None and columns["fingerprint"] is None


def test_the_INSERT_carries_the_caller_s_order():
    """Rule 6 in `schema.sql`: `index_by_fingerprint` walks by `seq` and the FIRST row
    wins a fingerprint, so the walk order decides which review a verdict is filed under.
    """
    seen = []

    class _Cursor:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def executemany(self, _sql, params): seen.extend(params)

    class _Conn:
        def cursor(self): return _Cursor()

    order = [ROWS["published"], ROWS["unanchored"], ROWS["absorbed"]]
    assert records.record_findings(_Conn(), "r", order) == 3
    assert [p[1] for p in seen] == [r["fingerprint"] for r in order]
    assert all(p[0] == "r" for p in seen)


def test_nothing_is_inserted_for_a_review_with_no_findings():
    class _Conn:
        def cursor(self): raise AssertionError("an empty capture must not open a cursor")

    assert records.record_findings(_Conn(), "r", []) == 0


@pytest.mark.parametrize("bad", ["{not json", "[]", '"a string"'])
def test_an_unreadable_line_is_COUNTED_and_the_readable_ones_still_land(tmp_path, bad):
    """`learn/capture.py` APPENDS, so a crash mid-write leaves exactly one stump.
    Dropping the whole file over it would throw away the rows that ARE readable.
    """
    from diffox.service import handler

    path = tmp_path / "capture.jsonl"
    path.write_text(json.dumps(ROWS["published"]) + "\n" + bad + "\n"
                    + json.dumps(ROWS["absorbed"]) + "\n")
    kept, unreadable = handler._capture_rows(path)
    assert unreadable == 1
    assert [r["fingerprint"] for r in kept] == [
        ROWS["published"]["fingerprint"], ROWS["absorbed"]["fingerprint"]]


#: A stump as a crash leaves it in a Turkish capture: `learn/capture.py` writes `ensure_ascii=False`, so `ç` is two
#: bytes on disk, and this line stops after the first of them.
_CUT_INSIDE_A_LETTER = json.dumps({"fingerprint": "cut", "finding": {"claim_reader": "kaç"}},
                                  ensure_ascii=False).encode()
_CUT_INSIDE_A_LETTER = _CUT_INSIDE_A_LETTER[:_CUT_INSIDE_A_LETTER.index("ç".encode()) + 1]


@pytest.mark.parametrize("where", ["mid-file", "last-line"])
def test_a_stump_CUT_INSIDE_A_LETTER_is_one_unreadable_line_too(tmp_path, where):
    """🔴 A CRASH CUTS AT A BYTE, NOT AT A CHARACTER. The reader decoded the whole file as text, so a stump that
    ended between the two bytes of a Turkish letter raised `UnicodeDecodeError` out of every caller — the titles,
    the suggestions, the translation, the findings record, the call ledger and the floor's count — and each of
    them catches `OSError` alone, promising that the one bad line is counted and not fatal. Found by the
    reader-seat branch's whole review, on the titles; the reader is where all six meet."""
    from diffox.service import handler

    first, last = (json.dumps(ROWS[name]).encode() + b"\n" for name in ("published", "absorbed"))
    path = tmp_path / "capture.jsonl"
    path.write_bytes(first + _CUT_INSIDE_A_LETTER + b"\n" + last if where == "mid-file"
                     else first + last + _CUT_INSIDE_A_LETTER)
    kept, unreadable = handler._capture_rows(path)
    assert unreadable == 1
    assert [r["fingerprint"] for r in kept] == [
        ROWS["published"]["fingerprint"], ROWS["absorbed"]["fingerprint"]]


@pytest.mark.parametrize("end", [b"\n", b"\r\n", b"\r"], ids=["LF", "CRLF", "CR"])
def test_a_line_ends_where_the_text_mode_ended_it(tmp_path, end):
    """Reading bytes must not narrow where a line ends. The text mode this reader used split at
    `\\n`, `\\r\\n` and a lone `\\r` — universal newlines — and iterating bytes splits at `\\n` alone, so a file
    whose lines end in `\\r` would be one unparseable line and every finding in it lost."""
    from diffox.service import handler

    path = tmp_path / "capture.jsonl"
    path.write_bytes(b"".join(json.dumps(ROWS[name]).encode() + end for name in ("published", "absorbed")))
    kept, unreadable = handler._capture_rows(path)
    assert unreadable == 0
    assert [r["fingerprint"] for r in kept] == [
        ROWS["published"]["fingerprint"], ROWS["absorbed"]["fingerprint"]]


def test_a_MISSING_capture_file_does_not_lose_the_paid_review(tmp_path, capsys):
    """The ranking, stated: by the time this runs the review is paid for and its cost is
    recorded. Raising would send the delivery back to `pending` to buy all of it again
    for an asset that is OURS. So it is loud and it is not fatal.
    """
    from diffox.service import handler

    class _Conn:
        def cursor(self): raise AssertionError("nothing to insert")

    handler._keep_findings(_Conn(), "r-9", tmp_path / "absent.jsonl")
    assert "no capture for r-9" in capsys.readouterr().err


def test_the_INSERT_NAMES_EACH_COLUMN_OVER_THE_VALUE_IT_HOLDS():
    """🔴 THE TWO HALVES OF ONE OPERATION WERE NEVER COMPARED TO EACH OTHER.

    `record_findings` builds its column list from `_FINDING_COLUMNS` and its values from
    `finding_row`'s tuple. Nothing checked that the two are in the same order: the only
    test reaching the INSERT declared `executemany(self, _sql, params)` and threw the SQL
    away, and every other test in this file builds its expectation with
    `dict(zip(records._FINDING_COLUMNS, records.finding_row(...)))` — deriving the mapping
    from the very constant under test, which is the self-confirming record `CLAUDE.md`
    names as the most expensive class here.

    Measured: swapping `"category"` and `"lens"` inside `_FINDING_COLUMNS` and leaving the
    tuple alone stores each under the other's name — both are `text`, so PostgreSQL
    accepts it in silence — and the whole suite stayed green.

    So the names are read off the EMITTED SQL, and the fixture's `lens_title` — what the
    `lens` column holds since 2026-09-13 — differs from its `category` (a real
    combination: 46% of the stored capture rows have `lens` and `category` differ, and a
    title never spells a category).
    """
    seen = {}

    class _Cursor:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def executemany(self, sql, params): seen["sql"], seen["params"] = sql, params

    class _Conn:
        def cursor(self): return _Cursor()

    row = ROWS["published"]
    finding = row["finding"]
    assert finding["lens_title"] != finding["category"], (
        "the fixture's lens title and category agree, so a swap between those two "
        "columns would be invisible here")

    records.record_findings(_Conn(), "svc-1", [row])
    names = seen["sql"].split("(", 1)[1].split(")", 1)[0].split(", ")
    got = dict(zip(names, seen["params"][0]))

    assert got["review_id"] == "svc-1"
    assert got["fingerprint"] == row["fingerprint"]
    assert got["category"] == finding["category"]
    # The TITLE — `test_the_lens_column_holds_the_TITLE_the_service_names_agents_by`.
    assert got["lens"] == finding["lens_title"]
    assert got["severity"] == finding["severity"]
    assert got["confidence"] == finding["confidence"]
    assert got["self_confidence"] == finding["self_confidence"]
    assert got["file"] == finding["file"]
    assert got["line"] == finding["line"]


def test_a_HELD_finding_keeps_its_text_and_a_PUBLISHED_one_keeps_none():
    """A finding the gate held back can be published
    later from the console, which needs its words; a published finding's words are on
    the pull request and are not kept. The split is the privacy page's sentence."""
    held = json.loads(json.dumps(ROWS["absorbed"]))
    held["published"] = False
    held["finding"].update({"claim": "the claim", "failure_scenario": "how it fails", "fix": "the fix"})
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(held, review_id="r")))
    assert (columns["claim"], columns["failure_scenario"], columns["fix"]) == ("the claim", "how it fails", "the fix")
    assert columns["published"] is False

    published = json.loads(json.dumps(held))
    published["published"] = True
    columns = dict(zip(records._FINDING_COLUMNS, records.finding_row(published, review_id="r")))
    assert (columns["claim"], columns["failure_scenario"], columns["fix"]) == (None, None, None)
    assert columns["published"] is True

    blank = json.loads(json.dumps(held))
    blank["finding"]["fix"] = "   "
    assert dict(zip(records._FINDING_COLUMNS, records.finding_row(blank, review_id="r")))["fix"] is None


def test_the_privacy_column_outlives_the_code_that_read_it_by_one_release(db):
    """It was confirmed on 2026-09-12 that the mode was never in use, and the column's last reader
    left with it. THE DROP WAITS ONE RELEASE, because the documented rollback is
    `gh workflow run deploy.yml --ref v0.10` and v0.10 still selects
    `installations.privacy` at ten sites (`git grep privacy 05ff80f9 -- src/diffox/service`):
    dropping it in the same release that removes the readers turns the rollback into
    `UndefinedColumn` in `remember_installation`, the console and the panel, and v0.10's
    own `schema.sql` cannot put the column back (`CREATE TABLE IF NOT EXISTS`). What
    moves on a rollback is the code and what does not is the schema. No deploy
    test replays the previous tag's queries against the new schema, so this
    is the pin; it flips the day v0.11 is the oldest rollback target.

    THE PRODUCTION SHAPE, NOT A FRESH DATABASE: a scratch database built from this
    file never had the column, so the test first gives it what v0.10 gave the box
    (`schema.sql:453` at `05ff80f9`) and then migrates it the way a deploy does.
    """
    from diffox.service.db import migrate

    db.execute("ALTER TABLE installations ADD COLUMN IF NOT EXISTS privacy text")
    migrate(db)
    cols = {r[0] for r in db.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'installations'").fetchall()}
    assert "installation_id" in cols, "a floor: this is reading the real table"
    assert "privacy" in cols, "this release's migration dropped the column v0.10 reads"


def test_the_summary_mode_column_outlives_the_code_that_read_it_by_one_release(db):
    """The summary setting was removed on 2026-09-21 — nothing in the wheel ever read it,
    see `schema.sql` beside the column — and the column stays for the privacy column's
    reason one test up: v0.20, the live release and so the first rollback target, still
    selects it in the console, the panel and `records` (`git grep summary_mode v0.20 --
    src/diffox/service`), and dropping it in the release that removes those readers turns
    `gh workflow run deploy.yml --ref v0.20` into `UndefinedColumn` on every settings page.
    This flips the day the release carrying the removal is the oldest rollback target.

    A FRESH DATABASE IS THE PRODUCTION SHAPE HERE, unlike `privacy`: the column is still in
    `CREATE TABLE`, so the assertion is on what `migrate` leaves behind either way.
    """
    from diffox.service.db import migrate

    migrate(db)
    cols = {r[0] for r in db.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'installations'").fetchall()}
    assert "installation_id" in cols, "a floor: this is reading the real table"
    assert "summary_mode" in cols, "this release's migration dropped the column v0.20 reads"


def test_the_agents_dial_columns_outlive_the_code_that_read_them_by_one_release(db):
    """The agents dial left on 2026-11-06 — no live arm ran agents, so nothing it held reached a review of today's engines —
    and `installations.quiet_agents`, `agent_tally` and `agent_preferences` lost their last readers and writers with it. The
    columns stay for the privacy column's reason two tests up: v0.127, the live release and so the first rollback target,
    selects them in `records`, `preferences` and the console (`git grep quiet_agents v0.127 -- src/diffox/service`), and
    dropping them in the release that removes those readers turns `gh workflow run deploy.yml --ref v0.127` into
    `UndefinedColumn` on the operator's pages, on an install and in the hourly thumbs timer. This flips the day the release
    carrying the removal is the oldest rollback target.

    A FRESH DATABASE IS THE PRODUCTION SHAPE HERE, as for `summary_mode`: the columns are still added by `schema.sql`, so the
    assertion is on what `migrate` leaves behind either way.
    """
    from diffox.service.db import migrate

    migrate(db)
    cols = {r[0] for r in db.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'installations'").fetchall()}
    assert "installation_id" in cols, "a floor: this is reading the real table"
    assert {"quiet_agents", "agent_tally", "agent_preferences"} <= cols, \
        "this release's migration dropped a column v0.127 reads"
