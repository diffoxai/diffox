"""The console's question job (build plan part 1, "Sor"): read one question, read the repository it is about at its default
branch's head, answer it with `look.ask` as measured, check the answer's language, and store the answer, what it cites and
its price (`ask_store.settle`) — the price drawn from the balance without a word on the page.

THE ORDER IS READS, THE WORK, THEN ONE WRITE. The question and the turns before it are read first; then the clone, which
names the branch, that branch's change list, the model, the second look at the answer's citations (`look.ask.check_citations`)
and the translation; then the answer and its charge, or the failure.
A failure of anything but the database is this question's (`ask_store.fail`, with a code word, and the queue settles the job
`done`); a failure of the database itself is raised to the worker, which retries it as it retries any job — a transaction
that failed cannot record anything anyway.

A FAILED QUESTION IS NOT CHARGED AND NOT TRIED AGAIN: the person watching the page is told it was not answered and asks again,
which is sooner than the queue's retry spacing (`queue.RETRY_SPACING_S`), and a model that gave no answer once is not paid to
give none twice. What it cost is still recorded on its row.

WHAT IS READ IS THE DEFAULT BRANCH AT ITS HEAD, ONE COMMIT DEEP. `git clone --depth 1` of the branch GitHub serves as the
repository's own, written out as the look's head is (`look.tree.export_head`), and removed with the clone
when the job ends. The history the question can ask about is the repo diary's (`changes`), never the clone's.

NOTHING BUT THE ANSWER IS KEPT. The question's text, the tree and the tool results are read and dropped; the journal line
carries ids, counts, seconds and dollars, never a question or an answer.
"""
from __future__ import annotations

import dataclasses
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, NamedTuple, Optional

import psycopg

from diffox import pricing
from diffox.comment.i18n import LANGUAGE_IN_ENGLISH
from diffox.security.credentials import masked_line
from diffox.look import ask as engine
from diffox.look.tree import export_head
from diffox.service import ask_store, engine as clone_engine
from diffox.service.own_key import KEY_MISSING_WORD, refusal_word
# THE KEY'S GATE BY ITS MODULE (`records.held_back`), so the one place a test takes it out of the way
# (`conftest.operator_key`) takes it out here too; `records` is a local name of this module's.
from diffox.service import records as gate
from diffox.service.records import KEY_OWNER_CUSTOMER
from diffox.service.queue import Delivery
from diffox.service.worker import WorkerError, said_by_us
from diffox.translate.gate import already_in_language

#: The longest a clone of the default branch may take. A POLICY: one commit deep is seconds for most repositories; a clone
#: that takes longer than this is not one the person on the page is still waiting for.
CLONE_TIMEOUT_S = 180
#: The wall clock a question's tools run inside (`look.ask.change_runner`'s `deadline`), from the moment the model is first
#: asked. A POLICY over the measured slowest question, 38 s: past it a tool answers that the time is up, and the
#: model answers with what it read.
TOOLS_DEADLINE_S = 150
#: How much of the change list a question reads: the diary's newest rows of the branch, at most this many. A POLICY far above
#: the 90 days a backfill reads for most repositories; `list_changes` pages through it.
RECORDS_MOST = 2000
#: The shortest abbreviation a commit is shown by, as `git log --format=%h` shows one; longer where two would collide.
SHA_SHORT = 7
#: How a translation is asked for (`translate`).
TRANSLATE_SYSTEM = (
    "You translate an answer about a software repository into {language}. Keep every code span, file path, line "
    "reference such as path:12 or path:12-20, commit sha, URL, number and Markdown mark exactly as it is, and translate "
    "only the prose. Answer with the translation and nothing else.")
#: The readers' languages other than English, which `needs_translation` reads an English answer for.
_OTHER_LANGUAGES = tuple(code for code in LANGUAGE_IN_ENGLISH if code != "en")


class Head(NamedTuple):
    """The commit a question reads: its full sha, its committer date (YYYY-MM-DD), and the branch it heads."""

    sha: str
    date: str
    branch: str


class Checkout(NamedTuple):
    """A clone and the head it holds; `remove()` deletes the clone."""

    root: pathlib.Path
    head: Head

    def remove(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


class Refused(Exception):
    """A question this job cannot answer, with the code word `ask_store.fail` records (`clone`, `empty`, `no_answer`)."""

    def __init__(self, word: str) -> None:
        self.word = word
        super().__init__(word)


def _git(argv: list[str], *, env: Optional[dict] = None, timeout: int = CLONE_TIMEOUT_S) -> str:
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise subprocess.CalledProcessError(done.returncode, argv[:3])
    return done.stdout.strip()


def clone(repo: str, token: str) -> Checkout:
    """`git clone --depth 1 --single-branch --no-tags` of `repo`'s default branch, the token carried as `engine.clone_env`
    carries it (never in the argv); `Refused("clone")` when it cannot be cloned and `Refused("empty")` when it has no
    commit. The caller removes it (`Checkout.remove`)."""
    root = pathlib.Path(tempfile.mkdtemp(prefix="diffox-ask-"))
    into = root / "repo"
    env = clone_engine.clone_env(token)
    try:
        _git(["git", "clone", "--depth", "1", "--single-branch", "--no-tags", f"{clone_engine.CLONE_ORIGIN}{repo}.git", str(into)],
             env=env)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        shutil.rmtree(root, ignore_errors=True)
        raise Refused("clone") from None
    try:
        sha = _git(["git", "-C", str(into), "rev-parse", "--verify", "HEAD^{commit}"], env=env)
        date = _git(["git", "-C", str(into), "log", "-1", "--format=%cs", sha], env=env)
        branch = _git(["git", "-C", str(into), "symbolic-ref", "--short", "HEAD"], env=env)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        shutil.rmtree(root, ignore_errors=True)
        raise Refused("empty") from None
    return Checkout(root, Head(sha, date, branch))


def change_records(conn: Any, *, installation_id: int, repository_id: int, branch: str,
                   most: int = RECORDS_MOST) -> tuple[list[dict], Optional[str]]:
    """The change list a question reads: the repo diary's settled rows of `branch`, newest first, as `look.ask` takes them
    (`sha` the shortest unique abbreviation from `SHA_SHORT` up, `full` the whole sha, `date`, `author`, `subject` with a pull
    request's number, `files`), and the date of the oldest — None for an empty list."""
    rows = conn.execute(
        "SELECT sha, (occurred_at AT TIME ZONE 'UTC')::date, coalesce(author_name, author_login, ''), coalesce(title, ''), "
        "kind, pr_number, coalesce(paths, '{}') FROM changes WHERE installation_id = %s AND repository_id = %s "
        "AND branch = %s AND state = 'final' ORDER BY occurred_at DESC, change_id DESC LIMIT %s",
        (installation_id, repository_id, branch, most)).fetchall()
    fulls = [str(row[0]).lower() for row in rows]
    width = SHA_SHORT
    while len({f[:width] for f in fulls}) < len(set(fulls)) and width < 40:
        width += 1
    out = []
    for (sha, day, author, title, kind, pr, paths), full in zip(rows, fulls):
        subject = title if kind != "pr" or not pr or f"#{pr}" in title else f"{title} (#{pr})"
        out.append({"sha": full[:width], "full": full, "date": day.isoformat(), "author": author, "subject": subject,
                    "files": list(paths)})
    return out, (out[-1]["date"] if out else None)


def needs_translation(text: str, lang: str) -> bool:
    """Whether an answer must be translated before `lang`'s reader sees it. For a language the gate can read
    (`translate.gate.already_in_language`), when the answer does not read as written in it — the gate fails closed, so a
    short answer in the right language is sent too, and comes back as it was. For English, which the gate cannot read,
    when the answer reads as written in one of the other readers' languages."""
    if lang == "en":
        return any(already_in_language(text, other) for other in _OTHER_LANGUAGES)
    return not already_in_language(text, lang)


def translate(text: str, language: str, *, llm: Any) -> str:
    """The answer in `language` (an English name), from one plain call on the question's own client, so its cost is the
    question's. An empty reply is the original text."""
    reply = llm.complete_text(system=TRANSLATE_SYSTEM.format(language=language), user=text, model=engine.MODEL,
                              think=False, max_tokens=4000)
    return (reply or "").strip() or text


def _masked(cited: dict) -> dict:
    """`cited` with every line of its excerpt masked (`security.credentials.masked_line`)."""
    if not cited.get("code"):
        return cited
    code = dict(cited["code"], lines=[[n, masked_line(text)] for n, text in cited["code"]["lines"]])
    return dict(cited, code=code)


def run(conn: Any, delivery: Delivery, *, token_for: Callable[[int], str], client_for: Callable[..., Any],
        own_key_for: "Callable[[Any, int], Optional[str]] | None" = None,
        checkout: Callable[[str, str], Checkout] = clone, clock: Callable[[], float] = time.monotonic) -> None:
    """`handler.review_delivery`'s console question: one question, answered and stored, or failed and stored.

    WHOSE KEY IT SPENDS: the installation's own (`own_key_for`, `handler._own_key`), and `client_for(key)` builds the
    client on that key alone. Asked once the question is known to be pending and before anything is cloned.

    NEVER THE OPERATOR'S (`records.held_back`, asked again here as a review's worker asks it, 2026-12-08): the console's door
    asks the gate when the question is asked, and a key removed before the job runs left a question that was answered on the
    worker's key. It now ends unanswered (`KEY_MISSING_WORD`), and its page says how to add a key. A stored key that
    cannot be opened raises out of `own_key_for` and is this question's failure too."""
    try:
        installation_id, question_id = ask_store.job_ids(delivery.body)
    except ValueError as exc:
        raise WorkerError(str(exc)) from None
    question = ask_store.one(conn, question_id)
    if question is None or question.state != ask_store.PENDING:
        # FORGOTTEN, OR SETTLED BY AN EARLIER ATTEMPT: nothing to do, and nothing to pay twice for.
        return
    if question.installation_id != installation_id:
        raise WorkerError(f"console question {question_id} belongs to another installation than its job names")
    earlier = ask_store.earlier(conn, question)
    started = clock()
    llm, head, answered, counts, key_owner = None, None, None, None, None
    try:
        token = token_for(question.installation_id)
        own_key = own_key_for(conn, question.installation_id) if own_key_for is not None else None
        if gate.held_back(conn, question.installation_id, own_key=own_key is not None) == gate.HELD_NO_KEY:
            raise Refused(KEY_MISSING_WORD)
        llm = client_for(own_key)
        # WRITTEN ONCE A CLIENT STANDS ON THE KEY, with the row's ending: a question that failed before this line
        # spent nobody's key, and its row says nothing of one.
        key_owner = None if own_key is None else KEY_OWNER_CUSTOMER
        got = checkout(question.repo, token)
        try:
            head = got.head
            records, since = change_records(conn, installation_id=question.installation_id,
                                            repository_id=question.repository_id, branch=head.branch)
            tree = export_head(str(got.root / "repo"), head.sha)
            try:
                language = LANGUAGE_IN_ENGLISH.get(question.lang, LANGUAGE_IN_ENGLISH["en"])
                answered = engine.answer(question.question, llm=llm, tree=tree, records=records, repo=question.repo,
                                         head_sha=head.sha, head_date=head.date, since=since, language=language,
                                         model=engine.MODEL, effort=engine.EFFORT, earlier=earlier,
                                         deadline=clock() + TOOLS_DEADLINE_S)
                counts = engine.tool_counts(answered.seen)
                if answered.text is None:
                    raise Refused("no_answer")
                text, translated, revised = answered.text, False, None
                try:
                    checked = engine.check_citations(question.question, text, tree=tree, records=records, llm=llm)
                    revised, text = checked != text, checked
                except Exception as exc:  # noqa: BLE001 - an unchecked answer is still the answer, and the row says so
                    print(f"diffox: console question {question_id}: the citation check failed "
                          f"({type(exc).__name__}); the answer is kept as written", file=sys.stderr)
                if needs_translation(text, question.lang):
                    try:
                        text, translated = translate(text, language, llm=llm), True
                    except Exception as exc:  # noqa: BLE001 - an untranslated answer is still the answer
                        print(f"diffox: console question {question_id}: the translation failed "
                              f"({type(exc).__name__}); the answer is kept as written", file=sys.stderr)
                try:
                    cited = _masked(engine.cited(text, tree, records))
                except Exception as exc:  # noqa: BLE001 - the answer stands without its sources, and the row says so
                    cited = None
                    print(f"diffox: console question {question_id}: its citations could not be read "
                          f"({type(exc).__name__}); the answer is kept without sources", file=sys.stderr)
            finally:
                shutil.rmtree(tree, ignore_errors=True)
        finally:
            got.remove()
    except Exception as exc:  # noqa: BLE001 - every failure outside the database is this question's, and said
        if isinstance(exc, psycopg.Error):
            raise
        # A REFUSED OWN KEY HAS A WORD OF ITS OWN (`own_key.refusal_word`, 2026-11-26), so the page can say what to do.
        word = (exc.word if isinstance(exc, Refused)
                else refusal_word(exc, own_key=key_owner is not None)
                or f"{'model' if llm is not None else 'setup'}:{type(exc).__name__}")
        seconds = clock() - started
        cost = llm.dollars() if llm is not None else None
        ask_store.fail(conn, question_id, error=word, seconds=seconds, cost_usd=cost,
                       branch=head.branch if head else None, head_sha=head.sha if head else None, counts=counts,
                       key_owner=key_owner)
        # THE ROW GETS THE CODE WORD, THE JOURNAL ALSO THE REASON WHERE IT IS OURS (`worker.said_by_us`): a stored key
        # that cannot be opened is such a failure, and the word alone told an operator nothing about it.
        print(f"diffox: console question {question_id} ({question.repo}) not answered: {word}{said_by_us(exc)} "
              f"after {seconds:.0f}s" + (f", ${cost:.4f}" if cost is not None else ""), file=sys.stderr)
        return
    seconds = clock() - started
    cost = llm.dollars()
    settled = ask_store.settle(conn, question, answer=text, source=answered.source, translated=translated, revised=revised,
                               cited=cited,
                               branch=head.branch, head_sha=head.sha, counts=counts, cost_usd=cost, seconds=seconds,
                               book=pricing.ASK, key_owner=key_owner)
    print(f"diffox: console question {question_id} ({question.repo}) answered in {seconds:.0f}s, "
          f"{counts['tool_calls']} tool calls, cost "
          + ("unmeasured" if cost is None else f"${cost:.4f}")
          + (f", settled ({settled.tag})" if settled else ", already settled"), file=sys.stderr)


def client_for_questions(own_key: Optional[str] = None) -> Any:
    """The model client one question runs on: `LLMClient` on the measured seat (`look.ask.MODEL` at `EFFORT`), built as the
    measurement built it — the SDK's own client from the environment's key, with its retries and its 180 s bounds, and the
    backup key behind it (`LLMClient.__init__`). A fresh one per question, so its `usage` is that question's bill. RAISES
    `MissingKeyError` when the worker holds no Anthropic key, which fails the question and says so.

    GIVEN `own_key` (the installation's own, `run`), the same seat on that key and NO backup: the environment is not
    asked for either key, so a worker that holds none still answers a question its asker pays for."""
    from diffox.config import Config  # noqa: PLC0415
    from diffox.llm.client import LLMClient  # noqa: PLC0415
    from diffox.llm.envfile import MissingKeyError, environ_key  # noqa: PLC0415

    seat = dataclasses.replace(Config(), finder_model=engine.MODEL, effort=engine.EFFORT)
    if own_key is not None:
        return LLMClient(seat, api_key=own_key)
    if not environ_key("ANTHROPIC_API_KEY"):
        raise MissingKeyError("ANTHROPIC_API_KEY is not set, and the console's questions run on Anthropic's API")
    return LLMClient(seat)
