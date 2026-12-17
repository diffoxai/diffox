"""Rendering the single review comment: pure functions, dicts in and markdown out.

THE SEAM WAS MEASURED RATHER THAN DRAWN BY EYE. The earlier version, which ran outside
the package, held 22 top-level functions; walking the call graph from `render` reaches
exactly 20 of them, and the other two are `_req` and `main` — the transport and the CLI.
The module-level constants split the same way with NO overlap: thirteen are read only by
the rendering side and one (`API`) only by the transport.

WHY IT LIVES IN THE PACKAGE. The earlier version sat in a directory that matches neither
`diffox*` nor `eval*` in `[tool.setuptools.packages.find]`, so it was NOT in the wheel.
The comment is the product's entire customer-facing surface, and a hosted worker — which
installs the wheel and nothing else — could not reach it. Every number this project
publishes describes a review whose output the hosted path could not render.

AND THE `sys.path` HACK IS GONE WITH IT. The earlier version used to insert its own
directory into `sys.path` so it could `import fingerprint`, and its own comment said why
that was a hazard: "a dependency that resolves through test ordering is not resolved."
These are package imports now, resolved by the same rules as everything else in `src/`.

WHAT DID NOT MOVE: `_req` and `main`. Posting needs a token and a transport, and the two
callers want different ones — the Actions job has `GITHUB_TOKEN`, a hosted worker has an
installation token. Rendering is the half they share.
"""
from __future__ import annotations

import re
import html
import pathlib
import unicodedata
import urllib.parse

from diffox.comment.assemble import fix_as_prose, without_evidence
from diffox.comment import fingerprint
from diffox.comment.badges import is_blocking, is_suggestion, lite_category
from diffox.comment.badges import badges as _badges
from diffox.comment import i18n
from diffox.comment.i18n import for_tenant, plural, t
from diffox.comment.titles import TITLE_MAX
from diffox.comment.untrusted import fenced_regions, md_block, md_code, md_text
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED

#: How the comment finds itself on the next run. Invisible when rendered.
MARKER = "<!-- diffox:summary -->"

#: The placeholder's marker, and it is DELIBERATELY NOT A SUBSTRING OF `MARKER` in either
#: direction. The hosted service's `is_ours` asks whether `MARKER` is IN a body, and
#: `existing_comment` skips a review when it finds one of ours carrying that marker and
#: this head's sha — so a placeholder that contained it would make the worker decline the
#: review it had just announced. That is the pull request suppressing its own review, one
#: function away from the guard written to stop a stranger doing it on purpose.
PENDING_MARKER = "<!-- diffox:working -->"

#: WHICH COMMIT THIS COMMENT DESCRIBES, WRITTEN FOR A MACHINE AND NOT FOR A READER.
#:
#: 🔴 THE HOSTED SERVICE USED TO LOOK FOR THE 40-CHARACTER SHA IN THE RENDERED BODY,
#: AND THE BODY DOES NOT CARRY ONE. The footer prints `sha[:7]`, and the full sha
#: appears only inside the permalinks `_link` builds for findings NOT placed inline — so
#: a clean review and an all-inline one were never recognised as already posted, and the
#: duplicate-summary guard was open on exactly the reviews most likely to be re-claimed.
#: One derivation now: this pattern is what `render` writes and what the guard reads, so
#: the two cannot drift the way a prose footer and a substring test did.
#:
#: SEPARATE FROM `MARKER` RATHER THAN FOLDED INTO IT, because `is_ours` asks whether
#: `MARKER` is IN a body and live comments still carry an older spelling of it. Widening
#: `MARKER` would unrecognise all of them at once; a second comment beside it recognises
#: strictly more than before.
#:
#: THE PATTERN GATES THE WRITE AS WELL AS THE READ. A sha is a hex string everywhere it
#: comes from, and a value that is not one would close this HTML comment early and put
#: whatever followed onto the page — so `sha_marker` refuses to write what `head_sha_of`
#: could not parse back.
SHA_MARKER_RE = re.compile(r"<!-- diffox:sha=([0-9a-fA-F]{7,40}) -->")


#: The mark an earlier summary carries once a newer review has taken its place. Not a
#: substring of `MARKER` or `PENDING_MARKER` in either direction, for the reason the latter
#: gives: `is_ours` and `is_pending` are substring tests.
SUPERSEDED_MARKER = "<!-- diffox:superseded -->"

#: WHICH REVIEW OF ITS COMMIT A SUMMARY IS, WHEN IT IS THE ONE A COMMAND BOUGHT UNDER A ROW OF ITS OWN —
#: `@diffoxai ultra review` where the commit's own review is another product's or is not on the pull
#: request. ABSENT ON A HEAD'S OWN SUMMARY, which is every summary posted before this existed: `upgrade_of`
#: answers `None` for all of them and none changes meaning. Beside `MARKER` and the sha stamp and never inside
#: either, for the reason the sha stamp gives.
#:
#: A SHORT LOWERCASE WORD AND NOTHING ELSE, and the pattern gates the write as `SHA_MARKER_RE` does: this is
#: written into an HTML comment, and a value that could close one would put what followed onto the page.
UPGRADE_MARKER_RE = re.compile(r"<!-- diffox:upgrade=([a-z]{1,16}) -->")


def upgrade_marker(upgrade: "str | None") -> str:
    """`<!-- diffox:upgrade=… -->` for the review a command bought of a commit, or `""` for a head's own."""
    marker = f"<!-- diffox:upgrade={upgrade} -->"
    return marker if upgrade and UPGRADE_MARKER_RE.fullmatch(marker) else ""


def upgrade_of(body: "str | None") -> "str | None":
    """Which command's review `body` is the summary of, or `None` — a head's own, or not a summary at all."""
    found = UPGRADE_MARKER_RE.search(body or "")
    return found.group(1) if found else None


def superseded_body(body: str, *, lang: "str | None", url: "str | None" = None) -> str:
    """An earlier summary, reduced to one line that says a newer one replaced it.

    🔴 EVERY ROUND LEFT ITS SUMMARY STANDING, AND THE FIRST ONE WAS THE LOUDEST. A pull
    request collects one summary per reviewed head, and nothing ever touched the old ones:
    of 503 summaries on this repository that a newer round followed, 2 had been edited.
    Once, a reader opening the page met "5 blocking" at the top, three rounds and one minor
    finding before the review that was current.

    🔴 AND THEN THE FOLD CARRIED THE WHOLE OLD BODY, WHICH WAS 44% OF WHAT THE BOT WROTE.
    Measured 2026-09-21 over six pull requests: 18 folded summaries, 120,536
    of 272,917 bytes — and a fold is read by nobody who has the current summary under it.
    This function had already made the argument for a body past GitHub's limit — "the line
    is the part a reader needs and the copy is one click away in the comment's own edit
    history" — and the argument never depended on the size.

    WHAT STAYS IS WHAT A MACHINE READS. The markers stay first and whole: `is_ours`,
    `head_sha_of` and so `existing_comment`'s duplicate guard read them — and `upgrade_of`,
    which says WHICH review of that commit this was: a command's review that lost its stamp in
    the fold would read as the head's own. Nothing reads the
    old body for anything else: its one reader, the publish command's tick beside a
    published row, retired with the command on 2026-09-23.

    `url` IS THE SUMMARY THAT REPLACED THIS ONE, and it is absent rather than guessed when
    the caller cannot name it: a link that 404s is the fabricated reference `_link` refuses.

    THE LINE NAMES NO COMMIT (the short sha left the lines a reader reads first), whether or not the
    old body carried a stamp. The stamp stays in the marker above it, which is what a machine reads and what the fold
    keeps whole; the line a reader meets is the same words for every folded summary.
    """
    code = for_tenant(lang)
    head = MARKER + sha_marker(head_sha_of(body)) + upgrade_marker(upgrade_of(body)) + SUPERSEDED_MARKER
    line = t("s.superseded", code)
    if url:
        line = f'<a href="{html.escape(url, quote=True)}">{line}</a>'
    return f"{head}\n⏪ {line}"


def sha_marker(sha: "str | None") -> str:
    """`<!-- diffox:sha=… -->` for `sha`, or `""` when there is nothing to stamp."""
    marker = f"<!-- diffox:sha={sha} -->"
    return marker if sha and SHA_MARKER_RE.fullmatch(marker) else ""


def head_sha_of(body: "str | None") -> "str | None":
    """The head `render` stamped into `body`, or `None` for a body that carries none.

    `None` is a THIRD STATE and not "a different head": every comment posted before this
    stamp existed answers it, and a caller must fall back rather than treat them all as
    somebody else's commit.
    """
    found = SHA_MARKER_RE.search(body or "")
    return found.group(1) if found else None


#: Kept equal to `diffox.llm.schemas`' own caps by a test rather than by an import:
#: this file is not in the wheel, so importing across that boundary works in the checkout
#: and fails where the tool actually runs.
#:
#: EACH CAP BOUNDS A FIELD, NOT THE BLOCK THAT HOLDS IT, and the difference is not
#: cosmetic. `DETAIL_LIMIT` was applied to the rendered block, which carries a label and
#: two fences of its own — so a `fix` of exactly `MAX_FIX_CHARS`, a model doing precisely
#: what the schema told it, came to 1223 characters and was ALWAYS truncated, and after
#: the fence became unconditional the truncation cut the closing fence off with it.
#: `md_block` applies the cap to the field inside instead. `DETAIL_LIMIT` is the largest
#: of the three fields that reach a detail block, so a conformant answer is never cut.
#:
#: `PATH_LIMIT` is the third: the path had no render cap at all, so a model ignoring
#: `MAX_PATH_CHARS` could put an unbounded string in the index, a heading and a link.
CLAIM_LIMIT = 400
DETAIL_LIMIT = 1200
PATH_LIMIT = 500
#: A LITE FINDING'S CLAIM IS ITS WHOLE MESSAGE, and `CLAIM_LIMIT` is the LENS schema's cap. The lite schema gives the message no
#: cap and no second field (`look/findings.to_finding`), so a claim cut at 400 was a sentence the model had finished, cut in the
#: middle: 44 of the 86 inline findings published on this repository's pull requests between lite becoming the default
#: (2026-10-22) and 2026-10-23 ended in "…". English is rarely the reason — the stored lite rounds of check 2 (2033
#: messages) have a p99 of 498 and a maximum of 605 characters. Translation is: a translated claim may grow to 1.3 times
#: its source (`translate/gate`), and the cross-file fold appends a sentence to it.
#:
#: DERIVED, NOT PICKED: a lite claim is a lens finding's claim and its detail in one field, so it gets the largest cap a detail
#: field gets. `claim_limit` is the one place a row's cap is chosen.
LITE_CLAIM_LIMIT = DETAIL_LIMIT
#: THE TOTAL BOUND ON ONE FINDING'S MESSAGE, and it was missing while all three above were
#: doing their job. Each of them caps a FIELD, and a message carries as many blocks as it has
#: parts: a `failure_scenario` of 50 fenced fields of 1,200 characters rendered a
#: 60,706-character findings section out of 60,449 in, with every per-field cap respected.
#: GitHub's comment body stops at 65,536 — past it the POST fails and the entire paid
#: review is lost, which is a worse outcome than any rendering defect the field caps fix.
#:
#: DERIVED, NOT PICKED. A conformant message is the claim, the scenario, a fenced quote and
#: a fenced fix; `report._fenced` grows each fence to one backtick MORE than the longest run
#: inside the field it wraps, so a fenced field can cost three times its own cap. That is
#: `CLAIM_LIMIT + DETAIL_LIMIT + 3 * DETAIL_LIMIT + 3 * DETAIL_LIMIT`, and 512 covers the
#: two labels, the marker and the blank lines `_message` joins its parts with.
MESSAGE_LIMIT = CLAIM_LIMIT + 7 * DETAIL_LIMIT + 512
#: 🔴 AND "THE ONLY BOUND THAT IS A TOTAL ONE" WAS FALSE OF THE THING GITHUB ACTUALLY
#: LIMITS. `MESSAGE_LIMIT` is a total over ONE FINDING; the comment holds one block per
#: published finding and a review publishes up to eight (`Config.attention_budget` then; the
#: look's `look.pipeline.MAX_COMMENTS` since that field went on 2026-11-25), so the bound on
#: the body is that many times the bound on a message. Measured on the shipped renderer with a hostile
#: `failure_scenario`: 1 finding renders 10,083 characters, 4 render 39,885 and **8 render
#: 79,453** — every per-field and per-message cap respected, and past 65,536, where the
#: POST fails and the whole paid review is lost. That is the same outcome the per-field
#: caps were added to prevent, one layer up, and it survived them because each layer
#: bounded a PART and nothing added the parts up.
#:
#: SO THE BOUND SITS WHERE THE LIMIT IS. GitHub's cap is on the BODY, not on a field, a
#: message or a finding, and this is the only number here that is not derived from the
#: schema — it is the platform's, minus room for the ellipsis line `_bounded` appends.
#: Everything above stays: they keep a CONFORMANT answer whole, which a cut on the body
#: cannot do, and without them the first finding would spend the whole comment.
BODY_LIMIT = 65_536
def _money(report: dict, extra: float | None = None) -> str:
    """`null` is not `$0.00`, and the difference is the whole point.

    `extra` is what the summary's OWN model call cost — the diagram, the lede and the
    translations. It is separate because it is spent after `usage.json` is written, and
    leaving it out published a total that was missing this tool's own share while looking
    complete. Asked for directly: *maliyet kısmına bu özetin üretilmesi de dahil mi?*

    `RoutingClient.dollars()` refuses to total a run when a vendor cannot price itself,
    because a total missing a vendor looks exactly like a correct one. Rendering that
    refusal as `$0.00` would put the most misleading number available on a pull request.

    🔴 A HOSTED REVIEW PRINTS WHAT IT COST (`cost_usd`, which the handler puts beside every settlement): the bare
    figure and no word beside it — no price, no "not charged", no name of the provider or the key: nothing is
    charged. `cost_usd` is what the settlement wrote to the row's `dollars`, so the comment and the record say one
    number. Two places; a cost under half a cent reads `<$0.01`, because `$0.00` would say the review cost nothing.
    `None` — the settlement did not know the whole cost — keeps the product's name and the duration and prints no
    figure, never a zero or a floor. The summary's own calls (`extra`) are not added to it: the settlement's figure is
    the row's. Without the key — the CLI, dogfood — the cost line below stands.
    """
    if "cost_usd" in report:
        return _cost_figure(report["cost_usd"]) if report["cost_usd"] is not None else ""
    dollars = report.get("dollars")
    if dollars is None:
        # A REFUSAL IS NOT A ZERO, so the extra cannot rescue it: a total missing the
        # review's own share would be exactly the misleading number this refusal exists to
        # avoid, and adding a known part to an unknown one produces a smaller lie, not a
        # truth.
        note = (report.get("dollars_note") or t("c.not_metered")).strip()
        return t("c.not_priced", note=note)
    return f"${dollars + (extra or 0.0):.3f}"
def _cost_figure(dollars: float) -> str:
    """A cost as the cost line prints it: two places, and `<$0.01` for a cost under half a cent (`_money`)."""
    return "<$0.01" if 0 < dollars < 0.005 else f"${dollars:.2f}"


def _duration(seconds: float | None) -> str:
    """`0.0` is a measured duration; only `None` is a missing one.

    `if not seconds` folded them together, so a sub-second review rendered as "—" — the
    unmeasured marker — which is the absent-key-as-value defect in miniature: a real
    measurement displayed as an absence.
    """
    if seconds is None:
        return "—"
    if seconds < 60:
        return t("c.secs", s=seconds)
    return t("c.mins", m=int(seconds // 60), s=int(seconds % 60))
#: WHAT THE READER SEES AS SEVERITY, and it is THREE levels because that is all rdjson
#: carries. `harness/report._RD_SEVERITY` folds `critical` and `high` both onto `ERROR`
#: (both are what `-fail-level=error` should block a merge for), `medium` onto `WARNING`
#: and `low` onto `INFO`. Printing a fourth word here would be inventing a distinction
#: this file cannot see — the same defect class as a number written in two places, which
#: this repository has paid for repeatedly. The mapping is stated once under the list
#: instead, so a reader can decode the emoji without being told a guess.
#:
#: THE MARKS' HISTORY IS KEPT HERE AND NOWHERE ELSE; every other comment about a mark points here, so the next change of a
#: mark is one paragraph to amend. `INFO` — the class called Öneri — was 🟡 until 2026-10-24 and is 🔵 since (chosen
#: after a side-by-side of real comments as GitHub renders them). A suggestion is information, not a problem, and
#: developer tools draw red for an error, orange or yellow for a warning and blue for information; orange beside
#: yellow is also the pair a colour-blind reader confuses most. The same day the heading of a review that posted nothing moved
#: from 🔵 to ⚪ (`_HELD_MARK`), and the count of findings whose severities never arrived from 🟠, Uyarı's mark, to ⚠️,
#: so that no mark on this surface means two things.
_SEVERITY_MARK = {"ERROR": "🔴", "WARNING": "🟠", "INFO": "🔵"}
#: EVERY MARK A FINDING'S OWN COMMENT HAS OPENED WITH, newest first. `_SEVERITY_MARK` is what is WRITTEN; the
#: marks after its values are only ever READ: a class's earlier mark (the history above), which the comments
#: posted under it still open with on the pull requests they stand on. `addressed.finding_text` knows a finding's
#: comment by this first character, and without the old mark a later round's table would lose the title of every
#: such comment. A mark comes out when no open comment carries it.
_EVERY_SEVERITY_MARK = (*_SEVERITY_MARK.values(), "🟡")
#: TWO OF THE VERDICT'S OWN MARKS, for a heading over no finding (`verdict_head`): nothing found, and nothing posted because
#: the customer's own settings held every finding (their history is `_SEVERITY_MARK`'s). Named once because
#: `_summary_section` asks which of them a heading wears, and a second spelling there is the one a change forgets.
_CLEAN_MARK, _HELD_MARK = "🟢", "⚪"
#: Worst first. Read by `_severity_marks` and by nothing else, so the two surfaces that
#: print severity cannot disagree about which colour leads.
_SEVERITY_ORDER = ("ERROR", "WARNING", "INFO")
def _severity_marks(group: "list[dict]") -> str:
    """`🔴×2 🟠` — one file's findings, counted per severity, worst first.

    ONE DERIVATION, TWO READERS. The map table taught this vocabulary near the top of the
    comment and the touch graph's changed boxes now speak it further down. Written out
    twice they would drift, and `CLAUDE.md` calls the duplication itself the defect rather
    than the drift that follows it.

    NO LEGEND ACCOMPANIES THIS, deliberately: three marks in the order developer tools already
    teach need none (`_SEVERITY_MARK` says which, and why), which is the recorded reason the
    severity key was deleted from this surface.
    """
    return " ".join(
        f"{_SEVERITY_MARK[sev]}×{n}" if (n := sum(1 for r in group
                                                  if r["severity"] == sev)) > 1
        else _SEVERITY_MARK[sev] * n
        for sev in _SEVERITY_ORDER if any(r["severity"] == sev for r in group))
#: The invisible join key `harness/report._message` appends. Read here so the summary can
#: print a SHORT form of it beside each finding: with every finding in ONE comment, a
#: reply has to name which one, and the verdict reader joins on this id.
#: ONE DERIVATION, EVERY READER (`fingerprint.py`). Written out by hand here and in
#: `collect_outcomes` until a third reader arrived with a pattern that matched nothing
#: this project emits — `CLAUDE.md`: the duplication is the defect.
_FINGERPRINT_RE = fingerprint.PATTERN
def _blocks(text: str) -> list[str]:
    """`report._message`'s parts: split on the blank line it joins them with.

    FENCE-AWARE, and a plain `split("\n\n")` is not. `_message` puts the evidence and the
    fix inside a fence, and a blank line INSIDE that fence is not a part boundary — split
    there and the opening fence lands in one block and the closing fence in another, so
    neither is a complete block any more and `md_block` correctly refuses to treat either
    as a fence. A multi-paragraph suggested fix is enough to reach it, and a reviewed
    repository can write one on purpose.

    The fence rule is `untrusted.fenced_regions`, the same one the renderer reads it back
    with — two functions disagreeing about where a fence ends is the whole defect.

    🔴 AND FENCE-AWARENESS ACROSS THE WHOLE MESSAGE HANDED THE PAIRING TO THE MODEL. A
    claim ending in a lone ``` pairs with the ``` that `Suggested fix:` opens, so every
    boundary between them stops being one and the entire message collapses into
    `body[0]` — measured with `claim='text\\n```'` and `fix='do x'`: `detail` came back
    EMPTY, the fold rendered with nothing in it, and the reader's content landed on the
    header line cut at `CLAIM_LIMIT`. `split("\\n\\n")` did not do that. `anchored=True`
    is the repair: only a fence our own renderer opened can capture a part, which is the
    asymmetry the naive split had for free and the fence rule threw away.
    """
    lines = str(text or "").split("\n")
    inside = {i for start, end, _ in fenced_regions(lines, anchored=True)
              for i in range(start, end + 1)}
    blocks: list[str] = []
    current: list[str] = []
    for i, line in enumerate(lines):
        if not line.strip() and i not in inside:
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return [b for b in blocks if b]


def _finding_rows(diagnostics: list,
                  translated: dict[str, str] | None = None,
                  attempted: "set | None" = None,
                  titles: "dict | None" = None) -> list[dict]:
    """rdjson diagnostics -> the fields this comment renders, and nothing invented.

    `harness/report._message` joins its parts with a blank line — claim, failure
    scenario, `Contradicted by:`, `Suggested fix:`, then the marker — so the FIRST block
    is the claim and the rest is detail. Split on that rather than re-deriving anything:
    the comment must say what the engine said.
    """
    rows = []
    # 🔴 AN ID TWO FINDINGS SHARE IS NOT A KEY EITHER OF THEM CAN BE JOINED BY (`fingerprint.shared`, the set the
    # placement's suggestion gate reads too). Joined by the id, both findings rendered ONE text and one of them read
    # its neighbour's words; then neither was joined, and a Turkish reader got both in English. Each is now
    # joined by its own `key` (`fingerprint.join_keys`): the id where it is alone, the id and the finding's own text
    # where it is shared, which is the key the translator and the titler write under. A payload that carries only
    # the bare id still lends a twin nothing: its key is not that id.
    keys = fingerprint.join_keys(d.get("message") or "" for d in diagnostics or [])
    for d, key in zip(diagnostics or [], keys):
        loc = d.get("location") or {}
        line = ((loc.get("range") or {}).get("start") or {}).get("line")
        message = (d.get("message") or "").strip()
        fid = fingerprint.short_id(message)

        # TRANSLATED IF THERE IS ONE FOR THIS EXACT ID, otherwise the engine's own words
        # and a line saying so. The lenses write a finding and they live in the engine, so
        # asking them for another language would change the prompt every published F1
        # number was measured under; `change_diagram.translations` re-words what they wrote
        # instead. A missing translation must never fall through to a NEIGHBOUR's — the
        # join is by id, and an id that matches nothing is skipped rather than guessed.
        native = (translated or {}).get(key) if key else None
        source = native or message
        if len(source) > MESSAGE_LIMIT:
            # AFTER `short_id`, NEVER BEFORE IT. The marker `_message` appends is the LAST
            # part of the message, so capping first would throw the join key away and the
            # reader would lose the three verdict commands on the finding most likely to
            # be wrong. The id is read from the full message above; only what is RENDERED
            # is bounded here.
            #
            # The ellipsis is its own part, so it arrives as its own block rather than
            # joining whatever the cut landed in — a truncation the reader can see.
            source = source[:MESSAGE_LIMIT].rstrip() + "\n\n…"
        blocks = _blocks(source)
        body = [b for b in blocks if not _FINGERPRINT_RE.fullmatch(b)]
        detail = body[1:]
        # 🔴 WHAT WAS TRIED, NOT WHAT CAME BACK. This read `if translated and fid and
        # not native`, so the note appeared only when SOMETHING had translated: a run
        # where the translator failed completely handed an empty mapping, which is
        # byte-identical to an English installation that asked for nothing — and every
        # finding rendered in English with nothing saying why. Silence is the worst way
        # to say "not translated", and it was the shipped way.
        #
        # `attempted` is a fact only the producer holds, which is why it could not be
        # inferred here: the dict cannot tell "nobody asked" from "everybody failed".
        # `None` means the question was never put, and English installations render as
        # they always did.
        # ASKED BY ITS OWN KEY: the producers list keys, so a twin is not "asked" because its
        # sibling was. A list of bare ids (a payload from before the keys) reads as it always did.
        untranslated = bool(attempted is not None and fid and (key in attempted or fid in attempted) and not native)
        if untranslated:
            detail = detail + [t("x.untranslated")]
        rows.append({
            "path": loc.get("path") or "",
            "line": line,
            "severity": (d.get("severity") or "INFO").upper(),
            "lens": ((d.get("code") or {}).get("value") or "").strip(),
            "claim": body[0] if body else t("f.no_claim"),
            "detail": detail,
            "id": fid,
            # WHAT A TRANSLATION AND A TITLE ARE JOINED BY (`fingerprint.join_keys`): `id` where no other finding of the
            # review carries it. The titler asks under it (`handler._titles`), so the title comes back to this row.
            "key": key,
            # DECIDED ONCE FOR A PUBLISHED FINDING, AND READ BY BOTH OF ITS SURFACES: the
            # sentence above goes into the detail of the finding's own comment, and the
            # index — a table with no room for that sentence — draws its mark from this
            # flag rather than asking again.
            "untranslated": untranslated,
            # THE TITLE IS WRITTEN AFTER THE REVIEW by the reader seat (`comment/titles`),
            # joined by id like a translation, and absent — not invented — when nobody
            # wrote one. Both surfaces read this one field.
            #
            # 🔴 AND IT IS DROPPED WHEN THE BODY BENEATH IT IS NOT IN THE SAME LANGUAGE.
            # The title seat writes in the installation's language directly, so it does
            # not know or care whether the FIELD translator reached this finding; when the
            # translator missed one, the reader met a Turkish heading over an English
            # claim, an English scenario and an English fix, with an italic line at the
            # bottom explaining the half they had already read. One finding is written in
            # one language: with the body in English the heading goes, and the claim is the
            # heading, as it is for every finding nobody titled.
            #
            # ASKED AGAIN ON A CUSTOMER'S PULL REQUEST (2026-11-04) AND THE RULE STOOD. Refused
            # findings there read as if they had lost a title, and the list drew `—` for some:
            # that `—` was `addressed.finding_text` failing to read a comment on a FILE, not
            # this line.
            "title": (None if untranslated
                      else (((titles or {}).get(key) if key else None) or None)),
        })
    return rows


def claim_limit(row: dict) -> int:
    """The cap `row`'s claim is rendered under, on every surface that renders one: `LITE_CLAIM_LIMIT` for a lite finding,
    `CLAIM_LIMIT` for everything else. A lite finding is recognised by `badges.lite_category`, the one reader of the lite
    lens prefix, so the gate here and the writer in `look/findings` search the same set."""
    return LITE_CLAIM_LIMIT if lite_category(row.get("lens")) is not None else CLAIM_LIMIT


def _link(row: dict, repo: str | None, sha: str | None) -> str:
    """A permalink when both halves of one are known, a plain reference otherwise.

    HTML, NOT MARKDOWN, and this is not a style choice: the caller puts this inside a
    `<summary>` tag, and GitHub does not render markdown inside raw HTML. The first
    version emitted `[L304](https://…)` and every finding's headline showed the bracket
    syntax LITERALLY — caught on this branch's own pull request, in a screenshot, which is
    the only instrument that reads a rendered comment. `<code>` for the same reason.

    NEVER a fabricated URL. `CLAUDE.md` treats an invented artifact reference as the
    defect a sourcing rule exists to prevent, and a link to a commit this run cannot
    name is exactly that — it would 404 for the reader who trusts it most.

    🔴 AND THE CAP BROKE THAT RULE SIX LINES UNDER IT. `PATH_LIMIT` reached this site as
    a TRUNCATION and the href was emitted anyway, so a path over 500 characters produced
    `blob/<sha>/<the first 500 of it>` — a well-formed link to a file that does not exist,
    which is a fabricated URL by this docstring's own definition and 404s for exactly the
    reader it names. The bound is kept and the link is not: over the cap this returns the
    plain `<code>` form, which is what the function already does whenever it cannot name
    both halves of a permalink. One rule, one behaviour, and one fewer special case.
    """
    # THE FOURTH PATH SITE, AND THE ONE `PATH_LIMIT` NEVER REACHED. The map table and the
    # per-file heading cap the path; this one interpolated it whole, so a 20,000-character
    # path came back as a 20,055-character href — measured. The cap is on the path as the
    # model wrote it, before percent-encoding, for the same reason `md_text` caps before
    # escaping: the encoding is what expands it.
    path = row.get("path") or ""
    # A FINDING WITH NO LINE IS NAMED BY ITS FILE. It said "file" — in English, on a Turkish review
    # (2026-10-08) — and told the reader nothing the link did not; the leaf is what they recognise.
    # BOUNDED LIKE EVERY OTHER PATH SITE: a name with no `/` is its own leaf, and this text is the link's own.
    leaf = _leaf(path) if path else "—"
    where = f"L{row['line']}" if row.get("line") else (leaf if len(leaf) <= PATH_LIMIT else leaf[:PATH_LIMIT] + "…")
    url = _blob_url(repo, sha, path, row.get("line"))
    if url:
        # THE PATH IS A FILE NAME FROM A REPO WE DO NOT CONTROL, and `where` can be its leaf: escaped
        # here for the element as `_blob_url` encodes it for the URL.
        return (f'<a href="{html.escape(url, quote=True)}">'
                f'{html.escape(where, quote=True)}</a>')
    # 🔴 ESCAPED ON THIS BRANCH TOO. `where` was `L{line}` or the word "file" when this fallback was written,
    # so it interpolated them bare; a file name with no `/` reached it whole — `<img src=x onerror=1>.py`
    # printed as markup (the final review of this branch, 2026-10-08).
    return f"<code>{html.escape(where, quote=True)}</code>"


def _blob_url(repo: "str | None", sha: "str | None", path: str, line=None) -> "str | None":
    """The file at the reviewed commit — `#L<line>` when there is one — or `None` when it cannot be named.

    ONE SPELLING FOR THE PROSE LINK AND THE INDEX ROW (`_link`, `_inline_index`): a finding no hunk carries is
    linked to its blob from both places, because the Files tab does not draw a line outside the diff.

    THE PATH IS A FILE NAME FROM A REPO WE DO NOT CONTROL. git accepts every byte but NUL and `/` in a path
    component, so a `"` in it would close the attribute early and let the rest reopen as arbitrary HTML — and
    `html.escape` alone was not enough, because a NEWLINE is legal inside an HTML attribute and illegal in a
    URL: a path containing one put the rest of itself at the start of a line in the middle of the comment,
    where an ATX heading interrupts the paragraph it lands in. Percent-encoding is the escape a URL actually
    has — it leaves an ordinary path byte-identical — and the caller still escapes the attribute that holds it.

    NO LINK OVER `PATH_LIMIT`: a capped path is a well-formed link to a file that does not exist, which 404s
    for exactly the reader who trusts it.
    """
    if not (repo and sha and path) or len(path) > PATH_LIMIT:
        return None
    anchor = f"#L{line}" if line else ""
    return f"https://github.com/{repo}/blob/{sha}/{urllib.parse.quote(path)}{anchor}"
def _nothing_ran(funnel: "dict | None") -> bool:
    """Whether this funnel leaves "nothing was wrong" and "nothing looked" the same answer.

    🔴 THE FUNCTION IS THE FIX, AND THE SECOND COPY WAS THE SECOND DEFECT. `_verdict_line`
    read BOTH counts — an absent `lenses_run` OR an absent `raw_candidates` means the two
    zeros cannot be told apart — and `_state` was given a hand-written reading of its own
    that looked at `lenses_run` alone. So a funnel carrying `lenses_run` and no
    `raw_candidates` printed "the funnel was not recorded" under a green `> [!TIP]` box:
    the disagreement `_state` exists to end, surviving in the case the repair missed.

    THE TWO KEYS MOVE TOGETHER TODAY — `manifest._funnel` writes both from `lens_yields is
    None` — and that is exactly the reason not to lean on it. Two constants happening to
    agree is what this project keeps paying for; one derivation is what makes the agreement
    a fact instead of a coincidence.

    Read with `in`, never `.get(...) or default`: an absent count is not a zero, which is
    `CLAUDE.md`'s most expensive defect class and the whole subject of this predicate.
    """
    fu = funnel if isinstance(funnel, dict) else {}
    lenses = fu["lenses_run"] if "lenses_run" in fu else None
    raw = fu["raw_candidates"] if "raw_candidates" in fu else None
    return lenses is None or raw is None or not lenses


def _upper_first(text: str) -> str:
    """A sentence's first letter in capitals and the rest untouched — `str.capitalize` would lower the rest.

    TURKISH `i` CAPITALISES TO `İ`, which `str.upper` does not know: a Turkish sentence opening "inceleme"
    must read "İnceleme". No sentence this module opens with one starts with an `i` today, and that is the
    reason to get it right here rather than to find out on the first one that does.
    """
    if not text:
        return text
    first = "İ" if text[0] == "i" and i18n.lang() == "tr" else text[0].upper()
    return first + text[1:]


def _worst_mark(rows: "list[dict]") -> str:
    """The mark of the most severe row — the colour a reader triages by, read off the rows themselves.

    🔴 `badges._BANNER_MARK` PAINTED EVERY MINOR REVIEW 🟠 while its rows were 🟡: one review body said
    "🟠 4 minör" above four 🟡 findings, one review in two colours (2026-10-08). The heading and the review
    body now take the mark from here, so they cannot disagree with the table they head.
    """
    rank = {sev: i for i, sev in enumerate(_SEVERITY_ORDER)}
    worst = min((r.get("severity") for r in rows), key=lambda sev: rank.get(sev, len(rank)))
    return _SEVERITY_MARK.get(worst, _SEVERITY_MARK["INFO"])


def verdict_head(rows: "list[dict]", n_comments: int, funnel: "dict | None" = None,
                 quieted: "int | None" = None, since: "str | None" = None) -> "tuple[str, str, list[str]]":
    """What this review found: the heading's mark, its words, and the sentences under it.

    ONE ANSWER PER PULL REQUEST, ON ONE SURFACE. The summary opens with it as a `###` heading, over every finding
    still open (`_render`: this round's and the earlier ones, 2026-10-14). The inline review block's body was this
    same answer on one line until that day; it is a fact about its own round now (`handler._review_body`), because
    a verdict on a block nobody rewrites goes stale on the next push. So "is there a problem" is answered here and
    nowhere else — the reason `_verdict_line` and `_state` were one function's job before them.

    COUNTS, NOT A SCORE, AND NEVER A GATE. "1 blocking · 2 minor" is arithmetic over the rows printed under
    it; the strongest wording is "worth a read before merging", advice a reader can decline (`CLAUDE.md`:
    the reviewer must never gate a merge). No confidence out of five: it is a number this project cannot
    calibrate.

    THREE PARTS, NOT TWO (2026-10-21): blocking, minor and suggestion, each counted by the rule the badge reads, a part that is
    zero left out, and the leading mark the heaviest finding's (`_SEVERITY_MARK`). A review of warnings alone keeps its heading as
    it was.

    THE ZEROS THAT ARE NOT CLEAN STAY APART (`CLAUDE.md`, a record that cannot distinguish "nothing was
    wrong" from "the stage never ran"). A review that recorded no reading wears ⚠️ on its heading and says so —
    a dead pipeline outranks "nothing found". (No agent that ran, an agent that died and a verification that did not
    finish were three more such answers, each with its own sentence, until 2026-11-25: only the lens engine could record
    one, and the look records its one pass on every review it publishes.) Findings that verification refuted
    are not mentioned at all: the old sentence called them "passed verification but not published" over a
    corridor that had killed them, and a reader read it as verified bugs withheld. A count of findings
    whose severities never arrived wears ⚠️ too: it is the same answer, "this summary could not tell", and no
    class mark may say it.

    `quieted` is what the installation's own choices held after the engine: the findings it had turned down with a 👎
    (`_held_after_the_engine`). Only a positive one gives an empty review `_HELD_MARK`. What the
    band, its ceiling and the highs' guard hold is the product's cut, not the customer's — the level that made it theirs
    left on 2026-10-27 — so an empty review held only by those reads as the clean one it is.

    `since` is the commit this review started after, when it did not read the whole pull request (`read_since`).
    It changes ONE answer, the green one: a clean read of a range is "No new findings" about that range, and
    "No findings" stays what a read of everything earns. Every other branch is about this review's own rows or
    its own failure, and is the same sentence whatever was read.
    """
    # THREE COUNTS, ONE ROW IN EXACTLY ONE OF THEM, by the rules the badge reads (`badges.is_blocking`, `is_suggestion`): a
    # suggestion is counted apart from a minor finding, on every arm. A part that is zero is left out of the heading.
    blocking = sum(1 for r in rows if is_blocking(r["severity"]))
    suggestions = sum(1 for r in rows if is_suggestion(r["severity"]))
    minor = len(rows) - blocking - suggestions
    if rows:
        if blocking:
            if suggestions:
                title = (t("v.head_blocking_minor_and_suggestion", b=blocking, m=minor, o=suggestions, s=plural(suggestions))
                         if minor else
                         t("v.head_blocking_and_suggestion", b=blocking, o=suggestions, s=plural(suggestions)))
            else:
                title = (t("v.head_blocking_only", n=blocking) if not minor
                         else t("v.head_blocking_and_minor", b=blocking, m=minor))
            return "🔴", title, [_upper_first(t("s.advice_blocking")) + "."]
        if suggestions:
            title = (t("v.head_minor_and_suggestion", m=minor, o=suggestions, s=plural(suggestions)) if minor
                     else t("v.head_suggestion", n=suggestions))
        else:
            # WARNINGS ONLY: the heading a minor-only review has always had, byte for byte.
            title = t("v.head_minor", n=minor)
        return _worst_mark(rows), title, []
    if n_comments:
        # DIAGNOSTICS ABSENT IS NOT THE SAME AS NO FINDINGS: a count without rows is what an older caller,
        # or a render the severities never reached, knows. ⚠️, the mark of every heading that could not tell —
        # as a review nobody looked at wears it below — and never green, nor a class mark: a class mark says how
        # serious a finding is, which is the one thing this count cannot say (`_SEVERITY_MARK` keeps the history).
        return "⚠️", t("v.head_unknown", n=n_comments), [t("s.no_severities_why")]
    if _nothing_ran(funnel):
        # AN UNREAD RECORD (`handler._read_usage` could not read `usage.json`) is how a look review reaches this: the look
        # records one pass on every review it publishes (`look/pipeline.run_look`: `lens_yields` holds its one label), so
        # no funnel it writes counts zero, and a zero is read here as a record that cannot be trusted, never as a clean one.
        return "⚠️", t("s.no_findings_lead"), [_upper_first(t("s.nf_unknown_no_agents"))]
    if quieted:
        return _HELD_MARK, t("v.head_held"), []
    if since:
        return _CLEAN_MARK, t("s.no_new_findings_lead"), [t("s.clean_since")]
    return _CLEAN_MARK, t("s.no_findings_lead"), [t("s.clean")]


def _positive_count(value) -> "int | None":
    """`value` when it is a count of something — a positive int and not a bool — else `None`."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _declined_count(report: "dict | None") -> "int | None":
    """What this repository's own earlier 👎 had held (`handler._hold_declined_before`: `{count}`), or `None`.

    Read strictly, as every count here is: the record and its count are each read with `in`, and a record
    that is not a dict is a count nobody took rather than a crash — a count read with `.get` once let a
    string there cost the whole comment of a paid review.
    """
    record = report["held_by_reactions"] if isinstance(report, dict) and "held_by_reactions" in report else None
    return _positive_count(record["count"] if isinstance(record, dict) and "count" in record else None)


def _declined_here(report: dict, total: int) -> int:
    """How many of the `total` findings `_declined_count` read were held by a 👎 on THIS pull request (`here`, a comment
    a move deleted — `handler._hold_declined_before`), or `0`. They get their own line: "on an earlier pull request"
    is false of them.

    `_declined_count`'s rules, and one more: a `here` past `total` is a count nobody took, and the line is the one every
    report before `here` existed had."""
    record = report["held_by_reactions"]
    here = _positive_count(record["here"] if isinstance(record, dict) and "here" in record else None)
    return here if here is not None and here <= total else 0


#: A pull request review comment on GitHub and nothing else: the only address the declined line links.
_EARLIER_COMMENT = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+#discussion_r\d+")
#: Links on that line before it stops: it is a way back, not a list.
_MAX_EARLIER_LINKS = 3


def _declined_line(n: int, report: dict) -> str:
    """"1 finding not posted again — marked 👎 on an earlier pull request", then the way back when there is one.

    WHY AND HOW TO UNDO IT, on the line itself: the hold is the reader's own thumb, so the
    way back is taking it off, and the comment it sits on is linked. An address nobody recorded, or one that is
    not a pull request comment on GitHub, draws no link and promises nothing — the record is a dict anything can
    have written."""
    record = report["held_by_reactions"]
    urls = record["earlier"] if isinstance(record, dict) and "earlier" in record else None
    urls = [u for u in urls if isinstance(u, str) and _EARLIER_COMMENT.fullmatch(u)] if isinstance(urls, list) else []
    text = t("w.declined", n=n)
    if not urls:
        return text
    links = " · ".join(f'<a href="{html.escape(u, quote=True)}">{t("w.declined_see")}</a>'
                       for u in urls[:_MAX_EARLIER_LINKS])
    return f"{text} {t('w.declined_undo')} {links}"


def _held_after_the_engine(report: "dict | None") -> "int | None":
    """The findings the engine published and the SERVICE then kept off the pull request for this installation — the
    ones it had turned down before — or `None` for none and for a count nobody took. ONE VALUE for the heading and for
    `settings_held`."""
    return _declined_count(report)


def read_since(report: "dict | None") -> "str | None":
    """The commit this review started AFTER, when it read the commits pushed since an earlier review and not the
    whole pull request — or `None`, for a whole read and for a report that names no commit.

    ONE VALUE FOR THREE SURFACES, `settings_held`'s pattern and for its reason. The heading (`verdict_head`: a
    clean read of a range is "No new findings"), the footer (`_footer`: the range it read) and the hosted
    service's merge-box label each say what the review covered, and until 2026-10-11 none did: "No findings"
    closed a round that had read one push, on a pull request whose earlier findings nobody had touched.
    `tests/comment/test_a_later_round_says_what_it_read.py` holds the heading and the footer to this.

    THE HANDLER WRITES THE KEY ONLY WHEN GIT SAYS SO (`handler._review_in`): the base it handed `prepare` is a
    commit AND an ancestor of the head, so the diff was exactly that commit to this one. A base that fell back
    to the branch point — a rebase, a force-push, GitHub's "Update branch" — read the whole pull request and
    leaves the key out. READ WITH `in` AND TYPE-CHECKED: "new" is a claim about a range,
    and a blank or a number names none.
    """
    value = report["since"] if isinstance(report, dict) and "since" in report else None
    return value if isinstance(value, str) and value.strip() else None


def settings_held(report: "dict | None") -> int:
    """How many findings the installation's own choices kept off the pull request — the ones it had turned down with a 👎
    — or `0`, for none and for a count nobody took.

    ONE VALUE FOR THREE SURFACES. The heading (`verdict_head`: `_HELD_MARK` when this is positive), the hosted
    service's merge-box label and its 👍 each ask "did the customer's own choices hold something back", and they
    answered from different slices of the report until 2026-10-08.

    THE LEVEL'S HOLDS ARE NOT COUNTED SINCE 2026-10-27: the level left the product, so what the band, its ceiling and the
    highs' guard hold is the product's cut and not the customer's, and a review held only by it is clean.
    `0` says "no claim", not "measured zero".
    """
    return _held_after_the_engine(report) or 0


def _summary_section(diagram: dict | None, rows: list[dict], n_comments: int,
                     report: "dict | None" = None, details_url: "str | None" = None) -> list[str]:
    """The verdict, as a `###` heading, and the sentences that belong under it.

    🔴 IT WAS A GITHUB ALERT BOX, AND THE BOX'S TITLE WAS ENGLISH ON EVERY LANGUAGE. GitHub writes "Warning",
    "Caution", "Note" or "Tip" above an alert itself and it cannot be translated, so the boldest word on a
    Turkish review was English — and "nothing blocking" sat inside a yellow WARNING. The colour was moved to
    the line that decides something on 2026-09-05 for a reason that still holds: the verdict must be the
    loudest thing on the page. A heading is that, in every language, and its first character carries the
    colour (2026-10-08, the comment from scratch, K5).

    WHAT FOLLOWS THE HEADING IS ONLY WHAT CHANGES ITS MEANING: the advice under a blocking count, the
    sentence that says a review is not whole, and — when nothing was posted — what the settings held.

    NO SENTENCE ABOUT COVERAGE. Two used to stand here: "N files not read" when the look's first message could not carry
    every diff, and "some files were read by their changed lines only" under a clean heading. Shown side by
    side with a rewrite, both were judged to confuse more than they told, and the second was not even true of
    the look, which reads whole files at the head itself. What was left out is still recorded — the funnel's
    `unread_files`, the coverage block — and for a look or lite review no surface shows it: nothing reads
    `unread_files`, and the console's count (`files_read`) has no answer for a review that records no
    `context_delivery`. That is deliberate: what was left out stays in the record only.
    """
    report = report if isinstance(report, dict) else {}
    funnel = report.get("funnel")
    # NO DEAD AGENT AND NO UNFINISHED VERIFICATION IS READ SINCE 2026-11-25 (`verdict_head`): `lens_failures` and
    # `corridor_failures` stay in the record, `[]` and `None` on every review the look writes.
    # NO HELD LINE (2026-10-27): what the product did not post is not mentioned on the pull request — not on a line, not
    # as a count — and the level that made it the customer's choice is gone.
    mark, title, lines = verdict_head(rows, n_comments, funnel, quieted=_held_after_the_engine(report),
                                      since=read_since(report))
    out = [f"### {mark} {title}", ""]
    for line in lines:
        out += [line, ""]
    text = (diagram or {}).get("summary")
    if text:
        # THE MODEL'S OWN PROSE, escaped like every other model-written string: `md_text` closes a link, a
        # bare URL and a leading `- `, which a `diagram.json` on disk may carry whoever wrote it. Never on
        # the hosted path today (`diagram` is the translations payload there); kept for the CLI's diagram.
        out += [md_text(text), ""]
    return out


#: Names on one edge label before the rest become `+N`.
_MAX_LABEL_SYMBOLS = 2
#: 🔴 THE PICTURE OVERRIDES NO COLOUR AT ALL, and the two attempts before this one are why.
#:
#: It shipped as `fill:#1f2d3d,color:#e6e6e6` — a dark-only pair that sat almost flush
#: against a dark page. The repair set `%%{init: {'theme':'base', …}}%%` with a low-alpha
#: tint, on the argument that alpha composites over either ground. The argument is right and
#: the delivery was fatal: `base` does not layer on top of GitHub's theme, it REPLACES it,
#: and its defaults are LIGHT. A dark page rendered cream boxes with dark text on a dark
#: fill, and the changed files became unreadable — found in a screenshot, one commit later.
#:
#: GitHub already renders mermaid in the reader's theme. So the only declaration left is a
#: STROKE: one mid-tone steel blue that is legible on either ground, touching neither the
#: fill the host theme chose nor the text colour it derived. The rounded/rectangular split
#: was added for exactly this reason a commit earlier and is now the primary channel.
_CHANGED_CLASS = "  classDef changed stroke:#3a6b8b,stroke-width:2px"
def _box_lines(boxes: "dict[str, tuple[str, str, bool, str]]") -> "list[str]":
    """`nid -> (path, label, is_changed, tag)` rendered as mermaid node declarations.

    THE DIRECTORY IS A LINE, NOT A BOX. It is prefixed here rather than in the loop above
    because the decision needs every node first: one directory for everything is repetition
    on every box, so the line is suppressed then, the same idiom as the map table skipped at
    one finding.

    SHAPE IS THE PRIMARY SPLIT — rectangle for a changed file, rounded for a caller — and it
    is primary because it needs no colour and therefore no theme. What the `classDef` beside
    it declares is NOT restated here: this paragraph said "a low-alpha fill" for one commit
    after that fill was reverted. A styling detail is a function of configuration, so it is
    not stated in prose here — `CLAUDE.md`, and the rule's own example is a note that was
    rewritten five times and was correct when written every time.
    """
    def parent_of(path: str) -> str:
        parent = str(pathlib.PurePosixPath(path).parent)
        # A ROOT FILE HAS NO DIRECTORY TO NAME. `PurePosixPath.parent` calls it `.`, and a
        # box labelled `.` reads as a missing value rather than as the repository root.
        return "" if parent == "." else parent

    show = len({parent_of(path) for path, _, _, _ in boxes.values()}) > 1
    out: list[str] = []
    for nid, (path, label, changed, tag) in boxes.items():
        parent = parent_of(path)
        # ESCAPE THE FRAGMENTS, THEN JOIN — never the joined string. `_mermaid_text`
        # turns `<` into `(`, and the joined form would eat this `<br/>` along with any
        # `<` a hostile path smuggled in. `label` (a file name from a repo we do not
        # control, via `_leaf`) is escaped exactly once, here — the two call sites that
        # build `label` do not escape it themselves, or this would double-escape it.
        #
        # AND `tag` IS JOINED AFTER, FOR THE REASON THE `+N` SUFFIX BELOW ALREADY GIVES.
        # It used to arrive baked into `label`, so it was inside the string
        # `_mermaid_text` truncates at 56 characters — a long enough file name ate the
        # severity marks off the end of its own box, which is the one thing on that box a
        # reader is looking for. It is OUR text, three emoji, so it needs no escaping and
        # must not be shortened; the same function two call sites down had this right and
        # said why, and the two comments gave opposite treatment to one hazard.
        text = (f"{_mermaid_text(parent)}<br/>{_mermaid_text(label)}"
                if (show and parent) else _mermaid_text(label)) + tag
        out.append(f'  {nid}["{text}"]:::changed' if changed
                   else f'  {nid}("{text}")')
    return out
def _is_hit(hit: object) -> bool:
    """Whether a row of `callers` is one this section can draw: a dict whose `file` is a string with something in
    it, and whose `symbol` and `kind` are each a string or not recorded. Filtered before anything indexes, sorts
    or truncates by those values — a `file` of `7` raised in `_leaf`, which turned one bad row into a missing
    picture for every good row beside it.

    `kind` IS HERE BECAUSE IT IS PUT IN A SET: a row whose `kind` is a list raised `TypeError` three screens
    down, inside the render of a paid review's summary, in front of the post. And an empty `file` drew a box
    labelled `?` — a caller with no name is not a caller anybody can go and read."""
    return (isinstance(hit, dict) and isinstance(hit.get("file"), str) and bool(hit["file"])
            and (hit.get("symbol") is None or isinstance(hit["symbol"], str))
            and (hit.get("kind") is None or isinstance(hit["kind"], str)))


def reached_count(reached: object, *, drawn: int, asked: int) -> "int | None":
    """`reached` when it can be the number of changed files reached from outside, `None` when it cannot.

    A count (`type is int`: `True` is an int in Python and is a flag, not a count) no smaller than the changed
    files in the picture, which are reached by construction, and no larger than the changed files that were
    asked about, which are all there is to reach. `max(drawn, asked)` because a document that draws more files
    than it says it asked about is a second defect, and this function answers for one.

    ONE DEFINITION, TWO CALLERS (`CLAUDE.md`: a gate and the value it selects search the same set).
    `_touch_section` prints the count and the hosted service refuses a document without a printable one.
    The service wrote the lower bound by hand and not the upper: a document saying 11 over ten asked
    files was accepted and RECORDED as 11 while the comment printed the files drawn — the row and the
    comment disagreeing about one review.
    """
    if type(reached) is int and drawn <= reached <= max(drawn, asked):
        return reached
    return None


def _touch_section(touch: dict, rows: list[dict]) -> list[str]:
    """Who reaches the changed code from OUTSIDE the pull request, as a diagram.

    THE PICTURE THE READER ASKED FOR — "nereye dokunuyor bu değişiklikler" — and the only
    one this project can draw without inventing: every edge is a resolved call or import
    site found by `context/touch.py` (`diffox touch` runs it), which queries the same code
    index the packer uses and refuses a name it cannot attribute. Three classes of false edge were removed
    before this shipped (ambiguous definitions, duplicate worktrees, prose mentions), each
    found by reading the output rather than by reasoning about it.

    ONE EDGE PER CALLER, not per reference. Six hits from three files drew six arrows in
    the first draft, two of them between the same pair of boxes — which is a table with
    extra steps. The symbols move onto the edge label, and a fourth symbol becomes `+N` so
    a busy caller cannot stretch the diagram off the page.

    WHAT IT DOES NOT CLAIM. Only files the index could reach, only names defined exactly
    once, only call and import sites.

    NOTHING IS DRAWN WHEN THERE IS NOTHING TO DRAW, AND NOTHING IS SAID ABOUT IT. This section used to
    print a `###` heading of its own, a sentence when it found no caller ("none under the index's own
    rules") and one when the index was cut by its time budget. All three left the surface on 2026-10-12: an
    empty picture was a sentence about nothing on every review whose change nobody calls from outside, and
    the sentence that qualified it ("under those rules") was read as reassurance anyway. A picture that is
    not there says nothing; one that is there is a lower bound by construction, and `more` says how much
    of the answer it is. A CUT INDEX DRAWS NOTHING (`truncated` is `True`): what a cut index found is not
    a sample of its callers, and a lower bound the reader cannot tell from the whole is the reassurance
    this paragraph refuses. Both keys are read with `in`: a producer that did not record `truncated` was
    not cut as far as this function can know, and one that did not record `more` has no count to print.

    ALWAYS OPEN, SO ALWAYS NAMED BY ITS BOLD LINE `c.fold_touch`. There were two forms until 2026-10-14, and
    the second was untitled inside the review's closed fold, whose own title named it — where a reader did not
    find it. It stands beside the change line under the verdict on a clean first review, and on every other
    after the table of open findings, the last-round line, the held lines and the findings, in front of the
    line's fold (`_render`); the bold line is its name in both. No heading: this comment's headings are the
    verdict and the findings.
    """
    if not isinstance(touch, dict):
        return []
    raw = touch["callers"] if "callers" in touch else None
    changed = touch["changed"] if "changed" in touch else None
    if not isinstance(raw, dict) or not isinstance(changed, list) or not changed:
        return []
    if "truncated" in touch and touch["truncated"] is True:
        return []
    # ONLY A TARGET THAT HAS A HIT IS A TARGET. An empty list drew a lone box with no arrow, which is the
    # claim of isolation `context/touch.edges` refuses to make about the other end; a hit that is not a
    # dict or has no string `file` or a `symbol` that is neither a string nor absent (`_is_hit`), or a target
    # that is not a name, is a payload this function was not promised and draws nothing.
    callers = {target: [h for h in hits if _is_hit(h)]
               for target, hits in raw.items() if isinstance(target, str) and isinstance(hits, list)}
    callers = {target: hits for target, hits in callers.items() if hits}
    if not callers:
        return []

    by_path: dict[str, list] = {}
    for row in rows:
        by_path.setdefault(row["path"], []).append(row)

    out = [f"**{t('c.fold_touch')}**", ""]
    ids: dict[str, str] = {}

    def node(path: str) -> str:
        if path not in ids:
            ids[path] = f"n{len(ids)}"
        return ids[path]

    # ONE DECLARATION PER NODE. `decls.append` inside the per-target loop emitted a
    # caller twice when it reached two changed files, so a box could be declared under
    # two different labels. `nid -> (path, label, is_changed, tag)`; the path is kept
    # because `_box_lines` needs the directory the label does not carry yet, and the
    # tag rides beside the label rather than inside it so escaping and the 56-character
    # truncation cannot eat it.
    boxes: dict[str, tuple[str, str, bool, str]] = {}
    links: list[str] = []
    dashed = 0
    for target, hits in callers.items():
        found_here = by_path.get(target)
        # INLINE, not a second line. A lone mark on its own line read as a floating
        # dot rather than a count, and the box already spends a line on its directory.
        tag = (" " + _severity_marks(found_here)) if found_here else ""
        boxes[node(target)] = (target, _leaf(target), True, tag)
        grouped: dict[str, list[str]] = {}
        kinds: dict[str, set[str]] = {}
        for hit in hits:
            caller = hit.get("file") or "?"
            syms = grouped.setdefault(caller, [])
            if hit.get("symbol") and hit["symbol"] not in syms:
                syms.append(hit["symbol"])
            # ABSENCE IS RECORDED, NOT SKIPPED, which is `CLAUDE.md` read literally:
            # a missing measurement is `None`, and `{"import", None}` is not
            # `{"import"}`, so an unclassified reference BLOCKS the dashed claim
            # instead of vanishing and licensing it. The gate was `if "kind" in hit`:
            # a PARTIAL artifact — one hit classified, one with no `kind` key —
            # dashed the arrow, while a wholly kindless one drew solid. Absence
            # cannot block the claim in one case and license it in the other, and the
            # fix is one call shorter than the gate it replaces.
            kinds.setdefault(caller, set()).add(hit.get("kind"))
        for caller, syms in grouped.items():
            # TWO NAMES, then a count. Three plus the separators ran the label wide
            # enough that three of them collided in the middle of the picture, each
            # drawn over the next. The third name is counted, not dropped.
            # EACH SYMBOL IS ESCAPED AS IT IS JOINED, not the assembled string: a
            # symbol is also a name from a repo we do not control, and `_mermaid_text`
            # truncates to 56 characters — escaping after the join would let the `+N`
            # suffix below get truncated away along with it.
            shown = ", ".join(_mermaid_text(s) for s in syms[:_MAX_LABEL_SYMBOLS])
            if len(syms) > _MAX_LABEL_SYMBOLS:
                shown += f" +{len(syms) - _MAX_LABEL_SYMBOLS}"
            boxes.setdefault(node(caller), (caller, _leaf(caller), False, ""))
            # DASHED ONLY WHEN EVERY RECORDED KIND IS `import`, which is a stricter
            # test than "no recorded kind is a call" and the difference is a claim.
            # This read `seen_kinds and "call" not in seen_kinds`: `CLAUDE.md`
            # records an unmeasured value as `None`, so `{"kind": None}` is the
            # SANCTIONED way to say "not measured" — and `{None}` is truthy and
            # holds no `"call"`, so the old form dashed an arrow that nothing had
            # classified. The set form also refuses the mixed case (one import, one
            # unclassified reference), where a caller is not positively known to be
            # import-only. A solid arrow is the older, wider claim ("this reaches
            # that") and stays the default for everything unproven, so an artifact
            # with no kinds draws exactly the picture it always drew.
            arrow = "-.->" if kinds.get(caller) == {"import"} else "-->"
            dashed += arrow == "-.->"
            links.append(f'  {node(caller)} {arrow}|"{shown}"| {node(target)}')

    out += (["```mermaid", "flowchart LR"] + _box_lines(boxes) + links
            + [_CHANGED_CLASS, "```", ""])
    sites = sum(len(v) for v in callers.values())
    froms = len({h.get("file") for v in callers.values() for h in v})
    # THE CHANGED SOURCE FILES THAT WERE ASKED ABOUT (`asked`) ARE THE UPPER BOUND OF `reached`, and no longer a printed
    # denominator: it was `len(changed)` — every changed file that is not a test, documents included — and read
    # "1 of its 11 changed files" under a pull request GitHub lists 25 files for (`CLAUDE.md`, Measurement); the
    # caption now names the reached files alone. `changed` when the producer wrote no `asked`.
    asked = touch["asked"] if "asked" in touch and isinstance(touch["asked"], list) else changed
    # 🔴 HOW MANY ARE REACHED IS NOT HOW MANY ARE DRAWN. `len(callers)` is the changed files that got a box, and
    # the sentence called that "reach": "reach 2 of its 10 changed source files" on a pull request where code
    # outside it reaches 7, the picture's caps having left five out. The producer counts the reached ones
    # (`reached`) and the sentence says both numbers, each as what it is. A DOCUMENT WITHOUT A PRINTABLE COUNT
    # (`reached_count`: absent, or anything that is not a number between the drawn files and the files asked
    # about) is read as "the ones in the picture". That is the LEAST that is true, not the answer: the files in
    # the picture are reached, and how many more are is not known. It never raises. `diffox touch` always
    # writes the count, and the handler refuses a document whose count this function would not print, so the
    # fallback is for documents this producer never writes: an older shape, or a caller that is not the service.
    hit = len(callers)
    reached = reached_count(touch["reached"] if "reached" in touch else None, drawn=hit, asked=len(asked))
    if reached is None:
        reached = hit
    out += [t("t.reaches", sites=sites, ss=plural(sites), froms=froms, fs=plural(froms), reached=reached), ""]
    # THE PICTURE'S OWN COUNT, ONLY WHEN IT IS SMALLER than the files reached: the caps leave boxes out, and a
    # reader comparing the caption's number with the boxes would find fewer than it says.
    if hit < reached:
        out += [t("t.drawn", hit=hit), ""]
    # WHAT THE PICTURE LEFT OUT, when it left something out: the producer caps it at a few boxes and
    # counts the distinct caller files it found and did not draw. `isinstance(..., int)` is not enough
    # in Python — `True` is an int and would print "And 1 more" for a flag nobody meant as a count.
    more = touch["more"] if "more" in touch else None
    if isinstance(more, int) and not isinstance(more, bool) and more > 0:
        out += [t("t.more", n=more), ""]
    # ONLY WHEN ONE IS DRAWN. A sentence explaining a style the reader cannot see is
    # the furniture this surface keeps deleting — the same rule that suppresses the map
    # table at one finding and the file heading at one file.
    if dashed:
        out += [t("t.dashed", n=dashed, total=len(links)), ""]
    return out


def _reading_section(diagram: dict | None) -> list[str]:
    """The model's reading of what the change DOES, as a sequence diagram.

    THE ONE PICTURE ON THIS SURFACE THAT IS NOT A QUERIED FACT, and it is labelled as
    such and captioned for exactly that reason. The picture of what the change touches (`_touch_section`,
    which has had no heading of its own since 2026-10-12) is drawn from the
    resolved index and every arrow is an import or a call found in the caller's own code; this is drawn from the diff by
    `gemini-3.7-flash` and can be wrong. A wrong reading under a heading that says "what
    the model reads this change as" is a summary a reader can disagree with. The same arrow
    presented as a fact would be the defect class this repository pays most for.

    IT WAS FOLDED UNTIL THE SECTIONS WERE LEVELLED, and the label — not the fold — was
    always the part doing the work. GitHub renders no markdown inside `<summary>`, so a
    folded section can never be the size of `## 🔎 Findings` beside it; asked for one size
    everywhere, this left the fold and kept the caption.

    THE MODEL DOES NOT WRITE MERMAID. This section's only producer, which retired with
    `review-pr.yml` on 2026-09-13 while no other caller passed participants, returned
    participants and steps under a schema and the syntax is emitted HERE, through
    generated aliases, so a label cannot close a quote or open a directive and invalid
    mermaid is impossible by construction. GitHub renders a broken diagram as a red
    error box in the middle of the review, which is the failure this avoids by never
    giving the model the pen.

    A BRANCH IS `alt`, NEVER `alt`/`else`. The model reports the condition a step happens
    under; it does not report that two conditions are mutually exclusive, and `else` claims
    exactly that. Each branch gets its own block, which is the weaker and true statement.
    """
    parts = (diagram or {}).get("participants") or []
    steps = (diagram or {}).get("steps") or []
    if len(parts) < 2 or not steps:
        return []
    alias = {name: f"P{i}" for i, name in enumerate(parts)}

    body = ["sequenceDiagram"]
    body += [f"  participant {alias[n]} as {_mermaid_text(n)}" for n in parts]
    branch = None
    for step in steps:
        if step.get("from") not in alias or step.get("to") not in alias:
            continue
        want = step.get("branch") or ""
        if want != branch:
            if branch:
                body.append("  end")
            if want:
                body.append(f"  alt {_mermaid_text(want)}")
            branch = want
        arrow = "-->>" if step.get("reply") else "->>"
        pad = "    " if branch else "  "
        body.append(f"{pad}{alias[step['from']]}{arrow}{alias[step['to']]}: "
                    f"{_mermaid_text(step.get('label'))}")
    if branch:
        body.append("  end")

    model = (diagram or {}).get("model") or t("r.the_model")
    # A REAL HEADING, NOT A FOLD TITLE, and the reason is a platform limit rather
    # than a preference: GitHub does not render markdown inside `<summary>`, so `### x`
    # there prints as literal hashes — which is why these titles were `<b>` and why they
    # came out smaller than the findings heading beside them. Asked for one size for every
    # section, the only way to it is to leave the fold. Nothing is lost: every fold had
    # already been opened by default, so the `<details>` was a collapse handle and not
    # disclosure.
    return ([t("h.reading"), "", "```mermaid"] + body
            + ["```", "", t("r.caption", model=model), ""])
def _mermaid_text(text: str | None) -> str:
    """Label text that cannot escape its own box.

    Belt to the braces `change_diagram._clean` wore until it retired on 2026-09-13: the
    renderer must hold on its own, because a `diagram.json` is a file on disk and the next
    caller may not be that tool.

    EACH CHARACTER IS REPLACED BY A LOOK-ALIKE THAT MEANS NOTHING TO MERMAID, and `%` and the backtick joined
    the list on 2026-10-12. `%%{init: …}%%` is a directive mermaid applies wherever it finds it, not only at the
    start of a line, so a path or a symbol carrying one chose the picture's theme and options, and one that was
    nothing else left an empty label. `%` becomes the full-width `％` (no pair of them can open a directive or a
    comment), and a backtick the modifier letter `ˋ` that `md_text` already writes for it, so a label cannot
    become a markdown string either. A name with neither character, which is nearly every name, is unchanged.

    THE LABEL ITSELF IS WRITTEN QUOTED at every site that uses this — the box (`_box_lines`) and the edge. What
    this function does to `<` and `>` (they become `(` and `)`) is legal inside quotes and a parse error outside
    them, which is why the edge label, once bare, broke on `Map<K,V>` with nobody hostile.
    """
    out = " ".join(str(text or "").replace(";", ",").replace('"', "'")
                   .replace("<", "(").replace(">", ")").replace("|", "/")
                   .replace("%", "％").replace("`", "ˋ").split())
    return out[:56].rstrip() or "?"
def _leaf(path: str) -> str:
    """The file name a reader recognises, without the path that makes a box too wide."""
    return pathlib.PurePosixPath(path).name

def _inline_note(rows: list, listed: list, repo: "str | None" = None,
                 pr: "int | None" = None, sha: "str | None" = None, earlier: "list | tuple" = (),
                 changed: "list | tuple" = ()) -> list[str]:
    """The index of every open finding, once something is on a line of its own — this round's placed ones and the
    rest, and the earlier ones still open (`_earlier_rows`), each of which already is — and, last, the ones whose lines
    this round changed (`_changed_rows`), which a review block's table says once before they leave it.

    🔴 SILENCE WOULD READ AS A REVIEW THAT FOUND NOTHING. When every finding is placed on
    its own line the summary's findings section is empty, and an empty section under a
    heading saying "2 blocking" is a contradiction the reader cannot resolve.
    One table, once, and only when something actually moved — or stands in an earlier round's thread.
    """
    moved = [r for r in rows if r not in listed]
    if not moved and not earlier and not changed:
        return []
    # 🔴 EVERY FINDING, NOT ONLY THE ONES THAT MOVED (2026-10-08, the comment from scratch, K8). The
    # table listed the placed findings and the prose section below it the rest, so one verdict said
    # "1 blocking · 2 minor" over two rows. A finding no line could carry has its row too, linked to its
    # file at the reviewed commit (`_blob_url`: the Files tab draws no line outside a hunk), and keeps its
    # prose under the table. AND EVERY EARLIER ONE STILL OPEN (2026-10-14, K1a), after this round's own, so the
    # sort below keeps the round's news first within a severity.
    moved = list(rows) + list(earlier)
    # WORST FIRST, then the engine's order within a severity. The engine ranks by what a
    # reader should act on; a reader scanning a table triages by colour first, and a suggestion
    # above a critical finding makes them read the whole table to find the one that matters. Stable, so
    # two blocking findings keep the ranker's order between them. Asked for on 2026-09-04.
    rank = {sev: i for i, sev in enumerate(_SEVERITY_ORDER)}
    moved.sort(key=lambda r: rank.get(r["severity"], len(rank)))
    # THE CHANGED ONES AFTER EVERY OPEN ONE, whatever severity they had: they are what this round closed, not what is
    # left to triage. In the order they were handed.
    moved += list(changed)
    # THE SENTENCE IS GONE, 2026-09-05: "3 findings are on their own lines in the diff
    # below" introduced a table whose rows are now LINKS to those lines. The table is
    # not silence — it has a header and a row per finding — and the sentence cost
    # chrome the page no longer pays for.
    return _inline_index(moved, repo=repo, pr=pr, sha=sha, unplaced=listed)


#: How much of a claim the index shows before it trims.
#:
#: 🔴 96 CUT ALMOST EVERY CLAIM MID-SENTENCE, and reported from a rendered comment: rows
#: ended `not that fail…`, `only check…`, and once `read from \`$…` — an orphan backtick,
#: which renders as a literal one. Measured over 7,054 published findings: the MEDIAN
#: claim is 193 characters and p90 is 389, so no cap this table can afford makes most
#: claims fit whole. 3.3% fit at 96; 25.1% at 150.
#:
#: 150 IS A JUDGEMENT AND ITS REASON IS THE ROW HEIGHT. At the width this column gets on a
#: laptop a row wraps at roughly 75 characters, so 150 is the last value that still draws
#: TWO lines; 160 draws three, and a table whose rows are three lines tall stops being the
#: thing this index exists for — one screen, every finding, triaged in three seconds. The
#: sentence is not lost: it is one click away, on the line it is about.
INDEX_CLAIM = 150

def _where_cell(path: str | None, line, whole: bool = False) -> str:
    """`name:line` for the index — or `parent/name:line` when two files share the name — and NEVER CUT.

    🔴 IT WAS CUT FROM THE FRONT AT 44 CHARACTERS (`INDEX_WHERE`), and a cut name is a link to
    something nobody can name. The bound existed because the cell cannot wrap — the mark and the
    path are joined by a non-breaking space so a lone 🔴 never sits above its own path — and one
    long basename would push the `what` column off the screen. It was raised once from 30 for that
    reason (`…ivate_moves_every_seat.py`), and `…e_live_snapshot_the_front_door_reads.py:108` met
    it again one length up. The comment from scratch (2026-10-08, K8) took the bound out:
    GitHub scrolls a table that outgrows the comment, and it cannot un-cut a name.

    `whole` keeps the `parent/leaf` pair `_index_cells` built on purpose — ONE parent segment,
    there only to tell two files that share a leaf apart; the default takes the leaf, which is
    every other caller's contract.
    """
    leaf = ((path or "") if whole else _leaf(path or "")) or "—"
    return leaf + (f":{int(line)}" if line else "")


def _cell(text, limit: int) -> str:
    """A model's words as ONE table cell: inert, one line, no pipe, and bounded.

    TRIMMED AT A WORD. `md_text` cuts at exactly `limit` because its own contract is about
    how much of an UNTRUSTED string can reach the page — the right rule there, and the
    wrong one here, where it ends a row mid-word and leaves half a quoted token behind
    (`read from ˋ$GITHUB…`, reported from a rendered comment). The trim is here rather than
    in `md_text`, whose other callers want the hard cap they asked for.

    THE ORPHAN BACKTICK IS NOT THIS FUNCTION'S PROBLEM, though it reads like it should be:
    `md_text` replaces an unclosed one with U+02CB, so nothing here can receive an odd
    number of backticks. A guard for it stood in this function for one commit and survived
    its own mutation, which is how it was found.
    """
    flat = " ".join(md_text(text or "", limit=limit).replace("|", "/").split())
    if not flat:
        return "—"
    if len(md_text(text or "")) <= limit:
        return flat
    # `md_text` APPENDS ITS OWN ELLIPSIS when it cuts, so it comes off before this function
    # trims and goes back on once at the end. Without this the row ended `…\u2026` on any
    # claim whose tail carried no space to trim to.
    flat = flat.rstrip("\u2026").rstrip()
    # 🔑 NO CODE-SPAN GUARD HERE, AND THE ONE THAT WAS HERE COULD NOT FIRE. A cut landing
    # between two backticks looked like it would leave an orphan that renders as a literal
    # one — and `md_text` already turns an unclosed backtick into U+02CB, so the string
    # this function receives never holds an odd number of them. The guard survived its
    # mutation for exactly that reason: it was dead. What removes the half-quoted token a
    # reader actually saw is the word trim below.
    # AND BACK TO THE LAST SPACE, so a row ends on a word. A cut with no space in it at all
    # is left alone: trimming that to nothing would lose the cell instead of tidying it.
    if " " in flat[len(flat) // 2:]:
        flat = flat[:flat.rfind(" ")].rstrip()
    return (flat.rstrip(",;:") or "—") + "…"


def _files_anchor(repo: str, pr: int, path: str, line) -> str:
    """The Files-tab URL for one line of one file in a pull request.

    GitHub anchors a file in the "Files changed" view by the SHA-256 of its path
    (`#diff-<hex>`), and a line on the right-hand side by `R<line>` after it. Both are
    functions of things this renderer already holds — no comment id, no API call — which
    is what makes the link possible at all: the summary is posted BEFORE the inline
    batch, so the inline comments' own ids do not exist yet. Landing on the line lands
    the reader on the comment beneath it.
    """
    import hashlib  # noqa: PLC0415

    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    at = f"R{int(line)}" if line else ""
    return f"https://github.com/{repo}/pull/{int(pr)}/files#diff-{digest}{at}"


def _seen_before(previous: "dict | None") -> "set[str]":
    """The SIX characters a row carries, of every finding an earlier round published (`previous`, `{full
    fingerprint: earlier rounds}`) — what tells this round's news from what was already there.

    THE PAGE JOINS ON WHAT A READER SEES (`fingerprint.SHORT`), and `previous` arrives in twelve
    (`records.findings_published_before`). A MEMBERSHIP AND NOT A COUNT, now that nothing prints how many rounds
    (`_new_mark`, 2026-10-14) — so two earlier findings whose twelve share their first six need no choosing between:
    the prefix WAS published, and a row carrying it is not called new. That is the direction that makes no claim;
    when the count was printed, the same clash was skipped, because a count has to belong to one of the two.
    """
    return {str(full)[:fingerprint.SHORT] for full in (previous or {})}


def _new_mark(row: dict) -> str:
    """` · *new*` for a finding this later round found first, and nothing for every other row.

    ITALIC AND AFTER THE TEXT: it is about the finding's history, not the finding, so it reads second. ONLY ON A
    LATER ROUND (`row["new"]`, set by `_render`): on a first review it would be on every row and say nothing, and on a
    later one the table lists the earlier findings still open too (2026-10-14, K1a), so the tag is how the round's
    news is told from what was already there.

    🔴 AND NOTHING ELSE IS TAGGED. A finding an earlier round published and this one found
    again wore "↻ seen in 3 rounds" until 2026-10-14; in a table that lists every open finding, it is one
    of the earlier ones and stands as they do, with no mark. The mark's words left all six tables with it
    (`x.round_seen`).
    """
    return f" · *{t('x.round_new')}*" if row.get("new") else ""


def _index_cells(moved: list[dict]) -> list[str]:
    """One `where` cell per row, and a leaf that two files share grows its parent.

    🔴 TWO ROWS THAT COULD NOT BE TOLD APART. One review listed
    `…ivate_moves_every_seat.py:119` and `…rivate_moves_every_seat.py:64` — the same
    leaf cut from the front at two different lengths, and a reader could not say
    whether they were one file or two. The cut is still from the front (the tail is what
    a reader navigates by), but a leaf that more than one PATH in this table ends in is
    shown with its parent directory first, so two files that share a name stay two.
    """
    leaves: dict[str, set] = {}
    for row in moved:
        path = row.get("path") or ""
        leaves.setdefault(_leaf(path), set()).add(path)
    cells = []
    for row in moved:
        path = row.get("path") or ""
        shown = path
        if len(leaves.get(_leaf(path), ())) > 1 and "/" in path:
            parent = path.rsplit("/", 2)[-2] if path.count("/") >= 1 else ""
            shown = f"{parent}/{_leaf(path)}" if parent else path
        cells.append(_where_cell(shown, row.get("line"), whole=shown != path))
    return cells


def _inline_index(moved: list[dict], repo: "str | None" = None,
                  pr: "int | None" = None, sha: "str | None" = None,
                  unplaced: "list | tuple" = ()) -> list[str]:
    """Every finding the verdict counts, as ONE table a reader can scan.

    🔴 THE SUMMARY NAMED A COUNT AND NOTHING ELSE. "6 findings are on their own lines in
    the diff below" is true and useless: to learn what was found a reader had to scroll a
    diff and open six boxes, and the one surface that could have answered in three seconds
    answered with a number. Measured on this repository's own reviews on 2026-09-03: of
    131 published findings, 116 were placed inline, so the summary said nothing about 89%
    of what the review found.

    SEVERITY, WHERE, WHAT — in that order, because that is the order a reader triages in.
    The mark is the class mark the per-file counts already use (`_SEVERITY_MARK`), so one
    comment teaches one vocabulary.

    🔗 EACH ROW IS A LINK, 2026-09-05, and to the LINE and not to the comment. The
    summary is posted BEFORE the inline batch, so the comments' own ids do not exist
    yet — which is why the first version had no link at all and told the reader to
    scroll. The Files-tab anchor (`_files_anchor`) needs only the path and the line, and
    landing on the line lands on the comment beneath it. Absent `repo` or `pr` (the
    CLI), the cell is plain: a link this renderer cannot name is not invented.
    """
    # TWO COLUMNS WITH NAMED HEADERS, NOT THREE WITH EMPTY ONES. The first version drew a
    # header row of three blank cells — a table has to have one — and the mark in a column
    # of its own; rendered, that read as an empty strip over an empty column, and the first
    # person to see it said so (2026-09-04). The mark rides in the `where` cell instead.
    out = [f"| {t('x.index_where')} | {t('x.index_what')} |", "|:--|:--|"]
    for row, where in zip(moved, _index_cells(moved)):
        if row.get("changed"):
            # A FINDING WHOSE LINES THIS ROUND CHANGED (`_changed_rows`): ✅ for its severity, its place unlinked, its
            # title struck through, and the commit that changed them — "satırları değişti", never "düzeltildi".
            title = _cell(row.get("title"), INDEX_CLAIM)
            what = f"~~{title}~~" if row.get("title") else title
            since = f" · {t('x.row_changed', sha=md_code(sha[:7], limit=40))}" if sha else ""
            out.append(f"| ✅&nbsp;`{_cell(where, PATH_LIMIT)}` | {what}{since} |")
            continue
        # A SEVERITY NO MARK NAMES WEARS `INFO`'S, READ FROM THE TABLE: the default was a second spelling of it, the one a change
        # of the table's mark leaves behind — the badge's rule (`badges.badges`), so a row and its finding agree.
        mark = _SEVERITY_MARK.get(row["severity"], _SEVERITY_MARK["INFO"])
        # `md_text` FIRST, because both fields are a model's words on a customer's
        # surface. Then TWO more things a table cell cannot survive and `md_text` has no
        # reason to know about: a pipe ends the cell, and a NEWLINE ends the row — a claim
        # carrying one put `| --- |` on a line of its own and turned the rest of the
        # comment into a second table. Found by this file's own hostile-input test.
        # `&nbsp;` AND NOT A SPACE, because a space is where the cell breaks. Rendered,
        # a broken cell puts the mark on one line and the path under it — the reader
        # reported it as two rows where there is one (2026-09-04). `_where_cell` is
        # what keeps the unbreakable cell from growing without bound.
        cell = _cell(where, PATH_LIMIT)
        # A PLACED ROW LANDS ON ITS COMMENT IN THE DIFF; A ROW NO HUNK CARRIES, ON ITS FILE AT THE REVIEWED
        # COMMIT (`_blob_url`) — the Files tab draws no line outside a hunk, so `files#diff-…R999` was an
        # anchor to nothing (the final review of this branch, 2026-10-08). Matched by identity: `unplaced`
        # holds the very rows this table was built from. AN EARLIER FINDING'S ROW LANDS ON ITS THREAD (2026-10-14,
        # K1a): its comment exists, so its id does, and its line at this head is not the line it was written on.
        if row.get("earlier"):
            href = _discussion_url(repo, pr, row["comment_id"])
        elif any(row is other for other in unplaced):
            href = _blob_url(repo, sha, row.get("path") or "", row.get("line"))
        elif repo and pr and row.get("path") and len(row["path"]) <= PATH_LIMIT:
            # A ROW WHOSE THREAD IS ON ITS FILE LANDS ON THE FILE: its line may be one no hunk prints.
            href = _files_anchor(repo, pr, row["path"], None if row.get("on_file") else row.get("line"))
        else:
            href = None
        if href:
            # INLINE HTML, NOT A MARKDOWN LINK: `&nbsp;` already commits this cell to
            # HTML, and `<code>` inside `<a>` is what GitHub draws for a linked span.
            # The text is escaped for HTML on top of `_cell`'s markdown neutralising —
            # a path can carry `<`.
            cell = (f'<a href="{html.escape(href, quote=True)}">'
                    f'<code>{html.escape(cell, quote=True)}</code></a>')
        else:
            cell = f"`{cell}`"
        # THE TITLE, WHEN THERE IS ONE: the whole point of it is a cell that is not the
        # first 95 characters of a sentence cut mid-word. The claim stays the fallback.
        what = row.get("title") or row.get("claim")
        # THE MARK SAYS WHY THIS ROW IS NOT IN THE READER'S LANGUAGE. The inline comment
        # for the same finding carries the sentence; the table had nothing, so English
        # rows sat beside Turkish ones unexplained. `_finding_rows` already decided this
        # per finding — the row carries the answer rather than this loop re-deriving it.
        note = _UNTRANSLATED_MARK if row.get("untranslated") else ""
        out.append(f"| {mark}&nbsp;{cell} | {_cell(what, INDEX_CLAIM)}{note}"
                    f"{_new_mark(row)} |")
    return out + _untranslated_footnote(out) + [""]


def held_severity(severity: "str | None") -> "str | None":
    """A held row's severity in the vocabulary `_SEVERITY_MARK` speaks, or `None`.

    🔴 THE FOLD SPOKE A DIFFERENT LANGUAGE FROM ITS OWN ROWS, AND EVERY ROW WAS 🟡. The
    capture and `findings.severity` hold the ENGINE's word (`high`, `medium`), the marks
    and the order are keyed by the rdjson word (`ERROR`, `WARNING`), and the lookup fell
    through to its default on every row: 435 of 435 held rows over the last sixty summaries
    on this repository wore yellow, and "worst severity first" sorted nothing. The mapping
    is `harness/report._RD_SEVERITY` — the one the published findings already went
    through — read here rather than written a second time.

    An rdjson word passes through unchanged, so a row that already speaks it is not moved.
    """
    from diffox.harness.report import _RD_SEVERITY  # noqa: PLC0415 - report imports comment

    word = str(severity or "").strip()
    engine = {sev.value: rd for sev, rd in _RD_SEVERITY.items()}
    if word.lower() in engine:
        return engine[word.lower()]
    return word.upper() if word.upper() in _SEVERITY_MARK else None


#: What a row carries when it is in the reviewer's language rather than the reader's.
#:
#: THE TABLES USED TO SAY NOTHING. A finding the translator did not reach renders in
#: English and the INLINE comment says so (`x.untranslated`), but the index is a table
#: with no room for that sentence — so a reader met English rows beside Turkish
#: ones with nothing to explain the difference, which is the record that cannot tell "the
#: model wrote English" from "the translation was refused". Measured on one pull request:
#: 5 of 11 findings untranslated, every table row silent about it.
#:
#: A MARK PLUS ONE FOOTNOTE, not a sentence per row: the sentence is `x.untranslated`,
#: already written in every language, and repeating it in twelve cells would cost more
#: than the claims it sits beside.
_UNTRANSLATED_MARK = "&nbsp;†"


def _untranslated_footnote(lines: list[str]) -> list[str]:
    """The one line under a table that has a marked row, and nothing under one that has
    none. Reads `lines` rather than a counter so the note cannot appear without the mark
    it explains.

    🔴 MARKDOWN AND NOT `<sub>`, though every other small line in this file is `<sub>`.
    `x.untranslated` carries its own emphasis — `*…*`, in all six languages — and GitHub
    does not render markdown inside raw HTML, so a `<sub>` wrapper would print the
    asterisks to the reader. The same trap `_link` records one screen down, met from the
    other side: there the markdown had to become HTML, here the HTML has to go.
    """
    if not any(_UNTRANSLATED_MARK in line for line in lines):
        return []
    return ["", f"† — {t('x.untranslated')}"]


def _findings_section(rows: list[dict], repo: str | None, sha: str | None, *,
                      heading: "str | None" = None, level: int = 3) -> list[str]:
    """Every finding, in ONE comment, grouped by file — CLAIM FIRST, detail under it.

    `heading` AND `level` ARE THE REDRAWN COMMENT'S (one size up, 2026-11-04): its sections carry their own
    words, so it asks for the findings no thread carries under `g.h_unplaced` at level 3 — the file headings under it
    one level down. NEITHER GIVEN IS THE SECTION EVERY OTHER SURFACE DREW, byte for byte: `t("h.findings")`, `###`,
    `####` per file.

    WHY ONE COMMENT. `CLAUDE.md`: a tool that floods a pull request gets muted, and a muted
    tool's recall is worth nothing. Replayed on the shipped arm, grouping by file already
    took 3.58 comment boxes per PR to 2.11 at IDENTICAL recall; one box is that argument
    carried to its end, and it buys what inline cannot: the findings arrive with the verdict
    and the footer's particulars beside them, and the comment is replaced whole on each
    run instead of being reconciled away.
    
    THE CLAIM IS NOT BEHIND A CLICK. It was, for one revision: every finding was a
    `<details>` whose `<summary>` carried the claim, which reads as an EMPTY comment until
    you notice the triangles — "şimdi de bomboş", said of exactly that. Progressive
    disclosure means the top level is a summary, not a lid: the claim is prose the reader
    lands on, and the long tail (the failing scenario, the suggested fix) follows it as
    prose too. It sat inside an OPEN fold until 2026-09-05, which hid nothing and cost a
    title line and a triangle per finding.
    """
    if not rows:
        return []
    by_file: dict[str, list] = {}
    for row in rows:
        by_file.setdefault(row["path"], []).append(row)
    out: list[str] = [t("h.findings") if heading is None else f"{'#' * level} {heading}", ""]
    # THE FILE HEADING IS A GROUP LABEL, AND A GROUP OF ONE NEEDS NO LABEL. Findings are
    # grouped per file, so each file earns an `###`; with exactly one file the heading
    # labels a group of one and reads as emphasis instead — a reader asked why
    # `CLAUDE.md` was "highlighted like a heading" on a review whose single finding was
    # a rounding slip. Severity is already carried by the class mark, so the heading
    # was adding prominence it did not mean. Suppressed only in the one-file case: with
    # two or more the label is what tells the groups apart, which is the whole reason
    # `comment_grouping="file"` ships.
    label_files = len(by_file) > 1
    for path, group in by_file.items():
        if label_files:
            # THE SAME UNTRUSTED PATH THE MAP TABLE AND THE PERMALINK WERE HARDENED FOR,
            # and it was raw here while both of those went through an escaper. It is the
            # more serious of the two sites that were missed: an `<img>` in a heading loads
            # through GitHub's camo proxy, and a backtick in a path component — which git
            # accepts — closes the code span and drops the rest onto the page as markdown.
            out += [f"{'#' * (level + 1)} 📄 `{md_code(path, limit=PATH_LIMIT)}`", ""]
        for row in group:
            star = "⭐ " if row.get("top") else ""
            # NO HTML NESTED INSIDE EMPHASIS. `**<a href=…>L42</a>**` may or may not
            # render as a bold link depending on the parser, and a rendering question
            # answered by confidence is what put `[L304](…)` on screen verbatim one
            # revision ago. The emoji and the link carry the prominence; nothing is bolded.
            # THE BADGES SIT ON THEIR OWN LINE, above the claim rather than inside it.
            # An `<img>` beside a link competes with it for the eye; above it, the two
            # facts a reader sorts by are read first and the claim is read as a sentence.
            #
            # AND THE STAR STAYS ON THE CLAIM. It marks the finding to read first, which
            # is a statement about the sentence and not about its labels — putting it on
            # the badge line moved it off the thing it points at, and took four tests
            # about the star with it.
            if row.get("title"):
                # TITLE ON THE ANCHOR LINE, CLAIM UNDER IT — the shape every competitor
                # opens a finding with, and the one the inline comment takes too.
                out += [_badges(row),
                        f"{star}{_link(row, repo, sha)} — "
                        f"**{md_text(str(row['title']), limit=TITLE_MAX)}**"
                        f"{_new_mark(row)}", "",
                        md_text(row['claim'], limit=claim_limit(row)), ""]
            else:
                out += [_badges(row),
                        f"{star}{_link(row, repo, sha)} — "
                        f"{md_text(row['claim'], limit=claim_limit(row))}{_new_mark(row)}", ""]
            # ONE FOLD PER FINDING, and its title says what is inside rather than
            # repeating the claim. The LENS rides in the title; the verdict commands used
            # to as well, and that was wrong for a reason nobody could see until the
            # commands were used in anger.
            #
            # THE TITLE CARRIED ONLY `/fp`, SO TWO OF THE THREE VERDICTS HAD TO BE TYPED.
            # A reader who had FIXED the finding copied `/fp b39a68`, then edited `fp` into
            # `fixed` — which is composing a command with extra steps, the exact failure
            # the id was moved beside the finding to avoid. Measured on this project's own
            # pull request in one day: eight `/fixed`, two `/fp`, so the most-used verdict
            # was the one not printed. All three are now printed with the id filled in, on
            # one line at the end of the fold, each labelled with what it MEANS — which is
            # what the retired syntax table was for, except attached to the finding it
            # applies to instead of taught in the abstract.
            #
            # 🔴 NO FOLD, 2026-09-05. This was `<details open>` under a `why, and the
            # fix` title, kept on the argument that an open fold still groups and still
            # gives the reader something to collapse. Rendered and looked at: an OPEN
            # fold hides nothing, so all the reader got for the triangle and the title
            # was a line of chrome and a control whose only action is to close the one
            # thing they came to read. The detail is prose now, directly under the
            # claim — the same shape the inline comment took the same day, because two
            # renderings of one finding drift.
            #
            # THE LENS MOVED TO A BADGE and does not ride here as well: said in both
            # places it is the same fact twice, on a surface whose measured problem was
            # that 64% of the body was not a finding.
            # THE `id` NO LONGER OPENS THIS BLOCK. It used to, because the verdict line
            # rendered under a finding that had an id and no detail; the commands left the
            # product on 2026-09-05 and an id with nothing to say is now an empty block.
            if row["detail"]:
                # THE QUOTE LEAVES WHAT A HUMAN READS. Same argument as the inline
                # comment's fold; `assemble.without_evidence` carries the measurements.
                # AND THE FIX IS TYPESET AS WHAT IT IS — `fix_as_prose`, safe here for
                # the same reason as on the inline surface and no other: every block
                # below goes through `md_block`. There is no clickable patch on this
                # surface, so there is nothing to compare the fix to and it stays whole.
                for block in fix_as_prose(without_evidence(row["detail"])):
                    # `md_block`, NOT `md_text`, AND THE TWO HALVES OF THIS BRANCH
                    # CANCELLED UNTIL IT EXISTED. `report._message` assembles this block
                    # itself and fences the evidence and the fix — unconditionally, since
                    # a reviewed repository chooses its input — and `md_text` rewrites
                    # every backtick to `ˋ`, so the fence that had just been made
                    # unconditional never reached the page: three literal `ˋ` characters
                    # where a code block should be, on essentially every finding, because
                    # `has_fix` is true on 97 of 99. Neither half was wrong on its own,
                    # which is why six per-task reviews each looking at one diff could not
                    # see it, and why the test for this renders a whole message end to end
                    # rather than calling the escaper directly.
                    out += [md_block(block, limit=DETAIL_LIMIT), ""]
    return out

def _ai_prompt(rows: list, heading: "str | None" = None) -> list[str]:
    """One collapsed fold carrying a prompt a reader can paste into an assistant.

    A TEMPLATE WRITES IT, NEVER A MODEL. Zero extra calls, and — more to the point —
    nothing in the block can say anything the review did not: every line is assembled
    from what was already published.

    ONE FOLD FOR THE WHOLE REVIEW ON THE SUMMARY, never one per finding there: N folds of
    near-identical instruction on a surface whose measured problem is that 64% of the
    body was not a finding (`memory/the-comment-surface-plan-2026-08-28.md`). The INLINE
    comment is a different surface with one finding on it, and since 2026-09-05 it
    carries the same block for that one finding — `inline.finding_comment` calls this
    with a single row and the singular `heading`, so the two blocks cannot drift.

    🔑 THE SHIELD AND THE WAY OUT ARE INSIDE THE FENCE, and that placement is the whole
    idea. A reader copies the FENCE CONTENTS; a caution printed around the block stays on
    the page and reaches nobody. The exit instruction is the other half: measured
    user-facing wrongness is 10.2%, so a block that paves the shortcut INTO the code
    without paving the way back out makes about one finding in ten worse.

    AFTER THE FINDINGS, so that `_bounded` reaches it before it reaches them. On a
    comment long enough to be cut, losing the prompt is the right casualty.
    """
    if not rows:
        return []
    lines = [t("x.prompt_head"), ""]
    for row in rows:
        where = row.get("path") or "?"
        if row.get("line"):
            where = f"{where}:{row['line']}"
        fid = row.get("id")
        lines.append(f"- {where}" + (f" [{fid}]" if fid else "") + f" — {row['claim']}")
        # THE REMEDY THE ENGINE ALREADY WROTE, and only that. `detail` holds the failure
        # scenario, the quote and the fix as separate blocks; they go in as they are.
        for extra in row.get("detail") or []:
            for piece in str(extra).splitlines():
                lines.append(f"  {piece}")
    # 🔴 THE FENCE OUTGROWS WHAT IS INSIDE IT, and the first version did not: a finding's
    # `Suggested fix` carries its own ``` block, which CLOSED the prompt's fence early
    # and spilled the rest — the instructions, the remaining findings and the `</details>`
    # — onto the page as text. Seen by rendering one real finding, not by a test.
    # `assemble._fenced` already grows to one backtick more than the longest run it
    # contains; this is the third caller and the reason has not changed.
    from diffox.comment.assemble import _fenced  # noqa: PLC0415

    # `heading` IS OURS — an i18n string the inline surface passes — and never a model's
    # finding title, which is why it is named so: a reviewer read `title` here as the
    # finding's and flagged an injection that could not happen.
    return ["<details>", f"<summary>{heading or t('x.prompt_open')}</summary>", "",
            _fenced("\n".join(lines)), "</details>"]


def _diff_counts(added: int, removed: int) -> "tuple[str, str]":
    """`+876` in green and `-85` in red — the one colour a GitHub comment keeps.

    🔴 THERE IS NO PLAIN INLINE COLOUR ON THIS SURFACE, and it was measured rather than
    assumed (`POST /markdown`, this repository's own context): `<span style="color:green">`
    comes back with **`style` stripped** and the `<span>` left behind, and `<font color>`
    comes back with the tag gone entirely. Inline math is what survives — GitHub renders
    `$…$` as a `<math-renderer>` and `\textcolor` carries real colour through it.

    THE COST, STATED BECAUSE IT IS VISIBLE: the counts come out in the math renderer's
    serif face rather than the sentence's own, and `<math-renderer>` is
    `display: inline-block`, so the baseline shifts a hair. That is accepted over the
    alternative on purpose.

    WHY NOT A ```diff FENCE, which is the PRETTIER colour — GitHub's own `pl-mi1`/`pl-md`,
    the exact palette a diff is read in. Because it is a BLOCK. The first character of a
    fence line decides that line's colour, so two counts cannot share one line; they
    stack, the line splits into three blocks, and a four-line placeholder becomes
    seven — for a line the finished review replaces seconds later.

    BUILT HERE AND NOT IN THE SIX TEMPLATES, and that is a hard constraint rather than
    tidiness: `i18n.t` runs `str.format`, so a `\textcolor{green}` in a template raises
    `KeyError: 'green'` on the first render. The templates keep `{added}`/`{removed}` as
    plain slots, which also lets a language put the two counts in either order.

    THE SIGN LIVES IN THE MATH, not in the template it used to sit in front of: inside
    math mode `-` sets a true minus, which is what the template spelled out as `\u2212`
    when it was plain text.
    """
    return (f"$\\textcolor{{green}}{{+{added}}}$",
            f"$\\textcolor{{red}}{{-{removed}}}$")


def pending_body(*, lang: "str | None", sha: "str | None",
                 files: "int | None" = None,
                 additions: "int | None" = None, deletions: "int | None" = None) -> str:
    """The comment that goes up before the review has run.

    WHY THERE IS ONE AT ALL. A hosted review is not instant, and for that whole time the
    pull request said nothing — the only sign of life was a commit-status row, which a
    reader sees only if they open the Checks tab. Silence there reads as "the bot is not
    installed", not as "the bot is working".

    ON A FIRST ROUND IT IS EDITED INTO THE SUMMARY RATHER THAN REPLACED. One comment id from
    the first second is what keeps the thread from growing two comments per review, and it
    is the id the thumb loop already knows how to ask about. A later round writes into the
    pull request's one summary instead and removes this comment.

    SHORT ON PURPOSE, AND THAT IS NOT THE SAME AS BARE. It said one line —
    "🔍 Reviewing `abc1234`…" — beside a competitor's acknowledgement carrying a note, a
    file list and a fold, and read as unfinished rather than as restrained. What it says
    now is only what is KNOWN at this moment: nothing has been prepared, nothing spent, so
    there is no file count and no finding to report.

    NO DURATION, STILL. `p.working` forecast "about a minute" once, was true of one model
    and became a broken promise on every review when the seat moved. Nothing here
    predicts a time.

    ONE NEUTRAL LEDE AND NO ROSTER (`p.pending_lede_no_agents`): one model reads the change. The
    placeholder of a review with agents named the agents reading it and folded their roster under it, until the
    lens engine that ran them was deleted (2026-11-24); the review's arm was asked which (`arms.has_agents`) until
    2026-11-25. The size line stays: it is a fact about the change.
    """
    #: `t(key, code)` AND NOT THE CONTEXT VARIABLE. `_ACTIVE` is set by `render`, which
    #: this function runs a minute before — so reading the ambient language here would
    #: give whatever the worker last rendered, which on a multi-tenant process is another
    #: installation's choice. The same defect `post_review`'s `lang` argument exists for.
    #: AND `for_tenant`, NOT THE RAW CODE. `t()` RAISES on a language this surface has no
    #: table for, and this runs BEFORE the review — so a `de` installation would have died
    #: posting the acknowledgement, with nothing reviewed. The status labels were fixed for
    #: exactly this an hour before this function was written, and it reopened the hole one
    #: function over.
    code = for_tenant(lang)
    where = f" `{sha[:7]}`" if sha else ""
    # 🔴 THE SUMMARY'S OWN SKELETON, 2026-09-05: a reader who watches the comment fill in should see one
    # shape grow, not one shape swapped for another — and the shape followed the verdict, which was a
    # `[!NOTE]` callout then. The verdict is a `###` heading since 2026-10-08 (the comment from scratch, K5),
    # because GitHub titles an alert box in English on every language, so this is a heading too (K12): the
    # "reviewing" line becomes the verdict, and the fold below sits where the prompt fold will.
    body = [f"### {t('p.working', code, sha=where)}", ""]
    # THE ONE NUMBER THAT IS KNOWN BEFORE ANYTHING RUNS. The 2026-09-04 decision kept
    # every count off this comment because nothing had been prepared or spent; the size
    # of the change is not prepared — GitHub counts it in the payload that queued the
    # review. It is still nothing more than that: no time, no findings, no promise.
    # Absent (the mention path) it is left out rather than guessed at.
    if files is not None:
        if additions is not None and deletions is not None:
            added_s, removed_s = _diff_counts(additions, deletions)
            body += [t('p.pending_size', code, n=files, s=plural(files, code), added=added_s, removed=removed_s), ""]
        else:
            body += [t('p.pending_size_files', code, n=files, s=plural(files, code)), ""]
    body += [t('p.pending_lede_no_agents', code), ""]
    # 🔴 NO "NEVER A REQUIRED CHECK" LINE ANY MORE. It was the placeholder's last line
    # in every language and it spent a line telling a reader
    # something the pull request already shows them: the check is not required, so
    # GitHub's own merge button is not blocked. A sentence that repeats what the UI
    # states is chrome on a comment that has no findings yet.
    # NO LEVEL LINE (2026-10-27): the level left the product, and the placeholder named it from the first second.
    body += [PENDING_MARKER]
    return "\n".join(body)

#: What a pull request is told about in its own thread, and no other: each is said WHEN A REVIEW IS REFUSED OR HELD.
#:
#: ⚠️ THESE ARE NOT `records.SETTLEMENTS` NAMES AND THE SENTENCE USED TO SAY THEY WERE.
#: A notice is what the READER is told; a settlement is what the ROW records, and the two
#: vocabularies do not line up name for name — one `capped` settlement is said as
#: `capped_day` or `capped_week` depending on which window closed, and `auto_off` is said
#: on a pull request whose row settles `paused`.
#:
#: 🔴 NO COUNT IS WRITTEN HERE, AND TWO WERE, ONE AFTER THE OTHER: a number retyped beside the list it can be read off
#: was wrong on the very edit that was fixing the sentence. Say the relationship and let the roster carry the arithmetic.
NOTICE_KINDS = ("capped_day", "capped_week", "paused", "auto_off", "no_key")


def notice_body(kind: str, *, lang: "str | None", cap: "int | None" = None,
                reviewed: "int | None" = None, mention: "str | None" = None,
                settings_url: "str | None" = None) -> str:
    """What a pull request is told when its review was refused or held: why, what it costs, and
    what happens next — `failed_body`'s three questions, for the endings that are
    the CUSTOMER's ceiling rather than our failure.

    🔴 THESE WERE COMMIT STATUSES AND NOTHING ELSE. `d.capped` and
    `d.paused` are one-line labels in the checks list, which a reader sees only by
    opening the Checks tab — the exact argument the placeholder was written on.
    So it is said in the thread as well, once per pull request per ending (`comment.post_notice`
    keeps it to once).

    NEVER "failed", never "error": a spent cap is the customer's own dial and a paused
    thread is the product's promise, and both sentences say what the reader can do.
    The mention is absent — not guessed — when the App's handle could not be read.

    `no_key` IS A REVIEW HELD FOR THE ACCOUNT'S OWN ANTHROPIC KEY: the title says it was not reviewed yet and what to
    add, the paragraph says whose key runs the review and who bills for it, and what happens once the key is added —
    the pull request is reviewed by itself (`records.release_onto_own_key`), so it names no command. Under it one bold
    line to the key card (`settings_url`, which the caller makes `handler.key_url_for`), and nothing about paying
    diffox: there is nothing to pay.

    NO SENTENCE SAYS WHAT A REVIEW IS CHARGED (cleanup 8d of the own-key program): nothing is. The cap's and the pause's
    next lines are the ones without the "nothing is charged" clause an own-key account used to read
    (`n.capped_next_own_key`, `_paused_next`), and the clause left the tables with the charge.
    `tests/comment/test_an_own_key_note_says_no_money.py`.
    """
    if kind not in NOTICE_KINDS:
        raise ValueError(f"{kind!r} is not a notice this surface writes; one of "
                         f"{', '.join(NOTICE_KINDS)}")
    code = for_tenant(lang)
    if kind in ("capped_day", "capped_week"):
        # SPELLED OUT, NOT INTERPOLATED: `test_no_string_in_the_table_is_unused` finds a
        # key by its literal, and a key assembled from `kind` would read as dead.
        titles = {"capped_day": "n.capped_day_title", "capped_week": "n.capped_week_title"}
        if cap is None:
            # A MISSING COUNT IS NOT A ZERO. `int(cap or 0)` printed "cap of 0 reviews"
            # to a customer for a caller that supplied nothing.
            raise ValueError(f"{kind} needs the cap it names; None is not 0")
        title = t(titles[kind], code, n=int(cap))
        nxt = t("n.capped_next_own_key", code)
    elif kind == "no_key":
        # NO MENTION SLOT: the review comes by itself when the key is stored, so a command would only buy the same note.
        title = t("n.no_key_title", code)
        nxt = t("n.no_key_why", code) + "\n\n" + t("n.no_key_next", code)
    elif kind == "auto_off":
        # NO COUNT, AND THAT IS THE WHOLE DIFFERENCE FROM `paused`. This installation set
        # its per-pull-request ceiling to zero, so nothing was reviewed and nothing was
        # declined for having been reviewed enough; a title carrying `n=0` would report a
        # tally nobody took. The next line is the same exit, because the mention is not
        # bounded by this ceiling.
        title = t("n.auto_off_title", code)
        nxt = _paused_next(code, mention)
    else:
        if reviewed is None:
            raise ValueError("paused needs the count of reviewed commits; None is not 0")
        # THE STATE IN THE HEADING, THE COUNT IN THE SENTENCE UNDER IT (2026-10-11). The heading carried
        # both and wrapped onto a second line in four languages; the count is the REASON for the pause, so
        # it opens the paragraph that also says what to do. `auto_off` above shares that next line and has
        # no reason to give — its ceiling declined nothing.
        title = t("n.paused_title", code)
        nxt = t("n.paused_why", code, n=int(reviewed)) + " " + _paused_next(code, mention)
    # `⏸️` WITH ITS SELECTOR: the bare character is text, and GitHub draws it as two hairlines beside the
    # colour marks every other state wears.
    out = [f"### ⏸️ {title}", "", nxt]
    if kind == "no_key":
        if settings_url:
            # THE KEY CARD, AS ONE BOLD LINE, the one place that lifts this hold. HTML, NOT `**…**` AROUND A TAG:
            # measured through `POST /markdown`, where `<strong><a>` is a bold link, while HTML inside markdown emphasis
            # is the form this file refuses further up.
            out += ["", f'<strong><a href="{html.escape(settings_url, quote=True)}">'
                        f'{t("x.add_key", code)} →</a></strong>']
    elif settings_url:
        out += ["", f'<sub><a href="{html.escape(settings_url, quote=True)}">'
                    f'{t("x.settings", code)}</a></sub>']
    return "\n".join(out)


def failed_body(*, lang: "str | None", attempts: "int | None" = None) -> str:
    """What the placeholder becomes when the review does not finish.

    🔴 IT WAS ONE LINE — "not reviewed — something went wrong on our side" — in the place a
    reader had just been promised a review. That sentence is right for the COMMIT STATUS,
    which has one line to spend and where `d.failed` still lives; in a comment it answers
    none of the three questions a reader actually has: whose fault, what does it cost, and
    what do I do now.

    NO EXCEPTION TEXT, EVER, and that rule is older than this function: an unvetted message
    may carry a DSN with a password. What the reader is told is that the detail exists and
    where it is, which is a different thing from being shown nothing.

    `attempts` IS THE QUEUE'S OWN CEILING (`queue.MAX_ATTEMPTS`), passed in rather than
    imported, because this module renders comments and does not depend on the service.
    Absent, the sentence about retrying is left out — a promise about a number nobody
    supplied is the one thing worse than saying less.

    NOTHING ABOUT MONEY: nothing is charged, whether a review finishes or not (cleanup 8d of the own-key program), so the
    sentence that said a review which does not finish is not charged left with the charge, and nothing stands in its place.
    """
    code = for_tenant(lang)
    out = [f"### ⚠️ {t('d.failed_title', code)}", "", t("d.failed_why", code)]
    if attempts:
        out += ["", t("d.failed_next", code, n=int(attempts))]
    return "\n".join(out)


def moved_body(*, lang: "str | None") -> str:
    """What the placeholder becomes when a newer commit overtook the review it announced.

    🔴 IT WAS THE COMMIT STATUS'S ONE LINE, PASTED INTO A COMMENT. `d.moved_own_key` is written for
    the merge box, where one line is all there is; as the ending of a placeholder it was a
    lower-case fragment with no heading, no next step and "head" for a word — 42 of them on
    this repository, three still in English. `failed_body` already made this argument
    about its own one-liner; this is the same repair for the sibling ending.

    NO MONEY SENTENCE: nothing is charged (cleanup 8d of the own-key program). The ending a force-push makes before the
    clone has no placeholder to edit and says so on its status row instead (`d.moved_free_own_key`).

    IT WAS DIFFOX THAT READ THE CODE: "the agents" read it on a review that had them, until
    the lens engine was deleted (2026-11-24), and the review's arm was asked which (`arms.has_agents`) until 2026-11-25.

    IT NAMES NO COMMIT (the short sha left the lines a reader reads first), so it takes none: the
    meaning line says that a newer commit arrived, which is all a reader needs from it.
    """
    code = for_tenant(lang)
    out = [f"### 🔄 {t('d.moved_title', code)}", "",
           t("d.moved_why", code), "",
           t("d.moved_next", code)]
    return "\n".join(out)


def gave_up_body(*, lang: "str | None", retry: "str | None" = None, push: bool = True) -> str:
    """What the placeholder becomes when the review ran, could not be published, and
    will not be tried again on its own — the retry guard's ending, in the reader's words.

    `failed_body` is the ending of an ATTEMPT and promises a retry; this is the ending
    of the DELIVERY and refuses one, which is why it is a second function and not a
    flag. NOTHING ABOUT MONEY, `failed_body`'s reason: nothing is charged, so nothing goes back.

    THE LAST SENTENCE NAMES ONLY A WAY BACK THAT WORKS, AND THE CALLER SAYS WHICH (2026-10-11). It read "push a
    commit and the next one is reviewed" on every ending, to a reader whose commit was already the one they
    wanted read — and on a pull request at its ceiling the next push is not reviewed at all.

    `retry` is THE WHOLE COMMAND THAT ASKS FOR THIS REVIEW AGAIN, as the caller spells it: `@handle review`,
    or `@handle ultra review` for a review a command bought — the plain one would not try that review again,
    it would ask for a different one. `None` is a caller for whom no command works, or one that could not read
    the App's handle: absent, not guessed.
    `push` is whether a later commit is reviewed, and it is `True` unless the caller knows otherwise.
    With neither, the note ends on what happened and promises nothing.
    """
    code = for_tenant(lang)
    out = [f"### ⚠️ {t('d.gave_up_title', code)}", "", t("d.failed_why", code)]
    command = md_code(retry, limit=120) if retry else None
    if command and push:
        out += ["", t("d.gave_up_next", code, command=command)]
    elif command:
        out += ["", t("d.gave_up_next_command", code, command=command)]
    elif push:
        out += ["", t("d.gave_up_next_anon", code)]
    return "\n".join(out)


#: THE NOTE'S WORDS FOR EACH WAY ANTHROPIC REFUSES AN ACCOUNT'S OWN KEY (`llm.client.KEY_REFUSALS`): its title — which is
#: also the commit status's line — and the sentence under it. Spelled out, not assembled from the refusal's word, so
#: each key is a literal the tables' reader finds (`test_no_string_in_the_table_is_unused`'s reason).
_KEY_NOTE = {KEY_REFUSED: ("k.refused_title", "k.refused_why"),
             KEY_NO_CREDIT: ("k.no_credit_title", "k.no_credit_why")}


def key_note_title(refusal: str, *, lang: "str | None") -> str:
    """The note's title in the reader's language: the commit status's line too, and short enough for one."""
    return t(_KEY_NOTE[refusal][0], for_tenant(lang))


def key_note_body(refusal: str, *, lang: "str | None", settings_url: "str | None" = None) -> str:
    """What a pull request is told when its review ran on the account's own Anthropic key and Anthropic refused the key
    (`refusal`, one of `llm.client.KEY_REFUSALS`): what happened, what to do — the key in the account's Anthropic console,
    the card in Settings — and what happens next (2026-11-25; the other five languages were written from the
    Turkish).

    A CARD OF THE CUSTOMER'S-CEILING FAMILY (`notice_body`), and for its reasons: it is the account's own key and not our
    failure, so it wears `⏸️` and the "not reviewed" title those cards wear, never "failed", and the review is ended rather
    than tried again (`d.gave_up_next_anon`, the approved sentence that says so: a later commit is reviewed). Never the
    key, never a limit of ours, never a price: the review cost nobody anything. `settings_url` is where the key is changed
    (`handler.key_url_for`), drawn as the cards draw theirs."""
    title_key, why_key = _KEY_NOTE[refusal]
    code = for_tenant(lang)
    out = [f"### ⏸️ {t(title_key, code)}", "", t(why_key, code), "", t("d.gave_up_next_anon", code)]
    if settings_url:
        out += ["", f'<sub><a href="{html.escape(settings_url, quote=True)}">{t("x.settings", code)}</a></sub>']
    return "\n".join(out)


def block_body(summary_md: str, *, banner: "str | None" = None) -> str:
    """The review block's body: today's summary, under a banner while something is happening to the block.

    THE SUMMARY IS THE BODY, UNCHANGED. With no banner the result IS `summary_md`, byte for byte, so a block at rest is
    exactly what `render` wrote and the markers `is_ours` and `head_sha_of` read are where they always were. A banner
    goes ABOVE it and the markers stay inside the summary: both readers search the whole body, and a copy of them on the
    banner would be a second stamp that could disagree with the first.

    THE BLANK LINE ABOVE THE RULE IS NOT SPACING. `---` directly under a paragraph is a setext heading in
    CommonMark, and the banner would render as a second-level title instead of a sentence over a line.

    AN EMPTY BANNER IS NO BANNER, because it would leave a rule over nothing.
    """
    if not banner:
        return summary_md
    return f"{banner}\n\n---\n\n{summary_md}"


#: One banner as `block_body` writes it: a line, a blank line, the rule, a blank line. Not a line that opens with an
#: HTML comment, because every summary opens with its marker (`render`, `superseded_body`) and a
#: summary's first line must never be read as a banner over the rest of it. `\r?` because a body GitHub hands back
#: is not promised to keep the line endings it was sent with.
_BANNER_RE = re.compile(r"(?!<!--)([^\r\n]+)\r?\n\r?\n---\r?\n\r?\n")


def _peeled(body: str) -> "tuple[list[str], str]":
    """The banners over `body`'s summary, outermost first, and the summary under them — or `([], body)` when what is
    under them is not a summary, which is then not a body `block_body` wrote and is left whole."""
    banners, rest = [], body or ""
    while (found := _BANNER_RE.match(rest)) is not None:
        banners.append(found.group(1))
        rest = rest[found.end():]
    return (banners, rest) if banners and rest.startswith("<!--") else ([], body or "")


def strip_banner(body: str) -> str:
    """`body` without the banner `block_body` put over its summary — the summary itself, byte for byte.

    EVERY BANNER, NOT ONE: a body is never written with two (`block_body` is handed what this answers), and one that
    came to carry two anyway — a write cut off between its read and its write, a version of this code that did not
    strip — is read back to its summary rather than keeping the older banner under the newer one."""
    return _peeled(body)[1]


def banner_of(body: str) -> "str | None":
    """The banner over `body`'s summary — the outermost, which is the one a reader meets — or `None`."""
    banners, _rest = _peeled(body)
    return banners[0] if banners else None


#: The mark the REVIEWING banner opens with, and what an ending reads a banner by: the banner that says a round is
#: running is the one that must not outlive the round (B7), while the pause and the failure banners are endings
#: already, and the next round is what replaces them. `banner_reviewing` writes it from here, so the reader and the
#: writer are one constant.
REVIEWING_MARK = "🔍"


def is_reviewing(banner: "str | None") -> bool:
    """Whether `banner` says a round is running (`banner_reviewing`)."""
    return bool(banner) and banner.startswith(f"{REVIEWING_MARK} ")


def _short_sha(sha: str) -> str:
    """The commit as a banner names it: seven characters, safe inside the backticks the template writes.

    NO COMMIT IS AN ERROR AND NOT AN EMPTY CODE SPAN. "The findings below are still for ``" is a claim about a
    commit nobody named, which is what `notice_body` refuses for a count it was not given.
    """
    if not sha:
        raise ValueError("a banner names the commit it speaks of; None is not one")
    return md_code(sha[:7])


def _paused_next(code: str, mention: "str | None") -> str:
    """What a reader does to get the latest commit reviewed, from the one pair of sentences that says it.

    The App's handle is absent — not guessed — when it could not be read, and a wrong handle is worse than none.
    One derivation for the notice card (`notice_body`, both of its kinds that end on it) and for the pause banner:
    three hand-written copies of "handle or anonymous" are three places for them to disagree.

    The pair without "nothing is charged until you do", which left with the charge (`notice_body` says why).
    """
    handle = md_code(mention, limit=80) if mention else None
    return t("n.paused_next_own_key", code, mention=handle) if handle else t("n.paused_next_anon_own_key", code)


def banner_reviewing(new_sha: str, old_sha: str, lang: str, *, ultra: bool = False) -> str:
    """The banner over a block while a later round reads `new_sha`: the findings below belong to `old_sha`.

    NO DURATION. The artifact said "genelde 1–2 dakika" and the product has not measured one; the placeholder's own
    argument (`pending_body`) holds here too.

    THE SAME COMMIT IS NAMED ONCE (B9): the review a command buys of a commit whose own review is the block's says the
    first sentence alone — "the findings below are for the previous commit" would name this one. Compared as a reader
    sees them, seven characters: two commits that print alike would read as one either way. AND WHEN THAT REVIEW IS
    diffox ultra's (`ultra`), the sentence names the product: "`sha` is being reviewed" over
    that commit's own review reads like the same review running again. Over an older commit's block `ultra` changes
    nothing — the two commits already say what is happening, as every other round's banner does.
    """
    code = for_tenant(lang)
    new, old = _short_sha(new_sha), _short_sha(old_sha)
    if new == old and ultra:
        return f"{REVIEWING_MARK} {t('b.reviewing_ultra', code, sha=new)}"
    reviewing = f"{REVIEWING_MARK} {t('b.reviewing', code, sha=new)}"
    return reviewing if new == old else f"{reviewing} {t('b.reviewing_old', code, old=old)}"


def banner_paused(n: int, sha: str, mention: "str | None", lang: str) -> str:
    """The banner over a block once a push arrived past the pull request's ceiling.

    BUILT FROM THE SENTENCES THE SEPARATE NOTICE USED (`n.paused_title`, `n.paused_why`, `n.paused_next_own_key`), in one
    paragraph, with the one sentence the notice had no need of: which commit the block below was written for.
    The notice was a comment of its own and the block is not, so without that sentence a reader meets a pause over
    findings of a commit they cannot place.

    `n` is the count of commits reviewed so far, as `notice_body("paused")` takes it. `⏸️` WITH ITS SELECTOR, for
    the reason `notice_body` gives.
    """
    code = for_tenant(lang)
    return " ".join([f"⏸️ **{t('n.paused_title', code)}.**", t("n.paused_why", code, n=int(n)),
                     t("b.paused_below", code, sha=_short_sha(sha)), _paused_next(code, mention)])


#: The two endings a banner can carry, each with the title it already has in the placeholder's `failed_body` and
#: `gave_up_body`. Spelled out, not assembled from `kind`: `test_no_string_in_the_table_is_unused` finds a key by its
#: literal.
_FAILURE_TITLES = {"failed": "d.failed_title", "gave_up": "d.gave_up_title"}


def banner_failed(sha: str, kind: str, lang: str) -> str:
    """The banner over a block whose later round did not end well: today's ending sentences, and the commit the
    findings below are STILL for.

    `kind` IS WHICH ENDING (`failed`: an attempt did not finish; `gave_up`: the review ran and could not be
    published), because the two say different things — `failed_body`'s title is not `gave_up_body`'s, and a retry
    that was given up on is not the attempt that failed.

    NOTHING ABOUT MONEY, `failed_body`'s reason. The way back (`d.failed_next`, `d.gave_up_next*`) is left out: it needs
    an attempt ceiling and a command this function is not given, and a banner is one paragraph.
    """
    if kind not in _FAILURE_TITLES:
        raise ValueError(f"{kind!r} is not an ending a banner carries; one of {', '.join(_FAILURE_TITLES)}")
    code = for_tenant(lang)
    out = [f"⚠️ **{t(_FAILURE_TITLES[kind], code)}.**", t("d.failed_why", code)]
    out.append(t("b.failed_below", code, sha=_short_sha(sha)))
    return " ".join(out)


def pointer_body(lang: str) -> str:
    """What an earlier block is reduced to when it cannot be removed: one line saying the current one is below.

    THE MARKERS ARE NOT HERE. `superseded_body` stamps its line with what a machine reads; this one is handed only a
    language, so whoever replaces a block's body with it decides what that body keeps.
    """
    return f"⏪ {t('b.pointer', for_tenant(lang))}"


#: A markdown image, and the alt text a reader is left with when it does not load.
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")


def reading_cost(body: str) -> dict:
    """What a rendered comment costs a reader, in characters they actually meet.

    🔴 THE SURFACE'S CRITERION WAS A SENTENCE IN A PLANNING DOCUMENT AND NOTHING COMPUTED
    IT. "At least 75% of the body is findings" was decided on a measurement of one pull request and
    then carried through six changes to this file in one day with nothing able to check
    it — which is the shape `CLAUDE.md` refuses: a status that is a function of the code
    does not belong in prose.

    A CLOSED FOLD COSTS ITS SUMMARY LINE. The AI prompt block is a COPY of every finding
    and runs to a third or a half of the body as a string; it ships collapsed, so a reader
    who does not open it meets one line. Counting those characters would condemn the one
    section that is free to skip and leave the ones that are not unmeasured.

    `chrome` IS THE NUMBER TO WATCH, not the ratio. A ratio's denominator is the findings'
    own length, which belongs to the review and not to this file; chrome is what this file
    writes — the marker, the headline, the funnel note, the cost line, the invitation, the
    change line and the fold it is kept in, the picture of what the change touches — and it
    is what a surface grows back when nobody is counting.
    """
    # 🔴 AN IMAGE COSTS ITS ALT TEXT, for the same reason a closed fold costs its summary
    # line: this function counts what a reader MEETS, and a reader meets a badge, not
    # ninety-six characters of shields.io URL. Counting the URL made every badge on the
    # page read as a paragraph of chrome — two per finding plus the banner — which is the
    # opposite of what a badge does to a reader, and it was inflating the one number this
    # surface is steered by. THE CEILING DID NOT MOVE — 420 was set above the old
    # spread and is still above the corrected one (378-396); what changed is that the
    # number it bounds now measures what it claims to. See
    # `test_the_chrome_stays_within_its_budget`, whose docstring carries both spreads.
    body = _IMAGE_RE.sub(r"\1", body)
    hidden = 0
    rest = body
    while "<details>\n<summary>" in rest:
        start = rest.index("<details>\n<summary>")
        head_end = rest.index("</summary>", start) + len("</summary>")
        close = rest.find("</details>", head_end)
        if close < 0:
            break
        hidden += close - head_end
        rest = rest[close + len("</details>"):]

    visible = len(body) - hidden
    heading = t("h.findings")
    if heading in body:
        start = body.index(heading)
        end = body.index("<details>\n<summary>" + t("x.prompt_open")) \
            if "<summary>" + t("x.prompt_open") in body else len(body)
        # THE FINDINGS END WHERE THE PICTURE OR THE CHANGE FOLD BEGINS, whichever the review carries first (both
        # drawn between the findings and the prompt fold, the picture first). Left inside the span, the fold's
        # `<details>`, its title and its closing tag were counted as FINDINGS — characters this file writes, in
        # the one category the budget does not watch. The fold is chrome: this file writes it and a reader meets
        # its title; what it holds costs nothing while it is closed, by the rule in this docstring. THE PICTURE
        # IS CHROME AND ALL OF IT IS MET, since it stands open after the findings: its
        # bold line is where it begins, and the mermaid block counts by its SOURCE characters, as any fenced block
        # here is counted. On a review with no findings the line and the picture stand open under the verdict and
        # there is no span to end. `test_the_chrome_stays_within_its_budget` carries a ceiling for each case.
        # Each looked for as a line of its own, from the newline in front of it.
        heads = (body.find("\n**" + t("c.fold_touch") + "**\n", start, end),
                 body.find("\n<details>\n<summary>" + t("c.fold") + "</summary>", start, end))
        found = [at + 1 for at in heads if at >= 0]
        if found:
            end = min(found)
        findings = max(0, (end - start) - _hidden_between(body, start, end))
    else:
        findings = 0
    return {"visible": visible, "findings": findings, "chrome": visible - findings}


def _hidden_between(body: str, start: int, end: int) -> int:
    """Characters inside closed folds within `body[start:end]`."""
    section = body[start:end]
    hidden = 0
    rest = section
    while "<details>\n<summary>" in rest:
        at = rest.index("<details>\n<summary>")
        head_end = rest.index("</summary>", at) + len("</summary>")
        close = rest.find("</details>", head_end)
        if close < 0:
            break
        hidden += close - head_end
        rest = rest[close + len("</details>"):]
    return hidden


def _bounded(body: str) -> str:
    """The comment body, cut to what GitHub will accept.

    LAST, AND ON WHOLE LINES. Every other cap in this file bounds a field or a message and
    is spent in the PRE-ESCAPE currency, so none of them can know what the assembled body
    costs; this one is measured on the string that is POSTed, which is the only place the
    platform's own limit can be checked. A cut lands at a line boundary because a cut
    inside a line can halve a `<a href=` or a fence marker and put the remains of one on
    the page as text.

    A TRUNCATED COMMENT IS THE FAILURE MODE THIS PREFERS, and the comparison is not close:
    without it the POST returns 422 and the reader gets NOTHING — no findings, no coverage
    gap, no verdict commands — for a review that has already been paid for. With it the
    reader loses the tail of a comment whose length was chosen by the reviewed repository.

    THE ELLIPSIS IS ITS OWN LINE, for the reason `md_block` gives for the same character:
    appended to whatever the cut landed in, it would join a closing fence and stop it
    closing anything. It is not translated — `_finding_rows` and `md_block` already mark a
    truncation with a bare `…`, and this layer has no sentence to say in either language.

    🔴 AND THAT REASONS ONE HALF OF A SYMMETRY. Its own line stops the marker JOINING a
    closing fence; it does nothing about a cut that lands BETWEEN an opening fence and its
    closer, which leaves the opener unclosed — and then the `…` renders INSIDE the code
    block rather than as a truncation notice, so the one line saying the comment was cut is
    the line the reader is least likely to read as one. Same severity as the `<details
    open>` case: a cosmetic loss at the very end of a comment whose length the reviewed
    repository chose, and preferred to the 422 that loses the whole review. Closing it
    needs the cut to know the fence state of what it kept, which is a scan this layer does
    not do and which the caps below it cannot supply either.
    """
    if len(body) <= BODY_LIMIT:
        return body
    keep = body[:BODY_LIMIT - 2]
    return (keep[:keep.rfind("\n")] if "\n" in keep else keep) + "\n…"
def _files_unread(coverage: dict, funnel: dict) -> list:
    """Changed files whose contents did not fully reach a lens, in one list.

    TWO CAUSES, ONE CONSEQUENCE. A file is missing from the review either because
    `prepare` never selected it (`files_without_context`) or because it was selected,
    rendered and then cut at `Config.max_context_chars` (`files_lost`, plus the one
    `files_partial` the cut landed inside). The reader's question is the same in both
    cases, and the band above counts both as unread — so a list naming only the first
    would leave the number and the list disagreeing.

    ORDER IS THE COLLECTION GAP FIRST and de-duplicated: a path can be in neither set
    twice, but a future producer reporting it in both must not make it two files.
    """
    # READ WITH `in`, NEVER `.get(...) or default` — `CLAUDE.md`'s rule, and this line
    # broke it twice while the function beside it was being fixed for the same thing.
    #
    # ⚠️ AND THE EXPECTED CONSEQUENCE DOES NOT REPRODUCE, which is worth writing down
    # next to the fix: an unrecorded collection does NOT render as "no gap", because the
    # two halves are unioned and the delivery half still names what the cut lost. What was
    # real is the read itself — a `None` silently becoming a measured empty list.
    delivery = funnel["context_delivery"] if "context_delivery" in funnel else None
    named = coverage["files_without_context"] if "files_without_context" in coverage else None
    # FILE NAMES ONLY: a list is the shape the engine writes, and an entry that is no string is not a path — it
    # would be counted as an unread file nobody named (the final review of the console's review details).
    out = [path for path in named if isinstance(path, str)] if isinstance(named, list) else []
    if isinstance(delivery, dict):
        # `files_partial` is ONE path or `None` — a block whose end the delivered text
        # does not prove. It belongs here for the reason it is not counted as delivered.
        #
        # 🔴 READ WITH `in` AND TYPE-CHECKED, and this line broke the rule the comment
        # eight lines up demands — twice, with `.get(...)`, and with no check at all. A
        # malformed artifact whose `files_partial` is a LIST had that list appended to the
        # named files and rendered as a path: a file name invented from bad bytes, on the
        # sentence this product's differentiator rests on.
        partial = delivery["files_partial"] if "files_partial" in delivery else None
        cut = [partial] if isinstance(partial, str) and partial else []
        # 🔴 THE INNER SHAPE, CHECKED LIKE THE OUTER ONE: `files_lost=5` raised out of `list(...)` — a 500 on the
        # console's review page and a lost comment on a paid review — and `files_lost="abc"` made three unread
        # files out of three letters. A list of strings is what the engine writes; anything else names no file.
        lost = delivery["files_lost"] if "files_lost" in delivery else None
        for path in (lost if isinstance(lost, list) else []) + cut:
            if isinstance(path, str) and path not in out:
                out.append(path)
    return out


def files_read(coverage: "dict | None", funnel: "dict | None") -> "tuple[int, int] | None":
    """`(read, total)` — how many of the diff's files reached a lens WHOLE — or `None` when the record cannot say.

    ONE DERIVATION (2026-10-08, the console's review details): the console's "N of M" is `M` minus
    `_files_unread`'s list. The pull request said the same thing in a sentence until 2026-11-03, when every
    coverage sentence came off it (`_summary_section`). It answers only a review that recorded a
    `context_delivery` — a lens review; a look or lite review records none, and the half below makes that `None`.
    `total` is `coverage.files_in_diff`.

    BOTH HALVES OR NOTHING. `_files_unread` unions what `prepare` never collected (`files_without_context`) with
    what the cut lost (`funnel.context_delivery`), and an absent half does not make a gap: it makes a shorter
    list, which would read as "everything was read". A record missing either half, a total that is no count and a
    list longer than the diff it was taken from (the record contradicts itself) all answer `None`.
    """
    if not isinstance(coverage, dict) or not isinstance(funnel, dict):
        return None
    total = coverage["files_in_diff"] if "files_in_diff" in coverage else None
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        return None
    named = coverage["files_without_context"] if "files_without_context" in coverage else None
    delivery = funnel["context_delivery"] if "context_delivery" in funnel else None
    if not isinstance(named, list) or not isinstance(delivery, dict):
        return None
    # A HALF THAT IS NOT A LIST OF FILE NAMES IS A HALF THE RECORD DID NOT CARRY: `_files_unread` reads it as
    # empty rather than raise, which is right for a sentence and wrong for a ratio — "N of M" over a half that
    # was garbage would say something the record never did.
    lost = delivery["files_lost"] if "files_lost" in delivery else None
    if not isinstance(lost, list) or not all(isinstance(path, str) for path in named + lost):
        return None
    unread = len(_files_unread(coverage, funnel))
    return None if unread > total else (total - unread, total)


#: The longest sentence the change line prints. Over it the line is LEFT OUT, never cut: half a sentence about
#: what a change does is a different claim. 420 is an earlier version's lid, measured on two-sentence Turkish
#: summaries; the engine's own sentence has a median of 226 characters (37 read on 2026-10-12).
CHANGE_SENTENCE_MAX = 420

def prints_nothing(escaped: str) -> bool:
    """Whether a sentence, as `md_text` left it, has nothing in it a reader can see.

    ONE TEST, AND EVERYONE WHO ASKS USES IT: `_change_line` before it draws, `change_line.decide` before it says a
    review shows the line, `change_line.check` before a reader's text may stand. They were two tests — the
    decision's `summary.strip()` on the raw sentence and the renderer's `.strip()` on the escaped one — and they
    disagreed about a bare `<!-- diffox:summary -->`, which is a sentence to the first and nothing to the second:
    recorded `shown: True`, drawn as nothing. Written twice they are a gate and its value over two sets.

    WHITESPACE AND WHAT HAS NO GLYPH: `str.strip` does not count a zero-width space as space, so a sentence made
    of one printed the type word and the attribution in front of nothing. Format and control characters (Unicode
    `Cf`, `Cc` — zero-width space and joiners, the word joiner, a byte-order mark, a soft hyphen) are skipped with
    the whitespace. That is what an author or a model leaves behind without meaning to; it is not a list of every
    character a font draws blank.
    """
    return not any(not ch.isspace() and unicodedata.category(ch) not in ("Cf", "Cc") for ch in escaped)


#: The engine's change types that get a word of ours. `chore` — also what `understand/intent` degrades an
#: unrecognised type to — gets none, so a type nobody chose is never printed as one. Written out as literals
#: and not built from the type names, so the i18n table's unused-key scan can see that each key is read.
_CHANGE_TYPE_KEYS = {
    "bugfix": "c.type_bugfix", "feature": "c.type_feature", "refactor": "c.type_refactor",
    "migration": "c.type_migration", "performance": "c.type_performance", "security": "c.type_security",
    "docs": "c.type_docs", "test": "c.type_test",
}


def _type_word(kind) -> "str | None":
    """A type key's word in the active language (`_CHANGE_TYPE_KEYS`), `None` for a key that has none: the change line's
    and a release list's one reading of it."""
    return t(_CHANGE_TYPE_KEYS[kind]) if isinstance(kind, str) and kind in _CHANGE_TYPE_KEYS else None


def _change_line(change: "dict | None") -> "list[str]":
    """`**<type>** · <sentence>` for a sentence written from the code, `**<type>**, as the author describes it:
    <sentence>` for the engine's, or nothing.

    TWO LABELS, BY WHERE THE SENTENCE CAME FROM (`change["basis"]`, `change_line.BASIS_CODE`), each in two forms — typed,
    and plain when the type has no word of ours. A sentence written from the code (`c.line_typed_code`,
    `c.line_plain_code`) is the product's own reading of the diff and says nothing about whose account it is. The engine's
    sentence (`c.line_typed`, `c.line_plain`) is a summary of what the AUTHOR wrote — title, description, commit messages,
    never the diff — and the first form of this line printed it bare: under a verdict of "No findings" that read as what
    the review had established about the change. It still says whose account it is, and it is what a review draws when
    the code's sentence could not be written.

    THE RENDERER DOES NOT DECIDE WHETHER A REVIEW SHOWS THE LINE, BUT IT CAN STILL DRAW NOTHING. Whether a review
    shows a line is `comment/change_line.decide`'s, and the sentence arrives in the reader's language or does not
    arrive (`change_line.settle`); that division stays. What this function holds is its own last line of defence
    for a payload it was handed: it re-checks the shape, the `CHANGE_SENTENCE_MAX` limit and whether the escaped
    sentence prints anything (`prints_nothing`), returns nothing when any of them fails, and chooses between the
    two templates (typed or plain). That is why `decide` and `change_line.check` apply the same tests first —
    `prints_nothing` and `CHANGE_SENTENCE_MAX` — so that the record and the page agree. And it escapes the
    sentence, so that a model-written string cannot leave its paragraph: the sentence is written from the
    author's description, which is the author's to plant things in.
    """
    if not isinstance(change, dict) or "text" not in change:
        return []
    text = change["text"]
    if not isinstance(text, str) or not text.strip() or len(text) > CHANGE_SENTENCE_MAX:
        return []
    # ESCAPED FIRST, AND THE EMPTINESS CHECKED ON WHAT PRINTS: `md_text` strips a bare marker such as
    # `<!-- diffox:summary -->` to nothing, and a type word standing before no sentence is a claim about nothing.
    # `prints_nothing` and not `.strip()`: it is the test `change_line.decide` applies, so a review recorded as
    # showing the line is one this function draws, and a zero-width space is not a sentence to either.
    sentence = md_text(" ".join(text.split()))
    if prints_nothing(sentence):
        return []
    word = _type_word(change["type"] if "type" in change else None)
    # THE SENTENCE GOES IN AS A SLOT'S VALUE, ALREADY ESCAPED. `t` is `str.format` over the TEMPLATE and never
    # reads a value as one, so a `{kind}`, a `{0}` or a lone brace in the author's sentence prints as typed: it
    # cannot raise on the way to the post and cannot pull the type word into the sentence
    # (`test_braces_in_the_sentence_are_the_authors_text_and_not_slots_of_the_template`).
    # READ WITH `in`, AND ONLY THE ONE VALUE COUNTS: a payload without a basis, or with one this does not know, is the
    # engine's sentence and wears its label — never the other way round, because the unattributed label is the claim.
    if "basis" in change and change["basis"] == "code":
        line = (t("c.line_typed_code", kind=word, sentence=sentence) if word
                else t("c.line_plain_code", sentence=sentence))
    else:
        line = t("c.line_typed", kind=word, sentence=sentence) if word else t("c.line_plain", sentence=sentence)
    return [line, ""]


def _change_fold(line: "list[str]") -> "list[str]":
    """The change line, closed, on every review but a clean first one — and no fold when there is no line.

    THE LINE ALONE, TITLED `c.fold` (this fold's first form, and its title is unchanged). It held the picture too,
    under `c.fold_both`, until 2026-10-14: the picture stands open in front of this fold (`_render`), and the
    sentence stays in it.
    `c.fold_both` left all six tables then, because nothing drew it any more.

    A blank line after `<summary>` so GitHub parses the markdown inside the fold (`_render`'s footer comment
    records the same rule)."""
    if not line:
        return []
    return ["<details>", f"<summary>{t('c.fold')}</summary>", "", *line, "</details>", ""]


def _earlier_severity(word) -> str:
    """An earlier finding's severity in `_SEVERITY_MARK`'s vocabulary. The record holds the engine's word
    (`findings.severity`: `critical`..`low`), read through `held_severity`; rdjson's words and the customer's
    `blocking` are read too, for older rows. A word none of those know is the mildest, which is the direction that
    does not invent a blocker."""
    mapped = held_severity(word)
    if mapped in _SEVERITY_MARK:
        return mapped
    upper = str(word or "").strip().upper()
    if upper in _SEVERITY_MARK:
        return upper
    return "ERROR" if upper == "BLOCKING" else _SEVERITY_ORDER[-1]


def _earlier_rows(carried: "list | None", repo: "str | None", pr: "int | None") -> "list[dict]":
    """The earlier findings still open, as rows of the summary's table — or none.

    🔴 ONE CURRENT REVIEW. A later round listed only its own findings in the table and named the earlier ones still open
    on a row of their own — "Önceki turdan açık: 🔴 legal.py:244 · …" — and once, three rounds in, a reader could not
    tell which comment belonged to which round. So the table is the pull request's open findings, every one: this
    round's, tagged as new on a later round, and these, each linked to the thread it has stood in since its round and
    named by what that comment opens with (`addressed.finding_text`: its title, or its claim when nobody titled it;
    `None` draws `_cell`'s `—`). The one row and its cap of five went with it. Its argument — a full list was measured
    to re-print acknowledged findings on 106 of 139 multi-round pull requests (the 2026-10-11 design, Y4) — was about a
    SECOND COPY of each finding, and a row in a table that the summary rewrites in place is not one: the finding's text
    stays in its thread, and this is a line pointing at it.

    `None` IS "COULD NOT BE TOLD" AND `[]` IS "NONE", and both draw nothing: the difference is the journal's
    (`handler._earlier_findings`). By file and line here; the table sorts worst first and keeps this order within a
    severity, after this round's own rows.

    AN ENTRY WITHOUT A PLACE OR A THREAD IS LEFT OUT rather than drawn half: this runs inside the render of a
    paid review's summary, and a row about earlier findings must not be what fails it. The path and the title are
    the reviewed repository's text and are drawn by `_inline_index`, which escapes both."""
    if not carried or not repo or not pr:
        return []

    def drawable(row) -> bool:
        return (isinstance(row, dict) and isinstance(row.get("path"), str) and bool(row["path"])
                and all(isinstance(row.get(key), int) and not isinstance(row.get(key), bool)
                        for key in ("line", "comment_id"))
                and row["line"] > 0)

    rows = []
    for item in sorted((row for row in carried if drawable(row)), key=lambda row: (row["path"], row["line"])):
        title = item["title"] if "title" in item and isinstance(item["title"], str) and item["title"].strip() else None
        rows.append({"path": item["path"], "line": item["line"], "severity": _earlier_severity(item.get("severity")),
                     "title": title, "comment_id": item["comment_id"], "earlier": True})
    return rows


def _changed_rows(changed: "list | None") -> "list[dict]":
    """The findings whose lines this round changed, as the review block's table draws them — or none (one-review-block,
    B1 item 4: one row each, ✅, the title struck through, the commit; `_inline_index` draws it).

    NOT OPEN, SO NOT COUNTED: the heading counts `rows + earlier`, and these go after both. NO LINK: the thread is folded
    (B4) or went with the block that moved (B5), and a link to a comment that is not there is what R4 forbids. An entry
    without a place is left out, `_earlier_rows`' rule and for its reason."""
    rows = []
    for item in changed or ():
        if not (isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]
                and isinstance(item.get("line"), int) and not isinstance(item["line"], bool) and item["line"] > 0):
            continue
        title = item.get("title") if isinstance(item.get("title"), str) and item["title"].strip() else None
        rows.append({"path": item["path"], "line": item["line"], "severity": None, "title": title, "changed": True})
    return rows


def _round_rows(diagnostics, diagram, titles, carried, repo, pr, first_round, previous, changed, on_file=None):
    """This round's rows, the earlier findings still open, the changed ones, and whether this is a later round — the
    ONE derivation the summary (`_render`) and the redrawn comment (`page.render`) both read, so the two cannot count a
    pull request's open findings two ways.

    THE ATTEMPTED SET TRAVELS WITH THE TRANSLATIONS, and its absence is a third state: `None` says nobody put the
    question, which is every English installation and every run made before the producer learned to record it.

    THE EARLIER FINDINGS STILL OPEN, AS ROWS OF THE SAME TABLE (`_earlier_rows`), and
    whether this is a LATER round: one the handler said is not the first, or one with an earlier finding still open,
    which no first round has. A round nobody could count (`None`) with nothing earlier to show is neither, and draws no
    tag and no last-round line rather than guess. AND THE ONES WHOSE LINES THIS ROUND CHANGED, a row each at the table's
    end — only for a review block's body, the one caller that hands them (one-review-block, B1 item 4). An earlier
    finding makes a later round of this one as an open one does.

    NEW IS ON THE ROW, so the table's tag, the prose section's and the last-round line's count read one answer
    (`_new_mark`). A finding an earlier round published (`_seen_before`) is not new, whatever round this is — and
    carries no mark of its own either (K5a).

    `on_file` IS THE POSITIONS WHOSE THREAD STANDS ON THEIR FILE (`handler._inline_comments`, `inline_on_file`), and each
    such row says so (`row["on_file"]`): a finding on a line no hunk prints has no line on the Files tab to land the
    reader on, only its file, and both renderers read the flag from the row rather than each asking the set."""
    _tr = diagram or {}
    _attempted = _tr.get("translation_attempted")
    rows = _finding_rows(diagnostics or [], _tr.get("translations"),
                         attempted=set(_attempted) if _attempted is not None else None,
                         titles=titles)
    for index, row in enumerate(rows):
        if index in (on_file or ()):
            row["on_file"] = True
    earlier = _earlier_rows(carried, repo, pr)
    changed_rows = _changed_rows(changed)
    later = first_round is False or bool(earlier) or bool(changed_rows)
    if later:
        seen = _seen_before(previous)
        for row in rows:
            if row.get("id") not in seen:
                row["new"] = True
    return rows, earlier, changed_rows, later


def _priced(report: dict, own_dollars) -> str:
    """What the review cost and how long it took, after the product's name when it has one of its own — the summary's
    footer and the redrawn comment's head read this one string.

    WHICH PRODUCT REVIEWED, WHEN IT HAS A NAME OF ITS OWN TO SAY — diffox ultra (the hosted service puts
    `products.NAMES`' word on the report for a review ultra's book priced). IN FRONT OF THE PRICE, because it is the
    reason for the figure beside it: a commit reviewed twice shows two summaries and two prices, and this is the word
    that tells them apart. A NAME, so no language table carries it; `md_text`, because the report is a dict anything
    can have written."""
    product = report.get("product")
    return " · ".join(x for x in (md_text(product) if isinstance(product, str) and product else "",
                                  _money(report, own_dollars), _duration(report.get("seconds"))) if x)


def _particulars(report: dict) -> "list[str]":
    """The lines a review owes its reader about the product, when it needs saying: ultra not served. Lines, each followed
    by a blank one."""
    detail: list[str] = []
    # THE INSTALLATION CHOSE ULTRA AND THE BOX IS NOT SERVING IT: the review ran on the box's default and the price
    # above is that product's. A LINE AND NOT A CARD OF ITS OWN: this review succeeded, and the comment is being
    # posted anyway — and never silence: a cheaper review with no reason beside it is what the customer would
    # otherwise find. Present only when it happened; `is True`, so a `None` somebody recorded for "not asked" is
    # not read as an answer.
    if "ultra_off" in report and report["ultra_off"] is True:
        detail += [t("c.ultra_off"), ""]
    return detail


def _discussion_url(repo: str, pr: int, comment_id: int) -> str:
    """The address of one inline comment's thread on the pull request — where an earlier finding has stood since
    its round. Built from what the record holds; never an id this renderer was not handed."""
    return f"https://github.com/{repo}/pull/{int(pr)}#discussion_r{int(comment_id)}"


def _last_round_line(rows: "list[dict]", *, sha: "str | None",
                     changed_under: "int | None", fixed: int = 0) -> "list[str]":
    """`Son tur: 2 yeni bulgu · 1 bulgunun satırları değişti` — what the last round did, in one line under the table
    of every open finding.

    THE LINE NAMES NO COMMIT: which commits the review read is the page's last line to say
    (`x.reviewed_since` / `x.reviewed`). `sha` stays as the GATE — no head, no round to describe — and is read for
    nothing else. "New" counts this round's rows that carry the tag (`row["new"]`), so the
    line and the table cannot disagree; a finding seen in an earlier round is not news. The second clause is the
    earlier findings this head changed the lines of (`handler._changed_under`), the ones whose comments get the ✅
    line after the post, and it is left out when it is zero — and when nobody could count it (`None`), rather than
    claimed as zero."""
    if not sha:
        return []
    new = sum(1 for row in rows if row.get("new"))
    parts = [t("s.last_round_new", n=new) if new else t("s.last_round_none")]
    changed = _positive_count(changed_under)
    if changed:
        parts.append(t("s.last_round_changed", n=changed))
    # THE REDRAWN COMMENT'S CLAUSE (spec 2026-11-02, R4): how many earlier findings this round's check closed. It says
    # nothing of lines changing — there "fixed" is said by the check — so its caller hands no `changed_under`.
    if fixed > 0:
        parts.append(t("g.fixed_n", n=fixed))
    return [t("s.last_round", what=" · ".join(parts)), ""]


def _render(report: dict, n_comments: int, top: dict | None = None,
            diagnostics: list | None = None, repo: str | None = None,
            sha: str | None = None, touch: dict | None = None,
            diagram: dict | None = None, inline_placed: "set | None" = None,
            mention: "str | None" = None, settings_url: "str | None" = None,
            pr: "int | None" = None,
            titles: "dict | None" = None, previous: "dict | None" = None,
            details_url: "str | None" = None,
            change: "dict | None" = None, carried: "list | None" = None,
            first_round: "bool | None" = True, changed_under: "int | None" = None,
            changed: "list | None" = None, on_file: "set | None" = None) -> str:
    # `report["models"]` IS DELIBERATELY NOT READ HERE. The cost line used to name the
    # provider and the model id, and a reader deciding whether to merge never asked: the
    # name changes whenever the seat moves, and it tells every reviewed repository which
    # vendor sits behind this product. It is not lost — `usage.json` records it per stage
    # and `reviews.usage` stores the whole artifact, which is where the per-stage figures
    # already went for the same reason.
    # Pinned by `test_the_MODEL_ID_never_reaches_the_reader`.

    # THE ROWS, THE EARLIER ONES STILL OPEN, THE CHANGED ONES AND WHETHER THIS IS A LATER ROUND: `_round_rows`, the
    # derivation the redrawn comment reads too (`page.render`).
    rows, earlier, changed_rows, later = _round_rows(diagnostics, diagram, titles, carried, repo, pr, first_round,
                                                     previous, changed, on_file)
    # NOTHING THE REPOSITORY CHECK REFUTED ARRIVES HERE: the engine takes it off the published list (`review._assemble`),
    # so it has no row, no count and no section of its own — the fold that listed it from 2026-10-15 went with that
    # decision, and a review whose every finding was refuted reads as one that posted nothing.
    # 🔴 THE COUNTS STILL COUNT EVERYTHING. What moves is where a finding is READ, not
    # how many there are — a heading that shrank with the transport would tell
    # the reader a different review happened.
    #
    # `None` MEANS THE QUESTION WAS NEVER ASKED, which is every CLI run and every review
    # whose findings all stayed here; the surface must not change shape for it.
    #
    # 🔴 POSITIONS, NOT IDS, AND THE ID IS WHY. `learn/outcome.finding_fingerprint` hashes
    # file + the FIRST content line of the anchor + category, so two findings on two
    # `@Test` methods of one file share one id — 89 of 2200 stored reviews, 4.05%. This
    # subtraction is by MEMBERSHIP, so a shared id dropped the twin that never got a
    # comment along with the one that did: the finding left the diff, left this section,
    # and stayed in the verdict count above it. `_finding_rows` emits one row per
    # diagnostic, in order, and skips none, so the index of a row IS the diagnostic the
    # caller placed — unique where the id is not.
    listed = rows if inline_placed is None else [
        r for i, r in enumerate(rows) if i not in inline_placed]

    # THE HEADING ANSWERS THE WHOLE QUESTION — is there a problem, and how many; the footer carries what it
    # cost and how long (K3). "findings", not "comments posted": this comment IS the posting now, but the
    # count is still what the engine published rather than what any transport accepted.
    # THE HEAD RIDES BESIDE THE MARKER, and `MARKER` stays whole so `is_ours` still
    # matches. `sha_marker` says why the guard cannot read the printed footer instead.
    # AND WHICH REVIEW OF THAT HEAD, when it is the second (`upgrade_marker`).
    out = [MARKER + sha_marker(sha) + upgrade_marker(report.get("upgrade"))]

    # 🔴 THE BAND UNDER THE VERDICT IS GONE, 2026-10-08 (the comment from scratch, K1 and K2). It said how many
    # changed files reached a lens with their content and how the funnel ran — "1 / 70 read with content ⚠️ ·
    # 14 / 17 agents → 4 raw → 4 verified → 4 published" — and on a large pull request it grew a second yellow
    # box naming sixty files. A reader could act on none of it, two of its numbers were ours ("verified"
    # counted what verification REFUTED as well, and "/ 17" changed from review to review), and it was the
    # most visible part of a review that blocked nothing. The numbers are not lost: the manifest's
    # funnel and `reviews.usage` keep every one, and the console's review page is where a reader who wants
    # them goes (K13). What still reaches the pull request is what changes what the verdict MEANS: a review
    # that is not whole says so under its heading (`verdict_head`), and "no findings" over files read by
    # their diff alone says that in one sentence (`_summary_section`).

    # WHAT THIS COMMENT'S OWN CALLS COST, folded into the same bill. The summary and the
    # translations are model calls made AFTER `usage.json` is written, so the cost used to
    # leave them out and publish a total that looked complete — `CLAUDE.md` refuses exactly
    # that shape for a missing vendor, and a tool omitting itself is the same defect.
    # `None` where it is unknown, never `0`.
    own_dollars = (diagram or {}).get("dollars")

    # WHAT IT COST AND HOW LONG IT TOOK, as the footer's second part (2026-10-08, K3). It was a line of its
    # own with a third part, the model-call count, and that part left the pull request: a reader cannot act
    # on "3 model calls" beside fourteen agents, and the count never included the titles and suggestion
    # patches the price pays for. `usage.json` and `reviews.usage` keep every per-stage figure, for the
    # people those numbers were ever for, and the console's review page is where a reader who wants them
    # goes.
    #
    # `_money` STILL REFUSES TO INVENT A TOTAL. A vendor that could not price itself makes the sum incomplete
    # by exactly its share, and the function says so rather than adding up what it has.
    # WHICH PRODUCT, AND THE ULTRA LINE WHEN IT NEEDS SAYING: `_priced` and `_particulars`.
    priced = _priced(report, own_dollars)
    detail = _particulars(report)

    if top and top.get("path") and len(rows) > 1:
        for row in rows:
            if row["path"] == top.get("path") and (
                    not top.get("line") or row.get("line") == top.get("line")):
                row["top"] = True
                break

    # ORDER, top to bottom, and each position is an argument (2026-10-08):
    #   verdict     the heading — how many open, how bad — and what changes its meaning
    #   index       one row per open finding, linked to its line or its thread: this round's, tagged new on a later
    #               round, and the earlier ones still open (2026-10-14, K1a)
    #   last round  on a later round, what it read and what it found and changed, in one line
    #   held        the findings the repository turned down with a 👎 before, and the way back
    #   findings    the ones no line could carry, as prose
    #   change line what the review took the change to be, and the picture of what it touches: both open under the
    #               verdict when nothing else is; otherwise the picture open under the findings and the line in
    #               a closed fold after it
    #   particulars the balance or the product when either needs saying
    #   fold        the prompt for an assistant, closed
    #   footer      which commit, what it cost, how long, the tier, where the details are, the commands
    #
    # 🔴 THE HEADING COUNTS EVERY OPEN FINDING, the earlier ones included, so it agrees with the table under it (K1a).
    # It counted this round alone while the earlier ones stood on a row of their own, and the inline review block's
    # body repeated it; that body is a fact about its round now (`handler._review_body`), so nothing else has to
    # stay equal to this. A clean later round with an earlier finding still open is therefore not green: the last-
    # round line under the table says the round itself found nothing.
    opened = rows + earlier
    head = _summary_section(diagram, opened, n_comments, report, details_url=details_url)
    held: list[str] = []
    # WHAT THE REPOSITORY TURNED DOWN BEFORE draws its own line: the reader finds the reason, and the finding itself, on
    # the console (`handler._hold_declined_before`). A 👎 given on THIS
    # pull request — on a comment a move deleted — is a line of its own, with no way back to link (`_declined_here`).
    declined = _declined_count(report)
    if declined:
        here = _declined_here(report, declined)
        if declined - here:
            held += [_declined_line(declined - here, report), ""]
        if here:
            held += [t("w.declined_here", n=here), ""]
    # 🔴 NO FOLD OF THE FINDINGS THIS REVIEW DID NOT PUBLISH: on the pull request they distract the reader. Nothing
    # here names them or counts them: the one line left of what was held is the 👎 line above, which says why a 👎'd
    # finding is not posted again.
    # THE CHANGE LINE AND THE PICTURE OF WHAT IT TOUCHES: both under the verdict, open, when the review has nothing
    # else to say. When it does, a reader with findings came for those (2026-10-12, C5), so both stand after them —
    # and there they part. 🔴 THE PICTURE STAYS OPEN. Until 2026-10-14 the two shared one closed fold titled for
    # both, and once the picture was drawn inside it and a reader did not see it. So the picture stands open right
    # after the findings, named by its bold line as it is under the verdict, and the line alone keeps the fold,
    # after the picture (`_change_fold`).
    nothing_posted = not rows and not n_comments
    # 🔴 AND AN EARLIER FINDING STILL OPEN IS SOMETHING ELSE TO SAY. Its row once stood below the open line and
    # picture, so a clean round with an earlier finding still open read: green heading, "nothing needing a comment",
    # the change sentence, a diagram — and only then "🔴 legal.py:244 is still open", the last thing above the
    # footer. The rows are computed ONCE (`earlier`), and a row that draws takes the line and the picture to where
    # they go on every review that has something to say: verdict, the table, the picture, the line's closed fold,
    # the footer. A round with no row to draw is the open form exactly as it was.
    # 🔴 AND ONLY ON A FIRST ROUND (2026-10-13). A later round draws the line and the picture too —
    # current, into the pull request's one living summary — and never in the form under the verdict, whether or
    # not it found anything: the reader has seen that once, and a later round is read for what changed. That
    # decision folded the picture as well; the one above (2026-10-14) supersedes it for the picture, which stands
    # open after the findings on a later round too, and the line keeps its fold. `is True`: a round nobody could
    # count (`None`) is not a first one.
    open_form = first_round is True and nothing_posted and not earlier
    line = _change_line(change)
    picture = _touch_section(touch, rows)
    # THE LAST-ROUND LINE, ON A LATER ROUND, UNDER THE TABLE — and only where it says something the heading does not:
    # with nothing open and no earlier finding's lines changed, the heading's own "No new findings" and the sentence
    # under it already are that line.
    last = (_last_round_line(rows, sha=sha, changed_under=changed_under)
            if later and (opened or _positive_count(changed_under)) else [])
    out += (head
            + (line + picture if open_form else [])
            + _inline_note(rows, listed, repo=repo, pr=pr, sha=sha, earlier=earlier, changed=changed_rows)
            + last
            + held
            + _findings_section(listed, repo, sha)
            + ([] if open_form else picture + _change_fold(line))
            + _reading_section(diagram)
            + detail)
    # THE FOOTER CARRIES NO CALIBRATION SENTENCE, and this is the SECOND removal from this
    # spot. It once printed precision 0.547, recall 0.537 and a Wilson interval — the
    # measurement record talking to its author. Those went, and the CLAIM they surrounded
    # stayed ("suggestions, not gates — about one in ten is wrong"), on the argument that a
    # bot which does not say what it is worth is trusted more than it has earned.
    #
    # THE CLAIM IS NOW REMOVED TOO, BY DECISION, and the reason it survived is recorded
    # beside the reason it did not. `CLAUDE.md`'s rule is that the reviewer must never GATE
    # a merge — a rule about what this tool may DO, never about what it must PRINT — so the
    # printing obligation was an interpretation layered on the rule rather than the rule.
    # Nothing about the gate changes: no workflow fails on a finding, and the summary's own
    # verdict sentence stays advice a reader can decline ("worth a read before merging").
    # What is given up is the DISCLOSURE, and the trade is a reader who is not handed an
    # error rate they did not ask for against one who over-trusts a list.
    #
    # It is asserted as an ABSENCE, the same way the benchmark figures are, because that is
    # how a disclaimer comes back: one defensible line at a time.
    # THE FOOTER IS THE PARTICULARS AND NOTHING ELSE (2026-10-08, the comment from scratch; `_footer` carries the
    # argument). Before that it was empty, and it had emptied in three steps rather than one — the rule above it
    # went with the last of them, because a horizontal rule introducing nothing is worse than the line it used
    # to introduce.
    #
    # FIRST the benchmark apparatus (precision, recall, a Wilson interval) — the
    # measurement record talking to its author. THEN the calibration claim that had survived that cut. THEN the
    # tool's own name beside a run id: the name existed because this comment once posted as
    # `github-actions[bot]`, the identity every workflow shares; today the GitHub App's NAME AND AVATAR are the
    # comment's author, which is how both leaders do it. `review_id` went for a different reason: nothing READ
    # it from the page, so on a pull request it was maintainer plumbing wearing the same clothes as the figures
    # this surface refuses. What the footer carries now is not self-description: the commit reviewed, what it
    # cost and how long, the tier, and where the details and the re-review command are. The product's NAME
    # appears only where it tells two reviews of one commit apart ("diffox ultra" before a price) or in the
    # command that buys the other one.
    #
    # AND NO SYNTAX TABLE, the oldest of these absences. It taught the reader to COMPOSE `/fp <id>`, which is a
    # demand; the typed verdicts left the product on 2026-09-05, and the reaction under each finding is the
    # invitation that replaced them. Plumbing the reader has to type is a design failure.
    #
    # NO ASK, EITHER. A one-line "was this review useful? 👍 / 👎" stood here from late August (`schema.sql`
    # dates its reader 2026-08-28) and left on 2026-10-08 (K4): a reaction lands on the COMMENT, so a thumb on
    # this one named the review and no finding, steered no agent, and a finding inside the summary was never
    # answerable through it. The ask is under each finding (`f.thumbs`), where a reaction teaches the agent
    # behind it.
    #
    # LAST, AND THEREFORE THE FIRST THING `_bounded` DROPS. That is the right casualty order and not an
    # oversight: on a comment long enough to be cut, the alternative is losing a finding. The harvester does
    # not depend on the line being visible — it reads reactions on the comment ids it recorded — so a
    # truncated comment loses the particulars and not the signal.
    # THE PROMPT FOLD BEFORE THE FOOTER AND AFTER EVERYTHING ELSE. `_bounded` cuts from the end, so the casualty
    # order on a long comment is: the footer, then the prompt, then a finding. Losing a finding is the one
    # outcome worth arranging the others around.
    # THIS ROUND'S FINDINGS ONLY, though the table above lists the earlier ones too (2026-10-14). The prompt is
    # assembled from what a finding SAYS — its claim, its scenario, its fix — and an earlier finding's words are on
    # its comment and nowhere else (`schema.sql`: a published finding stores no prose); the table has its first
    # line and nothing more. Each earlier comment carries its own prompt fold for that one finding
    # (`inline.finding_comment`), which is where its whole text already is.
    out += _ai_prompt(rows)
    # 🔴 A BLANK LINE FIRST, AND WITHOUT IT THE FOOTER'S BACKTICKS PRINTED RAW. Directly under `</details>`
    # the `<sub>` line is part of the fold's HTML block, which GitHub does not parse as markdown — so on every
    # review that had findings the reader saw "`05af8dc` incelendi" with its ticks (`POST /markdown`, 2026-10-08).
    out += ["", _footer(sha=sha, priced=priced, mention=mention, details_url=details_url,
                        ultra_hint=report.get("ultra_hint") is True, since=read_since(report))]
    return _bounded("\n".join(out))


def _footer(*, sha: "str | None", priced: "str | None", mention: "str | None",
            details_url: "str | None" = None, ultra_hint: bool = False, since: "str | None" = None) -> str:
    """The last line: what the review cost and how long it took, which commit it read, where the details are, and how to
    run it again.

    NO LEVEL AND NO SETTINGS LINK SINCE 2026-10-27: the level left the product, and the link stood in for it where a
    review recorded none.

    THE PARTICULARS AND NOTHING ELSE (2026-10-08, the comment from scratch). The sha, the re-review command and
    the settings link are what every reviewer on a public pull request closes with (read on 2026-09-04 across
    eleven live comments); the price and the time joined them from their own line (K3); the tier is new (K2),
    and links to the console's overview where it is chosen; "details" links to this review's own console page,
    where the numbers that left the pull request are kept (K13). The ask that opened this line went (K4): the
    inline findings ask, where a reaction teaches the agent behind them.

    ONE `<sub>`, and it may name the product: "diffox ultra" before a price, or the command that buys it.
    `test_the_comment_carries_no_signature_and_no_run_id` reads this line as the one small-text line that may,
    because it is the line that does the work rather than a signature.

    THE MENTION IS INSIDE BACKTICKS, and a code span is not a mention: `webhook._mentions_us` reads only the
    commenter's own words, so neither this footer nor a reader's "Quote reply" of it asks for a review. The
    backticks render only because a blank line comes before this line (`_render`).

    EACH PART IS OPTIONAL and absent means unknown: the CLI has no mention and no console, and a footer that
    named a page nobody can reach would be the invented artifact `CLAUDE.md` refuses.
    """
    parts: "list[str]" = []
    # 🔴 THE PRICE AND THE TIME LEAD, AND THEY ARE THE ONE BOLD THING HERE (2026-10-11). They were the second and
    # third of seven parts in a line GitHub draws at 75%, and a reader who knew they were there could not
    # find them. What a review cost is the one figure on this surface the customer pays, so it opens the line;
    # the commit, which only says which push this is about, follows it. BOLD RENDERS HERE for the reason the
    # backticks do: a blank line stands before this line (`_render`), so it is a paragraph and not part of the
    # fold's HTML block.
    if priced:
        parts.append(f"**{priced}**")
    if sha and since:
        # THE RANGE, IN GIT'S OWN TWO DOTS: a later round read the commits after `since`, and this is where
        # every such round says so — the one with findings as well as the clean one (`read_since`).
        parts.append(t("x.reviewed_since", base=md_code(since[:7], limit=40), sha=md_code(sha[:7], limit=40)))
    elif sha:
        parts.append(t("x.reviewed", sha=md_code(sha[:7], limit=40)))
    if details_url:
        parts.append(f'<a href="{html.escape(details_url, quote=True)}">{t("x.details")}</a>')
    if mention:
        parts.append(t("x.rereview", mention=md_code(mention, limit=80)))
    if mention and ultra_hint:
        # THE COMMAND THAT BUYS THE OTHER PRODUCT, ONLY WHERE IT CAN BE ASKED FOR AND WOULD CHANGE ANYTHING
        # (the hosted service decides).
        parts.append(t("x.ultra_hint", mention=md_code(mention, limit=80)))
    return f"<sub>{' · '.join(parts)}</sub>"


def render(report: dict, n_comments: int, top: dict | None = None,
           diagnostics: list | None = None, repo: str | None = None,
           sha: str | None = None, touch: dict | None = None,
           diagram: dict | None = None, lang: str | None = None,
           inline_placed: "set | None" = None, mention: "str | None" = None,
           settings_url: "str | None" = None, pr: "int | None" = None,
           titles: "dict | None" = None, previous: "dict | None" = None,
           details_url: "str | None" = None,
           change: "dict | None" = None, carried: "list | None" = None,
           first_round: "bool | None" = True, changed_under: "int | None" = None,
           changed: "list | None" = None, inline_on_file: "set | None" = None) -> str:
    """One comment body, in ONE language.

    `inline_on_file` is the positions of `diagnostics` whose thread stands on its FILE and not on a line
    (`handler._inline_comments`): their rows link to the file on the Files tab, where that thread is drawn.

    `first_round` is whether this is the pull request's first published review (`True`, `False`, `None` unknown): the
    line and the picture stand open under the verdict only on a clean first review; on every other the picture stands
    open after the findings and the line is folded behind it. `True` by default, because a caller with no rounds —
    every CLI run (`diffox review`) — renders a first review; the hosted service passes its own resolved answer. A
    later round also tags its own rows new and says in one line under the table what it read, found and changed.

    `carried` is the earlier findings still open (`handler._still_open`), listed in the table beside this round's
    and counted in the heading; `changed_under` is how many earlier findings this round changed the lines of
    (`handler._changed_under`). Both `None` when that could not be told, and for every caller with no rounds.
    `changed` is those findings themselves (`handler._changed_rows`), drawn as a struck row each — handed only for a
    review block's body (one-review-block, B1 item 4), so every other surface draws exactly what it drew before.

    THE LANGUAGE IS BOUND HERE AND NOWHERE ELSE. `lang` is the installation's choice; the
    environment answers when there is no installation to ask, which is every CLI run. What
    this replaced was `t` reaching for the process environment separately on each of its 33
    call sites — and the process that renders a hosted review is the worker, which never
    carried the variable. Bound once, the thirty-three cannot disagree with each other or
    with the engine that produced the findings they wrap.
    """
    with i18n.speaking(lang):
        return _render(report, n_comments, top, diagnostics, repo, sha, touch,
                       diagram, inline_placed, mention, settings_url, pr, titles, previous,
                       details_url, change, carried, first_round, changed_under, changed,
                       inline_on_file)
