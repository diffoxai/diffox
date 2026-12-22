"""The console a package carries is the one commit `deploy/console.pin` names, fetched before the wheel is built.

`tools/console_fetch.py` is driven for real against a git repository on this machine standing in for the console's:
its `builds` branch is committed here, the pin names its head, and the archive that comes out is opened and read. No
network is used. What is not run here is the fetch from GitHub: how git is asked is read instead, and the build that
runs the tool is what proves the route.
"""
from __future__ import annotations

import hashlib
import io
import json
import pathlib
import re
import subprocess
import sys
import zipfile

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "tools"))
import console_fetch  # noqa: E402

SOURCE = "c" * 40
#: A build as the console's CI commits one: the page, the theme script, the file naming its source, and hashed assets.
BUILD = {
    "index.html": "<!doctype html><title>diffox</title>",
    "theme.js": "1;",
    "build.json": json.dumps({"source": SOURCE}),
    "assets/index-abc123.js": "console.log(1);",
    "assets/index-def456.css": "body{}",
}


def _git(cwd: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                           "commit.gpgsign=false", *args], cwd=cwd, capture_output=True, text=True)
    assert done.returncode == 0, (args, done.stderr)
    return done.stdout.strip()


def _published(tmp_path: pathlib.Path, files: dict) -> tuple[pathlib.Path, str]:
    """A repository holding `files` as one commit of `builds`, and that commit's id."""
    repo = tmp_path / "console"
    repo.mkdir(parents=True)
    _git(repo, "init", "--quiet", "-b", "builds")
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "--all")
    _git(repo, "commit", "--quiet", "-m", f"build of {SOURCE}")
    return repo, _git(repo, "rev-parse", "HEAD")


def _pin(tmp_path: pathlib.Path, text: str) -> pathlib.Path:
    pin_file = tmp_path / "console.pin"
    pin_file.write_text(text, encoding="utf-8")
    return pin_file


def _run(tmp_path: pathlib.Path, pin: str, *more: str, remote: "pathlib.Path | None" = None) -> tuple[int, pathlib.Path]:
    pin_file, out = _pin(tmp_path, pin), tmp_path / "pkg" / "console_app.zip"
    args = ["--pin", str(pin_file), "--out", str(out), *more]
    if remote is not None:
        args += ["--remote", str(remote)]
    return console_fetch.main(args), out


def test_the_archive_holds_exactly_the_pinned_commit_and_is_the_same_bytes_each_time(tmp_path, capsys):
    repo, commit = _published(tmp_path, BUILD)
    code, out = _run(tmp_path, f"# a note\n\n{commit}\n", remote=repo)
    assert code == 0, capsys.readouterr().err
    first = out.read_bytes()
    with zipfile.ZipFile(io.BytesIO(first)) as packed:
        assert {name: packed.read(name).decode() for name in packed.namelist()} == BUILD
        assert packed.namelist() == sorted(BUILD), "names in one order, whatever order the disk gave them"
    said = capsys.readouterr().out
    assert commit in said and SOURCE in said and hashlib.sha256(first).hexdigest() in said, said
    assert f"{len(BUILD)} files" in said
    assert _run(tmp_path, commit, remote=repo)[0] == 0
    assert out.read_bytes() == first, "the same pin is the same archive, byte for byte"
    assert not out.with_suffix(".zip.partial").exists()


def test_a_pin_that_names_none_is_refused_and_ships_none(tmp_path, capsys):
    """THE SERVER DRAWS NO CONSOLE OF ITS OWN, so a release without a build would serve none at all: the build stops
    before the wheel exists, and an archive an earlier run left is removed all the same."""
    stale = tmp_path / "pkg" / "console_app.zip"
    stale.parent.mkdir()
    stale.write_bytes(b"an archive an earlier run left")
    code, out = _run(tmp_path, "# no console yet\n\n")
    assert code == 1 and not out.exists(), "an archive left behind must not ride along in the wheel"
    assert "no console is pinned" in capsys.readouterr().err


def test_a_pin_that_is_not_one_commit_id_is_refused_and_never_guessed_at(tmp_path, capsys, monkeypatch):
    """EACH PIN HERE HOLDS THE REAL COMMIT, so a reader that took the first line, the first word or the first digits
    would fetch it and succeed: the refusal has to be of the pin's shape, said as that, with nothing asked for."""
    repo, commit = _published(tmp_path, BUILD)
    asked = []
    fetch = console_fetch.fetch
    monkeypatch.setattr(console_fetch, "fetch", lambda *a, **k: asked.append(a) or fetch(*a, **k))
    for pin in (commit[:7], commit[:39], f"{commit} extra", f"{commit}\n{'b' * 40}", commit.upper(), commit + commit,
                f"builds\n# {commit}", "main"):
        code, out = _run(tmp_path, pin, remote=repo)
        assert code == 1 and not out.exists(), pin
        assert "the pin must be one commit id" in capsys.readouterr().err, pin
    assert asked == [], "a pin that is not one id is never fetched by any reading of it"
    assert _run(tmp_path, f"  {commit}  \n", remote=repo)[0] == 0 and len(asked) == 1, "control: the id alone is read"


def test_a_commit_the_repository_does_not_hold_is_refused(tmp_path, capsys):
    repo, commit = _published(tmp_path, BUILD)
    other = commit[:-1] + ("0" if commit[-1] != "0" else "1")
    code, out = _run(tmp_path, other, remote=repo)
    assert code == 1 and not out.exists()
    assert "could not be fetched" in capsys.readouterr().err
    assert _run(tmp_path, commit, remote=repo)[0] == 0, "control: the commit it does hold is fetched"


@pytest.mark.parametrize("files,why", [
    ({k: v for k, v in BUILD.items() if k != "index.html"}, "no index.html"),
    ({k: v for k, v in BUILD.items() if k != "build.json"}, "no build.json"),
    ({**BUILD, "build.json": "{}"}, "names no source commit"),
    ({**BUILD, "build.json": json.dumps({"source": "main"})}, "names no source commit"),
    ({**BUILD, "assets/a b.js": "x"}, "names it must not"),
])
def test_a_commit_that_is_not_a_build_is_refused(tmp_path, capsys, files, why):
    repo, commit = _published(tmp_path, files)
    code, out = _run(tmp_path, commit, remote=repo)
    assert code == 1 and not out.exists()
    assert why in capsys.readouterr().err


def test_a_link_in_the_build_is_refused_and_what_it_points_at_is_never_read(tmp_path, capsys):
    """THE BUILD IS READ OUT OF GIT'S OBJECTS, so a link is its own few bytes and is refused by its mode. The file it
    points at holds a mark; a tool that followed the link would have packed the mark."""
    outside = tmp_path / "outside-the-build.txt"
    outside.write_text("THE-MARK-OF-A-FILE-OUTSIDE", encoding="utf-8")
    repo, _commit = _published(tmp_path, BUILD)
    (repo / "assets" / "leak.js").symlink_to(outside)
    _git(repo, "add", "--all")
    _git(repo, "commit", "--quiet", "-m", "a build with a link in it")
    linked = _git(repo, "rev-parse", "HEAD")
    assert "120000" in _git(repo, "ls-tree", "-r", linked), "the fixture did commit a link"
    code, out = _run(tmp_path, linked, remote=repo)
    said = capsys.readouterr()
    assert code == 1 and not out.exists()
    assert "plain files alone" in said.err and "leak.js" in said.err
    assert "THE-MARK" not in said.err + said.out
    # the reading itself, without the refusal in front of it: what git holds for the link is its target's NAME
    work = tmp_path / "read"
    work.mkdir()
    _git(work, "init", "--quiet")
    _git(work, "fetch", "--quiet", str(repo), linked)
    raw = subprocess.run(["git", "cat-file", "blob", f"{linked}:assets/leak.js"], cwd=work, capture_output=True).stdout
    assert raw == str(outside).encode() and b"THE-MARK" not in raw


def test_only_a_plain_file_is_a_file_of_a_build(tmp_path, capsys):
    repo, _commit = _published(tmp_path, BUILD)
    (repo / "assets" / "run.js").write_text("x", encoding="utf-8")
    (repo / "assets" / "run.js").chmod(0o755)
    _git(repo, "add", "--all")
    _git(repo, "commit", "--quiet", "-m", "a build with an executable in it")
    code, out = _run(tmp_path, _git(repo, "rev-parse", "HEAD"), remote=repo)
    assert code == 1 and not out.exists()
    assert "100755" in capsys.readouterr().err


def _box(build):
    """The service's own reader and routes around `build`, asked as the deploy asks the box."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from diffox.service import console_files

    app = FastAPI()
    console_files.mount_console_files(app, None if build is None else console_files.read(build))
    client = TestClient(app)

    def get(url: str):
        answer = client.get(url.removeprefix("http://box"))
        return answer.status_code, answer.content

    return get


def test_the_box_is_asked_whether_it_serves_the_build_this_run_built(tmp_path):
    """THE TOOL'S ARCHIVE THROUGH THE SERVICE'S OWN READER: what one writes the other serves, and the comparison is
    with the bytes on both sides."""
    repo, commit = _published(tmp_path, BUILD)
    code, out = _run(tmp_path, commit, remote=repo)
    assert code == 0
    said = console_fetch.served("http://box", commit, out, _box(out.read_bytes()))
    assert commit in said and SOURCE in said

    other_repo, other = _published(tmp_path / "another", {**BUILD, "index.html": "<!doctype html><title>older</title>"})
    older = tmp_path / "older.zip"
    assert console_fetch.main(["--pin", str(_pin(tmp_path, other)), "--out", str(older), "--remote", str(other_repo)]) == 0
    with pytest.raises(console_fetch.Refused, match="is not the index.html of the pinned build"):
        console_fetch.served("http://box", commit, out, _box(older.read_bytes()))
    # the same page from another source: `build.json` is what tells the two apart
    twin_repo, twin = _published(tmp_path / "twin", {**BUILD, "build.json": json.dumps({"source": "d" * 40})})
    twin_zip = tmp_path / "twin.zip"
    assert console_fetch.main(["--pin", str(_pin(tmp_path, twin)), "--out", str(twin_zip), "--remote", str(twin_repo)]) == 0
    with pytest.raises(console_fetch.Refused, match="is not the build.json of the pinned build"):
        console_fetch.served("http://box", commit, out, _box(twin_zip.read_bytes()))
    with pytest.raises(console_fetch.Refused, match="answers 404"):
        console_fetch.served("http://box", commit, out, _box(None))

    def down(url):
        raise OSError("connection refused")

    with pytest.raises(console_fetch.Refused, match="could not be compared"):
        console_fetch.served("http://box", commit, out, down)
    with pytest.raises(console_fetch.Refused, match="could not be compared"):
        console_fetch.served("http://box", commit, tmp_path / "no-archive.zip", _box(out.read_bytes()))


def test_the_served_check_of_a_release_that_pins_no_console_is_refused_too(tmp_path, capsys, monkeypatch):
    """The box is not even asked, and the archive the check compares with is left where it is: it is the run's own."""
    repo, commit = _published(tmp_path, BUILD)
    code, out = _run(tmp_path, commit, remote=repo)
    assert code == 0 and out.exists(), "control: the same pin file with a commit is checked"

    def asked(url):
        raise AssertionError(f"the box was asked for {url}")

    monkeypatch.setattr(console_fetch, "_get", asked)
    capsys.readouterr()
    code, _out = _run(tmp_path, "# no console\n", "--served", "http://box/")
    assert code == 1 and "no console is pinned" in capsys.readouterr().err
    assert out.exists(), "the run's archive is not the check's to remove"


def test_the_served_check_ends_the_deploy_when_the_box_disagrees(tmp_path, capsys, monkeypatch):
    repo, commit = _published(tmp_path, BUILD)
    code, out = _run(tmp_path, commit, remote=repo)
    assert code == 0
    monkeypatch.setattr(console_fetch, "_get", _box(None))
    args = ["--pin", str(tmp_path / "console.pin"), "--out", str(out), "--served", "http://box/"]
    assert console_fetch.main(args) == 1
    assert "is not the build.json of the pinned build" in capsys.readouterr().err, "refused by the box's own answer"
    monkeypatch.setattr(console_fetch, "_get", _box(out.read_bytes()))
    assert console_fetch.main(args) == 0 and "the server serves" in capsys.readouterr().out


def test_a_check_fetches_and_writes_nothing(tmp_path, capsys):
    repo, commit = _published(tmp_path, BUILD)
    code, out = _run(tmp_path, commit, "--check", remote=repo)
    assert code == 0 and not out.exists()
    assert "checked, not written" in capsys.readouterr().out


def test_it_asks_github_for_the_public_repository_and_offers_no_credential(tmp_path, monkeypatch):
    """HOW GIT IS ASKED, read where it is asked: the console's public address over HTTPS, the pinned id, no stored
    credential (an empty `credential.helper` drops the machine's own) and no question put to anybody. A key in the
    environment changes nothing, because nothing reads one."""
    asked = []
    run = console_fetch._git

    def _git_seen(cwd, *args, **kw):
        if "fetch" in args:
            asked.append((args, kw["env"].get("GIT_TERMINAL_PROMPT")))
            return subprocess.CompletedProcess(args, 128, "", "stopped by the test before any network")
        return run(cwd, *args, **kw)

    monkeypatch.setattr(console_fetch, "_git", _git_seen)
    code, out = _run(tmp_path, "a" * 40)
    assert code == 1 and not out.exists()
    (args, prompt), = asked
    assert args == ("-c", "credential.helper=", "fetch", "--quiet", "--depth=1",
                    "https://github.com/diffoxai/console.git", "a" * 40)
    assert prompt == "0"


def test_a_repository_that_does_not_answer_is_refused(tmp_path, capsys, monkeypatch):
    run = console_fetch._git

    def _silent(cwd, *args, **kw):
        if "fetch" in args:
            raise subprocess.TimeoutExpired(args, kw["timeout"])
        return run(cwd, *args, **kw)

    monkeypatch.setattr(console_fetch, "_git", _silent)
    code, out = _run(tmp_path, "a" * 40)
    assert code == 1 and not out.exists()
    assert f"no answer in {console_fetch.FETCH_SECONDS}s" in capsys.readouterr().err


def test_the_pin_in_this_repository_names_one_commit():
    """NONE IS NOT AN ANSWER HERE: a pin that names none stops the build, so it is refused on the pull request."""
    pinned = console_fetch.pinned(console_fetch.PIN.read_text(encoding="utf-8"))
    assert pinned is not None and re.fullmatch(r"[0-9a-f]{40}", pinned)


def test_the_archive_is_written_where_the_service_looks_for_it():
    """TWO MODULES NAME THE FILE, the one that writes it and the one that serves it, and a build finds out only after
    it is installed."""
    from diffox.service import console_files

    assert console_fetch.OUT == _ROOT / "src" / "diffox" / "service" / console_files.ARCHIVE
    assert console_fetch.PREFIX == console_files.PREFIX
