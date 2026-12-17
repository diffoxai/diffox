"""Dependencies: osv-scanner's JSON read into items, the fixing version named, and the database refreshed safely.

Every fixture is REAL osv-scanner 2.7.0 output (CLAUDE.md, tests: a fixture is verified against a real artifact), with
the machine's paths replaced by `/tmp/repo` and `/tmp/work`, and each advisory's `summary` and `details` replaced by
made-up text: that prose is the advisory database's, and the parser reads neither field
(`test_the_advisory_prose_is_made_up_and_the_parser_reads_none_of_it`):
- `osv_uvlock_pyasn1.json`: this repository's own `uv.lock` on 2026-11-07, which pinned pyasn1 0.6.4 under four
  advisories (a later change moved it), trimmed to pyasn1 and two clean packages;
- `osv_scan_go_npm_dev.json`: a scan of a tree written for it, a `go.mod` requiring
  `github.com/Azure/azure-sdk-for-go/sdk/azidentity` 1.5.0 and a `package-lock.json` holding `@babel/traverse` 7.23.0
  as a development dependency;
- `osv_rematch_go_npm.json`: the same two packages read back with `-L osv-scanner:`, which is how `rematch` asks.
"""
from __future__ import annotations

import io
import json
import pathlib
import shutil
import subprocess
import sys
import urllib.error
import zipfile

import pytest

from diffox.security import deps

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "osv_uvlock_pyasn1.json"
SCAN_GO_NPM = pathlib.Path(__file__).parent / "fixtures" / "osv_scan_go_npm_dev.json"
REMATCH_GO_NPM = pathlib.Path(__file__).parent / "fixtures" / "osv_rematch_go_npm.json"
AZIDENTITY = "github.com/Azure/azure-sdk-for-go/sdk/azidentity"
_PASSWORD = "not-a-password"  # invented, kept apart from its URL so no line of the file holds a credential's shape


def test_real_osv_output_reads_as_one_item_with_its_fix_score_and_lockfile():
    got = deps.summarise(FIXTURE.read_text(encoding="utf-8"), root="/tmp/repo")
    assert got.packages == 3 and got.lockfiles == ("uv.lock",) and got.ecosystems == ("PyPI",)
    (item,) = got.items
    assert (item.ecosystem, item.name, item.version) == ("PyPI", "pyasn1", "0.6.4")
    assert item.advisories == ("GHSA-2qm8-x737-gmw5", "GHSA-9m75-vc3g-4x39", "GHSA-fm9c-5rcf-2q5p", "GHSA-mm57-4v3p-rchx")
    assert item.fixed == "0.6.5" and item.unfixed == ()
    assert item.max_cvss == 7.5 and item.severity == "high" and not item.dev and item.sources == ("uv.lock",)
    assert "PyPI\tpyasn1\t0.6.4\t\tuv.lock" in got.package_list and len(got.package_list) == 3


@pytest.mark.parametrize("fixture", [FIXTURE, SCAN_GO_NPM, REMATCH_GO_NPM], ids=lambda p: p.stem)
def test_the_advisory_prose_is_made_up_and_the_parser_reads_none_of_it(fixture):
    # Made up only while nothing reads it: blank both fields and the parser must answer exactly as before. If it ever
    # starts reading one, this fails, and the made-up text has to become a recorded one first.
    raw = fixture.read_text(encoding="utf-8")
    doc = json.loads(raw)
    vulns = [v for result in doc["results"] for pkg in result["packages"] for v in pkg.get("vulnerabilities", [])]
    assert len(vulns) >= 3
    assert all(v["summary"].startswith("Made-up summary for " + v["id"]) for v in vulns)
    assert all(v["details"].startswith(("Made-up ", "#")) and "Made-up " in v["details"] for v in vulns)
    for v in vulns:
        v["summary"] = v["details"] = ""
    assert deps.summarise(json.dumps(doc), root="/tmp/repo") == deps.summarise(raw, root="/tmp/repo")


def test_the_package_list_keeps_a_go_modules_case_and_a_development_flag():
    # osv-scanner's own purl for this module is `pkg:golang/github.com/azure/...`: a list of purls loses the case.
    got = deps.summarise(SCAN_GO_NPM.read_text(encoding="utf-8"), root="/tmp/repo")
    assert got.package_list == (f"Go\t{AZIDENTITY}\t1.5.0\t\tgo.mod", "npm\t@babel/traverse\t7.23.0\tdev\tpackage-lock.json")
    assert {(i.name, i.dev) for i in got.items} == {(AZIDENTITY, False), ("@babel/traverse", True)}
    assert [deps.read_entry(e) for e in got.package_list] == [("Go", AZIDENTITY, "1.5.0", False, "go.mod"),
                                                            ("npm", "@babel/traverse", "7.23.0", True, "package-lock.json")]


def test_no_package_at_all_is_an_empty_scan_not_an_error():
    got = deps.summarise("")
    assert got.items == () and got.lockfiles == () and got.packages == 0


@pytest.mark.parametrize("answer", ['Scanning dir /tmp/repo\n{"results": [', "[]", '"done"'])
def test_an_answer_that_is_not_a_json_object_is_a_failed_scan_and_does_not_quote_the_answer(answer):
    # The job catches `DepScanFailed` and says "check"; any other error leaves the scan waiting with no job to run it.
    with pytest.raises(deps.DepScanFailed) as caught:
        deps.summarise(answer, root="/tmp/repo")
    assert "/tmp/repo" not in str(caught.value) and "results" not in str(caught.value)


def _fake_scanner(tmp_path: pathlib.Path) -> tuple:
    """A stand-in for osv-scanner that writes the environment it was given to a file and answers with no package."""
    seen = tmp_path / "seen"
    fake = tmp_path / "osv-scanner"
    fake.write_text(f"#!/bin/sh\n/usr/bin/env > '{seen}'\necho '{{\"results\": []}}'\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake, seen


def _names(seen: pathlib.Path) -> set:
    return {line.split("=", 1)[0] for line in seen.read_text(encoding="utf-8").splitlines() if "=" in line}


@pytest.mark.parametrize("missing", [True, False], ids=["a-database-missing", "the-control"])
def test_a_run_that_could_not_load_a_database_is_no_answer(tmp_path, missing):
    # osv-scanner 2.7.0 exits 1 as usual when one ecosystem's database is missing, and the other packages of the same run
    # lose advisories too (D6b): the line on stderr is the only sign.
    line = "could not load db for Pub ecosystem: unable to fetch OSV database: no offline version of the OSV database"
    fake = tmp_path / "osv-scanner"
    fake.write_text(f"#!/bin/sh\n{'echo ' + repr(line) + ' >&2' if missing else ':'}\necho '{{\"results\": []}}'\nexit 1\n",
                    encoding="utf-8")
    fake.chmod(0o755)
    if missing:
        with pytest.raises(deps.DepScanFailed, match="database of Pub"):
            deps.scan(str(tmp_path), binary=str(fake))
    else:
        assert deps.scan(str(tmp_path), binary=str(fake)).items == ()


def test_the_scanner_is_given_the_database_and_its_memory_limit_and_none_of_the_workers_credentials(tmp_path,
                                                                                                    monkeypatch):
    fake, seen = _fake_scanner(tmp_path)
    subprocess.run([str(fake)], env={}, check=True, capture_output=True)
    the_shells_own = _names(seen)  # what /bin/sh adds to an empty environment on this machine (PWD, SHLVL, ...)
    monkeypatch.setenv("DATABASE_URL", f"postgresql://diffox:{_PASSWORD}@localhost/diffox")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-key")
    assert deps.scan(str(tmp_path), binary=str(fake), db_dir=str(tmp_path / "db")).items == ()
    got = seen.read_text(encoding="utf-8")
    assert f"{deps.DB_ENV}={tmp_path / 'db'}" in got.splitlines(), "the control: the scanner's environment was read"
    assert f"GOMEMLIMIT={deps.MEMORY_LIMIT}" in got.splitlines(), "D5b's memory limit reaches the scanner"
    assert _PASSWORD not in got and "sk-ant-not-a-key" not in got
    assert _names(seen) - the_shells_own <= {*deps.PASSED_ENV, deps.DB_ENV, "GOMEMLIMIT"}


@pytest.mark.parametrize("low,high", [("1.2", "1.2.3"), ("1.2.3", "1.2.10"), ("1.0.0-rc.1", "1.0.0"), ("v1.8.2", "1.8.10"),
                                      ("1.99.99", "2.0"), ("1.0.0-alpha", "1.0.0-beta"), ("0", "0.0.1"), ("4.17.20", "4.17.21")])
def test_version_order(low, high):
    assert deps.version_key(low) < deps.version_key(high)


def test_the_fix_is_the_range_that_holds_the_installed_version():
    vuln = {"affected": [{"package": {"ecosystem": "npm", "name": "axios"}, "ranges": [
        {"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "0.28.0"}, {"introduced": "1.0.0"}, {"fixed": "1.8.2"}]}]}]}
    assert deps._fix_for(vuln, "npm", "axios", "1.6.0") == "1.8.2"
    assert deps._fix_for(vuln, "npm", "axios", "0.21.1") == "0.28.0"
    assert deps._fix_for(vuln, "npm", "axios", "1.9.0") is None
    assert deps._fix_for(vuln, "npm", "other", "1.6.0") is None


@pytest.mark.parametrize("score,words,expected", [(9.8, (), "critical"), (None, ("CRITICAL",), "critical"),
                                                  (7.5, (), "high"), (5.3, (), "medium"), (None, ("MODERATE",), "medium"),
                                                  (2.0, (), "low"), (None, (), "unknown")])
def test_severity(score, words, expected):
    item = deps.DepItem(ecosystem="npm", name="x", version="1", advisories=("A",), fixed=None, unfixed=("A",),
                        max_cvss=score, db_severity=words, dev=False, sources=())
    assert item.severity == expected


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("GHSA-x.json", "{}")
    return buf.getvalue()


def test_the_refresh_replaces_a_database_only_with_a_whole_zip(tmp_path):
    target = tmp_path / "osv-scalibr" / "PyPI" / "all.zip"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"yesterday")
    good = _zip_bytes()
    answers = {"PyPI": good, "npm": b"<html>not a zip</html>"}
    done = deps.refresh_databases(str(tmp_path), ecosystems=("PyPI", "npm"),
                                  opener=lambda req, timeout: _Answer(answers[req.full_url.split("/")[-2]]))
    assert done["PyPI"] == len(good) and target.read_bytes() == good
    assert isinstance(done["npm"], str) and "not a zip" in done["npm"]
    assert not (tmp_path / "osv-scalibr" / "npm" / "all.zip").exists()
    assert [p.name for p in (tmp_path / "osv-scalibr" / "npm").iterdir()] == []  # the partial file is gone


def _counting_scanner(tmp_path: pathlib.Path) -> tuple:
    """A stand-in osv-scanner that counts its runs, keeps the file it was handed, and answers with the rematch fixture."""
    seen, runs = tmp_path / "seen.json", tmp_path / "runs"
    fake = tmp_path / "osv-scanner"
    fake.write_text(f"#!/bin/sh\necho run >> '{runs}'\nfor a in \"$@\"; do last=\"$a\"; done\n"
                    f"cp \"${{last#osv-scanner:}}\" '{seen}'\ncat '{REMATCH_GO_NPM}'\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake, seen, runs


def test_many_lists_are_matched_in_one_run_per_ecosystem_and_each_gets_its_own_lockfiles_and_flag(tmp_path):
    fake, runs = _answering_scanner(tmp_path)
    first = deps.summarise(SCAN_GO_NPM.read_text(encoding="utf-8"), root="/tmp/repo").package_list
    second = (deps.list_entry("Go", AZIDENTITY, "1.5.0", False, "services/api/go.mod"),)
    got = deps.rematch_all([first, second], binary=str(fake))
    handed = [json.loads(line) for line in runs.read_text(encoding="utf-8").splitlines()]
    assert handed == [[["Go", AZIDENTITY]], [["npm", "@babel/traverse"]]], "the union, each package once, one ecosystem a run"
    assert got.runs == 2
    assert {(i.name, i.sources, i.dev) for i in got.scans[0].items} == {(AZIDENTITY, ("go.mod",), False),
                                                                       ("@babel/traverse", ("package-lock.json",), True)}
    assert [(i.name, i.sources, i.dev) for i in got.scans[1].items] == [(AZIDENTITY, ("services/api/go.mod",), False)]
    assert got.unattributed == () and [s.package_list for s in got.scans] == [first, second]


def _answering_scanner(tmp_path: pathlib.Path, *, refuse: str = "") -> tuple:
    """A stand-in osv-scanner that logs what each run was handed (one JSON line per run) and answers with the real
    rematch fixture cut down to those packages, as osv-scanner itself would; a run handed `refuse`'s packages exits 2."""
    runs = tmp_path / "runs"
    fake = tmp_path / "osv-scanner"
    fake.write_text(f"""#!{sys.executable}
import json, sys
handed = json.load(open(sys.argv[-1].split(":", 1)[1]))
want = {{(p["package"]["ecosystem"], p["package"]["name"]) for r in handed["results"] for p in r["packages"]}}
open({str(runs)!r}, "a").write(json.dumps(sorted(want)) + "\\n")
if {refuse!r} and any(e == {refuse!r} for e, _n in want):
    sys.exit(2)
answer = json.load(open({str(REMATCH_GO_NPM)!r}))
for r in answer["results"]:
    r["packages"] = [p for p in r["packages"] if (p["package"]["ecosystem"], p["package"]["name"]) in want]
print(json.dumps(answer))
sys.exit(1)
""", encoding="utf-8")
    fake.chmod(0o755)
    return fake, runs


def test_the_union_is_matched_in_chunks_and_the_chunks_give_what_one_run_gives(tmp_path, monkeypatch):
    fake, runs = _answering_scanner(tmp_path)
    first = deps.summarise(SCAN_GO_NPM.read_text(encoding="utf-8"), root="/tmp/repo").package_list
    # A SECOND Go PACKAGE THAT SORTS FIRST, so the vulnerable one is in Go's second chunk once chunks are of one package.
    second = (deps.list_entry("Go", "github.com/AAA/first", "1.0.0", False, "services/api/go.mod"),
              deps.list_entry("Go", AZIDENTITY, "1.5.0", False, "services/api/go.mod"))
    whole = deps.rematch_all([first, second], binary=str(fake))
    monkeypatch.setattr(deps, "REMATCH_CHUNK", 1)
    chunked = deps.rematch_all([first, second], binary=str(fake))
    assert len(runs.read_text(encoding="utf-8").splitlines()) == 2 + 3, "one run per ecosystem, then one per package"
    def facts(got):
        return [[(i.name, i.advisories, i.sources, i.dev) for i in scan.items] for scan in got.scans]
    assert facts(chunked) == facts(whole) and [len(s.items) for s in whole.scans] == [2, 1]


def test_a_run_that_does_not_answer_leaves_only_the_lists_holding_its_packages_as_they_were(tmp_path):
    # One run failing must not fail the night for every report.
    fake, _runs = _answering_scanner(tmp_path, refuse="ConanCenter")
    first = deps.summarise(SCAN_GO_NPM.read_text(encoding="utf-8"), root="/tmp/repo").package_list
    second = (deps.list_entry("ConanCenter", "zlib", "1.2.11", False, "conan.lock"),
              deps.list_entry("Go", AZIDENTITY, "1.5.0", False, "services/api/go.mod"))
    got = deps.rematch_all([first, second], binary=str(fake))
    assert {i.name for i in got.scans[0].items} == {AZIDENTITY, "@babel/traverse"}, "the other list is rematched"
    assert got.scans[1] is None, "the list holding an unanswered package keeps what it had"
    assert [e for e, _why in got.failed] == ["ConanCenter"]
    with pytest.raises(deps.DepScanFailed, match="ConanCenter"):
        deps.rematch(second, binary=str(fake))


def test_a_name_given_back_in_another_case_reaches_its_list_and_one_no_list_holds_is_said(tmp_path):
    fake, _seen, _runs = _counting_scanner(tmp_path)
    lower = (deps.list_entry("Go", AZIDENTITY.lower(), "1.5.0", False, "go.mod"),)
    got = deps.rematch_all([lower], binary=str(fake))  # the answer also names @babel/traverse, which no list holds
    assert [(i.name, i.sources) for i in got.scans[0].items] == [(AZIDENTITY, ("go.mod",))]
    assert [i.name for i in got.unattributed] == ["@babel/traverse"]


def test_a_rematch_asks_with_the_names_as_listed_and_puts_back_the_lockfiles_and_the_development_flag(tmp_path,
                                                                                                     monkeypatch):
    """`rematch` with a stand-in that keeps the file it was handed and answers with the real rematch fixture."""
    listed = deps.summarise(SCAN_GO_NPM.read_text(encoding="utf-8"), root="/tmp/repo").package_list
    seen, args = tmp_path / "seen.json", tmp_path / "args"
    fake = tmp_path / "osv-scanner"
    fake.write_text(f'#!/bin/sh\necho "$@" > \'{args}\'\nfor a in "$@"; do last="$a"; done\n'
                    f'cp "${{last#osv-scanner:}}" \'{seen}\'\ncat \'{REMATCH_GO_NPM}\'\nexit 1\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(deps, "REMATCH_CHUNK", 10)  # both packages, and both ecosystems, would fit one run
    again = deps.rematch(listed, binary=str(fake))
    flag, value = args.read_text(encoding="utf-8").split()[-2:]
    assert flag == "-L" and value.startswith("osv-scanner:") and value.endswith("/" + deps.REMATCH_FILE)
    asked = [(p["package"]["ecosystem"], p["package"]["name"], p["package"]["version"])
             for r in json.loads(seen.read_text(encoding="utf-8"))["results"] for p in r["packages"]]
    assert asked == [("npm", "@babel/traverse", "7.23.0")], "the last run: npm's, after Go's"
    assert {(i.name, i.sources, i.dev) for i in again.items} == {(AZIDENTITY, ("go.mod",), False),
                                                                ("@babel/traverse", ("package-lock.json",), True)}
    assert again.package_list == listed


def _osv(catalogue: "bytes | None" = b"npm\nPyPI\nGo\n"):
    """OSV as the refresh meets it: `catalogue` as `ecosystems.txt` (None: unreachable) and a 404 for every database."""
    def opener(req, timeout):
        if req.full_url == deps.CATALOGUE_URL:
            if catalogue is None:
                raise urllib.error.URLError("unreachable")
            return _Answer(catalogue)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
    return opener


def test_an_ecosystem_osv_does_not_list_gets_an_empty_database_and_keeps_one_it_has(tmp_path):
    target = tmp_path / "osv-scalibr" / "ConanCenter" / "all.zip"
    assert deps.refresh_databases(str(tmp_path), ecosystems=("ConanCenter",), opener=_osv()) == {
        "ConanCenter": deps.NONE_PUBLISHED}
    with zipfile.ZipFile(target) as written:
        assert written.namelist() == []
    target.write_bytes(_zip_bytes())  # a copy from a day OSV did publish one
    kept = target.read_bytes()
    assert deps.refresh_databases(str(tmp_path), ecosystems=("ConanCenter",), opener=_osv()) == {
        "ConanCenter": deps.NONE_PUBLISHED}
    assert target.read_bytes() == kept and [p.name for p in target.parent.iterdir()] == ["all.zip"]


@pytest.mark.parametrize("ecosystem,catalogue", [("npm", b"npm\nPyPI\nGo\n"), ("ConanCenter", None), ("ConanCenter", b"")],
                         ids=["listed", "no-catalogue", "empty-catalogue"])
def test_a_404_is_a_failure_unless_osv_s_own_list_was_read_and_leaves_the_ecosystem_out(tmp_path, ecosystem, catalogue):
    # A moved bucket answers 404 for everything: it must not read as "no advisories anywhere".
    done = deps.refresh_databases(str(tmp_path), ecosystems=(ecosystem,), opener=_osv(catalogue))
    assert done[ecosystem] != deps.NONE_PUBLISHED and "404" in done[ecosystem]
    assert not (tmp_path / "osv-scalibr" / ecosystem / "all.zip").exists()


def test_a_server_error_is_not_read_as_nothing_published(tmp_path):
    # The catalogue is read and leaves npm out, so only the status code stands between a 500 and "none published".
    def broken(req, timeout):
        if req.full_url == deps.CATALOGUE_URL:
            return _Answer(b"PyPI\n")
        raise urllib.error.HTTPError(req.full_url, 500, "Server Error", {}, None)
    done = deps.refresh_databases(str(tmp_path), ecosystems=("npm",), opener=broken)
    assert done["npm"] != deps.NONE_PUBLISHED and "500" in done["npm"]
    assert not (tmp_path / "osv-scalibr" / "npm" / "all.zip").exists()


#: A `conan.lock` osv-scanner 2.7.0 reads as one ConanCenter package (checked on 2026-11-07).
CONAN_LOCK = '{"version": "0.5", "requires": ["zlib/1.2.11#6b8d1bd3e1b1d3a0b7b4b2a5c3c1e7f0%1667396813.733"], ' \
             '"build_requires": [], "python_requires": []}\n'


@pytest.mark.skipif(shutil.which("osv-scanner") is None, reason="osv-scanner is not installed here")
def test_a_tree_whose_only_lockfile_osv_publishes_nothing_for_is_read_not_failed(tmp_path):
    # LOCAL ONLY (no osv-scanner in CI). The control first: with no ConanCenter database, osv-scanner exits 127.
    tree, db = tmp_path / "tree", tmp_path / "db"
    tree.mkdir()
    (tree / "conan.lock").write_text(CONAN_LOCK, encoding="utf-8")
    with pytest.raises(deps.DepScanFailed):
        deps.scan(str(tree), db_dir=str(db))
    deps.refresh_databases(str(db), ecosystems=("ConanCenter",), opener=_osv())
    got = deps.scan(str(tree), db_dir=str(db))
    assert (got.packages, got.items, got.lockfiles, got.ecosystems) == (1, (), ("conan.lock",), ("ConanCenter",))
