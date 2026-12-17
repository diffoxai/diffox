"""`diffox-osv-refresh`, once a day (`diffox-osv-refresh.timer`): the console's dependency check kept current.

1. OSV's databases are downloaded into `DIFFOX_OSV_DB_DIR` (`deps.refresh_databases`), each replaced only by a whole zip.
2. Every repository's latest report has its dependencies matched again against them, with no clone: the union of all the
   stored package lists, one ecosystem per osv-scanner run (`deps.rematch_all`, `EXPERIMENTS.md` D6 to D6e), so an
   advisory published today reaches a repository nobody pushed to.
3. A latest report older than a week is queued to be scanned again (`scan_store.stale`), the switch willing.

THE ONLY PART OF THE CHECKS THAT REACHES THE NETWORK, and it reaches one host (`deps.DATABASE_URL`) and sends nothing of a
customer's: a scan itself only reads the local copy. A run that does not answer leaves every report holding one of its
packages as it was, and says so; the others are rematched. Each report's write runs in a savepoint of its own, so one
that fails is said and the others are kept.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any, Optional

from diffox.security import deps
from diffox.security.report import dependency_item
from diffox.service import scan_store
from diffox.service.db import connect
from diffox.service.settings import load, scans


def refresh(conn: Any, settings: Any, *, download: bool = True) -> dict:
    """The day's work on `conn` (not committed; `main` commits): `{"databases": {...}|None, "rematched", "changed",
    "failed", "queued"}`."""
    done = deps.refresh_databases(settings.osv_db_dir) if download else None
    if done is not None:
        none = sorted(k for k, v in done.items() if v == deps.NONE_PUBLISHED)
        failed = {k: v for k, v in done.items() if isinstance(v, str) and v != deps.NONE_PUBLISHED}
        print(f"diffox: osv databases refreshed: {len(done) - len(failed) - len(none)} of {len(done)}"
              + ("" if not none else f"; none published for {', '.join(none)}")
              + ("" if not failed else f"; kept the old copy of {', '.join(sorted(failed))}"), file=sys.stderr)
        for ecosystem, why in sorted(failed.items()):
            print(f"diffox: osv database {ecosystem}: {why}", file=sys.stderr)
    rematched = changed = broken = queued = 0
    seconds: Optional[float] = None
    runs: Optional[int] = None  # NOT MEASURED until the call answers: a night that failed whole ran an unknown number
    targets = scan_store.rematch_targets(conn)
    if targets:
        started = time.monotonic()
        try:
            again = deps.rematch_all([package_list for _scan_id, package_list in targets],
                                     binary=settings.osv_scanner, db_dir=settings.osv_db_dir)
        except Exception as exc:  # noqa: BLE001 - the night's one run failed: every report keeps what it had, and says so
            broken = len(targets)
            print(f"diffox: the rematch of {len(targets)} reports failed whole, and each keeps its items: "
                  f"{type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        else:
            runs = again.runs
            for ecosystem, why in again.failed:
                print(f"diffox: the rematch's run for {ecosystem} did not answer, so every report holding one of its "
                      f"packages keeps its items: {why}", file=sys.stderr)
            for (scan_id, _package_list), scan in zip(targets, again.scans):
                if scan is None:
                    broken += 1  # one of its packages was in a run that did not answer: it keeps what it had
                    continue
                try:
                    with conn.transaction():
                        before = conn.execute("SELECT count(*) FROM scan_items WHERE scan_id = %s AND kind = 'dependency'",
                                              (scan_id,)).fetchone()[0]
                        scan_store.apply_rematch(conn, scan_id, [dependency_item(i) for i in scan.items])
                    rematched += 1
                    changed += int(len(scan.items) != before)
                except Exception as exc:  # noqa: BLE001 - one report's write that fails is said, the others are kept
                    broken += 1
                    print(f"diffox: rematch of scan {scan_id} failed: {type(exc).__name__}: {str(exc)[:200]}",
                          file=sys.stderr)
            if again.unattributed:
                # COUNTED, NOT NAMED: a package's name beside the night's run says nothing a reader needs, and which
                # repository holds which package is the customer's.
                print(f"diffox: {len(again.unattributed)} advisories named a package no report lists by that name, so "
                      "no report got them", file=sys.stderr)
        seconds = time.monotonic() - started
    for installation_id, repository_id, repo in scan_store.stale(conn):
        if scans(settings, repo) and scan_store.queue_scan(conn, installation_id=installation_id,
                                                             repository_id=repository_id, repo=repo) is not None:
            queued += 1
    print(f"diffox: security reports rematched: {rematched} ({changed} changed, {broken} failed)"
          + ("" if seconds is None else f" in {seconds:.0f}s" if runs is None else
             f" in {runs} osv-scanner runs and {seconds:.0f}s")
          + f"; week-old reports queued again: {queued}", file=sys.stderr)
    return {"databases": done, "rematched": rematched, "changed": changed, "failed": broken, "queued": queued,
            "seconds": seconds, "runs": runs}


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="diffox-osv-refresh", description=__doc__.splitlines()[0])
    parser.add_argument("--no-download", action="store_true", help="match against the databases already on disk")
    args = parser.parse_args(argv)
    settings = load()
    if not settings.osv_db_dir:
        print("diffox: DIFFOX_OSV_DB_DIR is not set; the refresh has nowhere to write the databases", file=sys.stderr)
        return 2
    version = deps.installed_version(settings.osv_scanner)
    if version != deps.PINNED_VERSION:
        # A CLIENT REFUSES WHAT IT WAS NOT MEASURED WITH (CLAUDE.md, code): another release may read other flags or write
        # other JSON, and a rematch that read it wrong would replace every report's dependencies with nothing.
        print(f"diffox: {settings.osv_scanner} reports version {version!r}, not the pinned {deps.PINNED_VERSION}; "
              "nothing refreshed", file=sys.stderr)
        return 2
    with connect(settings) as conn:
        got = refresh(conn, settings, download=not args.no_download)
        conn.commit()
    return 0 if not got["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
