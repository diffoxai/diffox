"""The diary's analyses over stored changes, pure: no database, no network, no `.runs`.

Rows come from `row(**kw)`, which names only the values that matter to a test. The thresholds are read from
`diary_analysis`, never retyped, so a test says "at the threshold" and not "at 15".
"""
import itertools
from datetime import date, datetime, timedelta, timezone

import pytest

from diffox.service import diary
from diffox.service.diary_analysis import (
    HEALTH_WEEKS,
    HIGHLIGHTS,
    HOTSPOT_LEAD,
    HOTSPOT_MIN,
    LAST_DAYS,
    RISKY_SHOWN,
    SEVERITIES,
    TESTS_DROP_POINTS,
    TESTS_MIN_CODE,
    Item,
    ReviewFacts,
    Row,
    Share,
    attention,
    automatic,
    busiest_day,
    day_of,
    fix_share,
    headline,
    highlights,
    hotspot_item,
    hotspots,
    last_days,
    lines,
    needs_hand,
    periods,
    ref,
    test_share,
    weekly,
    who,
    within,
    working_offset,
)

NOW = datetime(2026, 11, 1, 1, 30, tzinfo=timezone.utc)
FACTS0 = ReviewFacts(critical=(), judged=0, addressed=0, judged_prev=None, addressed_prev=None, critical_findings=0)
_SHAS = itertools.count(1)


def ago(days, hours=0):
    return NOW - timedelta(days=days, hours=hours)


def row(**kw):
    values = dict(
        repository_id=1, repo="o/r", sha=f"{next(_SHAS):040x}", kind="pr", pr_number=None, title=None, summary=None,
        author_login="dev", author_name=None, author_is_bot=False, occurred_at=ago(1), utc_offset=0, files_changed=1,
        additions=1, deletions=1, paths=("src/a.py",), areas=None, change_kind="other", review_id=None, posted=None,
    )
    values.update(kw)
    return Row(**values)


def code_rows(n, tested, when):
    """`n` code changes, the first `tested` of which also touched a test. Each has its own files."""
    return [
        row(paths=(f"src/m{i}.py",) + ((f"tests/test_m{i}.py",) if i < tested else ()), occurred_at=when)
        for i in range(n)
    ]


def item(**kw):
    values = dict(rule="deps", severity="info", evidence=(), files=(), at=NOW)
    values.update(kw)
    return Item(**values)


# --- row helpers ---------------------------------------------------------------------------------------------------


def test_the_headline_is_the_summary_then_the_title_then_the_ref():
    assert headline(row(summary="Özet.", title="feat: x")) == "Özet."
    assert headline(row(summary="  ", title="feat: x")) == "feat: x"
    assert headline(row(summary=None, title=None, pr_number=None, sha="abcdef1234")) == "abcdef1"
    assert headline(row(summary=None, title=" ", pr_number=7)) == "#7"          # control: a pull request is its number


def test_a_ref_is_the_pull_request_or_the_short_sha_and_names_its_repository_on_request():
    pr, commit = row(pr_number=123, repo="acme/shop"), row(pr_number=None, repo="acme/shop", sha="abcdef1234")
    assert (ref(pr), ref(commit)) == ("#123", "abcdef1")
    assert ref(pr, named=True) == "shop#123" and ref(commit, named=True) == "shop@abcdef1"


def test_who_is_the_login_then_the_git_name_then_a_dash():
    assert who(row(author_login="ada", author_name="Ada L.")) == "ada"
    assert who(row(author_login=None, author_name="Ada L.")) == "Ada L."
    assert who(row(author_login=None, author_name=None)) == "—"


def test_lines_are_additions_plus_deletions_and_none_when_neither_is_known():
    assert lines(row(additions=3, deletions=4)) == 7
    assert lines(row(additions=3, deletions=None)) == 3
    assert lines(row(additions=None, deletions=None)) is None


def test_a_row_refuses_a_kind_the_diary_does_not_know():
    with pytest.raises(ValueError):
        row(change_kind="chore")
    assert [row(change_kind=k).change_kind for k in diary.CHANGE_KINDS] == list(diary.CHANGE_KINDS)   # control
    assert row(change_kind=None).change_kind is None


def test_an_unclassified_change_is_automatic_only_by_the_rule_its_kind_is_written_from():
    assert automatic(row(change_kind="auto"))
    assert not automatic(row(change_kind="feat"))
    assert automatic(row(change_kind=None, author_login="dependabot[bot]"))
    assert automatic(row(change_kind=None, files_changed=0))
    assert not automatic(row(change_kind=None, files_changed=None))      # an unknown count is not zero


# --- periods and the working zone ----------------------------------------------------------------------------------


def test_a_period_is_whole_days_of_the_working_zone_ending_today():        # NOW = 2026-11-01T01:30Z
    cur, prev = periods(NOW, LAST_DAYS, 180)
    assert day_of(cur.start, 180) == date(2026, 10, 26)
    assert cur.end - cur.start == timedelta(days=LAST_DAYS) and prev.end == cur.start
    assert prev.end - prev.start == timedelta(days=LAST_DAYS) and cur.days == prev.days == LAST_DAYS
    assert day_of(cur.end - timedelta(seconds=1), 180) == date(2026, 11, 1)      # today is in the period
    assert day_of(periods(NOW, LAST_DAYS, 0)[0].start, 0) == date(2026, 10, 26)
    assert day_of(periods(NOW, LAST_DAYS, -120)[0].start, -120) == date(2026, 10, 25)   # control: the zone moves the day


def test_a_period_is_half_open_at_both_ends():
    cur, _prev = periods(NOW, LAST_DAYS, 0)
    on_start, on_end = row(occurred_at=cur.start), row(occurred_at=cur.end)
    before = row(occurred_at=cur.start - timedelta(seconds=1))
    assert within([on_start, on_end, before], cur) == [on_start]


def test_last_days_are_the_rows_of_the_current_period():
    inside, outside = row(occurred_at=ago(2)), row(occurred_at=ago(LAST_DAYS + 1))
    assert last_days([inside, outside], NOW, LAST_DAYS, 0) == [inside]


def test_the_working_zone_is_the_most_common_offset_and_utc_without_history():
    assert working_offset([row(utc_offset=180)] * 3 + [row(utc_offset=0)]) == 180
    assert working_offset([]) == 0 == working_offset([row(utc_offset=None)])


def test_bots_do_not_set_the_working_zone():
    team = [row(utc_offset=180, occurred_at=ago(i)) for i in range(2)]
    bots = [row(utc_offset=0, change_kind="auto", occurred_at=ago(i)) for i in range(5)]
    assert working_offset(team + bots) == 180
    assert working_offset(bots) == 0 == working_offset([])             # no human history: UTC
    assert working_offset([*bots, row(utc_offset=-300)]) == -300       # control: one human row is history


def test_a_tie_of_zones_takes_the_newest_rows_offset():
    older, newer = row(utc_offset=60, occurred_at=ago(5)), row(utc_offset=-300, occurred_at=ago(1))
    assert working_offset([older, newer]) == -300 and working_offset([newer, older]) == -300
    # two rows each: the zone whose NEWEST row is newest wins, however old its other row is
    spread = [row(utc_offset=60, occurred_at=ago(1)), row(utc_offset=60, occurred_at=ago(9))]
    close = [row(utc_offset=-300, occurred_at=ago(3)), row(utc_offset=-300, occurred_at=ago(4))]
    assert working_offset(spread + close) == 60 == working_offset(close + spread)


def test_the_busiest_day_is_counted_in_the_working_zone_over_human_changes():
    late = datetime(2026, 10, 30, 22, 0, tzinfo=timezone.utc)           # 2026-10-31 in +180
    rows = [row(occurred_at=late), row(occurred_at=late + timedelta(hours=1)), row(occurred_at=ago(10))]
    rows += [row(occurred_at=ago(20), change_kind="auto")] * 5
    assert busiest_day(rows, 180) == (date(2026, 10, 31), 2)
    assert busiest_day(rows, 0)[0] == date(2026, 10, 30)                # control: the zone decides the day
    assert busiest_day([row(change_kind="auto")], 0) is None


# --- shares --------------------------------------------------------------------------------------------------------


def test_a_share_over_nothing_is_none():
    assert Share(0, 0).pct is None and Share(0, 4).pct == 0.0
    assert Share(1, 4).pct == 25.0


def test_automatic_changes_count_toward_nothing():
    assert fix_share([row(change_kind="auto"), row(change_kind="fix")]).whole == 1
    code_tested = row(paths=("src/a.py", "tests/test_a.py"))
    assert test_share([row(change_kind="auto", paths=("src/b.py",)), code_tested]) == Share(1, 1)


def test_an_unclassified_change_counts_toward_no_kind():
    assert fix_share([row(change_kind=None), row(change_kind="fix")]) == Share(1, 1)
    assert fix_share([row(change_kind="other"), row(change_kind="fix")]) == Share(1, 2)      # control: "other" is a kind


def test_the_test_share_is_code_changes_that_touched_a_test_over_all_code_changes():
    rows = [
        row(paths=("src/a.py", "tests/test_a.py")), row(paths=("src/b.py",)),
        row(paths=("doc/a.md",)), row(paths=("tests/test_c.py",)),        # no code: in neither number
    ]
    assert test_share(rows) == Share(1, 2)


# --- the attention items -------------------------------------------------------------------------------------------


def test_path_rule_items_look_at_the_last_seven_days_and_name_their_changes():       # schema changes 8 and 2 days ago
    old = row(paths=("prisma/schema.prisma",), occurred_at=ago(LAST_DAYS + 1))
    recent = row(paths=("db/schema.sql",), occurred_at=ago(2))
    cur = [old, recent]
    last7 = last_days(cur, NOW, LAST_DAYS, 0)
    schema = [i for i in attention(cur, [], last7, FACTS0, compared=True) if i.rule == "schema"]
    assert [r.sha for r in schema[0].evidence] == [recent.sha] and schema[0].files == ("schema.sql",)
    assert schema[0].at == recent.occurred_at and schema[0].severity == "attention"
    assert len(schema) == 1
    assert schema[0].figures == (("changes", 1),) and type(schema[0].figures[0][1]) is int


def test_a_path_rule_item_is_newest_first_with_basenames_in_first_seen_order_and_skips_automatic_changes():
    a = row(paths=("migrations/001_a.sql", "migrations/002_b.sql"), occurred_at=ago(3))
    b = row(paths=("migrations/002_b.sql", "migrations/003_c.sql"), occurred_at=ago(1))
    bot = row(paths=("migrations/004_bot.sql",), occurred_at=ago(0, 5), change_kind="auto")
    [schema] = [i for i in attention([a, b, bot], [], [a, b, bot], FACTS0, compared=True) if i.rule == "schema"]
    assert [r.sha for r in schema.evidence] == [b.sha, a.sha]
    assert schema.files == ("002_b.sql", "003_c.sql", "001_a.sql")
    assert "004_bot.sql" not in schema.files
    assert [i.rule for i in attention([bot], [], [bot], FACTS0, compared=True)] == []


def test_review_facts_cannot_carry_critical_changes_without_their_finding_count():
    """A hand-built `ReviewFacts` must say how many findings its critical changes carry; a default of 0 would let it say
    "critical changes" with no findings behind them."""
    few = dict(critical=(row(),), judged=0, addressed=0, judged_prev=None, addressed_prev=None)
    with pytest.raises(TypeError):
        ReviewFacts(**few)
    assert ReviewFacts(**few, critical_findings=1).critical_findings == 1, "control: given, it builds"


def test_a_critical_finding_is_an_item_from_the_facts_and_absent_without_any():
    older, newer = row(occurred_at=ago(4)), row(occurred_at=ago(1))
    facts = ReviewFacts(critical=(older, newer), judged=0, addressed=0, judged_prev=None, addressed_prev=None, critical_findings=2)
    [critical] = [i for i in attention([], [], [], facts, compared=False) if i.rule == "critical"]
    assert [r.sha for r in critical.evidence] == [newer.sha, older.sha]
    assert critical.severity == "security" and critical.at == newer.occurred_at
    assert not [i for i in attention([], [], [], FACTS0, compared=False) if i.rule == "critical"]


def test_a_critical_finding_on_an_automatic_change_is_not_an_item():
    bot, human = row(change_kind="auto", occurred_at=ago(1)), row(occurred_at=ago(2))
    only_bot = ReviewFacts(critical=(bot,), judged=0, addressed=0, judged_prev=None, addressed_prev=None, critical_findings=1)
    assert [i for i in attention([], [], [], only_bot, compared=False) if i.rule == "critical"] == []
    both = ReviewFacts(critical=(bot, human), judged=0, addressed=0, judged_prev=None, addressed_prev=None, critical_findings=2)
    [critical] = [i for i in attention([], [], [], both, compared=False) if i.rule == "critical"]
    assert [r.sha for r in critical.evidence] == [human.sha] and critical.at == human.occurred_at    # control


def _scenario():
    """Every item at once: critical, money newer than schema, untested at exactly the drop, a hotspot, deps."""
    money = row(paths=("config/billing.yaml",), occurred_at=ago(1))
    schema = row(paths=("prisma/schema.prisma",), occurred_at=ago(3))
    deps = row(paths=("package.json",), occurred_at=ago(2), pr_number=9)
    crit = row(occurred_at=ago(5))
    base = []
    for i in range(20):
        hot = "src/hot.py" if i < 12 else f"src/m{i}.py"
        base.append(row(paths=(hot,) + ((f"tests/test_{i}.py",) if i < 17 else ()), occurred_at=ago(10)))
    prev = code_rows(10, 10, ago(40))
    cur = [money, schema, deps, *base]
    facts = ReviewFacts(critical=(crit,), judged=0, addressed=0, judged_prev=None, addressed_prev=None, critical_findings=1)
    return cur, prev, last_days(cur, NOW, LAST_DAYS, 0), facts


def test_items_are_ordered_by_severity_then_recency():
    cur, prev, last7, facts = _scenario()
    items = attention(cur, prev, last7, facts, compared=True)
    assert [i.rule for i in items] == ["critical", "money", "schema", "untested", "hotspot", "deps"]
    assert [i.severity for i in items] == ["security", "attention", "attention", "quality", "advice", "info"]
    assert all(i.severity in SEVERITIES for i in items)
    assert [i.rule for i in needs_hand(items)] == ["critical", "money", "schema", "untested"]
    [hot] = [i for i in items if i.rule == "hotspot"]
    assert hot.files == ("src/hot.py",) and len(hot.evidence) == 12 and all("src/hot.py" in r.paths for r in hot.evidence)
    assert dict(hot.figures) == {"changes": 12, "fixes": 0, "score": 12}
    assert all(type(v) is int for v in dict(hot.figures).values())     # a count never prints as "12.0"


def _drop(cur_tested, prev_n=TESTS_MIN_CODE, cur_n=2 * TESTS_MIN_CODE, prev_tested=None):
    prev = code_rows(prev_n, prev_n if prev_tested is None else prev_tested, ago(40))
    cur = code_rows(cur_n, cur_tested, ago(2))
    return [i for i in attention(cur, prev, [], FACTS0, compared=True) if i.rule == "untested"]


def test_tests_fell_fires_at_fifteen_points_with_ten_code_changes_each_side():
    # prev 10/10 with tests: cur 17/20 is exactly 15 points. As a float, (1 - 17/20) * 100 is 15.000000000000002.
    assert TESTS_DROP_POINTS == 15 and TESTS_MIN_CODE == 10        # the arithmetic below is for these two
    [at_the_line] = _drop(cur_tested=17)
    assert at_the_line.severity == "quality" and at_the_line.files == ()
    assert dict(at_the_line.figures) == {"prev_pct": 100.0, "cur_pct": 85.0, "prev_code": 10, "cur_code": 20}
    assert type(dict(at_the_line.figures)["cur_code"]) is int
    assert len(at_the_line.evidence) == 3 and all(
        not any(p.startswith("tests/") for p in r.paths) for r in at_the_line.evidence      # the code changes with no test
    )
    assert _drop(cur_tested=18) == []                                # 10 points: under the line
    assert _drop(cur_tested=0) != []                                 # control: a real fall fires


def test_the_drop_is_compared_in_integers_where_a_float_would_miss_it():
    # 7/10 against 11/20 is exactly 15 points; as floats, (0.7 - 0.55) * 100 is 14.999999999999991
    assert (7 / 10 - 11 / 20) * 100 < 15
    assert _drop(cur_tested=11, prev_tested=7) != []
    assert _drop(cur_tested=12, prev_tested=7) == []                 # control: 10 points


def test_a_previous_period_with_too_few_code_changes_never_fires():
    assert _drop(cur_tested=0, prev_n=TESTS_MIN_CODE - 1) == []
    assert _drop(cur_tested=0, prev_n=TESTS_MIN_CODE) != []          # control: one more code change and it fires
    assert _drop(cur_tested=0, cur_n=TESTS_MIN_CODE - 1) == []
    assert _drop(cur_tested=0, cur_n=TESTS_MIN_CODE) != []           # control


def test_every_trend_is_silent_without_the_previous_period_on_record():
    cur, prev, last7, facts = _scenario()
    assert "untested" in {i.rule for i in attention(cur, prev, last7, facts, compared=True)}     # control
    assert "untested" not in {i.rule for i in attention(cur, prev, last7, facts, compared=False)}


# --- hotspots ------------------------------------------------------------------------------------------------------


def _touching(path, n, *, kind="other"):
    return [row(paths=(path,), change_kind=kind, occurred_at=ago(i % 5)) for i in range(n)]


def test_the_hotspot_fires_only_at_ten_changes_and_twice_the_runner_up():
    assert HOTSPOT_MIN == 10 and HOTSPOT_LEAD == 2                  # the cases below are for these two
    runner = lambda n: _touching("src/b.py", n)                     # noqa: E731
    top = lambda n: _touching("src/a.py", n)                        # noqa: E731
    assert hotspot_item(top(HOTSPOT_MIN) + runner(1)).path == "src/a.py"
    assert hotspot_item(top(HOTSPOT_MIN - 1) + runner(1)) is None   # 9 changes: one short
    assert hotspot_item(top(HOTSPOT_MIN) + runner(5)).path == "src/a.py"      # exactly 2.0x
    assert hotspot_item(top(HOTSPOT_MIN) + runner(6)) is None       # 1.67x
    assert hotspot_item(top(19) + runner(10)) is None               # 1.9x
    assert hotspot_item(top(20) + runner(10)).path == "src/a.py"    # control: 2.0x with the same runner-up
    assert hotspot_item(_touching("pnpm-lock.yaml", HOTSPOT_MIN + 5)) is None      # a lockfile is not a hotspot
    assert hotspot_item(_touching("src/a.py", HOTSPOT_MIN + 5)).changes == HOTSPOT_MIN + 5      # control: code is
    assert hotspot_item([]) is None


def test_a_hotspot_scores_changes_plus_two_per_fix_and_a_tie_goes_to_the_path():
    rows = _touching("src/b.py", 4, kind="fix") + _touching("src/a.py", 8) + _touching("src/c.py", 8)
    [b, a, c] = hotspots(rows, 5)
    assert (b.path, b.changes, b.fixes, b.score) == ("src/b.py", 4, 4, 12)
    assert (a.path, a.score) == ("src/a.py", 8) and c.path == "src/c.py"      # 8 and 8: by path
    assert len(hotspots(rows, 2)) == 2


def test_a_hotspot_counts_a_file_once_per_change_and_never_an_automatic_change():
    twice = row(paths=("src/a.py", "src/a.py"))
    bot = row(paths=("src/a.py",), change_kind="auto")
    assert hotspots([twice, bot], 3) == hotspots([twice], 3)
    assert hotspots([twice], 3)[0].changes == 1 and hotspots([bot], 3) == []


def test_risky_files_and_the_hotspot_rank_one_candidate_set():
    rows = (
        _touching("pnpm-lock.yaml", 30) + _touching("doc/guide.md", 25) + _touching("dist/app.min.js", 22)
        + _touching("src/a.py", HOTSPOT_MIN + 2) + _touching("src/b.py", 1)
    )
    ranked = hotspots(rows, RISKY_SHOWN)
    assert ranked[0].path == hotspot_item(rows).path == "src/a.py"
    assert {h.path for h in ranked} == {"src/a.py", "src/b.py"}     # the excluded files rank in neither


# --- highlights ----------------------------------------------------------------------------------------------------


def test_highlights_rank_by_rules_fired_then_lines_and_skip_automatic():
    assert HIGHLIGHTS == 4
    rows = [
        row(sha="no-rule-huge", paths=("src/a.py",), additions=5000, deletions=0),
        row(sha="one-rule-small", paths=("prisma/schema.prisma",), additions=1, deletions=0),
        row(sha="one-rule-big", paths=("config/billing.yaml",), additions=80, deletions=20),
        row(sha="two-rules", paths=("prisma/schema.prisma", "config/billing.yaml"), additions=2, deletions=0),
        row(sha="bot", paths=("prisma/schema.prisma", "config/billing.yaml"), additions=9999, change_kind="auto"),
        row(sha="a-fifth", paths=("src/z.py",), additions=1, deletions=0),
    ]
    assert [r.sha for r in highlights(rows)] == ["two-rules", "one-rule-big", "one-rule-small", "no-rule-huge"]


def test_unknown_lines_rank_below_known_ones_and_newer_wins_a_tie():
    known = row(sha="zero-lines", additions=0, deletions=0, occurred_at=ago(5))
    unknown = row(sha="unknown", additions=None, deletions=None, occurred_at=ago(1))
    newer = row(sha="newer", additions=0, deletions=0, occurred_at=ago(2))
    assert [r.sha for r in highlights([unknown, known, newer])] == ["newer", "zero-lines", "unknown"]


# --- weekly health -------------------------------------------------------------------------------------------------


def test_weekly_bars_before_coverage_are_none():
    rows = [row(occurred_at=ago(2), change_kind="fix"), row(occurred_at=ago(3), change_kind="feat")]
    weeks = weekly(rows, NOW, 0, covered=NOW - timedelta(days=30))
    assert len(weeks) == HEALTH_WEEKS and weeks[0].share is None and weeks[-1].share is not None
    assert weeks[-1].share == Share(1, 2)
    assert [w.start for w in weeks] == sorted(w.start for w in weeks)
    assert all(b.start - a.start == timedelta(days=7) for a, b in zip(weeks, weeks[1:]))
    covered_weeks = [w for w in weeks if w.share is not None]
    assert 0 < len(covered_weeks) < HEALTH_WEEKS and weeks[-len(covered_weeks):] == covered_weeks
    assert all(w.start >= NOW - timedelta(days=30) for w in covered_weeks)


def test_a_covered_week_with_no_changes_is_a_share_over_nothing_and_no_coverage_is_no_bar():
    weeks = weekly([], NOW, 0, covered=ago(HEALTH_WEEKS * 7 + 7))
    assert all(w.share == Share(0, 0) and w.share.pct is None for w in weeks)
    assert all(w.share is None for w in weekly([row()], NOW, 0, covered=None))


def test_weekly_takes_the_measure_it_is_given():
    rows = [row(occurred_at=ago(2), paths=("src/a.py", "tests/test_a.py")), row(occurred_at=ago(3), paths=("src/b.py",))]
    assert weekly(rows, NOW, 0, covered=ago(40), share=test_share)[-1].share == Share(1, 2)


# --- needs a hand --------------------------------------------------------------------------------------------------


def test_needs_hand_counts_security_attention_and_quality_only():
    items = [item(rule=r, severity=s) for r, s in zip(SEVERITY_RULES, SEVERITIES)]
    assert [i.rule for i in needs_hand(items)] == [i.rule for i in items if i.severity in ("security", "attention", "quality")]
    assert len(needs_hand(items)) == 3
    assert needs_hand([item(severity="advice"), item(severity="info")]) == []    # control: both are items, neither needs a hand


SEVERITY_RULES = ("critical", "money", "untested", "hotspot", "deps")

