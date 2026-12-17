"""What diffox kept off the pull request is the operator's to read and the customer's never (v0.111 merge; held findings
leave the customer's surfaces, 2026-11-01).

TWO PANELS DRAW ONE REVIEW OUT OF ONE SET OF ROWS. `records.REVIEW_COLUMNS` selects the engine's counts (`found`,
`published`, `blocking_published`, the held-with-text count) and, as its last two columns, what was SHOWN on the pull request
(`shown`, `shown_blocking`: `records.SHOWN_ON_PR`); `console_reviews.detail` draws a review's held half only for
`show_held=True`. The console reads the shown counts and never asks for the held half; the operator's pages read the engine's
counts and always ask. Either panel can lose its half silently — the operator's page by dropping `show_held=True` (no error:
the sections just stop being drawn), the customer's by a default that flips — so this file reads BOTH panels over the SAME
review, whose findings are of every kind:

* one shown on the pull request (published, no mark: a suggestion),
* one `declined` (👎'd earlier, held BEFORE posting) and one `stood_down`, both `published = true` and neither on the pull
  request (critical),
* two held with their text, one of them critical,
* one held with its text kept off (a bare proposal).

Every text this file looks for is a literal it planted, never a fragment of the code under test.
"""
from __future__ import annotations

import html

import pytest

from diffox.service import console_reviews, language, records
from tests.service.proto_seed import ACME, PULL_TITLES
from tests.service.shell_rows import page
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

def tx(text: str, **fields) -> str:
    """A sentence in English, the language every page below is read in (`_read`)."""
    with language.speaking("en"):
        return language.tx(text, **fields)


RID = "hk-1"
SHOWN_FILE = "src/shown.py"
#: `(file, severity, published, held_by, claim)`; the claim is None for a proposal whose text was not kept.
_FINDINGS = (
    (SHOWN_FILE, "low", True, None, "SHOWN-CLAIM-ZERO"),
    ("src/declined.py", "high", True, records.DECLINED, "DECLINED-CLAIM-ONE"),
    ("src/stood.py", "high", True, records.STOOD_DOWN, "STOOD-CLAIM-TWO"),
    ("src/held_critical.py", "high", False, "sensitivity", "HELD-CLAIM-THREE"),
    ("src/held_minor.py", "medium", False, "duplicate", "HELD-CLAIM-FOUR"),
    ("src/bare.py", "low", False, "dedup", None),
)
_NOT_SHOWN = [row for row in _FINDINGS if not records.shown_on_pr(row[2], row[3])]
#: The texts the operator reads and a customer must not: every claim of a finding that was not shown.
HELD_CLAIMS = [claim for _f, _s, pub, mark, claim in _NOT_SHOWN if claim and not pub]
HELD_FILES = [file for file, *_ in _NOT_SHOWN]


#: A pull request the cast's GitHub stub knows the title of (an unseeded one is the harness's tripwire), and acme's.
REPO, PR = next(key for key in sorted(PULL_TITLES) if key[0].startswith("acme/"))


def _plant(db) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, charged_usd, seconds, "
               " completed, created_at) VALUES (%s, %s, %s, %s, 'hk-sha', '{}'::jsonb, 0.04, 0.10, 90, true, now())",
               (RID, ACME, REPO, PR))
    for n, (file, severity, published, held_by, claim) in enumerate(_FINDINGS):
        db.execute("INSERT INTO findings (review_id, fingerprint, file, line, category, lens, severity, confidence, published, "
                   " comment_id, held_by, claim, failure_scenario, fix) "
                   "VALUES (%s, %s, %s, 10, 'x', 'lite:performance', %s, 0.9, %s, %s, %s, %s, %s, %s)",
                   (RID, f"{RID}-{n}", file, severity, published, 7100 + n if published else None, held_by, claim,
                    f"scenario of {claim}" if claim else None, f"fix of {claim}" if claim else None))


def _read(proto, door: str, path: str) -> str:
    pages = proto.pages()
    pages.doors[door]._transport.raise_server_exceptions = True    # a page that fails is its traceback, never "Internal Server Error"
    return html.unescape(page(pages, door, path, "en"))


def test_the_row_carries_the_engines_counts_and_what_was_shown_apart(proto):
    """THE COLUMNS THE TWO PANELS READ DIFFER ON THIS REVIEW, or the file would say nothing: the engine published five
    findings' worth (a declined and a stood-down one included) and critical ones among them, while the customer was shown
    one suggestion and no critical. `ReviewRow` names its last two columns without a default, so a select one short is
    refused and never read as 0."""
    _plant(proto.db)
    raw = proto.db.execute(records.REVIEW_COLUMNS + "WHERE r.review_id = %s", (RID,)).fetchone()
    row = console_reviews.ReviewRow.of(raw)
    assert len(raw) == len(console_reviews.ReviewRow._fields) > 22, "floor: the two shown counts are the row's last two"
    assert (row.found, row.published, row.shown) == (len(_FINDINGS), 3, 1), row
    assert (row.blocking_published, row.shown_blocking) == (2, 0), "a 👎'd critical lights the engine's count, not the shown"
    assert row.held_text == len(HELD_CLAIMS) == 2, "the held-with-text count the operator's list and chips read"
    assert (raw[21], raw[22]) == (row.shown, row.shown_blocking) and raw[19] == row.held_text
    for cut in range(19, len(raw)):
        with pytest.raises(TypeError):
            console_reviews.ReviewRow.of(raw[:cut])


def test_the_operator_review_page_reads_every_held_finding(proto):
    """THE OPERATOR'S REVIEW PAGE ASKS FOR THE HELD HALF (`panel.operator_review`, `show_held=True`): without it the sections
    just stop being drawn and nothing raises. Every held text, the held and not-shown sections, the Proposed and Held cards
    and the reasons' tally are on it, each text in the held section."""
    _plant(proto.db)
    admin = _read(proto, "admin", f"/admin/i/{ACME}/r/{RID}")
    assert 'data-route="operasyon-inceleme"' in admin and SHOWN_FILE in admin, "floor: the operator's page, with the posted finding"
    held_section = admin.split('aria-labelledby="ind-h-held"', 1)[1].split("</section>", 1)[0]
    for claim in HELD_CLAIMS:
        assert claim in held_section, claim
    for marker in ('aria-labelledby="ind-h-held"', 'aria-labelledby="ind-h-bare"', 'class="sum-row why"',
                   f'<span class="m-label">{tx("Held")}</span>', f'<span class="m-label">{tx("Proposed")}</span>'):
        assert marker in admin, marker
    for file in HELD_FILES:
        assert file in admin, file
    # THE OPERATOR'S HELD IS EVERYTHING THAT DID NOT REACH THE PULL REQUEST: the unpublished, and the published that this
    # service marked afterwards -- a `declined` finding was held BEFORE posting (`handler._hold_declined_before` posts the
    # rest), so no comment of it exists, and a stood-down round showed nothing. Counted here by hand from the plant, so the
    # page's count is not checked against the rule that draws it.
    held = sum(1 for _f, _s, published, mark, _c in _FINDINGS if not published or mark is not None)
    assert held == 5 and f'<div class="sum-row"><span>{tx("Held")}</span><b>{held}</b></div>' in admin, "the summary counts them"


# --- WHAT THE OPERATOR'S PAGE CALLS POSTED IS WHAT THE CUSTOMER'S PAGES CALL POSTED ----------------------------------------
#
# The operator's page drew its own rule once (`published and not stood down`), which read a `declined` finding -- published,
# marked, held before posting -- as posted: under "Posted on the pull request" with a link to a comment that was never
# written, no reason beside it, and counted in the verdict sentence. These tests read the page the way an operator does.

#: The operator's words for the mark (`panel._why`): what follows the lead of "held · you gave this a 👎 before".
DECLINED_REASON = "you gave this a 👎 before"


def _finding_block(section: str, file: str) -> str:
    """The one finding of `section` that names `file`; raises when none does, so an absence below is never a missing block."""
    blocks = [block for block in section.split('<div class="finding"')[1:] if file in block]
    assert len(blocks) == 1, (file, len(blocks))
    return blocks[0]


def _figure(page: str, label: str) -> str:
    """The figure of the metric card `label`."""
    return page.split(f'<span class="m-label">{label}</span>', 1)[1].split('<span class="fig">', 1)[1].split("<", 1)[0]


def test_a_declined_finding_is_in_the_operators_held_half_with_its_reason_and_not_among_the_posted(proto):
    """THE DECLINED FINDING WAS NEVER POSTED: the operator reads it under "Proposals that were not shown", with the reason
    (`panel._why`) and in the Held figures, and not under "Posted on the pull request" with a way to a comment that does not
    exist. The posted finding is the positive control: it is listed as posted and nowhere as not shown."""
    _plant(proto.db)
    admin = _read(proto, "admin", f"/admin/i/{ACME}/r/{RID}")
    posted, bare = (admin.split(f'aria-labelledby="{ident}"', 1)[1].split("</section>", 1)[0]
                    for ident in ("ind-h-written", "ind-h-bare"))
    assert SHOWN_FILE in posted and SHOWN_FILE not in bare, "positive control: the shown finding is posted, and only that"
    assert "src/declined.py" not in posted, posted
    declined = _finding_block(bare, "src/declined.py")
    assert f"<p>{DECLINED_REASON}</p>" in declined, declined
    assert "discussion_r" not in declined, "no comment to link: it was held before anything was written"
    # THE FIGURES COUNT IT WITH WHAT WAS HELD: Posted is the one shown finding, Held every other one (5 of 6), and the
    # summary's reason row says why under Held.
    assert (_figure(admin, tx("Posted on the pull request")), _figure(admin, tx("Held"))) == ("1", "5")
    assert f'<div class="sum-row"><span>{tx("Posted on the pull request")}</span><b>1</b></div>' in admin
    assert f'<div class="sum-row why"><span>{DECLINED_REASON}</span><b>1</b></div>' in admin
