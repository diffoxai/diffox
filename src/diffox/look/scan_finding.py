"""A code scan's finding as it is stored and drawn (build plan part 3), apart from the scan that writes it (`look.scan`).

ITS OWN MODULE SO THE WEB PROCESS STAYS LIGHT: the console reads and queues code scans, and `look.scan` imports the
look's tool list from `look.pipeline`, which brings the whole review pipeline with it. A page that draws a finding has no
use for any of that. `look.scan` re-exports both names, so its own readers are unchanged.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import re
from typing import Optional

#: The severities the measured schema allows, the most severe first (`look.scan.SUBMIT_FINDINGS`' enum).
SEVERITIES = ("critical", "high", "medium", "low")

_CWE = re.compile(r"CWE\D{0,3}(\d{1,5})", re.IGNORECASE)


def cwe_number(text: Optional[str]) -> Optional[int]:
    """The CWE number a finding's `cwe` names, or None for one written without a number. THE MODEL WRITES THAT FIELD (a URL,
    a name, a number), so the number is read out of it and nothing else of it is used. ONE READING for the page that prints
    it (`console_scan._cwe`) and for what "the same CWE" means (`cwe_key`)."""
    found = _CWE.search(text or "")
    return int(found.group(1)) if found else None


def cwe_key(text: Optional[str]) -> str:
    """What "the same CWE" compares: `CWE-<n>` when the field names a number, else its own words, trimmed and lowercased.
    Two findings the model wrote without a number are one CWE only when they say the same thing (read as two `None`s,
    any two unnumbered findings were one CWE)."""
    number = cwe_number(text)
    return f"CWE-{number}" if number is not None else " ".join((text or "").split()).lower()


#: How a finding of the latest scan got onto its list (`schema.sql`'s `code_findings.state`). The first three are open;
#: `gone` is drawn once, under "Düzeltilmiş görünen".
FOUND, NEW, KEPT, GONE = "found", "new", "kept", "gone"
STATES = (FOUND, NEW, KEPT, GONE)


@dataclasses.dataclass(frozen=True)
class Finding:
    """One finding as a page shows it. `excerpt` is `((line number, masked text), ...)`; `lang` is the language its title
    and three texts are written in (`en` until `look.scan.present` rewrites them).

    The last four are the store's, and the scan that writes a finding leaves them as they are:
    - `state`: one of `STATES`.
    - `first_seen`: when a scan first reported it, None when unknown.
    - `finding_id`: its row.
    - `closed_at`: when a reader closed it, None while it is open."""

    rank: int
    severity: str
    path: str
    line_start: int
    line_end: int
    cwe: str
    cls: str
    attacker_path: str
    impact: str
    fix: str
    excerpt: tuple
    title: str
    lang: str = "en"
    state: str = FOUND
    first_seen: Optional[dt.datetime] = None
    finding_id: Optional[int] = None
    closed_at: Optional[dt.datetime] = None
