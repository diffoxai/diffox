"""The summary's last line: what it cost, how long, which commit, where the details are, the commands.

THE RECEIPT JOINED THE FOOTER, AND LOST ITS THIRD PART (2026-10-08, the comment from scratch, K3). "$2.89 ·
1dk 10sn · 3 model çağrısı" stood on its own line; the price stays — it is the price CHARGED, kept by the
owner on 2026-08-31 as a price line and not a cost line, and what the review cost since nothing is charged
(cleanup 8d of the own-key program, `report["cost_usd"]`) — and so does the time. The call count went: a
reader could not act on "3" beside fourteen agents, and it did not even count every call the price pays for
(the titles and the suggestion patches were never in it). The console keeps it.

THE ASK LEFT THE SUMMARY (K4). Every inline finding asks for 👍/👎 where the reaction teaches the agent behind
it; the summary's own question steered nothing and split the reader between two asks on one pull request.
A reaction someone leaves on the summary anyway is still read (by the hosted service).

NO LEVEL AND NO SETTINGS LINK SINCE 2026-10-27. The tier was named here from 2026-10-08 (K2), linked to where it was
chosen; the level left the product, and the record still says what a review ran at (`funnel.sensitivity`) for nobody
on the pull request to read.

A BLANK LINE BEFORE IT (K10). Directly under the prompt fold the `<sub>` line was part of the fold's HTML
block, so its backticks printed raw — "`05af8dc` incelendi" with the ticks showing, on every review that had
findings. Measured with GitHub's own renderer (`POST /markdown`).
"""
from __future__ import annotations

from diffox.comment import summary as comment_summary

SETTINGS = "https://diffox.ai/console/i/158845112"
DETAILS = "https://diffox.ai/console/i/158845112/r/abc123"


def _diag(severity="INFO"):
    return {"message": "A claim\n\nA scenario\n\n<!-- diffox:f=9fbe35916507 -->", "severity": severity,
            "code": {"value": "Logic & Correctness"},
            "location": {"path": "app/pay.py", "range": {"start": {"line": 42}}}}


def _report(**kw):
    base = {"seconds": 70.0, "dollars": 0.9, "cost_usd": 2.89, "calls": 3,
            "funnel": {"lenses_run": 14, "raw_candidates": 4, "after_corridor": 4, "published": 1,
                       "sensitivity": "medium"},
            "coverage": {"files_in_diff": 3, "files_with_context": 3, "files_without_context": []},
            "lens_failures": []}
    base.update(kw)
    return base


def _render(report, n=1, diagnostics=None, lang="tr", **kw):
    kw.setdefault("sha", "05af8dc8a43e28031b616c8c4a040734c9349105")
    kw.setdefault("mention", "@diffoxai")
    kw.setdefault("settings_url", SETTINGS)
    kw.setdefault("details_url", DETAILS)
    return comment_summary.render(report, n, diagnostics=[_diag()] if diagnostics is None else diagnostics,
                                  lang=lang, **kw)


def _footer(body):
    return body.rstrip().splitlines()[-1]


def test_the_footer_carries_the_particulars_in_order():
    footer = _footer(_render(_report(ultra_hint=True)))
    assert footer == (
        "<sub>**$2.89 · 1dk 10sn** · `05af8dc` incelendi · "
        f'<a href="{DETAILS}">ayrıntılar</a> · '
        "yeniden incele: `@diffoxai review` · diffox ultra: `@diffoxai ultra review`</sub>"), footer


def test_the_footer_speaks_english_to_an_english_installation():
    footer = _footer(_render(_report(), lang="en"))
    assert footer.startswith(f'<sub>**$2.89 · 1m 10s** · reviewed `05af8dc` · <a href="{DETAILS}">details</a>'), footer


def test_ultras_name_rides_in_front_of_its_price():
    footer = _footer(_render(_report(product="diffox ultra")))
    assert footer.startswith("<sub>**diffox ultra · $2.89 · 1dk 10sn** · `05af8dc` incelendi · "), footer


def test_THE_PRICE_AND_THE_TIME_OPEN_THE_FOOTER_and_are_the_one_bold_thing_in_it():
    """🔴 A READER COULD NOT FIND THEM. They were the second and third of seven parts in a line GitHub draws at
    75%, and what a review cost is the one figure on this surface the customer pays. So they lead, and they are
    bold; nothing else in the footer is, or the emphasis is spent."""
    for report in (_report(), _report(product="diffox ultra"), _report(cost_usd=None, dollars=None)):
        footer = _footer(_render(report))
        assert footer.startswith("<sub>**"), footer
        assert footer.count("**") == 2, footer
        lead = footer[len("<sub>**"):footer.index("**", len("<sub>**"))]
        assert "incelendi" not in lead and "Duyarlılık" not in lead, lead
    # THE CONTROL: a price is in the pair when there is one, and the refusal to invent one is when there is not.
    assert _footer(_render(_report())).startswith("<sub>**$2.89 · ")
    assert "$" not in _footer(_render(_report(cost_usd=None, dollars=None))).split("**")[1]


#: A review that read the change in units (`badges.review_has_agents`: `units` is a number), at the middle level.
_UNITS_FUNNEL = {"units": 3, "raw_candidates": 4, "published": 1, "sensitivity": "medium"}


def test_no_review_names_a_level_or_links_where_one_was_chosen():
    """Whatever the record ran at, on either arm, with or without a recorded level, in either language: no part of the footer
    is a level, and none links to the console's overview, which is where the level was chosen."""
    funnel = {"lenses_run": 14, "raw_candidates": 4, "after_corridor": 4, "published": 1}
    for recorded in (_UNITS_FUNNEL, _report()["funnel"], funnel, dict(funnel, sensitivity="ultra")):
        for lang in ("tr", "en"):
            footer = _footer(_render(_report(funnel=recorded), lang=lang))
            assert f'href="{DETAILS}"' in footer, "POSITIVE CONTROL: the details link is drawn"
            assert f'href="{SETTINGS}"' not in footer, (recorded, footer)
            for word in ("Duyarlılık", "Yazılan bulgular", "Sensitivity", "Posted findings", "ayarlar", ">settings<"):
                assert word not in footer, (recorded, lang, word, footer)


def test_the_summary_asks_for_no_reaction_and_counts_no_model_call():
    body = _render(_report())
    assert "👍" not in body and "işinize yaradı" not in body.lower(), body
    assert "model çağrısı" not in body, body


def test_the_footer_stands_after_a_blank_line_so_its_backticks_render():
    body = _render(_report(), inline_placed={0}, repo="o/r", pr=7)
    lines = body.rstrip().splitlines()
    assert lines[-1].startswith("<sub>"), lines[-1]
    assert lines[-2] == "", lines[-3:]
    assert "</details>" in lines[-3], "the fold sits right above it — the case that broke"
