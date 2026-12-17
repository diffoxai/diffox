"""The words a commit status line of this bot never says, shared by the tests that hold it to that."""
from __future__ import annotations

#: The words a status row must never say. The row is `success` because this bot never gates a merge. ONE TUPLE: it was
#: copied into two places once, and a list kept in two places is widened in one. A STEM PER LANGUAGE for "blocked" and
#: for "failed": `bloqu…`, `blocc…`, `gesperrt`; `fehl…`, `échec`/`échou…`, `fall…` — the English and Turkish words
#: catch none of them.
REFUSED_STATUS_WORDS = ("block", "blok", "bloqu", "blocc", "sperr", "engelle",
                        "fail", "hata", "fehl", "échec", "échou", "fall")
