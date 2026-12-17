"""THE LOOK: one agentic pass over the whole pull request by one Claude model, reading the repository at the head commit
through four read-only tools until it submits at most `MAX_COMMENTS` comments — the engine of both editions since the
2026-10-31 measurements:

    diffox        Claude Haiku 5.5 at effort high   (arm `look`)
    diffox ultra  Claude Sonnet 5.5 at effort xhigh  (arm `look-ultra`)

WHAT WAS MEASURED IS WHAT RUNS: H16b's instructions with H26d's working method (`SYSTEM`, byte for byte — a test holds its
hash), H26d's Claude-Code-like tools (`look.tree`), a soft budget of 40 calls warned from 32, H15b's leads
(`look.leads`), H16's task text (`task_text`), the product's tool loop (`LLMClient.run_tools`) at the client's own
max_tokens, and the first 8 well-formed comments published as they came — no fold, no severity band, no selector.

ONE ADDITION THE MEASUREMENT DID NOT HAVE, and why: a turn that ends with text and no tool call is asked once more for
`submit_review` (`run_tools(nudges=1)`). Measured, such a turn ended the look with nothing (1 of 18 Opus reviews, S83);
nudged, the model's verified problems still reach the author. A look that answers nothing after the nudge is a dead
review, raised by name: never an empty review that reads like a clean change.

ONE CHANGE SINCE, and on whose measurement: the diff in the task text runs to `DIFF_CHARS` = 100,000 characters, not
H16's 30,000. At 30,000 a change of a dozen files already left most of its diffs out, and every file left out is named
unread on the pull request. Measured for diffox only (S91: serious catch level with the live look in one pooled draw,
correct share level, cost a review +30%); ultra runs the same cap unmeasured.

A SECOND CHANGE, and on whose measurement: the repository's own rules reach the model that writes the comments. Until
2026-11-07 `prepare` read the rules file (`harness/prepare._SPEC_FILES`) and the look never sent it on, while the front
door, the posts and the console said a review reads it. A repository with rules — its rules file, or a root
`REVIEW.md` — now gets them in the task text (`rules_sections`, between the commit messages and the file list) and
`SYSTEM_WITH_RULES` (two passages: a rule a changed line goes against is a problem to report, after every problem that
breaks something, within the same limits, severity medium, the rule named). A repository with neither gets `SYSTEM` and
the task text byte for byte as before. Measured on a public benchmark of 100 pull requests whose repositories all carry
a rules file (E2 and E3; one draw an arm, Haiku 5.5 at high): rule-violation goldens 16/85 -> 68/85, bug goldens level
once the comments that cite a rule are set aside (156 vs 155 on the 89 paired pull requests of E3), 2.45 -> 3.33
comments a pull request, mean bill a review $0.0116 -> $0.0145 — over the 25% the run had fixed in advance, by 0.4
points, and accepted. `REVIEW.md` rides on the same passages unmeasured: none of the measured repositories has one.
Ultra runs the same text unmeasured, as it runs the diff cap.

A THIRD CHANGE, and on whose measurement: `submit_review` is declared `strict`, so the API holds what the model hands it
to `SCHEMA` and the comment list cannot arrive as text. Until 2026-11-10 nothing held it. A list sent as JSON text with
one slip in it — a colon where a comma belongs, in the one such answer that was kept — could not be read, and the look
was raised dead with everything it had verified. Counted on every stored first attempt of the look: 5 of the 289 that
carried the rules passages ended on `submit_review` with no list the look could read, none of the 492 that did not.
Measured for diffox on that benchmark's 63 pull requests of at most 10 changed files, one draw against two stored draws
of the same call without the flag: the list arrived as a list in 63 of 63 and no look was dead; on the 62 pull requests
all three draws answered, known bugs by meaning 106 of 202 against 108 and 108, comments judged wrong 6 against 3 and 4
(three wrong claims against two and three), cost a review $0.0085 against $0.0086 and $0.0084; the first request's
prompt tokens are equal on all 63, so the flag adds nothing to what a request is billed for. A set of 63 cannot show
that the rate of dead looks fell: that rests on the API's guarantee. Ultra's look was sent the same definition once and
took it; its reviews under the flag are otherwise unmeasured. Which model each edition's arm reads with, and that both
arms run this one pipeline and so this one tool list, is configuration and not stated here. `comments_of` still reads a
list sent as text, and a look whose answer cannot be read now says in its error what arrived (`_why_unreadable`): of the
five dead looks, four left no trace of what they had sent.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from typing import Optional

from diffox.config import Config, Refused
from diffox.govern.taxonomy import tag_finding
from diffox.look.findings import CATEGORY_OF, SEVERITY_OF, to_finding
from diffox.look.diff_blocks import CODE, split_diff
from diffox.look.tools import FINAL_TOOL, TOOLS  # noqa: F401 - re-exported: the look's own names
from diffox.llm import call_stage
from diffox.look import leads as lead_stage
from diffox.look.leads import LeadRepo, LeadRun, diff_files, lead_run, render_leads
from diffox.look.tree import BUDGET_CALLS, export_head, tool_runner
from diffox.models import Finding, ReviewInput
from diffox.pipeline_run import PipelineRun as _Pipeline, pack_of as _pack_of
from diffox.understand.intent import infer_intent
from diffox.understand.risk import score_risk
from diffox.finding_ids import disambiguate_ids

#: H16's task text limits: the description's first 3,000 characters, 30 commit subjects, 150 listed files, the diff of
#: the files with the most added source lines up to `DIFF_CHARS` characters (H16's 30,000, raised by S91: the docstring's
#: diff-cap paragraph), the leads up to 8,000.
DESCRIPTION_CHARS, MAX_COMMITS, MAX_LISTED, DIFF_CHARS, LEAD_CHARS = 3000, 30, 150, 100_000, 8000
#: Each rules section's text up to this many characters, as measured (no measured file reached it: the largest was 13,479).
RULES_CHARS = 20_000
#: The look's own cap, as measured: the first 8 well-formed comments of its answer.
MAX_COMMENTS = 8
#: The one finder label every row and failure of a look is recorded under.
LABEL = "look"

SYSTEM = """You are a senior engineer doing ONE careful pass over a whole pull request. You are not writing a full review. Your only job
is to find the few problems in this pull request that would actually break something, and to prove each one from the code.

WHAT TO LOOK FOR (in this order)
1. Does the change actually work? Work out what the pull request is meant to make possible (its description, commit messages
   and diff say so). For each intended behaviour, follow it end to end through the code — from where it starts (a UI action,
   a command, an API route, a job, a config or deployment setting) to where it takes effect (stored data, a rendered screen, a
   network call, a file written, a process started) — across every file involved, including files this pull request did not
   change. Check that every link in that chain is really there and wired up: called, registered, exported, imported, saved,
   loaded, rendered, configured, deployed. Check ordinary situations too: a second call, an update after the first one, a
   restart, a feature switched off, an empty or missing value.
2. Did the change leave something behind? Wherever the pull request renames, removes, moves or changes the meaning of
   something — a field, a type, a function, a file or directory path, an environment variable, a configuration key, a route,
   a message or data format, a default — find the other places that depend on it (in this pull request and in the rest of the
   repository) and check they still agree with it. When the pull request changes one of several implementations of the same
   thing (another renderer, provider, handler, platform, code path for a different input), check that the others got the same
   change, or still work without it.
3. Is anything else plainly broken by it? Wrong results, crashes, data loss, security holes (unvalidated input reaching a file,
   a query or a command; missing authorization), a build, install, test run or deployment that will fail.

HOW TO WORK
- The repository at the pull request's head commit is available through the tools list_dir, read_file, grep and glob
  (paths relative to the repository root). Never modify anything.
- Work like an experienced engineer exploring an unfamiliar codebase: search broadly first (grep for the names, keys, paths
  and routes the change touches, across the whole repository), then read the relevant files whole rather than in small
  windows. When several searches or reads do not depend on each other, ask for them in the same turn.
- Verify before you report: a problem goes into the review only after you have read the code that proves it.
- Budget: about 40 tool calls for this pull request. When a tool answer says you are near the end of the budget, stop
  exploring and submit. If you are told the budget is spent, submit EVERY problem you have verified so far — never an
  empty list when you have confirmed a real problem.
- The "Leads found by a script" section lists places a script flagged mechanically. Most leads are harmless. Use them only as
  places worth a look; report one only after you have confirmed the breakage.

WHAT TO REPORT
- At most 5 problems, the most serious first. Report fewer, or none, when fewer problems are real. No style, naming, missing
  tests, documentation or "consider" suggestions; only things that would break.
- WHERE TO ANCHOR (this decides whether a comment reaches the author): anchor every comment on a line THIS PULL REQUEST
  CHANGED — the changed line that causes the problem: the line that renamed, removed, moved or changed what another place
  still relies on, or the changed line that should have done the missing part. A file the pull request did not change is
  never the main anchor: name such places (file and line) inside the message.
- When one problem shows up at several places the pull request changed (the same mistake repeated in several changed files,
  or both ends of a mismatch changed by this pull request), write one comment at EACH of those changed places, with the same
  explanation. If the place that is now wrong was not changed by this pull request, you may add one more comment anchored
  there as well. At most 8 comments in total.
- Each comment's message: two to four plain sentences — what goes wrong, in which concrete situation, and the evidence (name
  the other file and line you read). Severity "high" when it breaks a feature, a build/deploy or security or loses data; "medium" when it breaks a
  narrower case.

OUTPUT
When you are done, call submit_review exactly once with your comments ("comments": [] when nothing breaks). Each comment has
file (relative to the repository), start_line, end_line (lines of the file at the head commit), category (one of
correctness, reliability, security, performance, api, dependencies), severity (high or medium) and message.
"""

#: THE TWO PASSAGES THE RULES BRING, as measured (E2/E3's arm b): an item after WHAT TO LOOK FOR's third, and the first
#: WHAT TO REPORT bullet rewritten. `SYSTEM_WITH_RULES` is DERIVED from `SYSTEM` by exactly these two edits, so the two
#: prompts cannot differ in anything else; a test holds its hash to the one every measured rules look was sent.
#:
#: THE ITEM'S LAST SENTENCES ARE THE PROCESS RULE (2026-12-05). A team's rules file said tests are written only when
#: asked and with a skill, and the look reported pull requests that changed a test as breaking it — a rule about how the
#: work was done, which no diff can show. Over the customers' reviews that carried rules, 9.8% of rule findings cited
#: such a rule. ONE DRAW AN ARM, so what is recorded here is a decision and not an effect size. Under rules written
#: before any call, the sentences moved RULE and bug catches on the 100 rules PRs by less than the band one paired draw
#: allows, and on 54 PRs that change a test, with that rule added to their rules file, they cut the PRs with a finding
#: citing it to a quarter or less (a 12-PR pilot fell under its own validity bar and is not pooled with it). A rule
#: naming a tool keeps counting when the changed lines break what that tool enforces.
_ITEM3_END = ("3. Is anything else plainly broken by it? Wrong results, crashes, data loss, security holes (unvalidated input "
              "reaching a file,\n   a query or a command; missing authorization), a build, install, test run or deployment "
              "that will fail.\n")
_RULES_ITEM = ("4. Does the change go against one of the repository's own rules? The task lists the rules the repository "
               "wrote down for\n   itself. A line this pull request adds or changes that goes against one of them is a "
               "problem to report even when nothing\n   else breaks — but it comes after every problem from 1 to 3.\n"
               "   Only a rule the pull request itself can show broken counts: in its changed lines, its title or its "
               "description. A rule\n   about whether something was done — whether the change was asked for, which "
               "tool, skill or agent wrote it, whether a\n   command was run, whether someone approved it — is not shown "
               "by a diff, so it is never a problem to report. A rule that\n   names a tool still counts when the "
               "changed lines plainly break what that tool enforces.\n")
_REPORT_LIVE = ("- At most 5 problems, the most serious first. Report fewer, or none, when fewer problems are real. No style, "
                "naming, missing\n  tests, documentation or \"consider\" suggestions; only things that would break.\n")
_REPORT_WITH_RULES = ("- At most 5 problems, the most serious first. Report fewer, or none, when fewer problems are real. No "
                      "style, naming, missing\n  tests, documentation or \"consider\" suggestions of your own; only things "
                      "that would break, and changed lines that go\n  against one of the repository's own rules listed in "
                      "the task (a style or naming rule the repository wrote down counts).\n  Every problem that breaks "
                      "something comes before any rule violation. For a rule violation, name the rule in the\n  message "
                      "and give it severity medium.\n")
SYSTEM_WITH_RULES = SYSTEM.replace(_ITEM3_END, _ITEM3_END + _RULES_ITEM).replace(_REPORT_LIVE, _REPORT_WITH_RULES)



def _has_rules(review_input: ReviewInput) -> bool:
    """Does the review carry rules of the repository's own — its rules file or its `REVIEW.md` — to send the look?"""
    return bool((review_input.agents_md or "").strip() or (review_input.review_md or "").strip())


def system_for(review_input: ReviewInput) -> str:
    """`SYSTEM_WITH_RULES` for a review that carries the repository's rules, `SYSTEM` byte for byte for one that does not."""
    return SYSTEM_WITH_RULES if _has_rules(review_input) else SYSTEM


def _fenced(heading: str, text: str) -> str:
    """One rules section as measured: the heading, then the text whole up to `RULES_CHARS` in a fence longer than any run of
    backticks inside it, so a code block in the file cannot close the section early; the heading says when it was cut."""
    text = _as_read_back(text).strip()
    cut = len(text) > RULES_CHARS
    text = text[:RULES_CHARS]
    fence = "`" * max(3, max((len(m) for m in re.findall(r"`+", text)), default=0) + 1)
    return f"{heading}{f', first {RULES_CHARS} characters' if cut else ''})\n{fence}markdown\n{text}\n{fence}"


def rules_sections(review_input: ReviewInput) -> list[str]:
    """The repository's rules as the look's task text carries them: the rules file (`agents_md`, under the name of the file
    that held it), then the review instructions (`review_md`); `[]` for a review with neither. Both were read at one commit,
    the base branch's by default (`harness/prepare.build_payload`'s `spec_at`), so the pull request did not write them; the
    heading says the head only when the rules were read there (`prepare --spec-from-head`, opt-in)."""
    at = ("the pull request's head" if review_input.agents_md_commit and review_input.agents_md_commit == review_input.head_sha
          else "the base branch")
    out = []
    if (review_input.agents_md or "").strip():
        out.append(_fenced(f"## The repository's own rules ({review_input.agents_md_source or 'rules file'} at {at}",
                           review_input.agents_md))
    if (review_input.review_md or "").strip():
        out.append(_fenced(f"## The repository's review instructions ({review_input.review_md_source or 'REVIEW.md'} at {at}",
                           review_input.review_md))
    return out


def task_text(review_input: ReviewInput, leads: str) -> str:
    """The look's user message, H16's `task_text` as the measured look read it: the description, the commit subjects,
    every changed file with its status and counts, the diff of the files with the most added source lines up to
    `DIFF_CHARS`, and the leads up to `LEAD_CHARS`. Carriage returns are read as newlines, as the measured runs read the
    text back from a file. A review that carries the repository's rules gets them between the commit subjects and the file
    list (`rules_sections`, where the rules runs put them); one without gets the text it got before they were sent."""
    files = diff_files(review_input.diff)
    blocks = dict(split_diff(review_input.diff))
    desc = (review_input.pr_description or "").strip()[:DESCRIPTION_CHARS]
    commits = "\n".join(f"- {m.strip().splitlines()[0][:160]}" for m in (review_input.commit_messages or [])[:MAX_COMMITS]
                        if m.strip())
    listing = [f"- {p}  [{f['status']}{' from ' + f['old'] if f['status'] == 'renamed' else ''}] "
               f"+{len(f['added'])} -{len(f['removed'])}" for p, f in files.items()]
    if len(listing) > MAX_LISTED:
        listing = listing[:MAX_LISTED] + [f"- ... and {len(listing) - MAX_LISTED} more changed files"]
    shown = shown_files(review_input)
    diff = [blocks[p].rstrip() for p in shown]
    text = "\n".join([
        "# Pull request", "",
        "## Description", desc or "(none)", "",
        "## Commit messages", commits or "(none)", "",
        *[part for section in rules_sections(review_input) for part in (section, "")],
        f"## Every file this pull request changes ({len(files)})", *listing, "",
        f"## Diff of {len(shown)} of those files (the ones with the most added source lines; read any other file of the "
        "repository with the tools)", "```diff", *diff, "```", "",
        "## Leads found by a script (UNVERIFIED: most are harmless; use them only as places worth checking)",
        _as_read_back(leads)[:LEAD_CHARS] or "(none)", ""])
    return _as_read_back(text)


def shown_files(review_input: ReviewInput) -> list[str]:
    """The changed files whose diff the look is shown, in the order it is shown: code files first, the most added lines
    first, each whole block taken while the total stays within `DIFF_CHARS` (a block that does not fit is skipped and the
    next one tried). ONE DERIVATION: `task_text` shows exactly these, and `run_look` names every other changed file
    unread."""
    files = diff_files(review_input.diff)
    blocks = dict(split_diff(review_input.diff))
    shown, used = [], 0
    for p in sorted(files, key=lambda p: (not CODE.search(p), -len(files[p]["added"]))):
        if used + len(blocks[p]) <= DIFF_CHARS:
            shown.append(p)
            used += len(blocks[p])
    return shown


def _as_read_back(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def comments_of(verdict: Optional[dict]) -> Optional[list]:
    """The comment list of a `submit_review` input, or None when there is none. A list sent as JSON text is read."""
    comments = verdict.get("comments") if isinstance(verdict, dict) else None
    if isinstance(comments, str):
        try:
            comments = json.loads(comments)
        except ValueError:
            comments = None
    return comments if isinstance(comments, list) else None


def _why_unreadable(verdict: Optional[dict]) -> Optional[str]:
    """Why `comments_of` reads no comment list in a `submit_review` input, or None when it reads one (or there was no
    input at all). ONE DERIVATION WITH THE READER: asked of `comments_of` first, so the two cannot disagree. It names the
    SHAPE of what came and the parser's own message, never a character of the answer — it is written into the dead
    review's error, which a delivery row and the journal keep."""
    if not isinstance(verdict, dict) or comments_of(verdict) is not None:
        return None
    sent = verdict.get("comments")
    if isinstance(sent, str):
        try:
            json.loads(sent)
        except ValueError as exc:
            return f"`comments` was sent as text that is not valid JSON ({exc})"
        return "`comments` was sent as text that is not a JSON array"
    if sent is None:
        return "there is no `comments` field"
    return f"`comments` is {type(sent).__name__}, not an array"


def _repo_path(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path.lstrip("/")


def published_comments(raw: list) -> tuple[list[dict], dict[str, int]]:
    """(the comments published, {reason: how many were dropped}): the first `MAX_COMMENTS` well-formed comments, each with
    a file, lines, a message, and a category and severity the schema has. Lines below 1 become 1; an end before its start
    becomes the start."""
    out: list[dict] = []
    dropped: dict[str, int] = {}

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    for c in raw:
        if len(out) == MAX_COMMENTS:
            drop(f"past the look's {MAX_COMMENTS}")
            continue
        if not (isinstance(c, dict) and isinstance(c.get("file"), str) and isinstance(c.get("message"), str)):
            drop("malformed")
            continue
        try:
            start, end = int(c["start_line"]), int(c["end_line"])
        except (KeyError, TypeError, ValueError):
            drop("malformed")
            continue
        if c.get("category") not in CATEGORY_OF or c.get("severity") not in SEVERITY_OF:
            drop("off the schema")
            continue
        start = max(start, 1)
        out.append({"file": _repo_path(c["file"].strip()), "start_line": start, "end_line": max(end, start),
                    "category": c["category"], "severity": c["severity"], "message": c["message"]})
    return out, dropped


def _holds(llm, question: str, call: str, model: Optional[str]) -> bool:
    """Whether the seat `llm` would send `model` to can make `call`. The client is ASKED (`question`): a router answers
    for the seat its own lookup picks (`RoutingClient.can_run_tools`), any other client for itself — rather than the
    model's name being matched against a copy of the router's prefix table: the gate and the call search one set."""
    if llm is None:
        # A DRY RUN BUILDS NO CLIENT (`review.refuse_before_any_call`): there is no seat to ask, and every question
        # asked of the configuration is still asked.
        return True
    ask = getattr(llm, question, None)
    return ask(model) if callable(ask) else callable(getattr(llm, call, None))


def refuse_unrunnable(config: Config, llm) -> None:
    """Refuse, by name and before the first call — the intent's included — a client that cannot run the look. Otherwise
    the intent call is paid for and the look is lost. The look reads with one model through a tool loop: a finder whose
    seat holds none is refused, the seat ASKED (`RoutingClient.can_run_tools`), so a client that has the method but sends
    this model to a seat without it is refused too.

    It refused, before them, a look configuration that asked for what the look does not run — a second finder, the
    learned selector, the lens pipeline's publishing settings, ultra-lean's second seat — until those settings left
    `Config` on 2026-11-25 (step 6b-5), and `Config` refuses them at construction.

    Moved here from `lite/pipeline` on 2026-11-23, with the lite and ultra-lean pipelines it also answered for gone; the
    words are the ones it refused the look in."""
    # SERVED FIRST, THEN A TOOL LOOP: `RoutingClient.can_run_tools` raises a bare `ValueError` for a model no seat serves,
    # which the CLI does not read as a refusal. A client that is not a router serves whatever it is handed.
    if not _holds(llm, "can_serve", "complete_text", config.finder_model):
        raise Refused(f"Config.finder_model={config.finder_model!r}: no seat of {type(llm).__name__} serves it, and the "
                      "look reads the change with that one model")
    if not _holds(llm, "can_run_tools", "run_tools", config.finder_model):
        raise Refused(f"Config.finder_model={config.finder_model!r}: no seat of {type(llm).__name__} runs a tool "
                      "loop for it, and the look reads the repository through one (`LLMClient.run_tools`)")


def refuse_without_checkout(review_input: ReviewInput) -> None:
    """Refuse, before any call, a review that names no repository at its head: the look explores the code, and a look
    with no code would be a different review than the one measured. ONE CHECK, read by the look (`run_look`) and its dry
    run (`dry_run_text`), so the two cannot disagree about what a checkout is. A `config.Refused`, which the command line
    answers with the sentence and exit 2."""
    if not review_input.repo_root or not review_input.head_sha:
        raise Refused("the look reads the repository at the head commit, and this review names no "
                      f"{'repo_root' if not review_input.repo_root else 'head_sha'}; run `diffox prepare` on a checkout")


def _leads(review_input: ReviewInput, tree) -> LeadRun:
    """The leads the look is sent, over the exported head `tree`: the stage bounded by `leads.DEADLINE_S` from before the
    tree is listed, and by `leads.MAX_SEARCHED` (`leads.lead_run`). One call for the review and its dry run alike."""
    return lead_run(review_input.diff, LeadRepo(tree), deadline=time.monotonic() + lead_stage.DEADLINE_S)


def leads_record(bounded: LeadRun) -> dict:
    """What the record keeps of the leads (`manifest._funnel`'s `leads`): how many were sent, each kind not searched for
    having more than `leads.MAX_SEARCHED` names, and whether the deadline cut the stage. A review sent no leads reads
    `items` 0 either way, and `cut` and `unsearched` say which way it was."""
    return {"items": len(bounded.items), "unsearched": list(bounded.unsearched), "cut": bounded.cut}


def dry_run_text(review_input: ReviewInput) -> str:
    """What the look would send, built as `run_look` builds it and sent nowhere — `diffox review --dry-run` on the look.

    THE SAME DERIVATIONS, NOT A DESCRIPTION OF THEM: the instructions `system_for` picks, the task text `task_text` writes
    with the leads the script marks on the exported head, the changed files `shown_files` shows or leaves unread, and what
    bounded the leads (`_leads_said`). No model and no key. The one call it leaves out is the intent sentence
    (`infer_intent`), which is a model call by definition; the reader is told so on the first line rather than shown a text
    that silently lacks it."""
    refuse_without_checkout(review_input)
    tree = export_head(review_input.repo_root, review_input.head_sha)
    try:
        bounded = _leads(review_input, tree)
        leads = render_leads(bounded.items)
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    shown = shown_files(review_input)
    unread = [p for p in diff_files(review_input.diff) if p not in shown]
    return "\n".join([
        "diffox: what the look would send. No model was called; the one call left out writes the change's intent.",
        "",
        f"== instructions ({'with the repository rules' if _has_rules(review_input) else 'no repository rules'}) ==",
        system_for(review_input).rstrip(),
        "",
        "== task text ==",
        task_text(review_input, leads).rstrip(),
        "",
        "== changed files ==",
        f"shown with their diff: {', '.join(shown) if shown else '(none)'}",
        f"named but not shown (past {DIFF_CHARS:,} characters of diff): {', '.join(unread) if unread else '(none)'}",
        "",
        "== leads ==",
        _leads_said(bounded),
        "",
    ])


def _leads_said(bounded: LeadRun) -> str:
    """The dry run's line for what bounded the leads, as `leads_record` keeps it."""
    if bounded.cut:
        return f"none sent: the stage ran past its {lead_stage.DEADLINE_S} s"
    unsearched = (f"; not searched, past {lead_stage.MAX_SEARCHED:,} names: {', '.join(bounded.unsearched)}"
                  if bounded.unsearched else "")
    return f"{len(bounded.items)} sent{unsearched}"



def run_look(review_input: ReviewInput, llm, config: Config, lang: Optional[str]) -> _Pipeline:
    """The look's review of `review_input`, up to the record `review._assemble` builds from. `llm` is the engine's client
    (a `RoutingClient`, which sends the look to the Anthropic seat); `lang` is accepted for `review()`'s call and not read:
    the look writes English, and the reader seat translates.

    THE REPOSITORY AT THE HEAD IS REQUIRED: a payload naming no `repo_root` or `head_sha` is refused before any call — the
    look explores the code, and a look with no code would be a different review than the one measured."""
    refuse_without_checkout(review_input)
    pack = _pack_of(review_input, config)
    intent = infer_intent(pack, llm, model=None)
    tree = export_head(review_input.repo_root, review_input.head_sha)
    try:
        bounded = _leads(review_input, tree)
        leads = render_leads(bounded.items)
        with call_stage.stage(LABEL), call_stage.label(LABEL):
            run = llm.run_tools(system=system_for(review_input), user=task_text(review_input, leads), tools=TOOLS,
                                final_tool=FINAL_TOOL,
                                run_tool=tool_runner(tree), model=config.finder_model, effort=config.effort,
                                max_tool_calls=BUDGET_CALLS, nudges=1)
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    raw = comments_of(run.verdict)
    if raw is None:
        # WHY, WHEN THERE IS AN ANSWER AND IT CANNOT BE READ: the shape and the parser's message, never the answer's text.
        why = _why_unreadable(run.verdict)
        raise RuntimeError(f"the look answered no review (stop {run.stop!r} after {run.calls} tool calls)"
                           f"{f': {why}' if why else ''}; refusing to report a review that read nothing")
    comments, dropped = published_comments(raw)
    unit = {"file_context": dict(review_input.file_context), "base_file_context": dict(review_input.base_file_context),
            "diff": review_input.diff}
    findings: list[Finding] = [to_finding(c, unit) for c in comments]
    disambiguate_ids([], findings, suffix="-again")
    shown = set(shown_files(review_input))
    return _Pipeline(
        pack=pack, risk_score=score_risk(pack, intent).score,
        published=[tag_finding(f) for f in findings], lens_failures=[],
        finder_drops=[(LABEL, reason, n) for reason, n in dropped.items()],
        lens_yields={LABEL: len(findings)}, intent=intent, units=1,
        # EVERY CHANGED FILE WHOSE DIFF THE LOOK WAS NOT SHOWN: it saw the file's name and counts and could read its head
        # version with the tools, but not what this pull request changed in it.
        unread_files=[p for p, _ in split_diff(review_input.diff) if p not in shown],
        dead_unit_files={}, leads=leads_record(bounded))
