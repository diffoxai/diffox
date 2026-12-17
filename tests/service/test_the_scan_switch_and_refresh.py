"""The security checks' switch (`DIFFOX_SCAN_REPOS`, read as `DIFFOX_ASK_REPOS` is), their two box settings, the daily
refresh (`osv_refresh`) and the hourly errand (`deliveries._scan_errands`)."""
from __future__ import annotations

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.security import deps  # noqa: E402 - after the importorskip, on purpose
from diffox.security.agentcfg import AgentHit  # noqa: E402
from diffox.security.report import assemble  # noqa: E402
from diffox.security.secrets import SecretScan  # noqa: E402
from diffox.service import deliveries, osv_refresh, scan_store  # noqa: E402
from diffox.service.identity import console_scan_id  # noqa: E402
from diffox.service.settings import ConfigurationError, _ask_repos, _scan_repos, load, scans  # noqa: E402
from tests.service.test_handler import _Settings  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

OURS = "octo-lab/code-review"
I, R = 8_801, 9_901


@pytest.mark.parametrize("raw", [None, "", "*", " * ", f"{OURS},acme/api", "Acme/Api", "acme/api,*", "no-slash"])
def test_the_switch_reads_one_string_as_the_ask_switch_does(raw):
    def read(parse):
        try:
            return parse(raw)
        except ConfigurationError:
            return "refused"

    assert read(_scan_repos) == read(_ask_repos)


def test_the_switch_matches_as_github_does_and_load_reads_the_box_settings(monkeypatch, _min_env):
    assert scans(_Settings(scan_repos=(OURS,)), "octo-lab/code-review") is True
    assert scans(_Settings(), OURS) is False and scans(_Settings(scan_repos=("*",)), None) is False
    got = load()
    assert (got.scan_repos, got.osv_scanner, got.osv_db_dir) == ((), "osv-scanner", None)
    monkeypatch.setenv("DIFFOX_SCAN_REPOS", "*")
    monkeypatch.setenv("DIFFOX_OSV_SCANNER", "/usr/local/bin/osv-scanner")
    monkeypatch.setenv("DIFFOX_OSV_DB_DIR", "/var/lib/diffox-osv")
    got = load()
    assert (got.scan_repos, got.osv_scanner, got.osv_db_dir) == (("*",), "/usr/local/bin/osv-scanner", "/var/lib/diffox-osv")


def _allowed(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed') "
               "ON CONFLICT (installation_id) DO UPDATE SET status = 'allowed', uninstalled_at = NULL", (I,))


def _finished(db, package_list=("PyPI\tpyasn1\t0.6.4\t\tuv.lock",), age_days=0, repository_id=R, repo="acme/app"):
    sid = scan_store.queue_scan(db, installation_id=I, repository_id=repository_id, repo=repo)
    found = assemble(SecretScan(hits=(), files=3, lines=30, env_files=()),
                     deps.DepScan(items=(), packages=1, lockfiles=("uv.lock",), ecosystems=("PyPI",),
                                  package_list=package_list),
                     [AgentHit("M2_remote_server", ".mcp.json", 1, "url")], 1)
    scan_store.finish(db, sid, branch="main", head_sha="b" * 40, left_out=0, report=found, seconds=1.0)
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_scan_id(sid),))
    if age_days:
        db.execute("UPDATE repo_scans SET scanned_at = now() - make_interval(days => %s) WHERE scan_id = %s",
                   (age_days, sid))
    return sid


def test_the_refresh_rematches_dependencies_keeps_the_other_kinds_and_queues_week_old_reports(db, monkeypatch):
    _allowed(db)
    sid = _finished(db, age_days=8)
    item = deps.DepItem(ecosystem="PyPI", name="pyasn1", version="0.6.4", advisories=("GHSA-x",), fixed="0.6.5", unfixed=(),
                        max_cvss=7.5, db_severity=(), dev=False, sources=("uv.lock",))
    asked = []
    monkeypatch.setattr(osv_refresh.deps, "rematch_all", lambda lists, *, binary, db_dir: asked.append(
        [list(x) for x in lists]) or deps.Rematched(scans=tuple(deps.DepScan(
            items=(item,), packages=1, lockfiles=(), ecosystems=("PyPI",), package_list=tuple(x)) for x in lists),
            unattributed=()))
    got = osv_refresh.refresh(db, _Settings(scan_repos=("*",)), download=False)
    assert asked == [[["PyPI\tpyasn1\t0.6.4\t\tuv.lock"]]] and (got["rematched"], got["changed"], got["failed"]) == (1, 1, 0)
    _scan, items = scan_store.report(db, I, R)
    assert [(i.kind, i.package) for i in items] == [("agent", None), ("dependency", "pyasn1")]
    assert scan_store.get(db, sid).rematched_at is not None
    assert got["queued"] == 1, "the week-old report is queued again"


def test_the_refresh_says_none_published_apart_from_a_copy_it_kept(db, monkeypatch, capsys):
    monkeypatch.setattr(osv_refresh.deps, "refresh_databases", lambda db_dir: {
        "npm": 100, "ConanCenter": deps.NONE_PUBLISHED, "PyPI": "HTTPError: HTTP Error 500: Server Error"})
    osv_refresh.refresh(db, _Settings(scan_repos=(), osv_db_dir="/var/lib/diffox-osv"), download=True)
    err = capsys.readouterr().err
    assert "osv databases refreshed: 1 of 3; none published for ConanCenter; kept the old copy of PyPI" in err
    assert "osv database PyPI: HTTPError" in err and "osv database ConanCenter" not in err


def test_the_refresh_matches_every_report_in_one_call_and_each_gets_only_its_own(db, monkeypatch, capsys):
    # THE NIGHT OF 2026-11-08: one osv-scanner per report outlasted the unit's hour (`EXPERIMENTS.md`, D6).
    _allowed(db)
    first = _finished(db)
    second = _finished(db, package_list=("npm\tminimist\t0.0.8\tdev\tpackage-lock.json",), repository_id=R + 1,
                       repo="acme/web")
    calls = []

    def one_run(lists, *, binary, db_dir):
        calls.append([sorted(x) for x in lists])
        return deps.Rematched(scans=tuple(deps.DepScan(
            items=(deps.DepItem(ecosystem=x[0].split("\t")[0], name=x[0].split("\t")[1], version=x[0].split("\t")[2],
                                advisories=("GHSA-y",), fixed=None, unfixed=("GHSA-y",), max_cvss=None, db_severity=(),
                                dev=False, sources=()),),
            packages=1, lockfiles=(), ecosystems=(), package_list=tuple(x)) for x in lists), unattributed=(1,), runs=2)
    monkeypatch.setattr(osv_refresh.deps, "rematch_all", one_run)
    got = osv_refresh.refresh(db, _Settings(scan_repos=()), download=False)
    assert len(calls) == 1 and sorted(calls[0]) == [["PyPI\tpyasn1\t0.6.4\t\tuv.lock"],
                                                    ["npm\tminimist\t0.0.8\tdev\tpackage-lock.json"]]
    assert got["rematched"] == 2 and got["seconds"] is not None
    assert [i.package for i in scan_store.report(db, I, R)[1] if i.kind == "dependency"] == ["pyasn1"]
    assert [i.package for i in scan_store.report(db, I, R + 1)[1] if i.kind == "dependency"] == ["minimist"]
    assert scan_store.get(db, first).rematched_at and scan_store.get(db, second).rematched_at
    err = capsys.readouterr().err
    assert "rematched: 2 (2 changed, 0 failed) in 2 osv-scanner runs and" in err
    assert "1 advisories named a package no report" in err


def test_a_report_whose_run_did_not_answer_keeps_its_items_and_the_others_are_rematched(db, monkeypatch, capsys):
    _allowed(db)
    kept = _finished(db)
    redone = _finished(db, package_list=("npm\tminimist\t0.0.8\t\tpackage-lock.json",), repository_id=R + 1, repo="acme/web")
    item = deps.DepItem(ecosystem="npm", name="minimist", version="0.0.8", advisories=("GHSA-y",), fixed="0.2.1",
                        unfixed=(), max_cvss=9.8, db_severity=(), dev=False, sources=("package-lock.json",))

    def one_run(lists, *, binary, db_dir):
        scans = tuple(None if any(e.startswith("PyPI") for e in x) else deps.DepScan(
            items=(item,), packages=1, lockfiles=(), ecosystems=("npm",), package_list=tuple(x)) for x in lists)
        return deps.Rematched(scans=scans, unattributed=(), failed=(("PyPI", "DepScanFailed: exit 2"),))
    monkeypatch.setattr(osv_refresh.deps, "rematch_all", one_run)
    got = osv_refresh.refresh(db, _Settings(scan_repos=()), download=False)
    assert (got["rematched"], got["failed"]) == (1, 1)
    assert scan_store.get(db, kept).rematched_at is None and scan_store.get(db, redone).rematched_at is not None
    assert [i.package for i in scan_store.report(db, I, R + 1)[1] if i.kind == "dependency"] == ["minimist"]
    err = capsys.readouterr().err
    assert "the rematch's run for PyPI did not answer" in err
    assert "rematch of scan" not in err, "kept on purpose, not a write that failed"


def test_a_rematch_that_fails_is_counted_and_keeps_the_items_it_had(db, monkeypatch, capsys):
    _allowed(db)
    _finished(db)
    monkeypatch.setattr(osv_refresh.deps, "rematch_all",
                        lambda *a, **k: (_ for _ in ()).throw(deps.DepScanFailed("exit 2")))
    got = osv_refresh.refresh(db, _Settings(scan_repos=()), download=False)
    assert (got["rematched"], got["failed"], got["queued"]) == (0, 1, 0)
    # NOT MEASURED IS NOT ZERO (CLAUDE.md, records): the line gives no count of runs nobody counted.
    assert got["runs"] is None and "osv-scanner runs" not in capsys.readouterr().err
    assert [i.kind for i in scan_store.report(db, I, R)[1]] == ["agent"]


def test_the_refresh_refuses_an_osv_scanner_it_was_not_measured_with(monkeypatch, _min_env, capsys):
    monkeypatch.setenv("DIFFOX_OSV_DB_DIR", "/tmp/osv-db")
    monkeypatch.setattr(osv_refresh.deps, "installed_version", lambda binary: "2.6.0")
    assert osv_refresh.main(["--no-download"]) == 2 and "not the pinned" in capsys.readouterr().err
    monkeypatch.delenv("DIFFOX_OSV_DB_DIR")
    assert osv_refresh.main([]) == 2 and "DIFFOX_OSV_DB_DIR is not set" in capsys.readouterr().err


def test_the_hourly_errand_forgets_old_scans_and_queues_first_reports_only_while_the_switch_names_anything(db):
    _allowed(db)
    old = _finished(db)
    db.execute("UPDATE repo_scans SET queued_at = now() - interval '31 days' WHERE scan_id = %s", (old,))
    forgotten, starts = deliveries._scan_errands(db, _Settings(scan_repos=()))
    assert forgotten >= 1 and starts == 0 and scan_store.get(db, old) is None
    forgotten, starts = deliveries._scan_errands(db, _Settings(scan_repos=("*",)))
    assert starts >= 1
