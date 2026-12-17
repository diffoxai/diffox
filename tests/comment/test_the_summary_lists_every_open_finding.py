"""The summary is the pull request's one current review: its table lists every open finding, and a later round says
in one line what it did.

A DECISION OF 2026-10-14: a reader could not tell which comment had been written after which round, so the summary
became the one current review, edited in place. A later round listed only its own findings in the table and named the
earlier ones still open on a row of their own ("Önceki turdan açık: …"); the table now holds both, this round's tagged
new, every earlier one linked to its thread and named by what its comment opens with, and the heading counts them
all. The fixture is a made-up third round, in the form GitHub answers for diffox's comments
(`tests/service/earlier_finding_comments.json`).
"""
from __future__ import annotations

import json
import pathlib
import re

import pytest

from diffox.comment import summary
from diffox.service.addressed import finding_text
from tests.service.test_comment import _report

_REPO, _PR = "acme/widgets", 12
#: The third round read `5c1e0b7..fa35a66` (its living summary's footer); the base as `read_since` hands it.
_BASE, _HEAD = "5c1e0b7" + "0" * 33, "fa35a6649d82589f7a613687d625b083df7d4a3c"
_COMMENTS = json.loads((pathlib.Path(__file__).parents[1] / "service" / "earlier_finding_comments.json")
                       .read_text(encoding="utf-8"))["third_round"]
#: The database's severity word for each (`findings.severity`), as the badge on each comment shows it: 🟠 and 🟡 — the
#: mark `INFO` wore when such comments were posted, which they still open with (`summary._EVERY_SEVERITY_MARK`).
_SEVERITY = {5921311808: "medium", 5210295109: "low", 5272681728: "low"}

#: The three earlier findings still open, as `handler._still_open` hands them: the title is what the comment opens
#: with, read by the function the handler reads it with.
_CARRIED = [{"severity": _SEVERITY[c["id"]], "path": c["path"], "line": c["line"], "comment_id": c["id"],
             "title": finding_text(c["body"])} for c in _COMMENTS if c["id"] in _SEVERITY]


def _diag(path, line, severity, claim, marker):
    return {"message": f"{claim}\n\nSenaryo.\n\n<!-- diffox:f={marker} -->", "severity": severity,
            "code": {"value": "Data Integrity"}, "location": {"path": path, "range": {"start": {"line": line}}}}


#: The round's two new findings, in the words such comments carry.
_NEW = [_diag("app/web/notifications.py", 33, "ERROR",
              "Kısmi form eski kapalı kanal kaydını temizleyemiyor ve `at` damgasını yeniden yazabiliyor.", "c32dfec44f5c"),
        _diag("app/web/settings_page.py", 3817, "INFO",
              "`channels_form` doğrulamasının üstündeki yorum hâlâ her kanalı listelediğini söylüyor.", "be7660aaaaaa")]
_TITLES = {"c32dfe": "Kısmi form eski kanal kaydını temizleyemiyor",
           "be7660": "Doğrulama yorumu kısmi kanal kümesiyle çelişiyor"}


def _render(diagnostics=_NEW, carried=_CARRIED, *, first_round=False, changed_under=None, since=_BASE, lang="tr",
            placed=None, previous=None):
    # A FUNNEL THAT SAYS THE AGENTS RAN, so a round with nothing to say is the green "no new findings" and not the
    # amber "nothing looked" (`summary._nothing_ran`).
    report = {**_report(), "funnel": {"lenses_run": 17, "raw_candidates": 6, "published": len(diagnostics)},
              **({"since": since} if since else {})}
    placed = set(range(len(diagnostics))) if placed is None else placed
    return summary.render(report, len(diagnostics), diagnostics=diagnostics, repo=_REPO, sha=_HEAD, lang=lang,
                          inline_placed=placed, pr=_PR, titles=_TITLES, carried=carried, first_round=first_round,
                          changed_under=changed_under, previous=previous)


def _rows(body: str) -> "list[str]":
    """The table's body rows: every line of the table after its two header lines."""
    lines = body.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| ") and "|:--|" in lines[i + 1])
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("| "):
            break
        rows.append(line)
    return rows


def _row(body: str, where: str) -> str:
    (found,) = [row for row in _rows(body) if f"<code>{where}</code>" in row]
    return found


def _heading(body: str) -> str:
    return next(line for line in body.splitlines() if line.startswith("### "))


# --- the table ---------------------------------------------------------------------------------------------------

def test_the_posted_comments_open_with_the_titles_the_table_shows():
    """THE FIXTURE'S OWN CONTROL: two of the three were titled and one was not, and the one nobody titled is named by
    its claim — the fallback the table takes for any untitled row."""
    assert [row["title"] for row in _CARRIED] == [
        "`refunded` durumundaki kotayı yok sayıp yeniden `charged` olarak yazıyor; "
        "iade edilmiş bir yüklemenin ücreti yine alınabiliyor.",
        "`charged` kota sınır kontrolünü atlıyor",
        "Bildirim kutusu alt başlığı Sessiz mod seçeneğiyle çelişiyor"]


def test_a_later_round_lists_this_rounds_findings_and_every_earlier_one_still_open():
    body = _render()

    assert len(_rows(body)) == 5, _rows(body)
    for item in _CARRIED:
        row = _row(body, f"{item['path'].rsplit('/', 1)[1]}:{item['line']}")
        assert f'href="https://github.com/{_REPO}/pull/{_PR}#discussion_r{item["comment_id"]}"' in row, \
            "an earlier finding's row lands on the thread it has stood in since its round"
        assert "/files#diff-" not in row
    assert "`charged` kota sınır kontrolünü atlıyor" in _row(body, "quota.py:122"), "its title"
    assert "Bildirim kutusu alt başlığı Sessiz mod seçeneğiyle çelişiyor" in _row(body, "settings_page.py:3367")
    assert "`refunded` durumundaki kotayı" in _row(body, "quota.py:151"), "untitled: its claim"
    assert f"/pull/{_PR}/files#diff-" in _row(body, "notifications.py:33"), "POSITIVE CONTROL: this round's own row"


def test_the_still_open_row_is_gone():
    for lang in ("tr", "en"):
        body = _render(lang=lang)
        assert "Önceki turdan" not in body and "Still open from earlier" not in body
        assert len(_rows(body)) == 5, "POSITIVE CONTROL: the earlier findings are on the page, in the table"


def test_worst_first_and_this_rounds_news_first_within_a_severity():
    order = [re.search(r"<code>(.*?)</code>", row).group(1) for row in _rows(_render())]
    assert order == ["notifications.py:33", "quota.py:151", "settings_page.py:3817", "quota.py:122",
                     "settings_page.py:3367"]


def test_an_earlier_finding_whose_text_could_not_be_read_is_drawn_with_a_dash():
    unread = [dict(_CARRIED[1], title=None)]
    assert _row(_render([], unread), "quota.py:122").rstrip().endswith("| — |")


@pytest.mark.parametrize("word, mark", [
    ("critical", "🔴"), ("high", "🔴"), ("blocking", "🔴"), ("error", "🔴"), ("ERROR", "🔴"),
    ("medium", "🟠"), ("warning", "🟠"),
    ("low", "🔵"), ("minor", "🔵"), ("info", "🔵"), ("weird", "🔵"), (None, "🔵"),
])
def test_every_word_an_earlier_row_can_hold_is_drawn_in_its_colour(word, mark):
    """The record holds the engine's word; older rows hold rdjson's or the customer's. A word nobody knows is the
    mildest, which is the direction that does not invent a blocker."""
    row = _row(_render([], [dict(_CARRIED[1], severity=word)]), "quota.py:122")
    assert row.startswith(f"| {mark}&nbsp;"), (word, row)


def test_a_hostile_file_name_or_title_cannot_break_out_of_the_table():
    hostile = [dict(_CARRIED[0], path="src/x\n\n# PWNED\n```\nq`a`.py", comment_id=501),
               dict(_CARRIED[1], title="a | b\n| --- |\n<script>alert(1)</script> `c", comment_id=502)]
    body = _render([], hostile)
    assert len(_rows(body)) == 2, _rows(body)
    assert all(row.count("|") == 3 for row in _rows(body)), "two cells per row, and no pipe from a title"
    assert "# PWNED" not in [line.strip() for line in body.splitlines()]
    assert "<script>" not in body
    assert len(_rows(_render([], _CARRIED[:2]))) == 2, "POSITIVE CONTROL"


def test_an_entry_that_cannot_be_drawn_is_left_out_and_never_raises():
    good = dict(_CARRIED[1])
    bad = [dict(good, line=None), dict(good, path=None), dict(good, line=0), dict(good, comment_id=None),
           dict(good, line=True), "not a row"]
    body = _render([], [good] + bad)
    assert len(_rows(body)) == 1 and "discussion_r5210295109" in body
    assert "| konum |" not in _render([], bad), "nothing drawable: no table at all"


# --- the tag -----------------------------------------------------------------------------------------------------

def test_a_later_round_tags_its_own_rows_new_and_no_earlier_one():
    body = _render()
    for where in ("notifications.py:33", "settings_page.py:3817"):
        assert _row(body, where).endswith(" · *yeni* |"), where
    for where in ("quota.py:151", "quota.py:122", "settings_page.py:3367"):
        assert "*yeni*" not in _row(body, where), where
    assert " · *new* |" in _row(_render(lang="en"), "notifications.py:33")


def test_a_later_round_with_nothing_earlier_open_still_tags_its_rows():
    assert _row(_render(carried=[]), "notifications.py:33").endswith(" · *yeni* |")


def test_a_first_round_tags_nothing():
    body = _render(carried=None, first_round=True)
    assert len(_rows(body)) == 2, "POSITIVE CONTROL: the same two rows"
    assert "*yeni*" not in body


def test_a_round_nobody_could_count_with_nothing_earlier_tags_nothing():
    assert "*yeni*" not in _render(carried=None, first_round=None)
    assert "*yeni*" in _render(carried=_CARRIED, first_round=None), "an earlier finding still open is a later round"


def test_a_finding_an_earlier_round_published_and_this_one_found_again_carries_no_tag_and_no_mark():
    """Decided 2026-10-14: it is one of the earlier open findings and stands as they do — its row ends with its title,
    nothing after it. Only the round's genuinely new findings are tagged."""
    body = _render(previous={"c32dfec44f5c": 1})
    assert _row(body, "notifications.py:33").endswith("| Kısmi form eski kanal kaydını temizleyemiyor |")
    assert "↻" not in body
    assert _row(body, "settings_page.py:3817").endswith(" · *yeni* |"), "POSITIVE CONTROL: the other one is new"
    assert _last(body) == ["Son tur: 1 yeni bulgu"], "and the line counts what the table tags"


# --- the heading -------------------------------------------------------------------------------------------------

def test_the_heading_counts_every_open_finding():
    # ONE BLOCKING, ONE MINOR (the carried `medium`) AND THREE SUGGESTIONS (two carried `low`, one new `INFO`): a suggestion is
    # counted apart from a warning since 2026-10-21.
    assert _heading(_render()) == "### 🔴 1 kritik · 1 uyarı · 3 öneri"
    assert _heading(_render(carried=None)) == "### 🔴 1 kritik · 1 öneri", "POSITIVE CONTROL: this round alone"


def test_a_clean_later_round_with_earlier_findings_open_counts_them_and_is_not_green():
    assert _heading(_render([])) == "### 🟠 1 uyarı · 2 öneri · kritik yok"
    assert _heading(_render([], [])) == "### 🟢 Yeni bulgu yok", "POSITIVE CONTROL: nothing open is still green"


# --- the last round, in one line ---------------------------------------------------------------------------------

def _last(body: str) -> "list[str]":
    return [line for line in body.splitlines() if line.startswith("Son tur:") or line.startswith("Last round:")]


def test_the_last_round_line_with_new_findings_and_changed_lines():
    body = _render(changed_under=1)
    assert _last(body) == ["Son tur: 2 yeni bulgu · 1 bulgunun satırları değişti"]
    lines = body.splitlines()
    assert lines.index(_last(body)[0]) == lines.index(_rows(body)[-1]) + 2, "under the table, after a blank line"


@pytest.mark.parametrize("changed_under", [0, None], ids=["none changed", "could not be counted"])
def test_the_last_round_line_with_new_findings_and_nothing_changed(changed_under):
    assert _last(_render(changed_under=changed_under)) == ["Son tur: 2 yeni bulgu"]


def test_the_last_round_line_with_no_new_finding():
    assert _last(_render([])) == ["Son tur: yeni bulgu yok"]
    assert _last(_render([], changed_under=2)) == ["Son tur: yeni bulgu yok · "
                                                   "2 bulgunun satırları değişti"]


def test_the_last_round_line_is_the_same_whether_the_round_read_one_push_or_the_whole_pull_request():
    """Decided 2026-11-03: the line names no commit, so which span the review read changes nothing in it."""
    assert _last(_render(since=None)) == ["Son tur: 2 yeni bulgu"] == _last(_render())


def test_the_last_round_line_in_english():
    assert _last(_render(changed_under=1, lang="en")) == [
        "Last round: 2 new findings · 1 finding with changed lines"]


def test_no_last_round_line_on_a_first_round_or_where_the_heading_already_says_it():
    assert _last(_render(carried=None, first_round=True)) == []
    clean = _render([], [])
    assert _last(clean) == [] and "Yeni bulgu yok" in _heading(clean), "nothing open, nothing changed: the heading"
    assert _last(_render([], [], changed_under=1)) == ["Son tur: yeni bulgu yok · "
                                                       "1 bulgunun satırları değişti"], "POSITIVE CONTROL"
