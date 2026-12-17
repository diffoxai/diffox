"""WHAT A QUESTION, A CODE SCAN AND A DIARY SENTENCE COST, KEPT AFTER THEIR OWN ROWS GO (2026-12-11, for the console's
Maliyet, `costs`).

A question's row is deleted `ask_store.KEPT_DAYS` after it was asked (`ask_store.forget_old`), and a code scan's when a
later scan of its repository settles (`code_scan_store.settle`) or at `scan_store.KEEP_DAYS` (`code_scan_store.forget_old`):
the content's retention, which is right for the content. What the work cost on the account's own key is a record of another kind, and a
page that summed a period over rows deleted under it would read a quiet month where there was work — a repository scanned
every week keeps one scan, so it would read as scanned once. So each job, as it ends, leaves one row in `work_costs`: its
kind and id, its account and repository, who asked for it, what it cost and on whose key, and when it was asked. No text
of the question, no answer, no finding.

WRITTEN BY THE ENDING ITSELF, IN ITS TRANSACTION (`ask_store.settle` and `fail`, `code_scan_store.settle` and `fail`), from
the row that ending has just written, so the two cannot disagree; and filled once from what was still there when the table
was made, by these same two statements (`fill`, which `db.migrate` runs after the schema). An ending writes the row again over
one already there (`_KEEP`): the cost and the key are the ending's, and the rest is the job's and does not move.

A DIARY SENTENCE'S CALLS ARE KEPT AS THEY GO, NOT AS THEY END (`SUMMARIES`): `summary_calls` holds them as long as the
change they were about stands, and `diary_store._delete_changes` deletes them with it — a pending commit folded into its
pull request, a commit at a merge's sha — so the same statement that deletes them writes them here first.

WHETHER IT RAN (`ran`): a question answered, a scan done, a sentence's call that came back with a reply (`ok`, or one the
validator refused). A job that failed on a key Anthropic refused had its key written before it spent anything
(`ask_job`, `code_scan_job`), and `ran` false with no cost is how `costs` tells it from one that ran and was not priced.

WHO: a question's asker (`asked_by_login`); a code scan's, the person whose request the settings history recorded
(`actions`, `code_scan_requested`, by its `scan_id`; `scan_writes.request_code_scan`) — `None` for a scheduled scan, which
nobody asked for.
"""
from __future__ import annotations

from typing import Any

#: The two kinds of job kept here, by the word the table stores.
QUESTION, SCAN = "question", "scan"

_INTO = "INSERT INTO work_costs (kind, job_id, installation_id, repository_id, repo, login, cost_usd, key_owner, at, ran) "
#: A DIARY SENTENCE'S CALLS AS THEY ARE DELETED (`diary_store._delete_changes`, over the rows it deletes as `l`): one row a
#: call, by its `call_id`, with the change it was about.
SUMMARIES = ("INSERT INTO work_costs (kind, job_id, installation_id, repository_id, repo, login, cost_usd, key_owner, at, ran, "
             "change_sha) SELECT 'summary', l.call_id, l.installation_id, l.repository_id, l.repo, NULL, l.cost_usd, "
             "l.key_owner, l.created_at, l.outcome IN ('ok', 'invalid'), l.sha")
#: EVERY ENDED QUESTION as a row of `work_costs`; `keep_question` narrows it to one, `fill` runs it whole.
QUESTIONS = (_INTO + "SELECT 'question', q.question_id, q.installation_id, q.repository_id, q.repo, q.asked_by_login, "
             "q.cost_usd, q.key_owner, q.asked_at, q.state = 'answered' FROM console_questions q WHERE q.state <> 'pending'")
#: EVERY ENDED CODE SCAN as a row of `work_costs`, with the login of whoever asked for it; `keep_scan` narrows it to one,
#: `fill` runs it whole.
SCANS = (_INTO + "SELECT 'scan', s.scan_id, s.installation_id, s.repository_id, s.repo, "
         "(SELECT a.actor_login FROM actions a WHERE a.installation_id = s.installation_id "
         "AND a.action = 'code_scan_requested' AND a.after->>'scan_id' = s.scan_id::text ORDER BY a.seq LIMIT 1), "
         "s.cost_usd, s.key_owner, s.queued_at, s.state = 'done' FROM code_scans s WHERE s.state <> 'pending'")
_KEEP = (" ON CONFLICT (kind, job_id) DO UPDATE SET cost_usd = EXCLUDED.cost_usd, key_owner = EXCLUDED.key_owner, "
         "ran = EXCLUDED.ran")


def fill(conn: Any) -> int:
    """Keep what every ended question and code scan still on record cost, once: the rows from before this table, which
    no ending wrote. A row an ending already wrote is left as it is (`DO NOTHING`), so running it again changes nothing;
    `db.migrate` runs it on every deploy, after the schema, as it runs every data repair. Answers how many it kept.
    DOES NOT COMMIT: the migration's does."""
    return sum(conn.execute(statement + " ON CONFLICT (kind, job_id) DO NOTHING").rowcount  # noqa: S608 - from code
               for statement in (QUESTIONS, SCANS))


def keep_question(conn: Any, question_id: int) -> None:
    """Keep what an ended question cost, from its row as its ending just wrote it. DOES NOT COMMIT: the ending's does."""
    conn.execute(QUESTIONS + " AND q.question_id = %s" + _KEEP, (question_id,))  # noqa: S608 - built from code


def keep_scan(conn: Any, scan_id: int) -> None:
    """Keep what an ended code scan cost, from its row as its ending just wrote it, BEFORE the older scans of its
    repository are deleted (`code_scan_store.settle`). DOES NOT COMMIT: the ending's does."""
    conn.execute(SCANS + " AND s.scan_id = %s" + _KEEP, (scan_id,))  # noqa: S608 - built from code
