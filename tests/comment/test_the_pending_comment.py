# tests/comment/test_the_pending_comment.py
"""The comment that goes up BEFORE the review has run.

WHY IT EXISTS. A hosted review takes about a minute, and for that minute the pull request
said nothing: the only sign of life was a commit-status row, which a reader sees only if
they open the Checks tab. Every mature competitor posts an acknowledgement in the comment
thread from the first second and edits it into the result — so silence reads as "the bot
is not installed" rather than as "the bot is working".

🔴 AND IT MAY NEVER LOOK LIKE THE SUMMARY TO THE DUPLICATE GUARD. `existing_comment`
skips a review when it finds a comment of ours carrying `summary.MARKER` and this head's
sha. A placeholder carrying both would make the worker decline the review it just
announced — the pull request suppressing its own review, one function over from the
guard that exists to stop a stranger doing exactly that.
"""
from __future__ import annotations

from diffox.comment import i18n
from diffox.comment import summary
from diffox.service.comment import is_ours


def test_the_placeholder_is_not_mistaken_for_a_finished_review():
    body = summary.pending_body(lang="en", sha="abc1234")
    assert summary.MARKER not in body
    assert is_ours(body) is False


def test_the_placeholder_still_carries_a_marker_of_its_own():
    # Ours to find again — the edit at the end needs to name it, and a retry after a crash
    # needs to reuse it rather than posting a second one.
    body = summary.pending_body(lang="en", sha="abc1234")
    assert summary.PENDING_MARKER in body


def test_the_two_markers_are_not_substrings_of_each_other():
    # 🔴 THE ONE WAY THIS BREAKS SILENTLY. `is_ours` asks whether `MARKER` is IN the body,
    # so a pending marker that contained the summary's would pass that test and stop the
    # review. Asserted both ways, because either containment is fatal.
    assert summary.MARKER not in summary.PENDING_MARKER
    assert summary.PENDING_MARKER not in summary.MARKER


def test_it_names_the_commit_it_is_reviewing():
    assert "abc1234" in summary.pending_body(lang="en", sha="abc1234")


def test_it_speaks_the_installation_language():
    english = summary.pending_body(lang="en", sha="abc1234")
    turkish = summary.pending_body(lang="tr", sha="abc1234")
    assert english != turkish


def test_it_is_short_WHERE_A_READER_ACTUALLY_PAYS():
    """The surface's measured problem is that 64% of the body was not a finding, and a
    placeholder that argues for itself is that defect arriving before the review.

    🔑 THE LIMIT IS THE SAME 400 IT ALWAYS WAS; what changed is that it is measured with
    the surface's own instrument. This asserted `len(body)`, which counts the inside of a
    CLOSED FOLD — and `reading_cost` exists because that is not what a reader meets. The
    agent roster shipped folded, one summary line to a reader who did not open it, until it
    went with the lens engine (2026-11-25). Raising the number instead would have been the
    ratchet this repository refuses; this counts the thing the number was always about.
    """
    cost = summary.reading_cost(summary.pending_body(lang="en", sha="abc1234"))
    assert cost["visible"] < 400, cost
    # A FLOOR: a body that rendered nothing would also pass the line above. The lede is the one sentence it must carry.
    assert cost["visible"] > len(summary.t("p.pending_lede_no_agents", "en")), cost


def test_it_opens_with_the_SAME_heading_the_summary_will_open_with():
    """The placeholder is edited INTO the summary, so it takes the summary's skeleton: a
    reader watching the thread should see one shape grow, not be swapped for another and
    take it for a second comment (2026-09-05). The skeleton was a callout over a verdict
    then; it is a `###` heading since 2026-10-08 (the comment from scratch, K5/K12),
    because GitHub titles an alert box in English on every language.

    🔴 THE `<sub>` LAST IS NO LONGER PART OF THE CLAIM. The placeholder's footer said
    "never a required check", which was removed as redundant: the pull request
    already shows a reader that the check does not block their merge button. So the
    placeholder now ends at the fold and the summary that replaces it GAINS its own
    footer — the comment grows by a line instead of swapping shape, which is the same
    argument this test was written on. (It ended at the roster's fold until the fold went with the lens engine on
    2026-11-25; it ends at the lede now.)"""
    lines = summary.pending_body(lang="en", sha="abc1234").splitlines()
    assert lines[0] == "### 🔍 Reviewing `abc1234`…", lines[0]
    assert lines[2] == summary.t("p.pending_lede_no_agents", "en"), lines[2]
    assert not any(ln.startswith("> [!") for ln in lines), "an alert box came back"
    # AND NO FOOTER — but an `assert not found` needs a floor and a positive control, or
    # it is a search standing in for a claim. The floor: there ARE lines to search. The
    # control: the same instrument DOES see a `<sub>` in the body that still has one,
    # which is the summary this placeholder is edited into.
    assert len(lines) >= 4, lines
    finished = summary.render({"findings": 0}, n_comments=0, repo="o/r", sha="abc1234",
                              diagnostics=[], lang="en").splitlines()
    assert any(ln.startswith("<sub>") for ln in finished), (
        "the instrument cannot see a footer, so its absence below means nothing")
    assert not any(ln.startswith("<sub>") for ln in lines), lines[-4:]
    # THE MARKER IS STILL LAST, and the summary's callout marker is not this one: a
    # placeholder that opened with `[!CAUTION]` would be a verdict nobody reached yet.
    assert lines[-1] == summary.PENDING_MARKER
    assert "[!CAUTION]" not in lines and "[!WARNING]" not in lines and "[!TIP]" not in lines


def test_a_language_this_surface_cannot_speak_does_not_kill_the_placeholder():
    """🔴 `t()` RAISES ON AN UNKNOWN CODE, AND THIS RUNS BEFORE THE REVIEW.

    An installation may name a language with no table here. The status labels were fixed
    for this an hour earlier — `for_tenant` answers the default instead of raising — and
    the placeholder, added later, took the RAW language and reopened the same hole one
    function over. A `de` installation would have died posting the acknowledgement,
    before anything was reviewed.

    It surfaced as a language MISMATCH between creating the placeholder and resolving
    it; the crash was underneath.
    """
    from diffox.comment import i18n

    body = summary.pending_body(lang="pt", sha="abc1234")
    assert body  # it renders at all, which is the whole assertion
    assert body == summary.pending_body(lang=i18n.DEFAULT, sha="abc1234")


def test_the_placeholder_forecasts_no_DURATION_in_any_language():
    """`p.working` read "this takes about a minute" once: true of one model, a broken
    promise on every review after the seat moved. Nothing here predicts a time."""
    import re

    from diffox.comment import i18n

    for code in i18n.TABLES:
        body = summary.pending_body(lang=code, sha="abc1234").lower()
        assert not re.search(r"\b(minute|second|dakika|saniye|minuten|sekunden|minute|seconde|"
                             r"minuto|segundo)s?\b", body), (code, body[:120])


def test_every_language_renders_the_placeholder_without_falling_back_to_english():
    from diffox.comment import i18n

    for code in ("tr", "de", "fr", "es", "it"):
        body = summary.pending_body(lang=code, sha="abc1234")
        assert i18n.TABLES[code]["p.pending_lede_no_agents"] in body, code
        assert i18n.TABLES["en"]["p.pending_lede_no_agents"] not in body, code
    # 🔴 `p.pending_gate` IS GONE FROM EVERY TABLE, `en` INCLUDED — and the first version
    # of this assertion sat inside the loop above, which walks the five NON-English
    # languages, so the key could come back in `_EN` and nothing would notice. `t()` falls
    # back to `_EN` per key, so that one table is exactly where a removed string comes
    # back to life. The line was removed as redundant: the pull request already shows
    # a reader that the check does not block their merge button.
    # 🔴 A FLOOR AND A POSITIVE CONTROL, because `== []` over an empty mapping is a green
    # nothing and the instrument is never shown working.
    assert len(i18n.TABLES) > 3, i18n.TABLES.keys()
    present = [code for code, table in i18n.TABLES.items() if "p.pending_lede_no_agents" in table]
    assert len(present) == len(i18n.TABLES), (
        "the instrument cannot see a key that IS there, so its absence means nothing")
    assert [code for code, table in i18n.TABLES.items()
            if "p.pending_gate" in table] == []


def test_the_FAILURE_body_answers_the_three_questions_a_reader_has():
    """It was one line — "not reviewed — something went wrong on our side" — in the place
    a reader had just been promised a review. Whose fault, what now — and what it cost, until nothing was
    charged (cleanup 8d of the own-key program): the card says nothing of money since."""
    from diffox.service.queue import MAX_ATTEMPTS

    body = summary.failed_body(lang="en", attempts=MAX_ATTEMPTS)
    assert "did not finish" in body
    assert "on our side, not in your pull request" in body, "whose fault"
    assert "charg" not in body.lower(), "nothing of money"
    assert f"up to {MAX_ATTEMPTS} times" in body, "what happens next, from the queue's own ceiling"
    # THE STATUS LINE IS NOT THIS. `d.failed` has one line to spend and still says the
    # short thing; a comment and a commit status are different surfaces.
    from diffox.comment import i18n
    assert i18n.t("d.failed", "en") not in body


def test_the_failure_body_NEVER_carries_exception_text():
    """An unvetted message may carry a DSN with a password. The reader is told the detail
    exists and where it is, which is not the same as being shown nothing."""
    body = summary.failed_body(lang="en", attempts=5).lower()
    for leak in ("traceback", "exception", "postgresql://", "psycopg", "errno", "stack"):
        assert leak not in body, leak
    assert "in our logs" in body, "positive control: it says WHERE the detail is"


def test_a_retry_count_nobody_supplied_is_not_promised():
    """A sentence about "up to N times" with no N is worse than no sentence."""
    from diffox.comment import i18n

    body = summary.failed_body(lang="en")
    assert "{n}" not in body and "up to" not in body
    assert i18n.TABLES["en"]["d.failed_why"] in body, "the rest of the message survives"


def test_the_failure_body_speaks_every_language_and_falls_back_to_none():
    from diffox.comment import i18n

    for code in i18n.TABLES:
        body = summary.failed_body(lang=code, attempts=5)
        assert i18n.TABLES[code]["d.failed_title"] in body, code
        assert i18n.TABLES[code]["d.failed_why"] in body, code
    # A CODE WITH NO TABLE FALLS TO `i18n.DEFAULT`, NOT TO ENGLISH, and that is the
    # decision already argued in `test_the_status_line_speaks_the_readers_language`: only
    # an ABSENT choice means English. Unreachable through the product — `records.LANGS` is
    # derived from the tables and the settings form validates against it — and asserted
    # here because this test guessed the other way round and the code was right.
    assert i18n.TABLES[i18n.DEFAULT]["d.failed_title"] in summary.failed_body(lang="pt", attempts=5)
    assert i18n.TABLES["en"]["d.failed_title"] in summary.failed_body(lang=None, attempts=5), \
        "an installation that chose nothing is English"



def test_the_size_of_the_change_is_said_when_it_is_known_and_left_out_when_not():
    """The one count known before anything runs: GitHub's own, from the payload. Under the
    reviewing heading, and absent — not zero — on the mention path."""
    sized = summary.pending_body(lang="en", sha="abc1234", files=4, additions=212, deletions=38)
    lines = sized.splitlines()
    # THE COUNTS ARE COLOURED NOW (2026-09-10), and the sign moved INTO the math with
    # them: inside math mode `-` sets a true minus, which is what this line used to spell
    # out as U+2212 in plain text. `_diff_counts` records why `style`/`<font>`/a ```diff
    # fence are all unavailable here.
    assert lines[2] == (
        "**4 files** changed · "
        r"$\textcolor{green}{+212}$ $\textcolor{red}{-38}$"), lines[:4]
    assert lines[4] == summary.t("p.pending_lede_no_agents", "en")

    one = summary.pending_body(lang="en", sha="abc1234", files=1)
    assert "**1 file** changed" in one.splitlines()[2] and "+" not in one.splitlines()[2]

    bare = summary.pending_body(lang="en", sha="abc1234")
    assert "changed" not in bare
    assert bare.splitlines()[2] == summary.t("p.pending_lede_no_agents", "en")


#: A fragment of each language's OWN size sentence, read off the rendered comment on
#: 2026-09-10 rather than derived from `i18n.TABLES` — the whole point is to disagree with
#: a table that regressed. Italian is shaped differently on purpose (its own line puts the
#: count after the noun), which is exactly the kind of per-language shape a computed
#: expectation would have hidden.
_SIZE_WORDING = {
    "en": "**3 files** changed",
    "tr": "**3 dosya** değişti",
    "de": "**3 Dateien** geändert",
    "fr": "**3 fichiers** modifiés",
    "es": "**3 archivos** modificados",
    "it": "**File modificati: 3**",
}


def test_the_size_line_speaks_every_language_and_forecasts_no_duration():
    import re
    from diffox.comment import i18n
    for code in i18n.TABLES:
        body = summary.pending_body(lang=code, sha="abc1234", files=3, additions=9, deletions=2)
        # A POSITIVE CONTROL for the duration check below, and the counts now arrive
        # inside `$\textcolor{…}$` — so the minus is math's `-` rather than U+2212.
        # `test_EVERY_TEMPLATE_FORWARDS_BOTH_COUNT_SLOTS` is the one that asserts the
        # wrapper itself.
        assert "+9" in body and "-2" in body, code
        # 🔴 AND THE COUNTS ALONE MADE THIS LOOP UNABLE TO FAIL PER LANGUAGE. `+9`/`-2`
        # come out of `_diff_counts`, which is CODE and identical in every table — so a
        # table returning the ENGLISH size sentence for all six, or dropping its
        # translated file noun while still forwarding `{added}`/`{removed}`, stayed green
        # while this test's name claimed per-language coverage.
        #
        # HARD-CODED AND NEVER COMPUTED WITH `t()`: an expectation built from the same
        # table it is checking agrees with any table, which is the tautology
        # `CLAUDE.md` refuses ("a fixture that agrees with the code and nothing else").
        # ON THE SIZE LINE AND NOT IN THE BODY — the same defect this file was corrected
        # for one test down, arriving inside the fix for it. A fragment appearing anywhere
        # else would satisfy a claim about this line.
        size = [ln for ln in body.splitlines() if ln.startswith("**")]
        assert len(size) == 1, size
        assert _SIZE_WORDING[code] in size[0], (code, size[0])
        assert not re.search(r"\b(minute|second|dakika|saniye|minuten|sekunden|seconde|"
                             r"minuto|segundo)s?\b", body.lower()), code


# --- the diff stat's colour ----------------------------------------------------


def test_the_DIFF_STAT_IS_GREEN_AND_RED_by_the_only_mechanism_GITHUB_LEAVES_STANDING():
    """Additions green and deletions red, as a diff shows them.

    🔴 AND THE OBVIOUS WAY DOES NOT WORK. Measured against `POST /markdown` on this
    repository's own context: `<span style="color:green">` comes back with **`style`
    stripped** and `<font color>` comes back with the tag gone entirely. There is no plain
    inline colour in a GitHub comment, so the number is wrapped in inline math —
    `$\\textcolor{...}$` survives as a `<math-renderer>` and carries real colour.

    THE `diff` FENCE WAS THE OTHER CANDIDATE AND IT IS THE PRETTIER COLOUR — GitHub's own
    `pl-mi1`/`pl-md`, the exact palette a diff is read in. It was rejected because it is a
    BLOCK: a fence cannot hold two colours on one line (the first character of the line
    decides), so the two numbers stack, the note splits into three blocks, and a four-line
    placeholder becomes seven — for a line that is replaced by the real review seconds
    later. That is asserted below rather than argued: no fence reaches this body, and the
    stat stays on ONE line.

    A POSITIVE CONTROL FIRST, because the rest of this test is `not in`: the counts have
    to be on the line at all before their colour means anything.
    """
    body = summary.pending_body(lang="en", sha="abc1234",
                                files=21, additions=876, deletions=85)

    stat = [ln for ln in body.split("\n") if "876" in ln]
    assert len(stat) == 1, stat
    assert "21" in stat[0] and "85" in stat[0], stat[0]

    assert r"$\textcolor{green}{+876}$" in stat[0], stat[0]
    assert r"$\textcolor{red}{-85}$" in stat[0], stat[0]

    # THE MECHANISMS THAT DO NOT SURVIVE, so a later edit cannot quietly swap one in.
    assert "style=" not in body, "a stripped `style` attribute reached the comment"
    assert "<font" not in body, "a dropped `<font>` tag reached the comment"
    assert "```" not in body, "the fence this option was chosen over reached the comment"


def test_a_diff_stat_with_NO_COUNTS_still_renders_its_file_line():
    """`additions`/`deletions` are absent on the mention path, and the line is left out
    rather than guessed at — the colour change must not turn that into a crash or into a
    `+None`."""
    body = summary.pending_body(lang="en", sha="abc1234", files=21)

    # 🔴 A SEARCH OVER THE WHOLE BODY WAS STANDING IN FOR A CLAIM ABOUT ONE LINE, which
    # is the shape `CLAUDE.md` names: "an `assert not found` carries a positive control
    # and a floor... a search is not an assertion". `21` appears in a comment carrying an
    # agent roster and its counts, so the named size line could vanish entirely and this
    # stayed green.
    # SCOPED TO THE QUOTED SIZE LINE, and the first attempt at this test filtered on the
    # word "changed" alone — which also matched two ROSTER entries describing what the
    # agents look for: the same search over a body, one layer into the fix for it.
    size = [line for line in body.splitlines() if line.startswith("**")]
    assert len(size) == 1, size
    # 🔴 AND THE TWO `not in` CHECKS THAT FOLLOWED THIS WERE DEAD. An exact equality
    # already fixes every byte of the line, so neither could fail on its own — coverage in
    # appearance only, and a change that loosened the equality would have left two guards
    # that look like a safety net and are not one. The equality is the assertion and
    # says more than the three together did.
    assert "**21 files** changed" == size[0], size[0]


def test_EVERY_TEMPLATE_FORWARDS_BOTH_COUNT_SLOTS():
    """🔴 THIS LOOP ASSERTED A LOCALE-INDEPENDENT STRING SIX TIMES.

    It was named `COLOURED_STAT_renders_in_every_language` and checked the
    `$\textcolor{…}$` wrapper per language — a wrapper `_diff_counts` builds in CODE,
    so by the test's own docstring it CANNOT drift per table. Five of the six iterations
    asserted nothing new while the name told a reader that colour was verified per locale.

    WHAT IS ACTUALLY PER-TABLE IS SLOT FORWARDING: a template that dropped `{added}` or
    `{removed}` would lose the counts in that language alone and keep every other
    assertion in this file green. That is what the loop asserts now, and the wrapper's
    own shape is asserted ONCE — one language proves it for all.
    """
    once = summary.pending_body(lang="en", sha="abc1234",
                                files=21, additions=876, deletions=85)
    assert r"$\textcolor{green}{+876}$" in once
    assert r"$\textcolor{red}{-85}$" in once

    for code in i18n.TABLES:
        body = summary.pending_body(lang=code, sha="abc1234",
                                    files=21, additions=876, deletions=85)
        size = [ln for ln in body.splitlines() if ln.startswith("**")]
        assert len(size) == 1, (code, size)
        assert "+876" in size[0], (code, size[0], "the added slot was dropped")
        assert "-85" in size[0], (code, size[0], "the removed slot was dropped")
