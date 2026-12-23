"""The operator panel counts a customer's findings and shows none of them (the decision of 2026-12-23).

A finding is the customer's to read, in the console and on the pull request. The panel answers what an operator is asked — did
the review run, what stopped it, what did it cost — so it keeps how many findings a review had and why some were held, and
draws neither a finding's text nor the file and line it stands on.

ONE REVIEW IS PLANTED WITH A FINDING OF EVERY KIND, each carrying words and a place that exist nowhere else in the cast:

* one shown on the pull request (published, no mark: a suggestion), with a 👍 on its comment,
* one `declined` (👎'd earlier, held BEFORE posting) and one `stood_down`, both `published = true` and neither on the pull
  request (critical),
* two held with their text, one of them critical,
* one held with its text kept off (a bare proposal).

EVERY GET PAGE OF THE PANEL IS THEN WALKED, and the walk is held to the routes the app mounts, so a page added later without a
path here fails. The words are literals this file planted, never a fragment of the code under test.
"""
from __future__ import annotations

import html
import re
import urllib.parse

import pytest

from diffox.service import console_reviews, language, records
from tests.service.proto_seed import ACME, PULL_TITLES
from tests.service.shell_rows import get, page
from tests.service.test_an_operator_request_holds_one_connection_at_a_time import PATHS
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

RID = "hk-1"
#: `(file, severity, published, held_by, claim)`; the claim is None for a proposal whose text was not kept.
_FINDINGS = (
    ("src/zq_shown.py", "low", True, None, "SHOWN-CLAIM-ZERO"),
    ("src/zq_declined.py", "high", True, records.DECLINED, "DECLINED-CLAIM-ONE"),
    ("src/zq_stood.py", "high", True, records.STOOD_DOWN, "STOOD-CLAIM-TWO"),
    ("src/zq_held_critical.py", "high", False, "sensitivity", "HELD-CLAIM-THREE"),
    ("src/zq_held_minor.py", "medium", False, "duplicate", "HELD-CLAIM-FOUR"),
    ("src/zq_bare.py", "low", False, "dedup", None),
)
#: The line every one of them stands on: a number nothing else on a page is.
LINE = 480213
#: What no page of the panel may say: each text (its scenario and its fix carry the claim's own words), each file, the line.
SECRETS = [claim for *_rest, claim in _FINDINGS if claim] + [file for file, *_rest in _FINDINGS] + [str(LINE)]

#: A pull request the cast's GitHub stub knows the title of (an unseeded one is the harness's tripwire), and acme's.
REPO, PR = next(key for key in sorted(PULL_TITLES) if key[0].startswith("acme/"))
REVIEW = f"/admin/i/{ACME}/r/{RID}"


def tx(text: str, **fields) -> str:
    """A sentence in English, the language every page below is read in."""
    with language.speaking("en"):
        return language.tx(text, **fields)


def _plant(db) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, charged_usd, seconds, "
               " completed, created_at) VALUES (%s, %s, %s, %s, 'hk-sha', '{}'::jsonb, 0.04, 0.10, 90, true, now())",
               (RID, ACME, REPO, PR))
    for n, (file, severity, published, held_by, claim) in enumerate(_FINDINGS):
        shown = published and held_by is None
        db.execute("INSERT INTO findings (review_id, fingerprint, file, line, category, lens, severity, confidence, published, "
                   " comment_id, reaction_up, reaction_down, reaction_observed_at, held_by, claim, failure_scenario, fix) "
                   "VALUES (%s, %s, %s, %s, 'x', 'lite:performance', %s, 0.9, %s, %s, %s, %s, now(), %s, %s, %s, %s)",
                   (RID, f"{RID}-{n}", file, LINE, severity, published, 7100 + n if published else None,
                    1 if shown else None, 0 if shown else None, held_by, claim,
                    f"scenario of {claim}" if claim else None, f"fix of {claim}" if claim else None))


def _told(text: str) -> list[str]:
    """The planted words `text` carries."""
    return [secret for secret in SECRETS if secret in html.unescape(text)]


def test_no_page_of_the_panel_says_what_a_finding_says_or_where_it_stands(proto):
    _plant(proto.db)
    # POSITIVE CONTROL: the words are in the record, and the search below finds them when they are there.
    kept = " ".join(str(v) for row in proto.db.execute(
        "SELECT file, line, claim, failure_scenario, fix FROM findings WHERE review_id = %s", (RID,)).fetchall() for v in row)
    assert sorted(_told(kept)) == sorted(SECRETS) and len(SECRETS) == 12

    pages = proto.pages()
    client = pages.doors["admin"]
    client._transport.raise_server_exceptions = True    # a page that fails is its traceback, never "Internal Server Error"
    asked = [path for path, _drew in PATHS] + [
        REVIEW, f"/admin/i/{ACME}?tab=reviews&days=90", f"/admin/i/{ACME}/reviews.csv?days=90", "/admin/back?n=500",
        "/admin/search?q=" + urllib.parse.quote(f"{REPO}#{PR}"), "/admin/search?q=zq_shown", "/admin/search?q=" + RID,
        "/admin/console-errors", "/admin/preferences", "/admin/book"]
    drew = {path: get(pages, "admin", path, "en") for path in asked}
    leaks = {path: said for path, answer in drew.items() if (said := _told(answer.text))}
    assert leaks == {}

    # THE WALK REACHED THE REVIEW, or its silence says nothing: its own page, the account's list, the sheet and the feed.
    for path in (REVIEW, f"/admin/i/{ACME}?tab=reviews&days=90", "/admin/back?n=500"):
        assert drew[path].status_code == 200 and RID in drew[path].text, path
    assert RID in drew[f"/admin/i/{ACME}/reviews.csv?days=90"].text
    # AND IT REACHED EVERY PAGE THE PANEL MOUNTS: a GET route no path here answers is a page nobody read.
    assert {path for path, answer in drew.items() if answer.status_code != 200} == {"/admin/book"}, "a retired address, a redirect"
    walked = [path.split("?", 1)[0] for path in drew]
    mounted = [route for route in client.app.routes
               if getattr(route, "path", "").startswith("/admin") and "GET" in (getattr(route, "methods", None) or ())]
    assert len(mounted) > 12, "floor: the panel's own routes"
    assert [r.path for r in mounted if not any(r.path_regex.match(path) for path in walked)] == []


def test_the_review_page_counts_every_finding_and_says_why_the_held_ones_were_held(proto):
    """THE FIGURES ARE WHAT THE CUSTOMER'S PAGES CALL POSTED AND NOT: a `declined` finding was held BEFORE posting and a
    stood-down round showed nothing, so both are held here although the engine published them. Counted by hand from the
    plant, so the page's count is not checked against the rule that draws it."""
    _plant(proto.db)
    raw = html.unescape(page(proto.pages(), "admin", REVIEW, "en"))

    def figure(label: str) -> str:
        return raw.split(f'<span class="m-label">{label}</span>', 1)[1].split('<span class="fig">', 1)[1].split("<", 1)[0]

    assert [figure(tx(label)) for label in ("Proposed", "Posted on the pull request", "Held")] == ["6", "1", "5"]
    details = raw.split('aria-labelledby="ind-h-details"', 1)[1].split("</section>", 1)[0]
    rows = re.findall(r'<div class="sum-row( why)?"><span>([^<]*)</span><b>([^<]*)</b></div>', details)
    counted = [(label, n) for why, label, n in rows if not why][-3:]
    assert counted == [(tx("Proposed"), "6"), (tx("Posted on the pull request"), "1"), (tx("Held"), "5")], rows
    reasons = {label: int(n) for why, label, n in rows if why}
    assert sum(reasons.values()) == 5 and reasons["you gave this a 👎 before"] == 1, reasons
    assert reasons[tx("stood down · the ultra review stands")] == 1, "a stood-down round is not 'reason not recorded'"


def test_the_feed_leads_from_a_reaction_to_its_review(proto):
    """Geri bildirim keeps the thumbs, the category, the repository and the pull request, and its link opens the review."""
    _plant(proto.db)
    raw = page(proto.pages(), "admin", "/admin/back?n=500", "en")
    row = raw.split(f'href="{REVIEW}"', 1)[1].split("</tr>", 1)[0]
    assert f"#{PR}</td>" in row and "1 thumbs up" in row, row


def test_the_row_carries_the_engines_counts_and_what_was_shown_apart(proto):
    """THE COLUMNS THE TWO PANELS READ DIFFER ON THIS REVIEW, or the file would say nothing: the engine published a
    declined and a stood-down finding and critical ones among them, while the customer was shown one suggestion and no
    critical. `ReviewRow` names its last two columns without a default, so a select one short is refused and never read
    as 0."""
    _plant(proto.db)
    raw = proto.db.execute(records.REVIEW_COLUMNS + "WHERE r.review_id = %s", (RID,)).fetchone()
    row = console_reviews.ReviewRow.of(raw)
    assert len(raw) == len(console_reviews.ReviewRow._fields) > 21, "floor: the two shown counts are the row's last two"
    assert (row.found, row.published, row.shown) == (len(_FINDINGS), 3, 1), row
    assert (row.blocking_published, row.shown_blocking) == (2, 0), "a 👎'd critical lights the engine's count, not the shown"
    assert (raw[20], raw[21]) == (row.shown, row.shown_blocking)
    for cut in range(19, len(raw)):
        with pytest.raises(TypeError):
            console_reviews.ReviewRow.of(raw[:cut])
