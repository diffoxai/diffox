"""The comment's own words, in every language the surface ships in.

WHY A TABLE AND NOT A TRANSLATION CALL. Every string here is fixed text this project
writes — headings, units, the calibration sentence — so translating it at runtime would
pay a model to reproduce a constant, and a model that paraphrases a constant differently
on two runs makes the surface unstable. What a model IS asked for is the prose it already
generates (the summary, the diagram labels, and the findings' own words), and that is
handled where those are produced, not here.

THE KEY SETS MUST MATCH EXACTLY, and a test asserts it. A missing key would fall through
to English and ship a half-translated comment that reads as a bug in the product rather
than a gap in a table — the same reason `funnel` distinguishes "nothing was wrong" from
"the stage never ran": a silent fallback is a record of the wrong thing.

TURKISH IS THE DEFAULT BECAUSE IT WAS ASKED FOR, and it is only the default: a hosted
review speaks the language its INSTALLATION chose, which `render` resolves once and binds
for the whole render through `speaking`. `PROOFREAD_LANG` remains the seam for a CLI run,
where there is no installation to ask.

🔴 WHY THE ACTIVE LANGUAGE IS A CONTEXT VARIABLE AND NOT A PARAMETER. It used to be
neither: `lang()` read the process environment, and the process doing the rendering is the
WORKER, whose environment never carried the variable — `engine_env` exports it to the
engine SUBPROCESS. So the findings arrived in the installation's language and the headings
around them arrived in Turkish, and the two halves of one comment disagreed. Threading a
code through the eight helpers that call `t` would fix today's callers and quietly reopen
the same hole the first time a ninth helper forgot the argument; the failure would again be
a half-translated comment rather than an error. Bound once at the top, a helper cannot
forget it.
"""
from __future__ import annotations

import contextlib
import contextvars

from diffox import naming

DEFAULT = "tr"

_EN: dict[str, str] = {
    # headings
    "h.findings": "### 🔎 Findings",
    # The one-line remains of a superseded review. `{what}` is the old comment's own
    # verdict sentence when it can be recovered and empty when it cannot, so this string
    # has to read correctly both ways — hence the leading separator lives inside `{what}`
    # rather than here.
    "h.reading": "### 🧠 What the model reads this change as",
    # summary section
    "s.advice_blocking": "worth a read before merging",
    # map table
    # findings
    "d.no_findings": "no findings",
    "d.no_new_findings": "no new findings",
    "d.none_posted": "no findings posted",
    "d.no_artifact": "review produced no findings artifact",
    #: THE MERGE BOX COUNTS IN THE CLASS'S OWN WORDS, the badge's (`x.sev_*`): one word for a class everywhere ("kritik",
    #: not "ciddi"; `review_description` says why no word here may imply a gate, and none of these does).
    #: `{n}` alone, so `t()` fills `{s}` from it and the warning takes a real plural.
    "d.serious": "{n} critical",
    "d.minor": "{n} warning{s}",
    #: THE MERGE BOX COUNTS A SUGGESTION APART FROM A MINOR FINDING (2026-10-21), in the heading's words: `INFO` is `öneri`
    #: on the finding, in the heading and here (`review_description`).
    "d.suggestion": "{n} suggestion{s}",
    "d.files": "{n} file{s}",
    "d.reviewing": "reviewing…",
    #: THE HEAD MOVED DURING THE REVIEW. Its sibling said "and the run is charged" while diffox charged; it left with the
    #: charge (cleanup 8d of the own-key program), and this form — an own-key account's since step 6 — is the only one.
    "d.moved_own_key": "a newer commit arrived during the review; nothing posted",
    #: THE NOTE ON A PULL REQUEST WHOSE REVIEW RAN ON THE ACCOUNT'S OWN ANTHROPIC KEY AND ANTHROPIC REFUSED IT
    #: (`summary.key_note_body`, 2026-11-25): the key itself (`k.refused_*`), or its organisation's credit (`k.no_credit_*`).
    "k.refused_title": "Not reviewed — your Anthropic key was not accepted",
    "k.refused_why": ("This account's reviews run on the Anthropic key you saved in Settings, and Anthropic did not "
                      "accept that key. Check the key in your Anthropic console; if you need to, save a new one from "
                      "the Anthropic key card in Settings."),
    "k.no_credit_title": "Not reviewed — your Anthropic account is out of credit",
    "k.no_credit_why": ("This account's reviews run on the Anthropic key you saved in Settings, and Anthropic "
                        "reported that this key's account has no credit left. Check your credit in your Anthropic "
                        "console; to use another key, save it from the Anthropic key card in Settings."),
    #: EVERY `_own_key` FORM IS ITS SIBLING WITHOUT THE MONEY CLAUSE (step 6 of the own-key program). The siblings left
    #: with the charge (cleanup 8d of the own-key program), so each form here is the only
    #: one, and keeps its key so that no table's key moved.
    "d.moved_free_own_key": "a newer commit arrived before the review started; nothing posted",
    "d.moved_title": "A newer commit arrived while this review ran",
    "d.moved_why": ("Because a newer commit arrived, this review was not published: its findings would describe a "
                    "commit that is no longer the latest."),
    "d.moved_next": "The newer commit is queued on its own, and what happens to it is said separately.",
    "d.capped": "not reviewed — the day's cap of {n} runs is spent",
    #: NO EXCEPTION TEXT, EVER. An unvetted message may carry a DSN with a password,
    #: which is why `worker._describe` stores the class name alone. The journal is
    #: where the cause lives; this is what a customer is shown.
    "d.failed": "not reviewed — something went wrong on our side",
    "d.nothing": "nothing to review — the diff is empty",
    #: A SEPARATE SENTENCE AND NOT `{period}`. "come back tomorrow" and "come back
    #: Monday" are different instructions, and a caller that interpolated the window
    #: into one string would translate the noun out of its own grammar.
    "d.capped_week": "not reviewed — the week's cap of {n} runs is spent",
    # 🔴 THE HANDLE IS A PARAMETER AND NEVER A LITERAL. This line read
    # `say @vipuna to review` for a day after the App was renamed, while
    # `webhook._mentions_us` matched on the handle DERIVED from `GET /app` — so the only
    # way out of an auto-paused pull request was an instruction that did not work.
    # Two spellings of one fact with nothing comparing them; the caller passes the same
    # value the matcher uses.
    "d.paused": "paused after {n} commit{s} · say {mention} to review",
    # WHEN IT COULD NOT BE DERIVED, and a wrong handle is worse than none.
    "d.paused_anon": "paused after {n} commit{s} · mention this app to review",
    #: A CEILING OF ZERO, WHICH IS NOT A PAUSE AFTER ANYTHING. `pr_review_cap = 0` is an
    #: installation that asked for no automatic review; "paused after 0 commits" would
    #: report a count nobody took. Same exit as the pause — the mention is not bounded by
    #: that ceiling — and the same rule about the handle being passed, never spelled.
    "d.auto_off": "automatic review is off · say {mention} to review",
    "d.auto_off_anon": "automatic review is off · mention this app to review",
    "d.branch_skip": "pull requests into {branch} are not reviewed on their own · say {mention} to review",
    "d.branch_skip_anon": "pull requests into {branch} are not reviewed on their own · mention this app to review",
    "d.no_key": "not reviewed yet · add your Anthropic key to start",
    #: THE BASE BRANCH CHANGED UNDER A REVIEWED HEAD (`states.KIND_BASE_CHANGED`): the row stays `success` — this bot
    #: never gates a merge — and says the review was made against the previous base. The Turkish is the approved text;
    #: the others say the same thing in their own words, within GitHub's 140 characters.
    "d.base_changed": ("Base branch changed; this review was made against the previous base. The pull request will be "
                       "reviewed again on the next push."),
    #: THE SAME ROW WITHOUT ITS THIRD CLAUSE, WHERE THAT CLAUSE IS KNOWN NOT TO BE SO: Manual mode,
    #: a pull request past its automatic pause, a draft, a dependency bot's (`handler._base_changed_line`). Every
    #: language's is its `d.base_changed` cut at the end of the first sentence, with no word of its own.
    "d.base_changed_short": "Base branch changed; this review was made against the previous base.",
    "p.working": "🔍 Reviewing{sha}…",
    "p.hello_key": ("👋 {product} is installed here and you're on the waiting list: we enable accounts by hand, "
                    "usually within a day. This pull request is queued and will be reviewed once yours is. See "
                    "the status at {url}. Reviews run on your own Anthropic key; you can add it at the same "
                    "address."),
    "f.suggestion": "**Suggested change** — commits as you, on this branch.",
    "f.no_claim": "(no claim)",
    # touch graph
    # THE CAPTION SAYS WHO USES WHAT, AND IN THAT ORDER (2026-11-04: readers found "reaches 2 of its 10 changed
    # source files ... the picture shows 2 of them: 6 references from 3 outside files" convoluted). `{reached}`
    # is the changed files used from outside, which is not `{hit}`, the ones that got a box: the picture's caps
    # leave some out, so the number drawn has its own sentence (`t.drawn`), printed only when it is smaller.
    # The count of changed source files asked about is not printed: no reader could find it on the page.
    "t.reaches": ("Used outside this pull request: {reached} of its changed files, by {froms} file{fs} in "
                  "{sites} place{ss}. Arrows point from the user to the used file; their labels name what "
                  "is used."),
    "t.drawn": "The picture shows the {hit} most used.",
    # WHAT WAS LOOKED FOR, NOT WHAT IS TRUE OF THE CODE. A row is an import whenever no `name(` was found on
    # a line of code with its strings stripped — so a call inside an f-string or a template literal, a JSX
    # element, a decorator, a subclass, a reference handed on is drawn dashed. This said such an import
    # "never calls the changed code", and of 68 dashed arrows over this repository's `src/` two were calls.
    "t.dashed": "A dashed arrow is an import with no direct call found ({n} of {total}).",
    # the model's reading
    "r.caption": ("*Drawn from the diff by `{model}` — a reading, not a queried fact. The "
                  "arrows in **What this touches** are call sites; these are not.*"),
    "r.the_model": "the model",
    # cost
    "c.not_metered": "not metered",
    "c.ultra_off": "diffox ultra is unavailable right now, so this review ran on diffox.",
    "c.not_priced": "not priced — {note}",
    "c.secs": "{s:.0f}s",
    "c.mins": "{m}m {s:02d}s",
    # footer
    "x.untranslated": ("*This finding is shown in the language the reviewer produced it "
                       "in — translation was unavailable for this run.*"),
    # THE REVIEW ASKS NOTHING (2026-10-08, the comment from scratch, K4). "Was this review
    # useful? 👍 / 👎" opened this footer until then: a reaction on the summary names the
    # review and no agent, so it steered no dial, and a finding inside the summary was never
    # answerable through it either — a thumb on the review is not a thumb on one of them.
    # The ask is under each finding (`f.thumbs`).
    "x.reviewed": "reviewed `{sha}`",
    "x.reviewed_since": "reviewed `{base}..{sha}`",
    "x.rereview": "re-review: `{mention} review`",
    "x.ultra_hint": "diffox ultra: `{mention} ultra review`",
    "x.settings": "settings",
    "v.head_minor": "{n} warning{s} · nothing critical",
    "v.head_blocking_only": "{n} critical finding{s}",
    "v.head_blocking_and_minor": "{b} critical · {m} warning(s)",
    #: THE HEADING COUNTS A SUGGESTION APART FROM A MINOR FINDING, and leaves a part out when it is zero — seven shapes,
    #: one key each, because a language cannot agree a number with a word it composes at run time. A review of
    #: warnings only reads `v.head_minor`. Each language takes the plural idiom of its own siblings, French and Spanish
    #: `{s}` beside one count and `(s)` beside several, as `v.head_minor` and `v.head_blocking_and_minor` do.
    #:
    #: THE CLASS WORDS ARE CRITICAL · WARNING · SUGGESTION, lower case inside a count. A warning is a
    #: noun that takes a plural, which `minor` never needed: where the count is `{n}` the slot `t()` fills from it gives the
    #: real one, and beside another count — `{m}`, which no plural slot follows — the heading says `warning(s)` until these
    #: keys get a slot of their own. The key names keep their old words on purpose.
    "v.head_suggestion": "{n} suggestion{s} · nothing critical",
    "v.head_minor_and_suggestion": "{m} warning(s) · {o} suggestion{s} · nothing critical",
    "v.head_blocking_and_suggestion": "{b} critical · {o} suggestion{s}",
    "v.head_blocking_minor_and_suggestion": "{b} critical · {m} warning(s) · {o} suggestion{s}",
    "v.head_held": "No findings posted",
    "v.head_unknown": "{n} finding{s} published",
    "s.clean": "Nothing in this change needed a comment.",
    "s.clean_since": "Nothing in the changes since the last review needed a comment.",
    "s.no_severities_why": "Severities were not available to this render, so nothing here ranks them.",
    #: THE SETTINGS THE ENGINES BEFORE TODAY'S WERE MEASURED AT, in the words they were measured under. No pull request names
    #: a level since 2026-10-27; the architecture post's measured table reads these.
    "x.tier_high": "High",
    "x.tier_medium": "Medium",
    "x.tier_low": "Low",
    # THE CHANGE LINE (2026-10-12): the word in front of the engine's own sentence about the change, the title of
    # the fold that holds it under a review's findings, and the two forms of the line itself. `chore` is also the
    # engine's fallback for a type it did not recognise, and gets no word.
    #
    # THE LINE SAYS WHOSE ACCOUNT IT IS WHEN IT IS THE AUTHOR'S (`c.line_typed`, and `c.line_plain` for a change with no
    # type word). The engine's sentence is written from the pull request's title, description and commit messages and
    # never from the diff, so it is the author's description, summarised; printed bare under "No findings" it read as what
    # the review had established. The same rule `r.caption` follows: a model's reading is labelled as a reading. A sentence
    # written from the code has its own pair (`c.line_typed_code`, `c.line_plain_code`, below) and no such attribution.
    "c.type_bugfix": "Bug fix",
    "c.type_feature": "New feature",
    "c.type_refactor": "Refactor",
    "c.type_migration": "Migration",
    "c.type_performance": "Performance",
    "c.type_security": "Security",
    "c.type_docs": "Documentation",
    "c.type_test": "Tests",
    #: THE TEN CATEGORIES A LITE FINDING'S BADGE NAMES (`look/tools.SCHEMA`, E7), in the reader's language, where a lens
    #: finding's badge names its agent. Plain words: no emoji, nothing a `**` could close.
    "c.correctness": "correctness",
    "c.reliability": "reliability",
    "c.security": "security",
    "c.performance": "performance",
    "c.api": "API",
    "c.tests": "tests",
    "c.documentation": "documentation",
    "c.maintainability": "maintainability",
    "c.dependencies": "dependencies",
    "c.accessibility": "accessibility",
    "c.fold": "What changes",
    "c.fold_touch": "What this touches",
    "t.more": "And {n} more outside file{s}, not drawn.",
    "c.line_typed": "**{kind}**, as the author describes it: {sentence}",
    "c.line_plain": "As the author describes it: {sentence}",
    #: THE SAME LINE WHEN THE SENTENCE WAS WRITTEN FROM THE CODE (`change_line.BASIS_CODE`): no attribution, because it is the
    #: product's own reading and not the author's account. The same two forms and the same type words. THE FINAL WORDING
    #: IS CHOSEN SEPARATELY, which is why these are two keys of their own and the author-attributed pair above stays
    #: for the engine's sentence a review falls back to.
    "c.line_typed_code": "**{kind}** · {sentence}",
    "c.line_plain_code": "{sentence}",
    "x.details": "details",
    #: WHAT A LATER ROUND APPENDS TO AN EARLIER FINDING WHOSE LINES CHANGED, as the last line of that finding's own
    #: comment, under its text. It never says "fixed": diffox knows only that the lines changed.
    "x.changed_since": "These lines changed in `{sha}`.",
    "x.gone_since": "This file is gone at `{sha}`.",
    #: 🔴 THE ONE ASK ON THE PULL REQUEST, and the one that was always read. A reaction
    #: belongs to a COMMENT — a platform fact rather than a choice — so a thumb here means
    #: this finding; the outcome loop wants it, because "was this finding right" is the
    #: label it files. The ask and its reader ship together: a surface that asks for a
    #: signal nobody collects cannot tell "nobody reacted" from "we never looked".
    #:
    #: 🔴 THE PERSONAL CLAIM IS A DECISION, TAKEN WITH THE
    #: MEASUREMENT IN VIEW AND A FEATURE IN FRONT OF IT. Per-repository adaptation of the
    #: LENSES was measured and lost (adapted 0.445 against static 0.515).
    #: What was decided is different: a per-installation dial moved by that
    #: installation's own 👍/👎 — and on 2026-09-23 the claim moved here alone, because the
    #: votes that steer are these. The dial left on 2026-11-06; what a thumb here still
    #: steers is the repository's own record: a finding it turned down is not posted there
    #: again (`handler._hold_declined_before`).
    #:
    #: SHORT, because chrome is paid PER FINDING here. The measured problem of this
    #: surface was that 64% of the body was not a finding, and a nudge under every one of
    #: them is that defect arriving in instalments.
    "f.thumbs": "Was this useful? 👍 / 👎 — diffox gets to know you and your repo better.",
    # 🔴 THE LABELS ARE OURS, SO THEY ARE OURS TO TRANSLATE. On the route that translated
    # the whole rendered message these travelled inside it and came back in the reader's
    # language for free. Assembling from fields is what made them a decision — and the
    # first hosted comment built that way shipped Turkish findings under an English
    # `Quoted from the file, verbatim:`. Seen in a live comment; no test was looking.
    #
    # `harness/report._message` keeps its own English literals: that surface is the
    # benchmark contract, and every published number describes what it emits.
    # 🔑 THE SHIELD AND THE WAY OUT GO INSIDE THE FENCE, which is the whole reason these
    # are strings and not prose around the block. A reader copies the FENCE CONTENTS into
    # an assistant; a caution printed outside stays on the page and reaches nobody.
    # And the exit instruction is the other half: measured user-facing wrongness is
    # 10.2% (Wilson 95% CI [6.2%, 16.4%]), so paving the shortcut INTO the code
    # without paving the way back out makes one finding in ten worse.
    # THE SURFACE'S OWN SEVERITY WORDS, not a second vocabulary. The badge (`x.sev_*`), the
    # heading (`v.head_*`) and the merge box (`d.serious`, `d.minor`, `d.suggestion`) say one
    # word per class — Critical, Warning, Suggestion since 2026-10-23 — so a badge with a word
    # of its own, or the engine's `high`, would put two severity languages on one comment
    # about one finding. The three COLOURS carry the gradation the emoji used to.
    # WHERE THE FINDINGS WENT. Without it a summary whose findings are all inline reads
    # as a review that found nothing — the silence this repository refuses everywhere.
    #: 🔑 A COLUMN HEADER IS A NOUN IN EVERY LANGUAGE BUT THIS ONE. English tolerates a
    #: bare interrogative over a table — "where" and "what" read as headings — and Turkish,
    #: German, French and Spanish do not: `nerede` / `ne` over two columns reads as a
    #: question somebody forgot to finish, reported from a rendered comment. Each table
    #: names the thing in the column instead (`konum` / `bulgu`), which is what those
    #: languages put there. `test_i18n` refuses a bare question word in the four.
    "x.index_where": "where",
    "x.index_what": "what",
    "s.no_findings_lead": "No findings",
    "s.no_new_findings_lead": "No new findings",
    "s.nf_unknown_no_agents": "no record of the reading was kept, so this cannot be told apart from a review that never looked.",
    "s.superseded": "Earlier review — a newer summary replaced it further down",
    #: THE REVIEW BLOCK'S BODY, WRITTEN ONCE AND NEVER REWRITTEN: a fact about its own
    #: round, so no later round has a reason to touch it.
    "s.review_posted": "`{sha}` · {n} finding{s} posted",
    #: WHAT THE LAST ROUND DID, ONE LINE UNDER THE TABLE OF EVERY OPEN FINDING:
    #: NO COMMIT IN THE LINE: which commit a round read is the page's last line to say
    #: (`x.reviewed_since` / `x.reviewed`). `{what}` is the parts below.
    "s.last_round": "Last round: {what}",
    "s.last_round_new": "{n} new finding{s}",
    "s.last_round_none": "no new findings",
    "s.last_round_changed": "{n} finding{s} with changed lines",
    # THE TAG ON THIS ROUND'S OWN NEW ROWS, ON A LATER ROUND ONLY: the table lists every open finding, and this is
    # how a reader tells the round's news from what was already there (K1a). Never on a first round, where every
    # row would carry it and it would say nothing. AND THE ONLY TAG (K5a, 2026-10-14): "↻ seen in N rounds"
    # (`x.round_seen`) marked a finding found again until that day and left all six tables then — a finding found
    # again is one of the earlier ones, and stands as they do. Never a word about the ones that did not come back
    # (absence from a new review is not evidence).
    "x.round_new": "new",
    #: THE ROW A FINDING WHOSE LINES CHANGED THIS ROUND GETS IN THE REVIEW BLOCK'S TABLE (one-review-block, B1 item 4),
    #: after its title struck through. Turkish first, as the controller's ruling wrote it ("`{sha}` ile değişti"); the
    #: other five from it, in `x.changed_since`'s words. Lower case: it follows the title after a `·`, as `x.round_new`.
    "x.row_changed": "changed in `{sha}`",
    "x.ultra_unavailable": "diffox ultra is unavailable right now. Try again later, or ask for a regular review with `{mention} review`.",
    "x.ultra_unavailable_anon": "diffox ultra is unavailable right now. Try again later.",
    "x.ultra_mapped": "diffox ultra cannot be asked for in this repository: its reviews run on a setup the operator fixed.",
    "x.pub_retired": "diffox has no `publish` command: it posts the important problems it finds in the change as comments on this pull request.",
    #: THE RESOLVE COMMAND'S ONE LINE (`@diffoxai resolve`, 2026-12-04; the hosted service picks it). Turkish first,
    #: as four of them were approved; `x.resolve_failed` is the fifth, for a command that closed nothing for a reason
    #: other than the permission — the partial line would open with "✅ 0". `{command}` is the whole command in a code
    #: span and `{link}` the installation's own page on GitHub.
    "x.resolve_done": "✅ Marked diffox's {n} open conversation{s} on this pull request as resolved.",
    "x.resolve_none": "diffox has no open conversations on this pull request; there was nothing to close.",
    "x.resolve_permission": "I could not close the conversations: diffox's permission to close conversations has not been approved on this installation yet. You can approve it [in the installation settings]({link}); then just comment {command} again.",
    "x.resolve_partial": "✅ Marked {n} conversation{s} as resolved; {m} could not be marked. To try again, comment {command}.",
    "x.resolve_failed": "I could not close the conversations: none of diffox's {n} open conversation{s} on this pull request could be marked as resolved. To try again, comment {command}.",
    #: WHAT THE INSTALLATION ASKED NOT TO SEE. The engine published these; this service
    #: held them for THIS installation because the agent that found them is quiet here —
    #: by the customer's switch or by their own reactions. Said on the surface, because a
    #: review that silently shows less than it found is the record of the wrong thing.
    "w.declined_undo": "Take the 👎 off the earlier comment and it is posted again.",
    "w.declined_see": "Earlier comment",
    "w.declined": "{n} finding{s} not posted again — marked 👎 on an earlier pull request in this repository.",
    "w.declined_here": "{n} finding{s} not posted again — marked 👎 on this pull request.",
    #: THE CLASS'S NAME ON THE FINDING, A LABEL AND SO CAPITALISED (the design's rules of form, 2026-10-23): Critical ·
    #: Warning · Suggestion, the words the heading and the merge box count in, lower case there.
    "x.sev_blocking": "Critical",
    "x.sev_minor": "Warning",
    #: THE THIRD SEVERITY WORD, ON EVERY ARM: `INFO` is a suggestion. `INFO` is what rdjson calls the engine's `low`
    #: (`harness/report._RD_SEVERITY`), and it read `minor` until 2026-10-21 — one word for two marks, which is the gradation
    #: the class marks (`summary._SEVERITY_MARK`) exist to keep. The Turkish word is `Öneri`.
    "x.sev_suggestion": "Suggestion",
    "x.prompt_open": "Fix these with an AI assistant",
    "x.prompt_open_one": "Fix this with an AI assistant",
    "x.prompt_head": (
        "You are fixing findings from an automated code review of this pull request.\n"
        "Each item below is a CLAIM, not a fact: check it against the code before you "
        "change anything.\n"
        "If a claim does not hold, DO NOT change the code — say so in a reply on the pull "
        "request, with your reason, and move on to the next item."),
    "x.quote_label": "Quoted from the file, verbatim:",
    "x.fix_label": "Suggested fix:",
    #: THE LITE PIPELINE'S LINE (E13), and every review's since the lens engine went (2026-11-24): no agents, so the
    #: placeholder says one neutral sentence and draws no roster and no quiet line (`summary.pending_body`). The
    #: `_no_agents` keys keep their names; the agents' own sentences beside them went on 2026-11-25.
    "p.pending_lede_no_agents": "diffox is reading the change. The result will replace this comment.",
    "p.pending_size": "**{n} file{s}** changed · {added} {removed}",
    "p.pending_size_files": "**{n} file{s}** changed",
    #: THE STAGE ROW: diffox reads, not agents (E13).
    "d.stage_prepared_no_agents": "diffox reading · {n} file{s} prepared",
    "d.stage_verified": "writing the comments",
    "d.failed_title": 'This review did not finish',
    "d.failed_why": 'Something failed on our side, not in your pull request. The details are in our logs; nothing about your code is hidden from you here.',
    "d.failed_next": 'It is tried again automatically, up to {n} times. If nothing arrives, push a commit and the next one is reviewed.',
    "d.gave_up_title": "This review could not be published",
    #: THE COMMAND, WHEN THE HANDLE IS KNOWN (2026-10-11). A mention is a new delivery and starts over at
    #: attempt 1, so it is the shortest true answer to "what now"; the anonymous sentence is the one that stood
    #: here, for a caller with no handle to name — `d.paused`'s rule, a wrong handle is worse than none.
    "d.gave_up_next": ("It is not tried again on its own — say `{command}` to try again, or push a commit and the "
                       "next one is reviewed."),
    "d.gave_up_next_command": "It is not tried again on its own — say `{command}` to try again.",
    "d.gave_up_next_anon": "It is not tried again on its own — push a commit and the next one is reviewed.",
    "n.capped_day_title": "Not reviewed — the daily cap of {n} review{s} is spent",
    "n.capped_week_title": "Not reviewed — the weekly cap of {n} review{s} is spent",
    "n.capped_next_own_key": ("The cap opens again with the next window and the next commit here is reviewed then; "
                              "the cap itself is yours to change under settings."),
    #: A REVIEW HELD FOR THE ACCOUNT'S OWN ANTHROPIC KEY (`summary.notice_body("no_key")`, step 6 of the own-key
    #: program): the title, why, what happens next, and the bold link.
    "n.no_key_title": "Not reviewed yet — add your Anthropic key",
    "n.no_key_why": ("diffox runs reviews on your account's own Anthropic key; Anthropic bills you for the model's "
                     "use, and diffox charges nothing."),
    "n.no_key_next": ("Add the key from the Anthropic key card in Settings; once you do, this pull request is "
                      "reviewed on its own."),
    "x.add_key": "Add your Anthropic key",
    "n.paused_title": "Automatic reviews are paused on this pull request",
    "n.paused_why": "After {n} reviewed commit{s}, new commits here are not reviewed automatically.",
    "n.auto_off_title": "Automatic review is off",
    "n.paused_next_own_key": "Say `{mention} review` to review the latest commit.",
    "n.paused_next_anon_own_key": "Mention this app to review the latest commit.",
    #: THE REVIEW BLOCK'S BANNERS and its old-block pointer (`summary.banner_*`, `summary.pointer_body`). The mark that
    #: opens each one belongs to the state and is written by the renderer, not here; the sha's backticks belong to the
    #: string, and the caller passes the bare sha — as `s.review_posted` does. `b.paused_below` and `b.failed_below`
    #: are the sentence each of those two banners adds to the `n.paused_*` and `d.*` ones it is built from.
    #: `b.reviewing` and `b.reviewing_old` ARE ONE BANNER IN TWO SENTENCES (`summary.banner_reviewing`), split so that a
    #: round over a summary of its OWN commit — the review a command buys of a commit whose own review is up (B9) — says
    #: the first and not the second, which would name this commit as the previous one.
    "b.reviewing": "**Reviewing `{sha}`…**",
    "b.reviewing_ultra": "**diffox ultra is reviewing · `{sha}`**",
    "b.reviewing_old": "The findings below are for the previous commit (`{old}`).",
    "b.paused_below": "The last review below is for `{sha}`.",
    "b.failed_below": "The findings below are still for `{sha}`.",
    "b.pointer": "Earlier review · the current one is below",
    #: THE REDRAWN PULL-REQUEST COMMENT (`g.*`, spec 2026-11-02; `settings.comment_v2`). Each language reuses its own
    #: table's noun for a finding. The severity words and "new" are not repeated here: `x.sev_*` and `x.round_new` are
    #: the pills.
    "g.details": "Details on diffox ↗",
    "g.searching": "Reviewing…",
    "g.searching_ultra": "diffox ultra is reviewing…",
    "g.searching_line": "This can take a few minutes; this message updates itself when the review is done.",
    "g.open": "{n} open finding{s}",
    "g.fixed": "{n} fixed",
    "g.no_open": "No open findings",
    "g.fixed_n": "{n} finding{s} fixed",
    "g.closed_n": "{n} finding{s} resolved",
    "g.h_findings": "Findings",
    "g.h_unplaced": "Findings that could not be posted on a line",
    "g.h_fixed": "Fixed ({n})",
    "g.h_change": "What changes",
    "g.cmd_review": "Review again",
    "g.cmd_ultra": "Review deeper with diffox ultra",
    "g.previous": "from the previous review",
    "g.pill_fixed": "Fixed",
    "g.review_body": "**{n} new finding{s}**",
    "g.fixed_line": "✅ Fixed in `{sha}` — {why}",
    "g.fixed_line_bare": "✅ Fixed in `{sha}`",
    "g.left_line": "✅ This pull request no longer changes this file, as of `{sha}`",
    #: THE COMMANDS' OWN HEADING AND ITS ONE-LINE HINT, over the boxes `g.cmd_*` name: a person who
    #: meets an empty box at the foot of a comment is told what ticking it does. Drawn with the boxes and only with them.
    "g.h_commands": "Commands",
    "g.commands_hint": "Tick a box to run it.",
    #: A RELEASE ROUND'S WORDS (`page`): the heading over what the release brings in `g.h_change`'s place, and the count
    #: past the list's end. (A round that was not charged said so, with the fact that said why, until nothing was charged:
    #: cleanup 8d of the own-key program.)
    "g.h_release": "In this release",
    "g.release_more": "and {n} more pull request{s}",
    #: A RELEASE THAT IS NOT REVIEWED AGAIN (`page.release_seen`): the headline, the one fact that says why — its one
    #: pull request had a review of its own — and the status row's words, under GitHub's 140 characters. Nothing more is
    #: said of the rule behind them, and no price (cleanup 8d of the own-key program).
    "g.release_seen": "Already reviewed",
    "g.release_one": ("This release brings one change, #{pr}. It was reviewed in its own pull request, so the same code "
                      "was not reviewed again."),
    "d.release_seen": "Already reviewed in #{pr}",
}

_TR: dict[str, str] = {
    "h.findings": "### 🔎 Bulgular",
    "h.reading": "### 🧠 Model bu değişikliği nasıl okuyor",
    "s.advice_blocking": "merge etmeden önce okumaya değer",
    "d.no_findings": "bulgu yok",
    "d.no_new_findings": "yeni bulgu yok",
    "d.none_posted": "PR'a yazılan bulgu yok",
    "d.no_artifact": "inceleme sonuç dosyası üretmedi",
    "d.serious": "{n} kritik",
    "d.minor": "{n} uyarı",
    "d.suggestion": "{n} öneri",
    "d.files": "{n} dosya",
    "d.reviewing": "inceleniyor…",
    "d.moved_own_key": "inceleme sırasında yeni commit geldi; PR'a hiçbir şey yazılmadı",
    "k.refused_title": "İncelenmedi — Anthropic anahtarınız kabul edilmedi",
    "k.refused_why": ("Bu hesabın incelemeleri Ayarlar'a kaydettiğiniz Anthropic anahtarıyla çalışır ve Anthropic bu "
                      "anahtarı kabul etmedi. Anahtarı Anthropic konsolunuzda kontrol edin; gerekirse Ayarlar'daki "
                      "Anthropic anahtarı kartından yenisini kaydedin."),
    "k.no_credit_title": "İncelenmedi — Anthropic hesabınızda kredi kalmadı",
    "k.no_credit_why": ("Bu hesabın incelemeleri Ayarlar'a kaydettiğiniz Anthropic anahtarıyla çalışır ve Anthropic, "
                        "bu anahtarın hesabında kredi kalmadığını bildirdi. Kredinizi Anthropic konsolunuzda kontrol "
                        "edin; başka bir anahtar kullanacaksanız Ayarlar'daki Anthropic anahtarı kartından kaydedin."),
    "d.moved_free_own_key": "inceleme başlamadan yeni commit geldi; PR'a hiçbir şey yazılmadı",
    "d.moved_title": "İnceleme sürerken yeni bir commit geldi",
    "d.moved_why": "Yeni bir commit geldiği için bu inceleme PR'a yazılmadı: bulgular artık eski koda ait olurdu.",
    "d.moved_next": "Yeni commit de sıraya alındı; ona ne olduğunu ayrıca bildireceğiz.",
    "d.capped": "incelenmedi — günlük {n} inceleme kotası doldu",
    "d.failed": "incelenmedi — bizim tarafımızda bir şey ters gitti",
    "d.nothing": "incelenecek bir şey yok — diff boş",
    "d.capped_week": "incelenmedi — haftalık {n} inceleme kotası doldu",
    "d.paused": "{n} commit sonrası duraklatıldı · incelemek için {mention} yazın",
    "d.paused_anon": "{n} commit sonrası duraklatıldı · incelemek için uygulamayı etiketleyin",
    "d.auto_off": "otomatik inceleme kapalı · incelemek için {mention} yazın",
    "d.auto_off_anon": "otomatik inceleme kapalı · incelemek için uygulamayı etiketleyin",
    "d.branch_skip": "{branch} dalına açılanlar kendiliğinden incelenmiyor · incelemek için {mention} yazın",
    "d.branch_skip_anon": "{branch} dalına açılanlar kendiliğinden incelenmiyor · incelemek için uygulamayı etiketleyin",
    "d.no_key": "henüz incelenmedi · başlamak için Anthropic anahtarınızı ekleyin",
    "d.base_changed": "Taban dal değişti; bu inceleme önceki tabana göre. Sonraki push'ta yeniden incelenecek.",
    "d.base_changed_short": "Taban dal değişti; bu inceleme önceki tabana göre.",
    "p.working": "🔍{sha} inceleniyor…",
    "p.hello_key": ("👋 {product} burada kurulu ve bekleme listesindesiniz: hesapları elle açıyoruz, genellikle "
                    "bir gün içinde. Bu pull request sırada; hesabınız açılınca incelenecek. Durumu {url} "
                    "adresinden görebilirsiniz. İncelemeler kendi Anthropic anahtarınızla çalışır; anahtarınızı "
                    "da aynı adresten ekleyebilirsiniz."),
    "f.suggestion": "**Önerilen değişiklik** — sizin adınızla, bu dala commit'lenir.",
    "f.no_claim": "(iddia yok)",
    "t.reaches": ("Bu PR'ın değiştirdiği {reached} dosyayı PR dışındaki {froms} dosya kullanıyor ({sites} yerde). "
                  "Oklar kullanan dosyadan kullanılana gidiyor; üzerlerindeki adlar kullanılan fonksiyonlar."),
    "t.drawn": "Resimde en çok kullanılan {hit} tanesi var.",
    "t.dashed": "Kesikli ok: dosya içe aktarılıyor ama doğrudan çağrısı bulunamadı ({total} okun {n} tanesi).",
    "r.caption": ("*`{model}` bunu diff'e bakarak çizdi — bir yorum, doğrulanmış bilgi değil. **Neye "
                  "dokunuyor** bölümündeki oklar gerçek çağrılardır; buradakiler değil.*"),
    "r.the_model": "model",
    # the funnel, as five named agents and two forks
    "c.not_metered": "ölçülmedi",
    "c.ultra_off": "diffox ultra şu an kullanılamıyor; bu inceleme diffox ile yapıldı.",
    "c.not_priced": "fiyatlanmadı — {note}",
    "c.secs": "{s:.0f}sn",
    "c.mins": "{m}dk {s:02d}sn",
    "x.untranslated": "*Bu bulgu çevrilemedi, yazıldığı dilde gösteriliyor.*",
    "x.reviewed": "`{sha}` incelendi",
    "x.reviewed_since": "`{base}..{sha}` incelendi",
    "x.rereview": "yeniden incele: `{mention} review`",
    "x.ultra_hint": "diffox ultra: `{mention} ultra review`",
    "x.settings": "ayarlar",
    "v.head_minor": "{n} uyarı · kritik yok",
    "v.head_blocking_only": "{n} kritik bulgu",
    "v.head_blocking_and_minor": "{b} kritik · {m} uyarı",
    "v.head_suggestion": "{n} öneri · kritik yok",
    "v.head_minor_and_suggestion": "{m} uyarı · {o} öneri · kritik yok",
    "v.head_blocking_and_suggestion": "{b} kritik · {o} öneri",
    "v.head_blocking_minor_and_suggestion": "{b} kritik · {m} uyarı · {o} öneri",
    "v.head_held": "PR'a yazılan bulgu yok",
    "v.head_unknown": "{n} bulgu yayımlandı",
    "s.clean": "Bu değişiklikte yorum gerektiren bir şey çıkmadı.",
    "s.clean_since": "Son incelemeden bu yana yapılan değişikliklerde yorum gerektiren bir şey çıkmadı.",
    "s.no_severities_why": "Önem dereceleri bu çıktıda yoktu, o yüzden sıralanmadı.",
    "x.tier_high": "Yüksek",
    "x.tier_medium": "Orta",
    "x.tier_low": "Düşük",
    "c.type_bugfix": "Hata düzeltmesi",
    "c.type_feature": "Yeni özellik",
    "c.type_refactor": "Refactor",
    "c.type_migration": "Migration",
    "c.type_performance": "Performans",
    "c.type_security": "Güvenlik",
    "c.type_docs": "Belgeler",
    "c.type_test": "Testler",
    "c.correctness": "doğruluk",
    "c.reliability": "sağlamlık",
    "c.security": "güvenlik",
    "c.performance": "performans",
    "c.api": "API",
    "c.tests": "testler",
    "c.documentation": "belgeler",
    "c.maintainability": "bakım kolaylığı",
    "c.dependencies": "bağımlılıklar",
    "c.accessibility": "erişilebilirlik",
    "c.fold": "Ne değişiyor",
    "c.fold_touch": "Neye dokunuyor",
    "t.more": "Dışarıdan {n} dosya daha var; resimde yok.",
    "c.line_typed": "**{kind}**, yazar şöyle anlatıyor: {sentence}",
    "c.line_plain": "Yazar şöyle anlatıyor: {sentence}",
    "c.line_typed_code": "**{kind}** · {sentence}",
    "c.line_plain_code": "{sentence}",
    "x.details": "ayrıntılar",
    "x.changed_since": "Bu satırlar `{sha}` ile değişti.",
    "x.gone_since": "Bu dosya `{sha}` itibarıyla yok.",
    "f.thumbs": "İşinize yaradı mı? 👍 / 👎 — diffox sizi ve reponuzu daha iyi tanıyor.",
    "x.index_where": "konum",
    "x.index_what": "bulgu",
    "s.no_findings_lead": "Bulgu yok",
    "s.no_new_findings_lead": "Yeni bulgu yok",
    "s.nf_unknown_no_agents": "okumaya dair kayıt yok; bu sonuç, hiç bakılmamış bir incelemeyle aynı görünüyor.",
    "s.superseded": "Önceki inceleme — yerini aşağıdaki güncel özet aldı",
    "s.review_posted": "`{sha}` · {n} bulgu yazıldı",
    "s.last_round": "Son tur: {what}",
    "s.last_round_new": "{n} yeni bulgu",
    "s.last_round_none": "yeni bulgu yok",
    "s.last_round_changed": "{n} bulgunun satırları değişti",
    "x.round_new": "yeni",
    "x.row_changed": "`{sha}` ile değişti",
    "x.ultra_unavailable": "diffox ultra şu an kullanılamıyor. Daha sonra yeniden deneyin ya da `{mention} review` ile normal inceleme isteyin.",
    "x.ultra_unavailable_anon": "diffox ultra şu an kullanılamıyor. Daha sonra yeniden deneyin.",
    "x.ultra_mapped": "Bu repoda diffox ultra istenemez: incelemeleri operatörün belirlediği kurulumla yapılıyor.",
    "x.pub_retired": "diffox'un `publish` komutu yok: değişiklikte bulduğu önemli sorunları bu PR'a yorum olarak yazar.",
    "x.resolve_done": "✅ diffox'un bu pull request'teki {n} açık konuşması çözüldü olarak işaretlendi.",
    "x.resolve_none": "Bu pull request'te diffox'un açık konuşması yok; kapatılacak bir şey bulunmadı.",
    "x.resolve_permission": "Konuşmaları kapatamadım: diffox'un bu kurulumda konuşma kapatma izni henüz onaylanmamış. [Kurulum ayarlarından]({link}) onaylayabilirsiniz; ardından yeniden {command} yazmanız yeter.",
    "x.resolve_partial": "✅ {n} konuşma çözüldü olarak işaretlendi; {m} tanesi işaretlenemedi. Yeniden denemek için {command} yazın.",
    "x.resolve_failed": "Konuşmaları kapatamadım: diffox'un bu pull request'teki {n} açık konuşmasının hiçbiri çözüldü olarak işaretlenemedi. Yeniden denemek için {command} yazın.",
    "w.declined_undo": "Önceki yorumdaki 👎'yi kaldırırsanız yeniden yazılır.",
    "w.declined_see": "Önceki yorum",
    "w.declined": "{n} bulgu yeniden yazılmadı — bu repoda daha önceki bir pull request'te 👎 almıştı.",
    "w.declined_here": "{n} bulgu yeniden yazılmadı — bu pull request'te 👎 almıştı.",
    #: 🔑 THE CLASSES ARE NAMED `Kritik` · `Uyarı` · `Öneri`. `bloklayan` had been weighed
    #: and kept on 2026-08-30; this time the counter-argument won. Read literally, the word
    #: implies the merge is gated, and this project's rule is that this bot never gates a
    #: merge; `s.advice_blocking`, right beside it, says the honest thing
    #: ("merge etmeden önce okumaya değer"). `minör` belittled the middle class, which most of
    #: the findings the default settings write belong to. `Uyarı` is already that class's
    #: machine name (rdjson `WARNING`). Capitalised on the label (the badge), lower case inside
    #: a count ("1 kritik · 2 uyarı"). The key names (`x.sev_blocking`, `v.head_blocking_*`,
    #: `d.serious`) and the stored values (`blocking`/`minor`/`suggestion`) are unchanged on
    #: purpose; only the word the reader sees changed.
    #:
    #: 🔑 THE REAL QUESTION IS CALIBRATION, AND IT COULD NOT BE MEASURED. The strongest word
    #: we have goes to the `ERROR` severity (`report._RD_SEVERITY`: CRITICAL + HIGH), but
    #: whether that tier really is "before the merge" for the reader was not measured. The
    #: published 10.2% user-facing wrongness is for ALL findings, not per severity.
    #:
    #: The production database was read on 2026-08-30. Under that day's names 12.5% of the
    #: serious tier's verdicts were false positives and 2.7% of the minor tier's: the direction
    #: is uncomfortable, BUT NOTHING CAN BE SAID FROM SO FEW VERDICTS. The `critical` tier holds
    #: only a handful. Not a trend, a curiosity. Measuring it takes more verdicts, and those take
    #: more readers, which is this product's measured bottleneck. This is where to start once
    #: the data has accumulated.
    #:
    #: ⚠️ THE MERGE BOX SAYS `kritik` TOO (`d.serious`): one word for a class, everywhere. The
    #: rule stands: the status line sits on a surface that can be made required, so no word
    #: that implies a gate may appear there. But `kritik` implies none: it says "important",
    #: not "stops". The distinction between `bloklayan` on the badge and `ciddi` in the status
    #: existed only because of that rule; once the badge's word implied no gate, the reason
    #: for it was gone.
    "x.sev_blocking": "Kritik",
    "x.sev_minor": "Uyarı",
    "x.sev_suggestion": "Öneri",
    "x.prompt_open": "Bunları bir yapay zekâ asistanıyla düzelt",
    "x.prompt_open_one": "Bunu bir yapay zekâ asistanıyla düzelt",
    "x.prompt_head": (
        "Bu pull request'in otomatik incelemesinden çıkan bulguları düzeltiyorsun.\n"
        "Aşağıdaki her madde bir İDDİA, bir olgu değil: değiştirmeden önce kodla "
        "doğrula.\n"
        "Bir iddia tutmuyorsa kodu DEĞİŞTİRME — pull request'te bir cevapla nedenini "
        "söyle ve sonraki maddeye geç."),
    "x.quote_label": "Dosyadan birebir alıntı:",
    "x.fix_label": "Önerilen düzeltme:",
    "p.pending_lede_no_agents": "diffox değişikliği okuyor. Sonuç bu yorumun yerini alacak.",
    "p.pending_size": "**{n} dosya** değişti · {added} {removed}",
    "p.pending_size_files": "**{n} dosya** değişti",
    "d.stage_prepared_no_agents": "diffox okuyor · {n} dosya hazırlandı",
    "d.stage_verified": "yorumlar yazılıyor",
    "d.failed_title": "Bu inceleme tamamlanamadı",
    "d.failed_why": "Sorun bizim tarafımızda, pull request'inizde değil. Ayrıntı kayıtlarımızda.",
    "d.failed_next": 'Otomatik olarak en fazla {n} kez tekrar denenir. Hiçbir şey gelmezse bir commit atın, sonraki incelenir.',
    "d.gave_up_title": "Bu inceleme yayımlanamadı",
    "d.gave_up_next": ("Kendiliğinden tekrar denenmez — yeniden denemek için `{command}` yazın ya da bir commit "
                       "atın, sonraki incelenir."),
    "d.gave_up_next_command": "Kendiliğinden tekrar denenmez — yeniden denemek için `{command}` yazın.",
    "d.gave_up_next_anon": "Kendiliğinden tekrar denenmez — bir commit atın, sonraki incelenir.",
    "n.capped_day_title": "İncelenmedi — günlük {n} inceleme kotası doldu",
    "n.capped_week_title": "İncelenmedi — haftalık {n} inceleme kotası doldu",
    "n.capped_next_own_key": ("Kota yeni dönemde yeniden açılır ve bu pull request'e gelen sonraki commit o zaman "
                              "incelenir. Kotayı ayarlardan değiştirebilirsiniz."),
    "n.no_key_title": "Henüz incelenmedi — Anthropic anahtarınızı ekleyin",
    "n.no_key_why": ("diffox incelemeleri hesabınızın kendi Anthropic anahtarıyla çalıştırır; model kullanımını "
                     "Anthropic size faturalar, diffox ücret almaz."),
    "n.no_key_next": ("Anahtarı Ayarlar'daki Anthropic anahtarı kartından ekleyin; eklediğinizde bu pull request "
                      "kendiliğinden incelenir."),
    "x.add_key": "Anthropic anahtarını ekle",
    "n.paused_title": "Bu pull request'te otomatik inceleme duraklatıldı",
    "n.paused_why": "{n} incelenmiş commit'ten sonra buradaki yeni commit'ler otomatik olarak incelenmez.",
    "n.auto_off_title": "Otomatik inceleme kapalı",
    "n.paused_next_own_key": "Son commit'i incelemek için `{mention} review` yazın.",
    "n.paused_next_anon_own_key": "Son commit'i incelemek için uygulamayı etiketleyin.",
    "b.reviewing": "**`{sha}` inceleniyor…**",
    "b.reviewing_ultra": "**diffox ultra inceliyor · `{sha}`**",
    "b.reviewing_old": "Aşağıdaki bulgular bir önceki commit (`{old}`) için.",
    "b.paused_below": "Aşağıdaki son inceleme `{sha}` için.",
    "b.failed_below": "Aşağıdaki bulgular hâlâ `{sha}` için.",
    "b.pointer": "Önceki inceleme · güncel hâli aşağıda",
    "g.details": "Ayrıntılar diffox'ta ↗",
    "g.searching": "İnceleniyor…",
    "g.searching_ultra": "diffox ultra inceliyor…",
    "g.searching_line": "Birkaç dakika sürebilir; bitince bu mesaj kendiliğinden güncellenir.",
    "g.open": "{n} açık bulgu",
    "g.fixed": "{n} düzeltildi",
    "g.no_open": "Açık bulgu yok",
    "g.fixed_n": "{n} bulgu düzeltildi",
    "g.closed_n": "{n} bulgu kapatıldı",
    "g.h_findings": "Bulgular",
    "g.h_unplaced": "Satırına yorum yazılamayan bulgular",
    "g.h_fixed": "Düzeltilenler ({n})",
    "g.h_change": "Ne değişiyor",
    "g.cmd_review": "Yeniden incele",
    "g.cmd_ultra": "diffox ultra ile daha derin incele",
    "g.previous": "önceki incelemeden",
    "g.pill_fixed": "Düzeltildi",
    "g.review_body": "**{n} yeni bulgu**",
    "g.fixed_line": "✅ `{sha}` ile düzeltildi — {why}",
    "g.fixed_line_bare": "✅ `{sha}` ile düzeltildi",
    "g.left_line": "✅ Bu pull request `{sha}` itibarıyla bu dosyayı artık değiştirmiyor",
    "g.h_commands": "Komutlar",
    "g.commands_hint": "İşaretleyince çalışır.",
    "g.h_release": "Bu sürümde",
    "g.release_more": "ve {n} PR daha",
    "g.release_seen": "Daha önce incelendi",
    "g.release_one": ("Bu sürüm tek bir değişiklik getiriyor: #{pr}. O değişiklik kendi PR'ında incelendi; aynı kod "
                      "yeniden incelenmedi."),
    "d.release_seen": "Daha önce incelendi: #{pr}",
}

# THREE MORE LANGUAGES (2026-09-04), each a FULL table: `t()` falls back to `_EN` per key,
# so a half-translated table would ship a comment that changes language mid-sentence and
# nothing would say so. `test_every_language_carries_every_key` is the ratchet.
#
# 🔑 THE PLURAL SLOT APPENDS ONE SUFFIX PER LANGUAGE, so every counted noun in a table
# has to take THAT suffix — German does not have one, so its nouns were CHOSEN for it:
# Feststellung/-en, Datei/-en, Referenz/-en all take `-en`, which is why the table says
# "Feststellung" and not "Befund" (Befunde). The class word for a warning, Warnung/-en, takes
# it too (2026-10-23). Where a verb or adjective would have to agree with the count as well
# ("1 constat est", "2 constats sont"), the sentence is phrased without one.
# Address: Sie / vous / tú. German was `du` here while its site and console said `Sie`, so
# one reader was spoken to two ways; the comment moved to `Sie` on 2026-09-13.
_DE: dict[str, str] = {
    "h.findings": "### 🔎 Feststellungen",
    "h.reading": "### 🧠 Wie das Modell diese Änderung liest",
    "s.advice_blocking": "vor dem Merge lesenswert",
    "d.no_findings": "keine Feststellungen",
    "d.no_new_findings": "keine neuen Feststellungen",
    "d.none_posted": "keine Feststellungen gepostet",
    "d.no_artifact": "das Review hat kein Feststellungs-Artefakt erzeugt",
    "d.serious": "{n} kritisch",
    "d.minor": "{n} Warnung{s}",
    "d.suggestion": "{n} Vorschlag/Vorschläge",
    "d.files": "{n} Datei{s}",
    "d.reviewing": "wird geprüft…",
    "d.moved_own_key": "während des Reviews kam ein neuerer Commit; nichts veröffentlicht",
    "k.refused_title": "Nicht geprüft — Ihr Anthropic-Schlüssel wurde nicht akzeptiert",
    "k.refused_why": ("Die Reviews dieses Kontos laufen mit dem Anthropic-Schlüssel, den Sie in den Einstellungen "
                      "gespeichert haben, und Anthropic hat diesen Schlüssel nicht akzeptiert. Prüfen Sie den "
                      "Schlüssel in Ihrer Anthropic-Konsole; speichern Sie bei Bedarf einen neuen über die Karte "
                      "Anthropic-Schlüssel in den Einstellungen."),
    "k.no_credit_title": "Nicht geprüft — Ihr Anthropic-Konto hat kein Guthaben mehr",
    "k.no_credit_why": ("Die Reviews dieses Kontos laufen mit dem Anthropic-Schlüssel, den Sie in den Einstellungen "
                        "gespeichert haben, und Anthropic hat gemeldet, dass das Konto dieses Schlüssels kein "
                        "Guthaben mehr hat. Prüfen Sie Ihr Guthaben in Ihrer Anthropic-Konsole; wenn Sie einen "
                        "anderen Schlüssel verwenden möchten, speichern Sie ihn über die Karte Anthropic-Schlüssel "
                        "in den Einstellungen."),
    "d.moved_free_own_key": "vor Beginn des Reviews kam ein neuerer Commit; nichts veröffentlicht",
    "d.moved_title": "Während dieses Reviews kam ein neuerer Commit",
    "d.moved_why": ("Weil ein neuerer Commit kam, wurde dieses Review nicht veröffentlicht: Seine Feststellungen "
                    "würden einen Commit beschreiben, der nicht mehr der neueste ist."),
    "d.moved_next": ("Der neuere Commit wird eigenständig eingereiht; was mit ihm geschieht, wird gesondert "
                     "mitgeteilt."),
    "d.capped": "nicht geprüft — das Tageslimit von {n} Reviews ist aufgebraucht",
    "d.failed": "nicht geprüft — auf unserer Seite ist etwas schiefgegangen",
    "d.nothing": "nichts zu prüfen — der Diff ist leer",
    "d.capped_week": "nicht geprüft — das Wochenlimit von {n} Reviews ist aufgebraucht",
    "d.paused": "nach dem {n}. Commit pausiert · {mention} erwähnen, um ein Review zu starten",
    "d.paused_anon": "nach dem {n}. Commit pausiert · diese App erwähnen, um ein Review zu starten",
    "d.auto_off": "automatisches Review ist aus · {mention} erwähnen, um ein Review zu starten",
    "d.auto_off_anon": "automatisches Review ist aus · diese App erwähnen, um ein Review zu starten",
    "d.branch_skip": "Pull Requests gegen {branch} werden nicht automatisch reviewt · {mention} erwähnen, um ein Review zu starten",
    "d.branch_skip_anon": "Pull Requests gegen {branch} werden nicht automatisch reviewt · diese App erwähnen, um ein Review zu starten",
    "d.no_key": "noch nicht geprüft · Anthropic-Schlüssel hinzufügen, um zu starten",
    "d.base_changed": ("Basis-Branch geändert; dieses Review bezieht sich auf den vorherigen. Beim nächsten Push wird "
                       "der Pull Request erneut geprüft."),
    "d.base_changed_short": "Basis-Branch geändert; dieses Review bezieht sich auf den vorherigen.",
    "p.working": "🔍 Review läuft{sha}…",
    "p.hello_key": ("👋 {product} ist hier installiert und Sie stehen auf der Warteliste: Wir schalten Konten von "
                    "Hand frei, meist innerhalb eines Tages. Dieser Pull Request ist eingereiht und wird geprüft, "
                    "sobald Ihr Konto freigeschaltet ist. Den Stand sehen Sie unter {url}. Reviews laufen mit "
                    "Ihrem eigenen Anthropic-Schlüssel; Sie können ihn unter derselben Adresse hinzufügen."),
    "f.suggestion": "**Vorgeschlagene Änderung** — wird in Ihrem Namen auf diesem Branch committet.",
    "f.no_claim": "(keine Aussage)",
    "t.reaches": ("Außerhalb dieses Pull Requests genutzt: {reached} der geänderten Dateien, von {froms} "
                  "Datei{fs} an {sites} Ort{ss}. Pfeile zeigen von der nutzenden zur genutzten Datei; "
                  "ihre Beschriftungen nennen, was genutzt wird."),
    "t.drawn": "Das Bild zeigt die meistgenutzten: {hit}.",
    "t.dashed": ("Gestrichelter Pfeil: Datei wird importiert, aber kein direkter Aufruf gefunden "
                 "({n} von {total})."),
    "r.caption": "*Aus dem Diff von `{model}` abgeleitet — eine Lesart, kein abgefragter Fakt. Die Pfeile unter **Was diese Änderung berührt** sind Aufrufstellen; diese hier sind es nicht.*",
    "r.the_model": "das Modell",
    "c.not_metered": "nicht gemessen",
    "c.ultra_off": "diffox ultra ist derzeit nicht verfügbar; dieses Review lief mit diffox.",
    "c.not_priced": "nicht bepreist — {note}",
    "c.secs": "{s:.0f} s",
    "c.mins": "{m} min {s:02d} s",
    "x.untranslated": ("*Diese Feststellung wird in der Sprache gezeigt, in der der Reviewer sie "
                       "erzeugt hat — eine Übersetzung war für diesen Lauf nicht verfügbar.*"),
    "x.reviewed": "geprüft: `{sha}`",
    "x.reviewed_since": "geprüft: `{base}..{sha}`",
    "x.rereview": "erneut prüfen: `{mention} review`",
    "x.ultra_hint": "diffox ultra: `{mention} ultra review`",
    "x.settings": "Einstellungen",
    "v.head_minor": "{n} Warnung{s} · nichts Kritisches",
    "v.head_blocking_only": "{n} kritische Feststellung{s}",
    "v.head_blocking_and_minor": "{b} kritisch · {m} Warnung(en)",
    "v.head_suggestion": "{n} Vorschlag/Vorschläge · nichts Kritisches",
    "v.head_minor_and_suggestion": "{m} Warnung(en) · {o} Vorschlag/Vorschläge · nichts Kritisches",
    "v.head_blocking_and_suggestion": "{b} kritisch · {o} Vorschlag/Vorschläge",
    "v.head_blocking_minor_and_suggestion": "{b} kritisch · {m} Warnung(en) · {o} Vorschlag/Vorschläge",
    "v.head_held": "Keine Feststellungen gepostet",
    "v.head_unknown": "{n} Feststellung{s} veröffentlicht",
    "s.clean": "An dieser Änderung war nichts zu kommentieren.",
    "s.clean_since": "An den Änderungen seit dem letzten Review war nichts zu kommentieren.",
    "s.no_severities_why": "Diesem Render lagen keine Schweregrade vor, deshalb ist hier nichts gewichtet.",
    "x.tier_high": "Hoch",
    "x.tier_medium": "Mittel",
    "x.tier_low": "Niedrig",
    "c.type_bugfix": "Fehlerbehebung",
    "c.type_feature": "Neue Funktion",
    "c.type_refactor": "Refactoring",
    "c.type_migration": "Migration",
    "c.type_performance": "Performance",
    "c.type_security": "Sicherheit",
    "c.type_docs": "Dokumentation",
    "c.type_test": "Tests",
    "c.correctness": "Korrektheit",
    "c.reliability": "Zuverlässigkeit",
    "c.security": "Sicherheit",
    "c.performance": "Performance",
    "c.api": "API",
    "c.tests": "Tests",
    "c.documentation": "Dokumentation",
    "c.maintainability": "Wartbarkeit",
    "c.dependencies": "Abhängigkeiten",
    "c.accessibility": "Barrierefreiheit",
    "c.fold": "Was sich ändert",
    "c.fold_touch": "Was diese Änderung berührt",
    "t.more": "Und {n} weitere Datei{s} außerhalb, nicht gezeichnet.",
    "c.line_typed": "**{kind}**, laut Autor: {sentence}",
    "c.line_plain": "Laut Autor: {sentence}",
    "c.line_typed_code": "**{kind}** · {sentence}",
    "c.line_plain_code": "{sentence}",
    "x.details": "Details",
    "x.changed_since": "Diese Zeilen wurden in `{sha}` geändert.",
    "x.gone_since": "Diese Datei gibt es in `{sha}` nicht mehr.",
    "f.thumbs": "Nützlich? 👍 / 👎 — diffox lernt Sie und Ihr Repository besser kennen.",
    "x.index_where": "Stelle",
    "x.index_what": "Feststellung",
    "s.no_findings_lead": "Keine Feststellungen",
    "s.no_new_findings_lead": "Keine neuen Feststellungen",
    "s.nf_unknown_no_agents": ("vom Lesen wurde nichts aufgezeichnet, das lässt sich also nicht von einem "
                               "Review unterscheiden, das nie hingesehen hat."),
    "s.superseded": "Früheres Review — eine neuere Zusammenfassung weiter unten ersetzt es",
    "s.review_posted": "`{sha}` · {n} Feststellung{s} gepostet",
    "s.last_round": "Letzte Runde: {what}",
    "s.last_round_new": "{n} neue Feststellung{s}",
    "s.last_round_none": "keine neuen Feststellungen",
    "s.last_round_changed": "{n} Feststellung{s} mit geänderten Zeilen",
    "x.round_new": "neu",
    "x.row_changed": "in `{sha}` geändert",
    "x.ultra_unavailable": "diffox ultra ist derzeit nicht verfügbar. Versuchen Sie es später erneut oder fordern Sie mit `{mention} review` ein normales Review an.",
    "x.ultra_unavailable_anon": "diffox ultra ist derzeit nicht verfügbar. Versuchen Sie es später erneut.",
    "x.ultra_mapped": "In diesem Repository kann diffox ultra nicht angefordert werden: Seine Reviews laufen mit einer vom Betreiber festgelegten Konfiguration.",
    "x.pub_retired": "diffox hat keinen Befehl `publish`: Die wichtigen Probleme, die es in der Änderung findet, schreibt es als Kommentare in diesen Pull Request.",
    "x.resolve_done": "✅ diffox hat {n} offene Unterhaltung{s} in diesem Pull Request als gelöst markiert.",
    "x.resolve_none": "diffox hat in diesem Pull Request keine offenen Unterhaltungen; es gab nichts zu schließen.",
    "x.resolve_permission": "Ich konnte die Unterhaltungen nicht schließen: Die Berechtigung von diffox, Unterhaltungen zu schließen, ist für diese Installation noch nicht bestätigt. Sie können sie [in den Einstellungen der Installation]({link}) bestätigen; danach genügt es, erneut {command} zu schreiben.",
    "x.resolve_partial": "✅ {n} Unterhaltung{s} als gelöst markiert; bei {m} war das nicht möglich. Für einen neuen Versuch schreiben Sie {command}.",
    "x.resolve_failed": "Ich konnte die Unterhaltungen nicht schließen: Keine der offenen Unterhaltungen von diffox in diesem Pull Request ({n}) ließ sich als gelöst markieren. Für einen neuen Versuch schreiben Sie {command}.",
    "w.declined_undo": "Ohne das 👎 am früheren Kommentar wird wieder gepostet.",
    "w.declined_see": "Früherer Kommentar",
    "w.declined": "{n} Feststellung{s} nicht erneut gepostet — in einem früheren Pull Request dieses Repositorys mit 👎 bewertet.",
    "w.declined_here": "{n} Feststellung{s} nicht erneut gepostet — in diesem Pull Request mit 👎 bewertet.",
    "x.sev_blocking": "Kritisch",
    "x.sev_minor": "Warnung",
    "x.sev_suggestion": "Vorschlag",
    "x.prompt_open": "Diese Punkte mit einem KI-Assistenten beheben",
    "x.prompt_open_one": "Diesen Punkt mit einem KI-Assistenten beheben",
    "x.prompt_head": (
        "Du behebst Feststellungen aus einem automatischen Code-Review dieses Pull Requests.\n"
        "Jeder Punkt unten ist eine BEHAUPTUNG, kein Fakt: prüfe ihn am Code, bevor du "
        "etwas änderst.\n"
        "Hält eine Behauptung nicht, ändere den Code NICHT — sag es in einer Antwort im "
        "Pull Request, mit Begründung, und geh zum nächsten Punkt."),
    "x.quote_label": "Wörtlich aus der Datei zitiert:",
    "x.fix_label": "Vorgeschlagene Korrektur:",
    "p.pending_lede_no_agents": "diffox liest die Änderung. Das Ergebnis ersetzt diesen Kommentar.",
    "p.pending_size": "**{n} Datei{s}** geändert · {added} {removed}",
    "p.pending_size_files": "**{n} Datei{s}** geändert",
    "d.stage_prepared_no_agents": "diffox liest · {n} Datei{s} vorbereitet",
    "d.stage_verified": "Kommentare werden geschrieben",
    "d.failed_title": "Dieses Review wurde nicht abgeschlossen",
    "d.failed_why": ("Etwas ist auf unserer Seite schiefgegangen, nicht in Ihrem Pull Request. Die Details "
                     "stehen in unseren Logs; nichts über Ihren Code wird Ihnen hier vorenthalten."),
    "d.failed_next": ("Es wird automatisch bis zu {n}-mal erneut versucht. Kommt nichts an, pushen Sie einen "
                      "Commit — der nächste wird geprüft."),
    "d.gave_up_title": "Dieses Review konnte nicht veröffentlicht werden",
    "d.gave_up_next": ("Es wird nicht von selbst erneut versucht — schreiben Sie `{command}` für einen neuen "
                       "Versuch, oder pushen Sie einen Commit, der nächste wird geprüft."),
    "d.gave_up_next_command": ("Es wird nicht von selbst erneut versucht — schreiben Sie `{command}` für einen "
                               "neuen Versuch."),
    "d.gave_up_next_anon": ("Es wird nicht von selbst erneut versucht — pushen Sie einen Commit, der nächste wird "
                            "geprüft."),
    "n.capped_day_title": "Nicht geprüft — das Tageslimit von {n} Reviews ist aufgebraucht",
    "n.capped_week_title": "Nicht geprüft — das Wochenlimit von {n} Reviews ist aufgebraucht",
    "n.capped_next_own_key": ("Das Limit öffnet sich mit dem nächsten Fenster wieder, und der nächste Commit hier "
                              "wird dann geprüft; das Limit selbst ändern Sie in den Einstellungen."),
    "n.no_key_title": "Noch nicht geprüft — fügen Sie Ihren Anthropic-Schlüssel hinzu",
    "n.no_key_why": ("diffox führt Reviews mit dem eigenen Anthropic-Schlüssel Ihres Kontos aus; die Nutzung des "
                     "Modells stellt Ihnen Anthropic in Rechnung, diffox berechnet nichts."),
    "n.no_key_next": ("Fügen Sie den Schlüssel über die Karte Anthropic-Schlüssel in den Einstellungen hinzu; "
                      "sobald Sie das tun, wird dieser Pull Request von selbst geprüft."),
    "x.add_key": "Anthropic-Schlüssel hinzufügen",
    "n.paused_title": "Automatische Reviews sind für diesen Pull Request pausiert",
    "n.paused_why": "Nach dem {n}. geprüften Commit werden neue Commits hier nicht mehr automatisch geprüft.",
    "n.auto_off_title": "Automatisches Review ist ausgeschaltet",
    "n.paused_next_own_key": "Schreiben Sie `{mention} review`, um den neuesten Commit zu prüfen.",
    "n.paused_next_anon_own_key": "Erwähnen Sie diese App, um den neuesten Commit zu prüfen.",
    "b.reviewing": "**Review läuft für `{sha}`…**",
    "b.reviewing_ultra": "**Review von diffox ultra läuft · `{sha}`**",
    "b.reviewing_old": "Die Feststellungen unten gehören zum vorherigen Commit (`{old}`).",
    "b.paused_below": "Das letzte Review unten gilt für `{sha}`.",
    "b.failed_below": "Die Feststellungen unten gelten weiterhin für `{sha}`.",
    "b.pointer": "Früheres Review · das aktuelle steht weiter unten",
    "g.details": "Details bei diffox ↗",
    "g.searching": "Review läuft…",
    "g.searching_ultra": "Review von diffox ultra läuft…",
    "g.searching_line": "Das kann einige Minuten dauern; diese Nachricht aktualisiert sich von selbst, sobald das Review fertig ist.",
    "g.open": "{n} offene Feststellung{s}",
    "g.fixed": "{n} behoben",
    "g.no_open": "Keine offenen Feststellungen",
    "g.fixed_n": "{n} Feststellung{s} behoben",
    "g.closed_n": "{n} Feststellung{s} geschlossen",
    "g.h_findings": "Feststellungen",
    "g.h_unplaced": "Feststellungen, die sich nicht an einer Zeile kommentieren ließen",
    "g.h_fixed": "Behoben ({n})",
    "g.h_change": "Was sich ändert",
    "g.cmd_review": "Erneut prüfen",
    "g.cmd_ultra": "Mit diffox ultra gründlicher prüfen",
    "g.previous": "aus dem vorherigen Review",
    "g.pill_fixed": "Behoben",
    "g.review_body": "**{n} neue Feststellung{s}**",
    "g.fixed_line": "✅ Behoben in `{sha}` — {why}",
    "g.fixed_line_bare": "✅ Behoben in `{sha}`",
    "g.left_line": "✅ Dieser Pull Request ändert diese Datei seit `{sha}` nicht mehr",
    "g.h_commands": "Befehle",
    "g.commands_hint": "Zum Ausführen ein Kästchen anhaken.",
    "g.h_release": "In diesem Release",
    "g.release_more": "Weitere Pull Requests: {n}",
    "g.release_seen": "Bereits geprüft",
    "g.release_one": ("Dieses Release bringt eine einzige Änderung: #{pr}. Sie wurde in ihrem eigenen Pull Request "
                      "geprüft, daher wurde derselbe Code nicht erneut geprüft."),
    "d.release_seen": "Bereits geprüft in #{pr}",
}

# FRENCH: a held-back finding is `en réserve` in the hosted service's French strings, never `retenu`. In audit French
# "les constats retenus" are the findings that were ACCEPTED — the opposite of held back — so the word the console
# printed on its "Retenus" tab told a French reader the reverse of what it meant. `en réserve` also takes no agreement.
# THIS TABLE SAYS NOTHING OF HELD FINDINGS since 2026-11-01: the two lines it keeps about findings not posted,
# `w.declined` and `w.declined_here`, are about findings marked 👎, and carry their own agreement.
_FR: dict[str, str] = {
    "h.findings": "### 🔎 Constats",
    "h.reading": "### 🧠 Comment le modèle lit ce changement",
    "s.advice_blocking": "à lire avant de merger",
    "d.no_findings": "aucun constat",
    "d.no_new_findings": "aucun nouveau constat",
    "d.none_posted": "aucun constat publié",
    "d.no_artifact": "la review n'a produit aucun artefact de constats",
    "d.serious": "{n} critique{s}",
    "d.minor": "{n} avertissement{s}",
    "d.suggestion": "{n} suggestion{s}",
    "d.files": "{n} fichier{s}",
    "d.reviewing": "review en cours…",
    "d.moved_own_key": "un commit plus récent est arrivé pendant la review ; rien n'a été publié",
    "k.refused_title": "Pas de review — votre clé Anthropic n'a pas été acceptée",
    "k.refused_why": ("Les reviews de ce compte utilisent la clé Anthropic que vous avez enregistrée dans les "
                      "paramètres, et Anthropic n'a pas accepté cette clé. Vérifiez la clé dans votre console "
                      "Anthropic ; si nécessaire, enregistrez-en une nouvelle depuis la carte Clé Anthropic des "
                      "paramètres."),
    "k.no_credit_title": "Pas de review — votre compte Anthropic n'a plus de crédit",
    "k.no_credit_why": ("Les reviews de ce compte utilisent la clé Anthropic que vous avez enregistrée dans les "
                        "paramètres, et Anthropic a indiqué que le compte de cette clé n'a plus de crédit. Vérifiez "
                        "votre crédit dans votre console Anthropic ; pour utiliser une autre clé, enregistrez-la "
                        "depuis la carte Clé Anthropic des paramètres."),
    "d.moved_free_own_key": "un commit plus récent est arrivé avant le début de la review ; rien n'a été publié",
    "d.moved_title": "Un commit plus récent est arrivé pendant cette review",
    "d.moved_why": ("Comme un commit plus récent est arrivé, cette review n'a pas été publiée : ses constats "
                    "décriraient un commit qui n'est plus le dernier."),
    "d.moved_next": ("Le commit plus récent est mis en file d'attente à part, et ce qu'il en advient est "
                     "indiqué séparément."),
    "d.capped": "pas de review — plafond quotidien de {n} exécutions atteint",
    "d.failed": "pas de review — une erreur s'est produite de notre côté",
    "d.nothing": "rien à passer en review — le diff est vide",
    "d.capped_week": "pas de review — plafond hebdomadaire de {n} exécutions atteint",
    "d.paused": "en pause après {n} commit{s} · mentionnez {mention} pour relancer la review",
    "d.paused_anon": "en pause après {n} commit{s} · mentionnez cette app pour relancer la review",
    "d.auto_off": "review automatique désactivée · mentionnez {mention} pour relancer la review",
    "d.auto_off_anon": "review automatique désactivée · mentionnez cette app pour relancer la review",
    "d.branch_skip": "les pull requests vers {branch} ne sont pas revues automatiquement · mentionnez {mention} pour lancer la review",
    "d.branch_skip_anon": "les pull requests vers {branch} ne sont pas revues automatiquement · mentionnez cette app pour lancer la review",
    "d.no_key": "pas encore de review · ajoutez votre clé Anthropic pour commencer",
    "d.base_changed": ("Branche de base modifiée ; cette review porte sur la base précédente. La pull request "
                       "repassera en review au prochain push."),
    "d.base_changed_short": "Branche de base modifiée ; cette review porte sur la base précédente.",
    "p.working": "🔍 Review en cours{sha}…",
    "p.hello_key": ("👋 {product} est installé ici et vous êtes sur la liste d'attente : nous activons les comptes "
                    "à la main, en général sous un jour. Cette pull request est en file d'attente et passera en "
                    "review dès que votre compte sera activé. Suivez l'état sur {url}. Les reviews utilisent "
                    "votre propre clé Anthropic ; vous pouvez l'ajouter à la même adresse."),
    "f.suggestion": "**Modification suggérée** — committée en votre nom, sur cette branche.",
    "f.no_claim": "(aucune affirmation)",
    "t.reaches": ("Utilisation hors de cette pull request : {reached} de ses fichiers modifiés, par {froms} "
                  "fichier{fs} à {sites} endroit{ss}. Les flèches vont du fichier qui utilise vers le fichier "
                  "utilisé ; leurs étiquettes nomment ce qui est utilisé."),
    "t.drawn": "Le schéma montre les plus utilisés : {hit}.",
    "t.dashed": ("Flèche en pointillé : fichier importé, mais aucun appel direct trouvé "
                 "({n} sur {total})."),
    "r.caption": "*Déduit du diff par `{model}` — une lecture, pas un fait vérifié. Les flèches de **Ce que cela touche** sont des sites d'appel ; celles de cette lecture n'en sont pas.*",
    "r.the_model": "le modèle",
    "c.not_metered": "non mesuré",
    "c.ultra_off": "diffox ultra est indisponible pour le moment ; cette review a été faite avec diffox.",
    "c.not_priced": "non tarifé — {note}",
    "c.secs": "{s:.0f} s",
    "c.mins": "{m} min {s:02d} s",
    "x.untranslated": ("*Ce constat est affiché dans la langue dans laquelle le relecteur l'a produit — la "
                       "traduction n'était pas disponible pour cette exécution.*"),
    "x.reviewed": "review du commit `{sha}`",
    "x.reviewed_since": "review des commits `{base}..{sha}`",
    "x.rereview": "relancer : `{mention} review`",
    "x.ultra_hint": "diffox ultra: `{mention} ultra review`",
    "x.settings": "paramètres",
    "v.head_minor": "{n} avertissement{s} · rien de critique",
    "v.head_blocking_only": "{n} constat{s} critique{s}",
    "v.head_blocking_and_minor": "{b} critique(s) · {m} avertissement(s)",
    "v.head_suggestion": "{n} suggestion{s} · rien de critique",
    "v.head_minor_and_suggestion": "{m} avertissement(s) · {o} suggestion(s) · rien de critique",
    "v.head_blocking_and_suggestion": "{b} critique(s) · {o} suggestion(s)",
    "v.head_blocking_minor_and_suggestion": "{b} critique(s) · {m} avertissement(s) · {o} suggestion(s)",
    "v.head_held": "Aucun constat publié",
    "v.head_unknown": "{n} constat{s} publié{s}",
    "s.clean": "Rien dans ce changement ne demandait de commentaire.",
    "s.clean_since": "Rien dans les changements depuis la dernière review ne demandait de commentaire.",
    "s.no_severities_why": "Les niveaux de gravité n'étaient pas disponibles pour ce rendu, rien n'est donc classé ici.",
    "x.tier_high": "Élevée",
    "x.tier_medium": "Moyenne",
    "x.tier_low": "Faible",
    "c.type_bugfix": "Correction de bug",
    "c.type_feature": "Nouvelle fonctionnalité",
    "c.type_refactor": "Refactorisation",
    "c.type_migration": "Migration",
    "c.type_performance": "Performance",
    "c.type_security": "Sécurité",
    "c.type_docs": "Documentation",
    "c.type_test": "Tests",
    "c.correctness": "exactitude",
    "c.reliability": "fiabilité",
    "c.security": "sécurité",
    "c.performance": "performance",
    "c.api": "API",
    "c.tests": "tests",
    "c.documentation": "documentation",
    "c.maintainability": "maintenabilité",
    "c.dependencies": "dépendances",
    "c.accessibility": "accessibilité",
    "c.fold": "Ce qui change",
    "c.fold_touch": "Ce que cette modification touche",
    "t.more": "Et {n} fichier{s} extérieur{s} de plus, non dessiné{s}.",
    "c.line_typed": "**{kind}**, selon l'auteur : {sentence}",
    "c.line_plain": "Selon l'auteur : {sentence}",
    "c.line_typed_code": "**{kind}** · {sentence}",
    "c.line_plain_code": "{sentence}",
    "x.details": "détails",
    "x.changed_since": "Ces lignes ont changé dans `{sha}`.",
    "x.gone_since": "Ce fichier n'existe plus dans `{sha}`.",
    "f.thumbs": "Utile ? 👍 / 👎 — diffox apprend à vous connaître, vous et votre dépôt.",
    "x.index_where": "emplacement",
    "x.index_what": "constat",
    "s.no_findings_lead": "Aucun constat",
    "s.no_new_findings_lead": "Aucun nouveau constat",
    "s.nf_unknown_no_agents": ("aucune trace de la lecture n'a été enregistrée : impossible de distinguer ce "
                               "résultat d'une review qui n'a rien regardé."),
    "s.superseded": "Review précédente — un résumé plus récent la remplace plus bas",
    "s.review_posted": "`{sha}` · {n} constat{s} publié{s}",
    "s.last_round": "Dernier tour : {what}",
    "s.last_round_new": "{n} constat{s} apparu{s}",
    "s.last_round_none": "aucun nouveau constat",
    "s.last_round_changed": "{n} constat{s} dont les lignes ont changé",
    "x.round_new": "nouveau",
    "x.row_changed": "changé dans `{sha}`",
    "x.ultra_unavailable": "diffox ultra est indisponible pour le moment. Réessayez plus tard, ou demandez une review normale avec `{mention} review`.",
    "x.ultra_unavailable_anon": "diffox ultra est indisponible pour le moment. Réessayez plus tard.",
    "x.ultra_mapped": "diffox ultra ne peut pas être demandé dans ce dépôt : ses reviews tournent sur une configuration fixée par l'opérateur.",
    "x.pub_retired": "diffox n'a pas de commande `publish` : il publie en commentaires sur cette pull request les problèmes importants qu'il trouve dans la modification.",
    "x.resolve_done": "✅ diffox a marqué comme résolue{s} {n} conversation{s} ouverte{s} sur cette pull request.",
    "x.resolve_none": "diffox n'a aucune conversation ouverte sur cette pull request ; il n'y avait rien à fermer.",
    "x.resolve_permission": "Je n'ai pas pu fermer les conversations : l'autorisation de diffox de fermer des conversations n'a pas encore été approuvée sur cette installation. Vous pouvez l'approuver [dans les paramètres de l'installation]({link}) ; il suffira ensuite d'écrire à nouveau {command}.",
    "x.resolve_partial": "✅ {n} conversation{s} marquée{s} comme résolue{s} ; échec pour {m}. Pour réessayer, écrivez {command}.",
    "x.resolve_failed": "Je n'ai pas pu fermer les conversations : aucune des conversations ouvertes de diffox sur cette pull request ({n}) n'a pu être marquée comme résolue. Pour réessayer, écrivez {command}.",
    "w.declined_undo": "Retirez le 👎 du commentaire précédent pour qu'il soit republié.",
    "w.declined_see": "Commentaire précédent",
    "w.declined": "{n} constat{s} non republié{s} — noté{s} 👎 dans une pull request précédente de ce dépôt.",
    "w.declined_here": "{n} constat{s} non republié{s} — noté{s} 👎 dans cette pull request.",
    "x.sev_blocking": "Critique",
    "x.sev_minor": "Avertissement",
    "x.sev_suggestion": "Suggestion",
    "x.prompt_open": "Corriger ces points avec un assistant IA",
    "x.prompt_open_one": "Corriger ce point avec un assistant IA",
    "x.prompt_head": (
        "Vous corrigez les constats d'une review de code automatisée de cette pull request.\n"
        "Chaque point ci-dessous est une AFFIRMATION, pas un fait : vérifiez-la dans le code "
        "avant de changer quoi que ce soit.\n"
        "Si une affirmation ne tient pas, NE MODIFIEZ PAS le code — dites-le dans une "
        "réponse sur la pull request, avec votre raison, et passez au point suivant."),
    "x.quote_label": "Extrait du fichier, mot pour mot :",
    "x.fix_label": "Correction suggérée :",
    "p.pending_lede_no_agents": "diffox lit le changement. Le résultat remplacera ce commentaire.",
    "p.pending_size": "**{n} fichier{s}** modifié{s} · {added} {removed}",
    "p.pending_size_files": "**{n} fichier{s}** modifié{s}",
    "d.stage_prepared_no_agents": "diffox lit · {n} fichier{s} préparé{s}",
    "d.stage_verified": "rédaction des commentaires",
    "d.failed_title": "Cette review n'est pas allée au bout",
    "d.failed_why": 'Quelque chose a échoué de notre côté, pas dans votre pull request. Les détails sont dans nos journaux ; rien de votre code ne vous est caché ici.',
    "d.failed_next": ("Elle est retentée automatiquement, jusqu'à {n} fois. Si rien n'arrive, pushez un commit "
                      ": le suivant passera en review."),
    "d.gave_up_title": "Cette review n'a pas pu être publiée",
    "d.gave_up_next": ("Elle n'est pas retentée d'elle-même — écrivez `{command}` pour réessayer, ou pushez un "
                       "commit : le suivant passera en review."),
    "d.gave_up_next_command": "Elle n'est pas retentée d'elle-même — écrivez `{command}` pour réessayer.",
    "d.gave_up_next_anon": ("Elle n'est pas retentée d'elle-même — pushez un commit : le suivant passera en "
                            "review."),
    "n.capped_day_title": "Pas de review — le plafond quotidien de {n} review{s} est atteint",
    "n.capped_week_title": "Pas de review — le plafond hebdomadaire de {n} review{s} est atteint",
    "n.capped_next_own_key": ("Le plafond se réinitialise à la période suivante, et le prochain commit ici passera "
                              "alors en review ; ce plafond, c'est vous qui le réglez dans les paramètres."),
    "n.no_key_title": "Pas encore de review — ajoutez votre clé Anthropic",
    "n.no_key_why": ("diffox exécute les reviews avec la propre clé Anthropic de votre compte ; Anthropic vous "
                     "facture l'utilisation du modèle, et diffox ne facture rien."),
    "n.no_key_next": ("Ajoutez la clé depuis la carte Clé Anthropic des paramètres ; dès que c'est fait, cette pull "
                      "request passe en review d'elle-même."),
    "x.add_key": "Ajouter votre clé Anthropic",
    "n.paused_title": "Les reviews automatiques sont en pause pour cette pull request",
    "n.paused_why": ("Après la review de {n} commit{s}, les nouveaux commits ne passent plus automatiquement en "
                     "review ici."),
    "n.auto_off_title": "La review automatique est désactivée",
    "n.paused_next_own_key": "Écrivez `{mention} review` pour lancer la review du dernier commit.",
    "n.paused_next_anon_own_key": "Mentionnez cette app pour lancer la review du dernier commit.",
    "b.reviewing": "**Review en cours pour `{sha}`…**",
    "b.reviewing_ultra": "**Review diffox ultra en cours · `{sha}`**",
    "b.reviewing_old": "Les constats ci-dessous concernent le commit précédent (`{old}`).",
    "b.paused_below": "La dernière review ci-dessous porte sur `{sha}`.",
    "b.failed_below": "Les constats ci-dessous portent toujours sur `{sha}`.",
    "b.pointer": "Review précédente · la version à jour se trouve plus bas",
    "g.details": "Détails sur diffox ↗",
    "g.searching": "Review en cours…",
    "g.searching_ultra": "Review diffox ultra en cours…",
    "g.searching_line": "Cela peut prendre quelques minutes ; ce message se met à jour tout seul à la fin de la review.",
    "g.open": "{n} constat{s} ouvert{s}",
    "g.fixed": "{n} corrigé{s}",
    "g.no_open": "Aucun constat ouvert",
    "g.fixed_n": "{n} constat{s} corrigé{s}",
    "g.closed_n": "{n} constat{s} résolu{s}",
    "g.h_findings": "Constats",
    "g.h_unplaced": "Constats qui n'ont pas pu être commentés sur une ligne",
    "g.h_fixed": "Corrigés ({n})",
    "g.h_change": "Ce qui change",
    "g.cmd_review": "Relancer la review",
    "g.cmd_ultra": "Review plus approfondie avec diffox ultra",
    "g.previous": "de la review précédente",
    "g.pill_fixed": "Corrigé",
    "g.review_body": "**{n} constat{s} apparu{s}**",
    "g.fixed_line": "✅ Corrigé dans `{sha}` — {why}",
    "g.fixed_line_bare": "✅ Corrigé dans `{sha}`",
    "g.left_line": "✅ Cette pull request ne modifie plus ce fichier depuis `{sha}`",
    "g.h_commands": "Commandes",
    "g.commands_hint": "Cochez une case pour lancer la commande.",
    "g.h_release": "Dans cette version",
    "g.release_more": "et {n} pull request{s} de plus",
    "g.release_seen": "Déjà passé en review",
    "g.release_one": ("Cette version apporte un seul changement : #{pr}. Il a eu sa propre review dans sa pull request ; "
                      "le même code n'a donc pas eu de seconde review."),
    "d.release_seen": "Déjà passé en review dans #{pr}",
}

# SPANISH: `publicado(s)` is SHOWN, here and in the hosted service's Spanish strings. The
# funnel's last step and the console's shown count are one number, and a held finding joins it
# through `publish`; `mostrado` beside it would name the same thing twice. Kept by the reading
# pass of 2026-09-06, lost to the one of 2026-09-13, restored in the same pull request.
_ES: dict[str, str] = {
    "h.findings": "### 🔎 Hallazgos",
    "h.reading": "### 🧠 Cómo lee el modelo este cambio",
    "s.advice_blocking": "vale la pena leerlo antes de hacer merge",
    "d.no_findings": "sin hallazgos",
    "d.no_new_findings": "sin hallazgos nuevos",
    "d.none_posted": "ningún hallazgo publicado",
    "d.no_artifact": "la revisión no produjo ningún artefacto de hallazgos",
    "d.serious": "{n} crítico{s}",
    "d.minor": "{n} advertencia{s}",
    "d.suggestion": "{n} sugerencia{s}",
    "d.files": "{n} archivo{s}",
    "d.reviewing": "revisando…",
    "d.moved_own_key": "llegó un commit más reciente durante la revisión; no se publicó nada",
    "k.refused_title": "No revisado — tu clave de Anthropic no fue aceptada",
    "k.refused_why": ("Las revisiones de esta cuenta usan la clave de Anthropic que guardaste en Ajustes, y "
                      "Anthropic no aceptó esa clave. Revisa la clave en tu consola de Anthropic; si hace falta, "
                      "guarda una nueva desde la tarjeta Clave de Anthropic en Ajustes."),
    "k.no_credit_title": "No revisado — tu cuenta de Anthropic se quedó sin crédito",
    "k.no_credit_why": ("Las revisiones de esta cuenta usan la clave de Anthropic que guardaste en Ajustes, y "
                        "Anthropic informó de que la cuenta de esta clave no tiene crédito. Revisa tu crédito en tu "
                        "consola de Anthropic; para usar otra clave, guárdala desde la tarjeta Clave de Anthropic en "
                        "Ajustes."),
    "d.moved_free_own_key": "llegó un commit más reciente antes de empezar la revisión; no se publicó nada",
    "d.moved_title": "Llegó un commit más reciente mientras se ejecutaba esta revisión",
    "d.moved_why": ("Como llegó un commit más reciente, esta revisión no se publicó: sus hallazgos describirían un "
                    "commit que ya no es el último."),
    "d.moved_next": "El commit más reciente entra en cola por separado, y lo que ocurra con él se indica aparte.",
    "d.capped": "sin revisar — se alcanzó el límite diario de {n} ejecuciones",
    "d.failed": "sin revisar — algo falló de nuestro lado",
    "d.nothing": "nada que revisar — el diff está vacío",
    "d.capped_week": "sin revisar — se alcanzó el límite semanal de {n} ejecuciones",
    "d.paused": "en pausa tras {n} commit{s} · menciona a {mention} para revisar",
    "d.paused_anon": "en pausa tras {n} commit{s} · menciona esta app para revisar",
    "d.auto_off": "la revisión automática está desactivada · menciona a {mention} para revisar",
    "d.auto_off_anon": "la revisión automática está desactivada · menciona esta app para revisar",
    "d.branch_skip": "los pull requests hacia {branch} no se revisan automáticamente · menciona a {mention} para revisar",
    "d.branch_skip_anon": "los pull requests hacia {branch} no se revisan automáticamente · menciona esta app para revisar",
    "d.no_key": "aún sin revisar · añade tu clave de Anthropic para empezar",
    "d.base_changed": ("La rama base cambió; esta revisión se hizo sobre la base anterior. El pull request se "
                       "volverá a revisar en el siguiente push."),
    "d.base_changed_short": "La rama base cambió; esta revisión se hizo sobre la base anterior.",
    "p.working": "🔍 Revisando{sha}…",
    "p.hello_key": ("👋 {product} está instalado aquí y estás en la lista de espera: activamos las cuentas a mano, "
                    "normalmente en un día. Este pull request está en cola y se revisará cuando tu cuenta esté "
                    "activa. Mira el estado en {url}. Las revisiones usan tu propia clave de Anthropic; puedes "
                    "añadirla en la misma dirección."),
    "f.suggestion": "**Cambio sugerido** — se hace commit en tu nombre, en esta rama.",
    "f.no_claim": "(sin afirmación)",
    "t.reaches": ("Uso fuera de este pull request: {reached} de sus archivos modificados, por {froms} "
                  "archivo{fs} en {sites} punto{ss}. Las flechas van del archivo que usa al archivo usado; "
                  "sus etiquetas nombran lo que se usa."),
    "t.drawn": "La imagen muestra los más usados: {hit}.",
    "t.dashed": ("Flecha discontinua: archivo importado, pero sin ninguna llamada directa encontrada "
                 "({n} de {total})."),
    "r.caption": ("*Inferido a partir del diff por `{model}` — una lectura, no un hecho "
                  "consultado. Las flechas de **Qué toca este cambio** son sitios de llamada; "
                  "estas no lo son.*"),
    "r.the_model": "el modelo",
    "c.not_metered": "sin medir",
    "c.ultra_off": "diffox ultra no está disponible ahora; esta revisión se hizo con diffox.",
    "c.not_priced": "sin precio — {note}",
    "c.secs": "{s:.0f} s",
    "c.mins": "{m} min {s:02d} s",
    "x.untranslated": ("*Este hallazgo se muestra en el idioma en que lo produjo el revisor — la "
                       "traducción no estuvo disponible en esta ejecución.*"),
    "x.reviewed": "revisado: `{sha}`",
    "x.reviewed_since": "revisado: `{base}..{sha}`",
    "x.rereview": "volver a revisar: `{mention} review`",
    "x.ultra_hint": "diffox ultra: `{mention} ultra review`",
    "x.settings": "ajustes",
    "v.head_minor": "{n} advertencia{s} · nada crítico",
    "v.head_blocking_only": "{n} hallazgo{s} crítico{s}",
    "v.head_blocking_and_minor": "{b} crítico(s) · {m} advertencia(s)",
    "v.head_suggestion": "{n} sugerencia{s} · nada crítico",
    "v.head_minor_and_suggestion": "{m} advertencia(s) · {o} sugerencia(s) · nada crítico",
    "v.head_blocking_and_suggestion": "{b} crítico(s) · {o} sugerencia(s)",
    "v.head_blocking_minor_and_suggestion": "{b} crítico(s) · {m} advertencia(s) · {o} sugerencia(s)",
    "v.head_held": "Ningún hallazgo publicado",
    "v.head_unknown": "{n} hallazgo{s} publicado{s}",
    "s.clean": "Nada en este cambio necesitaba un comentario.",
    "s.clean_since": "Nada en los cambios desde la última revisión necesitaba un comentario.",
    "s.no_severities_why": "La gravedad no estaba disponible al generar este comentario, así que aquí no se ordenan por gravedad.",
    "x.tier_high": "Alta",
    "x.tier_medium": "Media",
    "x.tier_low": "Baja",
    "c.type_bugfix": "Corrección de error",
    "c.type_feature": "Nueva funcionalidad",
    "c.type_refactor": "Refactorización",
    "c.type_migration": "Migración",
    "c.type_performance": "Rendimiento",
    "c.type_security": "Seguridad",
    "c.type_docs": "Documentación",
    "c.type_test": "Pruebas",
    "c.correctness": "corrección",
    "c.reliability": "fiabilidad",
    "c.security": "seguridad",
    "c.performance": "rendimiento",
    "c.api": "API",
    "c.tests": "pruebas",
    "c.documentation": "documentación",
    "c.maintainability": "mantenibilidad",
    "c.dependencies": "dependencias",
    "c.accessibility": "accesibilidad",
    "c.fold": "Qué cambia",
    "c.fold_touch": "Qué toca este cambio",
    "t.more": "Y {n} archivo{s} externo{s} más, sin dibujar.",
    "c.line_typed": "**{kind}**, según el autor: {sentence}",
    "c.line_plain": "Según el autor: {sentence}",
    "c.line_typed_code": "**{kind}** · {sentence}",
    "c.line_plain_code": "{sentence}",
    "x.details": "detalles",
    "x.changed_since": "Estas líneas cambiaron en `{sha}`.",
    "x.gone_since": "Este archivo ya no existe en `{sha}`.",
    "f.thumbs": "¿Te sirvió? 👍 / 👎 — diffox aprende a conocerte mejor, a ti y a tu repo.",
    "x.index_where": "ubicación",
    "x.index_what": "hallazgo",
    "s.no_findings_lead": "Sin hallazgos",
    "s.no_new_findings_lead": "Sin hallazgos nuevos",
    "s.nf_unknown_no_agents": "no se registró la lectura, así que no se distingue de una revisión que no examinó nada.",
    "s.superseded": "Revisión anterior — la reemplaza un resumen más reciente más abajo",
    "s.review_posted": "`{sha}` · {n} hallazgo{s} publicado{s}",
    "s.last_round": "Última ronda: {what}",
    "s.last_round_new": "{n} hallazgo{s} nuevo{s}",
    "s.last_round_none": "sin hallazgos nuevos",
    "s.last_round_changed": "{n} hallazgo{s} con líneas cambiadas",
    "x.round_new": "nuevo",
    "x.row_changed": "cambió en `{sha}`",
    "x.ultra_unavailable": "diffox ultra no está disponible ahora. Inténtalo más tarde o pide una revisión normal con `{mention} review`.",
    "x.ultra_unavailable_anon": "diffox ultra no está disponible ahora. Inténtalo más tarde.",
    "x.ultra_mapped": "En este repositorio no se puede pedir diffox ultra: sus revisiones usan una configuración fijada por el operador.",
    "x.pub_retired": "diffox no tiene un comando `publish`: publica como comentarios en esta pull request los problemas importantes que encuentra en el cambio.",
    "x.resolve_done": "✅ diffox marcó como resueltas sus conversaciones abiertas en esta pull request ({n}).",
    "x.resolve_none": "diffox no tiene conversaciones abiertas en esta pull request; no había nada que cerrar.",
    "x.resolve_permission": "No pude cerrar las conversaciones: el permiso de diffox para cerrar conversaciones aún no se ha aprobado en esta instalación. Puedes aprobarlo [en la configuración de la instalación]({link}); después basta con volver a escribir {command}.",
    "x.resolve_partial": "✅ Conversaciones marcadas como resueltas: {n}; no se pudieron marcar: {m}. Para volver a intentarlo, escribe {command}.",
    "x.resolve_failed": "No pude cerrar las conversaciones: no se pudo marcar como resuelta ninguna de las conversaciones abiertas de diffox en esta pull request ({n}). Para volver a intentarlo, escribe {command}.",
    "w.declined_undo": "Quita el 👎 del comentario anterior y se publicará de nuevo.",
    "w.declined_see": "Comentario anterior",
    "w.declined": "{n} hallazgo{s} no publicado{s} de nuevo — marcado{s} con 👎 en un pull request anterior de este repositorio.",
    "w.declined_here": "{n} hallazgo{s} no publicado{s} de nuevo — marcado{s} con 👎 en este pull request.",
    "x.sev_blocking": "Crítico",
    "x.sev_minor": "Advertencia",
    "x.sev_suggestion": "Sugerencia",
    "x.prompt_open": "Corregir esto con un asistente de IA",
    "x.prompt_open_one": "Corregir este punto con un asistente de IA",
    "x.prompt_head": (
        "Estás corrigiendo hallazgos de una revisión de código automática de este pull request.\n"
        "Cada punto de abajo es una AFIRMACIÓN, no un hecho: compruébala contra el código "
        "antes de cambiar nada.\n"
        "Si una afirmación no se sostiene, NO cambies el código — dilo en una respuesta "
        "en el pull request, indicando el motivo, y pasa al siguiente punto."),
    "x.quote_label": "Citado del archivo, literalmente:",
    "x.fix_label": "Corrección sugerida:",
    "p.pending_lede_no_agents": "diffox está leyendo el cambio. El resultado sustituirá a este comentario.",
    "p.pending_size": "**{n} archivo{s}** modificado{s} · {added} {removed}",
    "p.pending_size_files": "**{n} archivo{s}** modificado{s}",
    "d.stage_prepared_no_agents": "diffox lee · {n} archivo{s} preparado{s}",
    "d.stage_verified": "escribiendo los comentarios",
    "d.failed_title": 'Esta revisión no llegó a terminar',
    "d.failed_why": 'Algo falló de nuestro lado, no en tu pull request. Los detalles están en nuestros registros; aquí no se te oculta nada sobre tu código.',
    "d.failed_next": 'Se reintenta automáticamente, hasta {n} veces. Si no llega nada, haz push de un commit y se revisará el siguiente.',
    "d.gave_up_title": "Esta revisión no se pudo publicar",
    "d.gave_up_next": ("No se reintenta por sí sola — escribe `{command}` para reintentarla, o haz push de un "
                       "commit y se revisará el siguiente."),
    "d.gave_up_next_command": "No se reintenta por sí sola — escribe `{command}` para reintentarla.",
    "d.gave_up_next_anon": "No se reintenta por sí sola — haz push de un commit y se revisará el siguiente.",
    "n.capped_day_title": "No revisado — se alcanzó el límite diario de {n} revisiones",
    "n.capped_week_title": "No revisado — se alcanzó el límite semanal de {n} revisiones",
    "n.capped_next_own_key": ("El límite se restablece en el siguiente periodo y entonces se revisará el próximo "
                              "commit aquí; puedes cambiar el límite en los ajustes."),
    "n.no_key_title": "Aún sin revisar — añade tu clave de Anthropic",
    "n.no_key_why": ("diffox ejecuta las revisiones con la propia clave de Anthropic de tu cuenta; Anthropic te "
                     "factura el uso del modelo y diffox no cobra nada."),
    "n.no_key_next": ("Añade la clave desde la tarjeta Clave de Anthropic en Ajustes; en cuanto lo hagas, este pull "
                      "request se revisará solo."),
    "x.add_key": "Añadir tu clave de Anthropic",
    "n.paused_title": "Las revisiones automáticas están en pausa en este pull request",
    "n.paused_why": "Tras {n} commit{s} revisado{s}, los nuevos commits de aquí ya no se revisan automáticamente.",
    "n.auto_off_title": "La revisión automática está desactivada",
    "n.paused_next_own_key": "Escribe `{mention} review` para revisar el último commit.",
    "n.paused_next_anon_own_key": "Menciona esta app para revisar el último commit.",
    "b.reviewing": "**Revisando `{sha}`…**",
    "b.reviewing_ultra": "**diffox ultra está revisando · `{sha}`**",
    "b.reviewing_old": "Los hallazgos de abajo son del commit anterior (`{old}`).",
    "b.paused_below": "La última revisión de abajo es de `{sha}`.",
    "b.failed_below": "Los hallazgos de abajo siguen siendo de `{sha}`.",
    "b.pointer": "Revisión anterior · la actual está más abajo",
    "g.details": "Detalles en diffox ↗",
    "g.searching": "Revisando…",
    "g.searching_ultra": "diffox ultra está revisando…",
    "g.searching_line": "Puede tardar unos minutos; este mensaje se actualiza solo cuando termina la revisión.",
    "g.open": "{n} hallazgo{s} abierto{s}",
    "g.fixed": "{n} corregido{s}",
    "g.no_open": "Sin hallazgos abiertos",
    "g.fixed_n": "{n} hallazgo{s} corregido{s}",
    "g.closed_n": "{n} hallazgo{s} resuelto{s}",
    "g.h_findings": "Hallazgos",
    "g.h_unplaced": "Hallazgos que no se pudieron comentar en una línea",
    "g.h_fixed": "Corregidos ({n})",
    "g.h_change": "Qué cambia",
    "g.cmd_review": "Revisar de nuevo",
    "g.cmd_ultra": "Revisar a fondo con diffox ultra",
    "g.previous": "de la revisión anterior",
    "g.pill_fixed": "Corregido",
    "g.review_body": "**{n} hallazgo{s} nuevo{s}**",
    "g.fixed_line": "✅ Corregido en `{sha}` — {why}",
    "g.fixed_line_bare": "✅ Corregido en `{sha}`",
    "g.left_line": "✅ Este pull request ya no cambia este archivo desde `{sha}`",
    "g.h_commands": "Comandos",
    "g.commands_hint": "Marca una casilla para ejecutarlo.",
    "g.h_release": "En esta versión",
    "g.release_more": "y {n} pull request{s} más",
    "g.release_seen": "Ya revisado",
    "g.release_one": ("Esta versión trae un solo cambio: #{pr}. Tuvo su propia revisión en su pull request, así que el "
                      "mismo código no se revisó de nuevo."),
    "d.release_seen": "Ya revisado en #{pr}",
}

#: IN THE ORDER A SETTINGS MENU SHOWS THEM. `records.LANGS` is derived from this mapping
#: and the console's menu from `LANGUAGE_NAMES`, so a table added here is a language the
#: product offers — one set, read by the gate and by the menu (`CLAUDE.md`, "a gate and
#: the value it selects must search the same set").
# ITALIAN (2026-09-06), a FULL table like the four before it — `t()` falls back to `_EN` per
# key, so a half-translated table would ship a comment that changes language mid-sentence.
#
# 🔑 NO PLURAL SUFFIX, AND EVERY COUNTED NOUN IS PHRASED AROUND IT. Italian pluralises by
# changing the ending (rilievo → rilievi, agente → agenti), never by appending, so the one
# suffix `{s}` can add fits no Italian noun. `PLURAL_S["it"]` is therefore empty, as
# Turkish's is, and each counted sentence puts the number AFTER the noun as a figure
# ("Rilievi pubblicati: {n}") or counts something invariant ("{n} file", "{n} commit" — both
# are loanwords that do not inflect). A bare class count is the same figure after its plural
# ("critici: {n}", "avvisi: {n}", "suggerimenti: {n}"). Address: tu, which is what Italian
# developer tools use.
#
# `rilievo` for a finding (what a reviewer raises — "segnalazione" is a report, "problema"
# prejudges), and `review` for the review — the word the site and the console already used;
# `revisione` sat beside it on the same surfaces until 2026-09-13. `Critico` / `Avviso` /
# `Suggerimento` are the classes' words (2026-10-23), on the badge as they are and counted in
# their plurals.
_IT: dict[str, str] = {
    "h.findings": "### 🔎 Rilievi",
    "h.reading": "### 🧠 Come il modello legge questa modifica",
    "s.advice_blocking": "da leggere prima del merge",
    "d.no_findings": "nessun rilievo",
    "d.no_new_findings": "nessun nuovo rilievo",
    "d.none_posted": "nessun rilievo pubblicato",
    "d.no_artifact": "la review non ha prodotto alcun artefatto dei rilievi",
    "d.serious": "critici: {n}",
    "d.minor": "avvisi: {n}",
    "d.suggestion": "suggerimenti: {n}",
    "d.files": "{n} file",
    "d.reviewing": "review in corso…",
    "d.moved_own_key": "è arrivato un commit più recente durante la review; nulla è stato pubblicato",
    "k.refused_title": "Nessuna review — la tua chiave Anthropic non è stata accettata",
    "k.refused_why": ("Le review di questo account usano la chiave Anthropic che hai salvato nelle Impostazioni, e "
                      "Anthropic non ha accettato questa chiave. Controlla la chiave nella tua console Anthropic; se "
                      "serve, salvane una nuova dalla scheda Chiave Anthropic nelle Impostazioni."),
    "k.no_credit_title": "Nessuna review — il tuo account Anthropic ha esaurito il credito",
    "k.no_credit_why": ("Le review di questo account usano la chiave Anthropic che hai salvato nelle Impostazioni, e "
                        "Anthropic ha segnalato che l'account di questa chiave non ha più credito. Controlla il tuo "
                        "credito nella tua console Anthropic; per usare un'altra chiave, salvala dalla scheda Chiave "
                        "Anthropic nelle Impostazioni."),
    "d.moved_free_own_key": "è arrivato un commit più recente prima dell'inizio della review; nulla pubblicato",
    "d.moved_title": "È arrivato un commit più recente durante questa review",
    "d.moved_why": ("Poiché è arrivato un commit più recente, questa review non è stata pubblicata: i suoi rilievi "
                    "descriverebbero un commit che non è più l'ultimo."),
    "d.moved_next": "Il commit più recente è in coda per conto suo, e cosa gli succede viene detto a parte.",
    "d.capped": "nessuna review — il limite giornaliero di {n} esecuzioni è esaurito",
    "d.failed": "nessuna review — qualcosa è andato storto da parte nostra",
    "d.nothing": "niente da esaminare — il diff è vuoto",
    "d.capped_week": "nessuna review — il limite settimanale di {n} esecuzioni è esaurito",
    "d.paused": "in pausa dopo {n} commit · scrivi {mention} per una review",
    "d.paused_anon": "in pausa dopo {n} commit · menziona questa app per una review",
    "d.auto_off": "la review automatica è disattivata · scrivi {mention} per una review",
    "d.auto_off_anon": "la review automatica è disattivata · menziona questa app per una review",
    "d.branch_skip": "le pull request verso {branch} non vengono revisionate automaticamente · scrivi {mention} per una review",
    "d.branch_skip_anon": "le pull request verso {branch} non vengono revisionate automaticamente · menziona questa app per una review",
    "d.no_key": "ancora nessuna review · aggiungi la tua chiave Anthropic per iniziare",
    "d.base_changed": ("Branch di base cambiato; questa review si riferisce alla base precedente. Al prossimo push la "
                       "pull request riceverà una nuova review."),
    "d.base_changed_short": "Branch di base cambiato; questa review si riferisce alla base precedente.",
    "p.working": "🔍 Review in corso{sha}…",
    "p.hello_key": ("👋 {product} è installato qui e sei in lista d'attesa: abilitiamo gli account a mano, di "
                    "solito entro un giorno. Questa pull request è in coda e riceverà la review appena il tuo "
                    "account sarà abilitato. Vedi lo stato su {url}. Le review usano la tua chiave Anthropic; "
                    "puoi aggiungerla allo stesso indirizzo."),
    "f.suggestion": "**Modifica suggerita** — committata a tuo nome, su questo branch.",
    "f.no_claim": "(nessuna affermazione)",
    "t.reaches": ("Uso dall'esterno di questa pull request — file modificati: {reached}; file esterni che "
                  "li usano: {froms}; punti d'uso: {sites}. Le frecce vanno dal file che usa al file usato; "
                  "le etichette indicano cosa viene usato."),
    "t.drawn": "Nell'immagine, i più usati: {hit}.",
    "t.dashed": ("Freccia tratteggiata: file importato, ma nessuna chiamata diretta trovata "
                 "({n} su {total})."),
    "r.caption": ("*Ricavato dal diff da `{model}` — una lettura, non un fatto verificato. Le frecce "
                  "in **Cosa tocca questa modifica** sono call site; queste no.*"),
    "r.the_model": "il modello",
    "c.not_metered": "non misurato",
    "c.ultra_off": "diffox ultra non è disponibile al momento; questa review è stata fatta con diffox.",
    "c.not_priced": "non prezzato — {note}",
    "c.secs": "{s:.0f}s",
    "c.mins": "{m}m {s:02d}s",
    "x.untranslated": ("*Questo rilievo è mostrato nella lingua in cui è stato generato — la traduzione non era "
                       "disponibile in questa esecuzione.*"),
    "x.reviewed": "review di `{sha}`",
    "x.reviewed_since": "review di `{base}..{sha}`",
    "x.rereview": "nuova review: `{mention} review`",
    "x.ultra_hint": "diffox ultra: `{mention} ultra review`",
    "x.settings": "impostazioni",
    "v.head_minor": "Avvisi: {n} · niente di critico",
    "v.head_blocking_only": "Rilievi critici: {n}",
    "v.head_blocking_and_minor": "Critici: {b} · avvisi: {m}",
    "v.head_suggestion": "Suggerimenti: {n} · niente di critico",
    "v.head_minor_and_suggestion": "Avvisi: {m} · suggerimenti: {o} · niente di critico",
    "v.head_blocking_and_suggestion": "Critici: {b} · suggerimenti: {o}",
    "v.head_blocking_minor_and_suggestion": "Critici: {b} · avvisi: {m} · suggerimenti: {o}",
    "v.head_held": "Nessun rilievo pubblicato",
    "v.head_unknown": "Rilievi pubblicati: {n}",
    "s.clean": "Nulla in questa modifica richiedeva un commento.",
    "s.clean_since": "Nulla nelle modifiche successive all'ultima review richiedeva un commento.",
    "s.no_severities_why": "Le gravità non erano disponibili in questo rendering, quindi qui non sono ordinati per gravità.",
    "x.tier_high": "Alta",
    "x.tier_medium": "Media",
    "x.tier_low": "Bassa",
    "c.type_bugfix": "Correzione di bug",
    "c.type_feature": "Nuova funzionalità",
    "c.type_refactor": "Refactoring",
    "c.type_migration": "Migrazione",
    "c.type_performance": "Prestazioni",
    "c.type_security": "Sicurezza",
    "c.type_docs": "Documentazione",
    "c.type_test": "Test",
    "c.correctness": "correttezza",
    "c.reliability": "affidabilità",
    "c.security": "sicurezza",
    "c.performance": "prestazioni",
    "c.api": "API",
    "c.tests": "test",
    "c.documentation": "documentazione",
    "c.maintainability": "manutenibilità",
    "c.dependencies": "dipendenze",
    "c.accessibility": "accessibilità",
    "c.fold": "Cosa cambia",
    "c.fold_touch": "Cosa tocca questa modifica",
    "t.more": "Altri file esterni non disegnati: {n}.",
    "c.line_typed": "**{kind}**, secondo l'autore: {sentence}",
    "c.line_plain": "Secondo l'autore: {sentence}",
    "c.line_typed_code": "**{kind}** · {sentence}",
    "c.line_plain_code": "{sentence}",
    "x.details": "dettagli",
    "x.changed_since": "Queste righe sono cambiate in `{sha}`.",
    "x.gone_since": "Questo file non esiste più in `{sha}`.",
    "f.thumbs": "Utile? 👍 / 👎 — diffox impara a conoscere meglio te e il tuo repo.",
    "x.index_where": "posizione",
    "x.index_what": "rilievo",
    "s.no_findings_lead": "Nessun rilievo",
    "s.no_new_findings_lead": "Nessun nuovo rilievo",
    "s.nf_unknown_no_agents": ("non è stata registrata la lettura, quindi non si può distinguere da una review "
                               "che non ha esaminato nulla."),
    "s.superseded": "Review precedente — la sostituisce un riepilogo più recente più sotto",
    "s.review_posted": "`{sha}` · rilievi pubblicati: {n}",
    "s.last_round": "Ultimo giro — {what}",
    "s.last_round_new": "rilievi nuovi: {n}",
    "s.last_round_none": "nessun nuovo rilievo",
    "s.last_round_changed": "rilievi con righe cambiate: {n}",
    "x.round_new": "nuovo",
    "x.row_changed": "cambiato in `{sha}`",
    "x.ultra_unavailable": "diffox ultra non è disponibile al momento. Riprova più tardi oppure chiedi una review normale con `{mention} review`.",
    "x.ultra_unavailable_anon": "diffox ultra non è disponibile al momento. Riprova più tardi.",
    "x.ultra_mapped": "In questo repository non si può chiedere diffox ultra: le sue review usano una configurazione fissata dall'operatore.",
    "x.pub_retired": "diffox non ha un comando `publish`: pubblica come commenti su questa pull request i problemi importanti che trova nella modifica.",
    "x.resolve_done": "✅ diffox ha segnato come risolte le sue conversazioni aperte in questa pull request: {n}.",
    "x.resolve_none": "diffox non ha conversazioni aperte in questa pull request; non c'era nulla da chiudere.",
    "x.resolve_permission": "Non sono riuscito a chiudere le conversazioni: il permesso di diffox di chiudere le conversazioni non è ancora stato approvato in questa installazione. Puoi approvarlo [nelle impostazioni dell'installazione]({link}); poi basta scrivere di nuovo {command}.",
    "x.resolve_partial": "✅ Conversazioni segnate come risolte: {n}; non è stato possibile segnarne {m}. Per riprovare, scrivi {command}.",
    "x.resolve_failed": "Non sono riuscito a chiudere le conversazioni: nessuna delle conversazioni aperte di diffox in questa pull request ({n}) è stata segnata come risolta. Per riprovare, scrivi {command}.",
    "w.declined_undo": "Togli il 👎 dal commento precedente e verrà ripubblicato.",
    "w.declined_see": "Commento precedente",
    "w.declined": "Rilievi non ripubblicati: {n} — già segnati con 👎 in una pull request precedente di questo repository.",
    "w.declined_here": "Rilievi non ripubblicati: {n} — già segnati con 👎 in questa pull request.",
    "x.sev_blocking": "Critico",
    "x.sev_minor": "Avviso",
    "x.sev_suggestion": "Suggerimento",
    "x.prompt_open": "Correggili con un assistente AI",
    "x.prompt_open_one": "Correggilo con un assistente AI",
    "x.prompt_head": (
        "Stai correggendo i rilievi di una code review automatica di questa pull request.\n"
        "Ogni voce qui sotto è un'AFFERMAZIONE, non un fatto: verificala sul codice prima di "
        "cambiare qualcosa.\n"
        "Se un'affermazione non regge, NON cambiare il codice — dillo in una risposta sulla "
        "pull request, con il tuo motivo, e passa alla voce successiva."),
    "x.quote_label": "Citato dal file, alla lettera:",
    "x.fix_label": "Correzione suggerita:",
    "p.pending_lede_no_agents": "diffox sta leggendo la modifica. Il risultato sostituirà questo commento.",
    "p.pending_size": "**File modificati: {n}** · {added} {removed}",
    "p.pending_size_files": "**File modificati: {n}**",
    "d.stage_prepared_no_agents": "diffox sta leggendo · file preparati: {n}",
    "d.stage_verified": "sto scrivendo i commenti",
    "d.failed_title": "Questa review non è terminata",
    "d.failed_why": "Qualcosa è fallito da parte nostra, non nella tua pull request. I dettagli sono nei nostri log; qui non ti viene nascosto nulla sul tuo codice.",
    "d.failed_next": ("Viene ritentata automaticamente, fino a un massimo di {n} volte. Se non arriva nulla, "
                      "fai push di un nuovo commit e la review verrà fatta su quello."),
    "d.gave_up_title": "Non è stato possibile pubblicare questa review",
    "d.gave_up_next": ("Non viene ritentata da sola — scrivi `{command}` per riprovare, oppure fai push di un "
                       "nuovo commit e la review verrà fatta su quello."),
    "d.gave_up_next_command": "Non viene ritentata da sola — scrivi `{command}` per riprovare.",
    "d.gave_up_next_anon": ("Non viene ritentata da sola — fai push di un nuovo commit e la review verrà fatta su "
                            "quello."),
    "n.capped_day_title": "Nessuna review — il limite giornaliero di {n} review è esaurito",
    "n.capped_week_title": "Nessuna review — il limite settimanale di {n} review è esaurito",
    "n.capped_next_own_key": ("Il limite si riapre con il periodo successivo e a quel punto verrà fatta la review del "
                              "prossimo commit; il limite stesso lo puoi cambiare nelle impostazioni."),
    "n.no_key_title": "Ancora nessuna review — aggiungi la tua chiave Anthropic",
    "n.no_key_why": ("diffox esegue le review con la chiave Anthropic del tuo account; l'uso del modello te lo "
                     "fattura Anthropic, e diffox non addebita nulla."),
    "n.no_key_next": ("Aggiungi la chiave dalla scheda Chiave Anthropic nelle Impostazioni; appena lo fai, la "
                      "review di questa pull request parte da sola."),
    "x.add_key": "Aggiungi la tua chiave Anthropic",
    "n.paused_title": "Le review automatiche sono in pausa per questa pull request",
    "n.paused_why": "Dopo la review di {n} commit, i nuovi commit qui non ricevono più la review automatica.",
    "n.auto_off_title": "La review automatica è disattivata",
    "n.paused_next_own_key": "Scrivi `{mention} review` per avviare la review dell'ultimo commit.",
    "n.paused_next_anon_own_key": "Menziona questa app per avviare la review dell'ultimo commit.",
    "b.reviewing": "**Review in corso per `{sha}`…**",
    "b.reviewing_ultra": "**Review diffox ultra in corso · `{sha}`**",
    "b.reviewing_old": "I rilievi qui sotto riguardano il commit precedente (`{old}`).",
    "b.paused_below": "L'ultima review qui sotto riguarda `{sha}`.",
    "b.failed_below": "I rilievi qui sotto riguardano ancora `{sha}`.",
    "b.pointer": "Review precedente · la versione aggiornata è più sotto",
    "g.details": "Dettagli su diffox ↗",
    "g.searching": "Review in corso…",
    "g.searching_ultra": "Review diffox ultra in corso…",
    "g.searching_line": "Può richiedere qualche minuto; questo messaggio si aggiorna da solo al termine della review.",
    "g.open": "Rilievi aperti: {n}",
    "g.fixed": "corretti: {n}",
    "g.no_open": "Nessun rilievo aperto",
    "g.fixed_n": "Rilievi corretti: {n}",
    "g.closed_n": "Rilievi risolti: {n}",
    "g.h_findings": "Rilievi",
    "g.h_unplaced": "Rilievi che non è stato possibile commentare su una riga",
    "g.h_fixed": "Corretti ({n})",
    "g.h_change": "Cosa cambia",
    "g.cmd_review": "Rivedi di nuovo",
    "g.cmd_ultra": "Review più approfondita con diffox ultra",
    "g.previous": "dalla review precedente",
    "g.pill_fixed": "Corretto",
    "g.review_body": "**Rilievi nuovi: {n}**",
    "g.fixed_line": "✅ Corretto in `{sha}` — {why}",
    "g.fixed_line_bare": "✅ Corretto in `{sha}`",
    "g.left_line": "✅ Questa pull request non modifica più questo file da `{sha}`",
    "g.h_commands": "Comandi",
    "g.commands_hint": "Spunta una casella per eseguirlo.",
    "g.h_release": "In questo rilascio",
    "g.release_more": "Altre pull request: {n}",
    "g.release_seen": "Già esaminato",
    "g.release_one": ("Questo rilascio porta una sola modifica: #{pr}. Ha avuto la propria review nella sua pull "
                      "request, quindi lo stesso codice non ha avuto una seconda review."),
    "d.release_seen": "Già esaminato in #{pr}",
}

TABLES: dict[str, dict[str, str]] = {"en": _EN, "tr": _TR, "de": _DE, "fr": _FR, "es": _ES,
                                     "it": _IT}

#: How each language names itself, for a menu a reader picks from. Native names, because
#: the reader choosing "Deutsch" may not read the word "German".
LANGUAGE_NAMES: dict[str, str] = {"en": "English", "tr": "Türkçe", "de": "Deutsch",
                                  "fr": "Français", "es": "Español", "it": "Italiano"}

#: The same languages named in English, for an instruction to a model: "translate into
#: tr" leans on the model knowing ISO codes, "translate into Turkish" does not.
LANGUAGE_IN_ENGLISH: dict[str, str] = {"en": "English", "tr": "Turkish", "de": "German",
                                       "fr": "French", "es": "Spanish", "it": "Italian"}

def reader_language(code: "str | None") -> "str | None":
    """The reader's language as a normalised code, or `None` when there is not one.

    ONE DERIVATION, EVERY DOOR. "Is there a second language to write?" was asked by
    `llm.schemas.finding_list_schema` (which added three fields), by
    `hunt.ensemble._reader_language_instruction` (which named it to the model) — both the
    lens engine's, deleted on 2026-11-24 — and by `harness.cli` (which forwards it into
    `review()`), and each of them used to spell the answer by hand as
    `not lang or lang.strip().lower() == "en"`.

    🔴 ALL THREE SPELLINGS LET `" "` THROUGH: a whitespace-only code is TRUTHY, so
    `not lang` is False, and `"".lower()` is not `"en"`, so the guard fell through — the
    schema declared three reader fields and the user turn asked for them in a language it
    named as the empty string. Three hand-written copies of one question is the
    duplication CLAUDE.md names, and a review sees only the copy in its own diff; a third
    clause added to one of them would have left the other two.

    `en`, empty, blank and `None` are all "no second language", and surrounding
    whitespace is TRIMMED rather than treated as a different language — `" tr "` is `tr`,
    not a fourth thing. Case is folded for the same reason: `TR` is a code a human typed.
    """
    normalised = (code or "").strip().lower()
    return None if not normalised or normalised == "en" else normalised


#: Turkish has no plural suffix on a counted noun ("2 bulgu", not "2 bulgular"), so the
#: `{s}` slot every English plural uses must resolve to nothing here. Kept as data rather
#: than as an `if lang == "tr"` in the renderer: the next language decides for itself.
#: German has no single plural suffix; its counted nouns were CHOSEN to share `-en`
#: (Feststellung, Datei, Referenz) — see the note above `_DE`.
#: Italian pluralises by changing the ending, never by appending, so its table phrases
#: every count around the slot (see the note above `_IT`) and the suffix is empty.
PLURAL_S = {"en": "s", "tr": "", "de": "en", "fr": "s", "es": "s", "it": ""}

#: THE ONLY SLOTS A TRANSLATION MAY LEAVE UNUSED. Every other slot carries DATA — a count,
#: a path, a finding id — and dropping one prints a sentence with the fact missing. A test
#: enforces exactly this split; it is a list rather than a naming rule because "any slot
#: whose name is short" is not a rule, and a new plural has to be declared here to be
#: allowed to vanish.
#:
#: There are three because one string needs two plurals at once (`t.reaches` counts
#: references and files), and `{s}` twice in one format string is one slot, not two.
PLURAL_SLOTS = frozenset({"s", "ss", "fs"})


#: The language the render in progress speaks, or `None` outside one. A context variable
#: rather than a module global because it is set around a render and must not leak past it.
_ACTIVE: contextvars.ContextVar[str | None] = contextvars.ContextVar("diffox_lang", default=None)


def resolve(code: str | None = None) -> str:
    """The language a render speaks, from an explicit choice or the environment.

    An unknown value falls back to the default rather than raising, because a misconfigured
    installation should still get its review — but an unknown value is not silently English
    either, since the default is what the product ships as. An empty string is not a choice:
    a column that has never been written reads as NULL here and must not shadow the caller's
    default with `""`.
    """
    want = ((code or "").strip() or naming.usable("LANG") or DEFAULT).strip().lower()
    return want if want in TABLES else DEFAULT



def for_tenant(code: "str | None") -> str:
    """The language for ONE installation, never the process's own.

    🔴 `resolve` FALLS THROUGH TO `PROOFREAD_LANG`, WHICH IS RIGHT FOR A CLI AND WRONG
    FOR A WORKER. One process serves many installations, so an absent choice must not
    mean "whatever this machine was started with" — otherwise one tenant's status rows
    speak another tenant's language, or the operator's.

    AND AN ABSENT CHOICE MEANS ENGLISH, NOT `DEFAULT`. The two are different defaults and
    the difference is the product's: `DEFAULT` is `tr`, this repository's own language and
    the right answer for its CLI; `Settings.default_lang` is `en`, because the service is
    installed by strangers. Falling back to `DEFAULT` here is the defect this project
    already shipped once — every hosted review came out in Turkish for everybody, because
    the engine was handed no language and fell through to the module's own.

    The literal is not imported from `Settings` because a renderer
    may not depend on the service.

    AND BLANK IS ABSENT. `None` and `""` were already handled by the caller's `or`; a
    blank-but-truthy `"   "` was not — it survives the `or`, and `resolve` then strips it
    to nothing and reaches the environment anyway. That door was closed in one call site
    and left open in the other, which is what makes this a function rather than a line
    repeated twice.
    """
    named = (code or "").strip()
    return resolve(named) if named else "en"

@contextlib.contextmanager
def speaking(code: str | None):
    """Bind one resolved language for the duration of a render.

    Yields the resolved code so the caller can record what it actually spoke rather than
    what it asked for — the two differ whenever an installation names a language this
    surface does not have a table for.
    """
    chosen = resolve(code)
    token = _ACTIVE.set(chosen)
    try:
        yield chosen
    finally:
        _ACTIVE.reset(token)


def lang() -> str:
    """The active language: the one bound by `speaking`, else the environment's."""
    return _ACTIVE.get() or resolve(None)


def plural(n: int, code: str | None = None) -> str:
    return PLURAL_S[code or lang()] if n != 1 else ""


def t(key: str, code: str | None = None, **kw) -> str:
    """One string, formatted. Raises on an unknown key rather than printing the key.

    A `KeyError` here fails the summary step, which is `continue-on-error` — so a typo
    costs the comment and not the review, and it is loud in the log. Printing the key
    instead would ship `h.summary` to a customer.
    """
    code = code or lang()
    table = TABLES[code]
    text = table[key] if key in table else _EN[key]
    # THE PLURAL MARKER FOLLOWS THE COUNT. English needs `{s}` on a handful of nouns and
    # its callers pass it; French and Spanish inflect the severity word too ("2 critiques",
    # "1 crítico") in strings whose callers pass only `n`. So a translation may put `{s}`
    # beside any `{n}` and it is filled here — which is also why an added `{s}` is the one
    # slot `test_every_language_uses_the_same_format_slots` lets a translation invent.
    if kw and "s" not in kw and "n" in kw and "{s}" in text:
        kw["s"] = plural(int(kw["n"]), code)
    return text.format(**kw) if kw else text


#: 🔴 THE PLACEHOLDER FORECASTS NOTHING, AND THAT IS THE POINT. `p.working` read
#: "this takes about a minute" in both languages — true of `gemini-3.7-flash`, whose
#: median hosted review was 53s. The shipped seat moved to `z-ai/glm-5.3-flash` on
#: 2026-08-31 and its median is 1047s, so the sentence became a promise the product
#: could not keep, in front of the customer, on every single review. It was spotted by
#: reading the placeholder on this project's own pull request.
#:
#: A DURATION IS A FUNCTION OF THE SHIPPED MODEL, and `CLAUDE.md` refuses a status that
#: is a function of configuration living in prose. Naming a bigger number would only
#: move the day it goes stale. The placeholder's job is to say the work STARTED — the
#: comment it replaces says what happened, and it arrives when it arrives.
