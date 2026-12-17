"""Dependencies with known vulnerabilities: osv-scanner over one tree's lockfiles, against a local OSV database.

LOCKFILES, NOT GITHUB'S SBOM (`EXPERIMENTS.md`, D0): the SBOM endpoint answered 404 for 48 of 192 repositories and
covered 84.7% of the packages the lockfiles held, under the 90% rule. osv-scanner reads the lockfiles itself; D2
measured it on 217 repositories and ten ecosystems.

NOTHING LEAVES THE BOX AND NOTHING FROM THE REPOSITORY RUNS:
- `--offline-vulnerabilities` matches against the local database, refreshed by its own daily job
  (`refresh_databases`), never during a scan;
- `--no-resolve` turns off transitive resolution, which would ask deps.dev;
- `--no-call-analysis=all`: call analysis compiles Go and runs Rust build scripts, which is running the repository.

A STORED PACKAGE LIST IS MATCHED AGAIN WITHOUT A CLONE (`rematch`): the packages a scan read, named as osv-scanner named
them, are written back in osv-scanner's own JSON and read again, so an advisory published tomorrow reaches a repository
nobody pushed to.
"""
from __future__ import annotations

import dataclasses
import itertools
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Optional, Sequence

#: THE osv-scanner THIS MODULE WAS MEASURED WITH (D2, D4b) AND IS WRITTEN FOR: its flags, exit codes and JSON. The
#: box installs exactly this release, checked against Google's own SHA256 list, and the daily refresh refuses
#: another (`installed_version`).
PINNED_VERSION = "2.7.0"
#: The flags of every scan. `rematch` adds `-L`, `scan` adds `-r`.
OSV_FLAGS = ("scan", "source", "--format", "json", "--all-packages", "--offline-vulnerabilities", "--no-resolve",
             "--no-call-analysis=all")
#: osv-scanner's own exit codes that are answers: nothing found, something found, no package found.
OK_EXITS = (0, 1, 128)
#: Where osv-scanner keeps its local databases; it reads this variable (checked with osv-scanner 2.7.0).
DB_ENV = "OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY"
#: ALL osv-scanner IS GIVEN OF THE WORKER'S ENVIRONMENT (`_env`), and the database's directory is added to it. The
#: worker's environment holds the service's credentials (`diffox.env`), and osv-scanner parses files a stranger wrote,
#: so a parser with a bug in it finds nothing there worth leaking.
PASSED_ENV = ("PATH", "HOME", "TMPDIR")
#: GO'S SOFT MEMORY LIMIT, given to osv-scanner as `GOMEMLIMIT` (`EXPERIMENTS.md`, D5 and D5b): a repository with an npm
#: lockfile loads npm's whole advisory database, and the heaviest measured peaks were collectable garbage. With this
#: limit, the four heaviest repositories gave byte-identical answers at a lower peak and no measurable slowdown; the box
#: has 3.8 GB for everything it runs. A soft limit makes the collector work harder near it and never fails a scan.
MEMORY_LIMIT = "448MiB"
#: The ecosystems the daily refresh downloads: every ecosystem D2's 217 repositories read, and the common neighbours.
ECOSYSTEMS = ("npm", "PyPI", "Go", "crates.io", "Maven", "RubyGems", "Packagist", "NuGet", "Pub", "Hex", "GIT",
              "SwiftURL", "Hackage", "CRAN", "ConanCenter")
DATABASE_URL = "https://osv-vulnerabilities.storage.googleapis.com/{ecosystem}/all.zip"
#: OSV's own list of the ecosystems it publishes, one name per line (47 names on 2026-11-07, and no ConanCenter).
CATALOGUE_URL = "https://osv-vulnerabilities.storage.googleapis.com/ecosystems.txt"
#: `refresh_databases`' answer for an ecosystem `CATALOGUE_URL` does not name, which is not a failure: osv-scanner 2.7.0
#: reads `conan.lock` by default, and OSV publishes nothing for ConanCenter.
NONE_PUBLISHED = "none published"


class DepScanFailed(RuntimeError):
    """osv-scanner ended with a code that is not an answer, or printed no JSON."""


@dataclass(frozen=True)
class DepItem:
    """One vulnerable package version in one tree (D2's "item"): its advisories, the version that fixes all of them when
    one can be named, the heaviest score, and whether every lockfile that holds it marks it a development dependency."""

    ecosystem: str
    name: str
    version: str
    advisories: tuple
    fixed: Optional[str]
    unfixed: tuple
    max_cvss: Optional[float]
    db_severity: tuple
    dev: bool
    sources: tuple

    @property
    def severity(self) -> str:
        """`critical`, `high`, `medium`, `low` or `unknown`: the CVSS score where the database gives one, else its own
        word. D2's "high and critical" filter is this property at `high` or above."""
        words = set(self.db_severity)
        score = self.max_cvss
        if (score is not None and score >= 9.0) or "CRITICAL" in words:
            return "critical"
        if (score is not None and score >= 7.0) or "HIGH" in words:
            return "high"
        if (score is not None and score >= 4.0) or words & {"MODERATE", "MEDIUM"}:
            return "medium"
        if (score is not None and score > 0) or "LOW" in words:
            return "low"
        return "unknown"


@dataclass(frozen=True)
class DepScan:
    """What one scan read: the vulnerable items (heaviest first), how many packages, from which lockfiles and
    ecosystems, and the package list a later `rematch` needs (`package_list`, one `list_entry` per package and lockfile),
    so a rematch names the same files and the same development flag the scan did. `lockfiles` empty is "nothing to
    read", which the report says in words, never as "0 vulnerabilities"."""

    items: tuple
    packages: int
    lockfiles: tuple
    ecosystems: tuple
    package_list: tuple = field(default=())


_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "unknown": 4}


def _by_weight(item: "DepItem") -> tuple:
    """Heaviest first: severity, score, how many advisories, then the whole name, so equal weights keep one order however
    the answer was split into runs."""
    return (_RANK[item.severity], -(item.max_cvss or 0), -len(item.advisories), item.name, item.ecosystem, item.version)
_VERSION_PARTS = 10


def version_key(version: str) -> tuple:
    """A sort key for a version string that holds for the semver-like versions most ecosystems use: a leading `v` and
    build metadata dropped, numeric parts compared as numbers, and a pre-release (`-rc.1`) before its release. Used
    only to NAME the fixing version for a reader; whether a package is affected is osv-scanner's decision."""
    v = version.strip().lstrip("vV").split("+", 1)[0]
    main, _, pre = v.partition("-")

    def parts(s: str) -> tuple:
        return tuple((0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"[._]", s) if p != "")
    # EVERY KEY HAS ONE SHAPE: `_VERSION_PARTS` (tag, value) pairs, missing parts as (0, 0) so "1.2" is "1.2.0" and below
    # "1.2.3", then one tail, (1, ()) for a release and (0, parts) for a pre-release. A tag decides a value's type, so
    # two keys always compare without a TypeError.
    head = (parts(main) + ((0, 0),) * _VERSION_PARTS)[:_VERSION_PARTS]
    return head + (((1, ()),) if not pre else ((0, parts(pre)),))


def _fix_for(vuln: dict, ecosystem: str, name: str, installed: str) -> Optional[str]:
    """The `fixed` event of the range of `vuln` that holds `installed`, for this package; None when there is none."""
    key = version_key(installed)
    for affected in vuln.get("affected") or []:
        pkg = affected.get("package") or {}
        if pkg.get("name") != name or (pkg.get("ecosystem") or "").split(":")[0] != ecosystem.split(":")[0]:
            continue
        for rng in affected.get("ranges") or []:
            if rng.get("type") == "GIT":
                continue
            introduced, fixed = None, None
            for event in rng.get("events") or []:
                if "introduced" in event:
                    introduced, fixed = event["introduced"], None
                elif "fixed" in event:
                    fixed = event["fixed"]
                    if version_key(introduced or "0") <= key < version_key(fixed):
                        return fixed
    return None


def list_entry(ecosystem: str, name: str, version: str, dev: bool, lockfile: str) -> str:
    """One package of `DepScan.package_list`: `ecosystem, name, version, "dev" or "", lockfile`, tab-separated, with the
    lockfile last so a path with a tab in it still reads back whole.

    THE NAME AS osv-scanner NAMED IT, NEVER A PURL: osv-scanner 2.7.0 writes a Go module's purl in lower case and reads one
    back in lower case, so a rematch from purls found nothing for `github.com/Azure/...` (`EXPERIMENTS.md`, D2c)."""
    return "\t".join((ecosystem, name, version, "dev" if dev else "", lockfile))


def read_entry(entry: str) -> Optional[tuple]:
    """`list_entry`'s fields back as `(ecosystem, name, version, dev, lockfile)`, or None for an entry it did not write."""
    parts = entry.split("\t", 4)
    if len(parts) != 5 or not all(parts[:3]) or parts[3] not in ("", "dev"):
        return None
    ecosystem, name, version, dev, lockfile = parts
    return ecosystem, name, version, dev == "dev", lockfile


def summarise(stdout: str, *, root: str = "") -> DepScan:
    """osv-scanner's JSON as a `DepScan`; `root` is stripped from the lockfile paths it reports.

    An answer that is not a JSON object is `DepScanFailed`, the failure a scan reports as a check that did not answer,
    rather than an error the job does not catch, which would leave the scan waiting with no job to run it. The answer
    is not quoted in the error, because it names the repository's packages.
    """
    try:
        doc = json.loads(stdout) if stdout.strip() else {"results": []}
    except ValueError:
        raise DepScanFailed(f"osv-scanner's answer is not JSON ({len(stdout)} characters)") from None
    if not isinstance(doc, dict):
        raise DepScanFailed(f"osv-scanner's answer is JSON but not an object ({type(doc).__name__})")
    items: dict = {}
    packages, listed, lockfiles, ecosystems = 0, set(), [], set()
    for result in doc.get("results") or []:
        source = (result.get("source") or {}).get("path") or ""
        if root and source.startswith(root.rstrip("/") + "/"):
            source = source[len(root.rstrip("/")) + 1:]
        lockfiles.append(source)
        for entry in result.get("packages") or []:
            pkg = entry.get("package") or {}
            packages += 1
            ecosystem, name, version = pkg.get("ecosystem") or "", pkg.get("name") or "", pkg.get("version") or ""
            if ecosystem:
                ecosystems.add(ecosystem)
            groups = set(pkg.get("depGroups") or entry.get("dependency_groups") or [])
            if ecosystem and name and version:
                listed.add(list_entry(ecosystem, name, version, "dev" in groups, source))
            vulns = entry.get("vulnerabilities") or []
            if not vulns:
                continue
            scores = []
            for group in entry.get("groups") or []:
                try:
                    scores.append(float(group.get("max_severity")))
                except (TypeError, ValueError):
                    pass
            key = (ecosystem, name, version)
            item = items.setdefault(key, {"ids": set(), "fixes": {}, "scores": [], "db": set(), "dev": True,
                                          "sources": []})
            item["sources"].append(source)
            item["scores"] += scores
            item["dev"] = item["dev"] and "dev" in groups
            for v in vulns:
                vid = v.get("id")
                if not vid:
                    continue
                item["ids"].add(vid)
                item["fixes"][vid] = _fix_for(v, ecosystem, name, version)
                word = str((v.get("database_specific") or {}).get("severity") or "").upper()
                if word:
                    item["db"].add(word)
    out = []
    for (ecosystem, name, version), it in items.items():
        fixes = [f for f in it["fixes"].values() if f]
        unfixed = tuple(sorted(vid for vid, f in it["fixes"].items() if not f))
        out.append(DepItem(ecosystem=ecosystem, name=name, version=version, advisories=tuple(sorted(it["ids"])),
                           fixed=max(fixes, key=version_key) if fixes else None, unfixed=unfixed,
                           max_cvss=max(it["scores"]) if it["scores"] else None, db_severity=tuple(sorted(it["db"])),
                           dev=it["dev"], sources=tuple(sorted(set(it["sources"]) - {""}))))
    out.sort(key=_by_weight)
    return DepScan(items=tuple(out), packages=packages, lockfiles=tuple(sorted(set(lockfiles))),
                   ecosystems=tuple(sorted(ecosystems)), package_list=tuple(sorted(listed)))


def installed_version(binary: str = "osv-scanner") -> Optional[str]:
    """The version `binary --version` reports (`osv-scanner version: 2.7.0`), or None when it does not run."""
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30, env=_env(None)).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"osv-scanner version:\s*v?([0-9][0-9A-Za-z.\-]*)", out)
    return m.group(1) if m else None


def refresh_databases(db_dir: str, *, ecosystems: Sequence[str] = ECOSYSTEMS, opener=None,
                      timeout: int = 300) -> dict:
    """Download each ecosystem's database into the layout osv-scanner reads (`<db_dir>/osv-scalibr/<ecosystem>/all.zip`).

    EACH FILE IS WRITTEN BESIDE THE OLD ONE AND RENAMED OVER IT only once it is a whole zip, so a scan running at the
    same moment reads yesterday's database or today's, never half of one. An ecosystem that fails keeps the copy it had
    and is reported, so the caller can tell "refreshed" from "kept"; nothing here raises for one ecosystem.

    AN ECOSYSTEM OSV PUBLISHES NOTHING FOR GETS AN EMPTY DATABASE when it has none, and keeps the one it has. Without
    one, osv-scanner exits 127 on a tree whose only lockfile is of that ecosystem, and the whole report fails as "check".
    With one, it reads the lockfile and finds no advisory, which is what OSV holds for it.

    "NOTHING PUBLISHED" IS OSV'S OWN WORD, NEVER A 404'S. An ecosystem is called unpublished only when its download
    answers 404 AND `CATALOGUE_URL` was read and does not name it. A 404 for a listed ecosystem, or with no catalogue, is
    a failure that keeps the copy it had: a moved bucket must not read as "no advisories anywhere".
    Returns {ecosystem: bytes written, `NONE_PUBLISHED`, or the error's text}.
    """
    import urllib.error  # noqa: PLC0415 - only the refresh reaches the network
    import urllib.parse  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415
    import zipfile  # noqa: PLC0415

    opener = opener or urllib.request.urlopen
    published: Optional[set] = None
    try:
        with opener(urllib.request.Request(CATALOGUE_URL, headers={"User-Agent": "diffox-osv-refresh"}),
                    timeout=timeout) as answer:
            published = {n.strip() for n in answer.read(1 << 20).decode("utf-8", "replace").splitlines() if n.strip()}
    except Exception:  # noqa: BLE001 - with no catalogue, no ecosystem may be called unpublished; a 404 stays a failure
        published = None
    done: dict = {}
    for ecosystem in ecosystems:
        target_dir = os.path.join(db_dir, "osv-scalibr", ecosystem)
        os.makedirs(target_dir, exist_ok=True)
        target = os.path.join(target_dir, "all.zip")
        fd, partial = tempfile.mkstemp(dir=target_dir, prefix=".all.zip.")
        try:
            try:
                # THE FILE IS OPENED FIRST, so a request that fails before its first byte still closes the descriptor.
                with os.fdopen(fd, "wb") as out:
                    request = urllib.request.Request(DATABASE_URL.format(ecosystem=urllib.parse.quote(ecosystem)),
                                                     headers={"User-Agent": "diffox-osv-refresh"})
                    with opener(request, timeout=timeout) as answer:
                        size = 0
                        while chunk := answer.read(1 << 20):
                            out.write(chunk)
                            size += len(chunk)
            except urllib.error.HTTPError as exc:
                if exc.code != 404 or not published or ecosystem in published:
                    raise
                if os.path.exists(target):
                    os.unlink(partial)
                else:
                    with zipfile.ZipFile(partial, "w"):
                        pass
                    os.replace(partial, target)
                done[ecosystem] = NONE_PUBLISHED
                continue
            if not zipfile.is_zipfile(partial):
                raise ValueError("the download is not a zip")
            os.replace(partial, target)
            done[ecosystem] = size
        except Exception as exc:  # noqa: BLE001 - one ecosystem's failure keeps its old copy and is reported
            done[ecosystem] = f"{type(exc).__name__}: {str(exc)[:160]}"
            try:
                os.unlink(partial)
            except OSError:
                pass
    return done


def _env(db_dir: Optional[str]) -> dict:
    """osv-scanner's whole environment: `PASSED_ENV` from the worker's, `MEMORY_LIMIT`, and `DB_ENV` when there is a
    database directory."""
    env = {name: os.environ[name] for name in PASSED_ENV if name in os.environ}
    env["GOMEMLIMIT"] = MEMORY_LIMIT
    if db_dir:
        env[DB_ENV] = db_dir
    return env


#: WHAT osv-scanner 2.7.0 WRITES WHEN AN ECOSYSTEM'S DATABASE IS MISSING, while it still exits as if it had answered.
#: The other packages of the same run then lose advisories too: one run over D6b's list found 904 vulnerable packages
#: with the Pub database missing and 2,356 without its Pub packages (`EXPERIMENTS.md`, D6b). So the run did not answer.
_MISSING_DATABASE = re.compile(r"could not load db for (.+?) ecosystem")


def _run(args: Sequence[str], *, binary: str, db_dir: Optional[str], timeout: int) -> str:
    with tempfile.TemporaryDirectory() as neutral:
        run = subprocess.run([binary, *OSV_FLAGS, *args], capture_output=True, text=True, timeout=timeout,
                             env=_env(db_dir), cwd=neutral)
    if run.returncode not in OK_EXITS:
        raise DepScanFailed(f"osv-scanner exited {run.returncode}: {(run.stderr or '').strip()[-300:]}")
    missing = sorted(set(_MISSING_DATABASE.findall(run.stderr or "")))
    if missing:
        raise DepScanFailed(f"osv-scanner could not load the database of {', '.join(missing)}; a run missing one loses "
                            "other packages' advisories too, so it is not an answer")
    return run.stdout


def scan(root: str, *, binary: str = "osv-scanner", db_dir: Optional[str] = None, timeout: int = 900) -> DepScan:
    """Every lockfile under `root`, matched against the local database."""
    return summarise(_run(["-r", root], binary=binary, db_dir=db_dir, timeout=timeout), root=root)


#: The file a rematch writes: osv-scanner's own JSON, which `-L osv-scanner:<path>` reads back with every name as given.
REMATCH_FILE = "packages.json"
#: HOW MANY DISTINCT PACKAGES OF ONE ECOSYSTEM ONE RUN OF THE REMATCH IS GIVEN (`EXPERIMENTS.md`, D6c to D6e). Every
#: chunking gives the same answer as one run over the whole union, but a run's peak grows with the names it is handed.
#: On a list shaped like the box's, one run peaked at 932 MB. Chunks of this size, one ecosystem each, peaked at 508 MB,
#: in 2 min 9 s on a Mac.
REMATCH_CHUNK = 2_000


@dataclass(frozen=True)
class Rematched:
    """`rematch_all`'s answer, list by list in the order given.

    - `scans`: one `DepScan` per list, or None for a list holding a package whose run did not answer. Such a list keeps
      what it had: a partial answer written over a report would be a finding deleted.
    - `unattributed`: the items osv-scanner named in a way no list holds, by exact name or by case. D2c and D6 measured
      none; they are kept here to be said, not dropped unseen.
    - `failed`: `(ecosystem, why)` for each run that did not answer.
    - `runs`: how many osv-scanner runs it took, or None when nobody counted (a hand-built answer)."""

    scans: tuple
    unattributed: tuple
    failed: tuple = ()
    runs: Optional[int] = None


def _read_list(package_list: Sequence[str]) -> dict:
    read: dict = {}
    for entry in package_list:
        got = read_entry(entry)
        if got is not None:
            ecosystem, name, version, dev, lockfile = got
            read.setdefault((ecosystem, name, version), []).append((dev, lockfile))
    return read


def rematch_all(package_lists: Sequence[Sequence[str]], *, binary: str = "osv-scanner", db_dir: Optional[str] = None,
                timeout: int = 1800) -> Rematched:
    """Stored package lists (`DepScan.package_list`) matched again, with no clone: the union of their packages written as
    osv-scanner's own JSON, `REMATCH_CHUNK` distinct packages per run, and read back with `-L osv-scanner:`.

    THE UNION, BECAUSE EVERY RUN LOADS EVERY DATABASE IT NEEDS AND MATCHES EVERY PACKAGE IT IS GIVEN (`EXPERIMENTS.md`, D6
    and D6b). One run per report took about 16 s each on the box. On 2026-11-08 the night's reports outlasted the
    refresh unit's hour and were killed with nothing written. Only 10.5% of the list entries those reports held were
    distinct packages.

    The lockfiles and the development flag are each report's own, put back from its list, because they are facts about
    its tree and the rematch never sees a tree. The advisories, fixes and scores are the database's, which is why the
    rematch runs."""
    reads = [_read_list(package_list) for package_list in package_lists]
    union = set().union(*reads) if reads else set()
    if not union:
        return Rematched(scans=tuple(DepScan(items=(), packages=0, lockfiles=(), ecosystems=(), package_list=tuple(pl))
                                     for pl in package_lists), unattributed=())
    matched: list = []
    unanswered: set = set()
    failed: list = []
    runs = 0
    with tempfile.TemporaryDirectory() as work:
        path = os.path.join(work, REMATCH_FILE)
        # ONE ECOSYSTEM PER RUN: a run missing a database loses other packages' advisories too (D6b), so a missing one
        # must not reach another ecosystem. A run that does not answer leaves its packages unanswered, and only the
        # lists holding them are left as they were.
        for ecosystem, group in itertools.groupby(sorted(union), key=lambda k: k[0]):
            keys = list(group)
            for start in range(0, len(keys), REMATCH_CHUNK):
                chunk = keys[start:start + REMATCH_CHUNK]
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"results": [{"source": {"path": REMATCH_FILE, "type": "lockfile"}, "packages": [
                        {"package": {"ecosystem": e, "name": n, "version": v}} for e, n, v in chunk]}]}, f)
                runs += 1
                try:
                    matched += summarise(_run(["-L", f"osv-scanner:{path}"], binary=binary, db_dir=db_dir,
                                              timeout=timeout), root=work).items
                except (DepScanFailed, subprocess.TimeoutExpired, OSError) as exc:
                    unanswered.update(chunk)
                    failed.append((ecosystem, f"{type(exc).__name__}: {str(exc)[:200]}"))
    matched.sort(key=_by_weight)
    # A NAME NO LIST HOLDS EXACTLY, given back in another case, goes to the lists holding it in that case; any other is
    # unattributed. A name some list holds exactly goes to those lists only: a list holding another spelling gets from
    # its own scan what that spelling matches, and the rematch gives it the same.
    by_case: dict = {}
    for key in union:
        by_case.setdefault(tuple(part.lower() for part in key), []).append(key)
    found: list = []
    unattributed: list = []
    for i in matched:
        key = (i.ecosystem, i.name, i.version)
        keys = [key] if key in union else by_case.get(tuple(part.lower() for part in key), [])
        if keys:
            found.append((i, keys))
        else:
            unattributed.append(i)
    scans: list = []
    for package_list, read in zip(package_lists, reads):
        if unanswered and not unanswered.isdisjoint(read):
            scans.append(None)
            continue
        items = []
        for i, keys in found:  # summarise's order: heaviest first
            mine = [d for k in keys if k in read for d in read[k]]
            if mine:
                items.append(dataclasses.replace(i, sources=tuple(sorted({lf for _dev, lf in mine if lf})),
                                                 dev=all(dev for dev, _lf in mine)))
        scans.append(DepScan(items=tuple(items), packages=len(read), lockfiles=(),
                             ecosystems=tuple(sorted({k[0] for k in read})), package_list=tuple(package_list)))
    return Rematched(scans=tuple(scans), unattributed=tuple(unattributed), failed=tuple(failed), runs=runs)


def rematch(package_list: Sequence[str], *, binary: str = "osv-scanner", db_dir: Optional[str] = None,
            timeout: int = 300) -> DepScan:
    """One stored package list matched again: `rematch_all` of one. An item osv-scanner named in a way the list does not
    hold is kept here, without a lockfile, rather than dropped: with one list there is only one report it can be."""
    got = rematch_all([package_list], binary=binary, db_dir=db_dir, timeout=timeout)
    scan = got.scans[0]
    if scan is None:
        raise DepScanFailed("; ".join(f"{ecosystem}: {why}" for ecosystem, why in got.failed))
    if got.unattributed:
        scan = dataclasses.replace(scan, items=scan.items + tuple(dataclasses.replace(i, sources=())
                                                                  for i in got.unattributed))
    return scan
