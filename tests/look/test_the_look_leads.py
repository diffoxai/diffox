"""The look's leads (`look.leads`): each of the four kinds found on a small head tree, and NOT found when the condition
that makes it a lead is gone — so a lead that fires on everything, or on nothing, fails here. And the stage's bounds: a kind
with too many names, the deadline, and the pattern that searches the names."""
from __future__ import annotations

import pathlib
import random
import re

import pytest

from diffox.look import leads
from diffox.look.leads import LeadRepo, lead_items, lead_run, longest_first, render_leads


def _write(root: pathlib.Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _diff(path: str, added: list[str] = (), removed: list[str] = (), status: str = "") -> str:
    body = "".join(f"-{x}\n" for x in removed) + "".join(f"+{x}\n" for x in added)
    return (f"diff --git a/{path} b/{path}\n{status}--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,{len(removed)} +1,{len(added)} @@\n{body}")


def _kinds(root, diff) -> list[tuple[str, str]]:
    return [(it["kind"][:2], it["key"]) for it in lead_items(diff, LeadRepo(root))]


@pytest.mark.parametrize("still_used", [True, False])
def test_r1_a_removed_name_still_used_elsewhere(tmp_path, still_used):
    _write(tmp_path, {"src/money.py": "def add_amounts(a, b):\n    return a + b\n",
                      "src/caller.py": "print(compute_total_amount(1))\n" if still_used else "print(1)\n"})
    diff = _diff("src/money.py", added=["def add_amounts(a, b):"], removed=["def compute_total_amount(a):"])
    assert (("R1", "compute_total_amount") in _kinds(tmp_path, diff)) is still_used


@pytest.mark.parametrize("exists", [False, True])
def test_r0_a_path_written_that_does_not_exist(tmp_path, exists):
    files = {"config/base.yaml": "a: 1\n", "src/app.py": "x\n"}
    if exists:
        files["config/settings.yaml"] = "b: 2\n"
    _write(tmp_path, files)
    diff = _diff("src/app.py", added=["load('config/settings.yaml')"])
    assert (("R0", "config/settings.yaml") in _kinds(tmp_path, diff)) is (not exists)


@pytest.mark.parametrize("read_elsewhere", [False, True])
def test_r2_an_environment_key_nothing_else_reads(tmp_path, read_elsewhere):
    files = {"deploy/app.env": "NEW_FEATURE_FLAG=1\n"}
    if read_elsewhere:
        files["src/flags.py"] = "import os\nenabled = os.environ['NEW_FEATURE_FLAG']\n"
    _write(tmp_path, files)
    diff = _diff("deploy/app.env", added=["NEW_FEATURE_FLAG=1"])
    assert (("R2", "NEW_FEATURE_FLAG") in _kinds(tmp_path, diff)) is (not read_elsewhere)


@pytest.mark.parametrize("sibling_changed", [False, True])
def test_r3_a_sibling_implementation_left_behind(tmp_path, sibling_changed):
    _write(tmp_path, {"src/renderers/dom_renderer.ts": "draw()\n", "src/renderers/gpu_renderer.ts": "draw()\n"})
    diff = _diff("src/renderers/dom_renderer.ts", added=["rotate()"])
    if sibling_changed:
        diff += _diff("src/renderers/gpu_renderer.ts", added=["rotate()"])
    assert (("R3", "src/renderers/dom_renderer.ts") in _kinds(tmp_path, diff)) is (not sibling_changed)


def test_vendored_and_built_directories_are_not_read(tmp_path):
    _write(tmp_path, {"node_modules/x/index.js": "compute_total_amount()\n", "src/money.py": "def add(a, b):\n"})
    diff = _diff("src/money.py", added=["def add(a, b):"], removed=["def compute_total_amount(a):"])
    assert ("R1", "compute_total_amount") not in _kinds(tmp_path, diff)


def test_the_render_names_each_kind_as_the_look_reads_it():
    items = [{"kind": "R1 dangling", "key": "total", "at": [], "sites": [("src/c.py", 3, "total()")]},
             {"kind": "R0 missing path", "key": "config/x.yaml", "at": [("src/a.py", 7, "load('config/x.yaml')")], "sites": []},
             {"kind": "R2 key (found nowhere else)", "key": "FLAG_X", "at": [("a.env", 1, "FLAG_X=1")], "sites": []},
             {"kind": "R3 sibling not changed", "key": "src/dom.ts", "at": [("src/dom.ts", 0, "")], "sites": [("src/gpu.ts", 0, "")]}]
    assert render_leads(items).splitlines() == [
        "- [removed by this PR, still used elsewhere] `total`:", "    src/c.py:3: total()",
        "- [path that does not exist] `config/x.yaml` written at src/a.py:7: load('config/x.yaml')",
        "- [key found nowhere else] `FLAG_X` at a.env:1: FLAG_X=1",
        "- [same kind of file, NOT changed by this PR] src/dom.ts <-> src/gpu.ts"]


def test_a_link_in_the_tree_is_never_read_into_a_lead(tmp_path):
    """The tree is the pull request's content: a link to a file outside it (the box's environment file, say) must never be
    read, or its lines would be quoted into the model's prompt. POSITIVE CONTROL: the same name in a regular file IS found."""
    outside = tmp_path / "secret.env"
    outside.write_text("compute_total_amount=hunter2\n")
    root = tmp_path / "head"
    _write(root, {"src/money.py": "def add(a, b):\n"})
    (root / "src" / "linked.py").symlink_to(outside)
    diff = _diff("src/money.py", added=["def add(a, b):"], removed=["def compute_total_amount(a):"])
    repo = LeadRepo(root)
    assert "src/linked.py" not in repo.files and repo.text("src/linked.py") == []
    assert "hunter2" not in render_leads(lead_items(diff, repo))
    _write(root, {"src/caller.py": "compute_total_amount(1)\n"})
    assert ("R1", "compute_total_amount") in _kinds(root, diff)


def test_an_added_line_that_starts_with_plus_plus_is_an_added_line():
    """`+++i;` inside a hunk is the added line `++i;`, and `----y;` the removed `---y;`: only lines before the first hunk
    are the file header. Counted wrong, every new-side line number after it would be one short."""
    from diffox.look.leads import diff_files

    diff = ("diff --git a/a.c b/a.c\n--- a/a.c\n+++ b/a.c\n@@ -1,2 +1,3 @@\n x = 0;\n+++i;\n----y;\n+z = 1;\n")
    f = diff_files(diff)["a.c"]
    assert f["added"] == [(2, "++i;"), (3, "z = 1;")] and f["removed"] == ["---y;"]


def test_a_file_under_a_linked_directory_is_never_read(tmp_path):
    """`O_NOFOLLOW` refuses a link only as the LAST part of a path; a directory link in the middle is what the
    resolve-inside check stops. POSITIVE CONTROL: the same file in a real directory is read."""
    outside = tmp_path / "box"
    outside.mkdir()
    (outside / "secret.env").write_text("TOKEN=hunter2\n")
    root = tmp_path / "head"
    _write(root, {"real/secret.env": "TOKEN=fine\n"})
    (root / "linked").symlink_to(outside, target_is_directory=True)
    repo = LeadRepo(root)
    assert repo.text("linked/secret.env") == []
    assert repo.text("real/secret.env") == ["TOKEN=fine"]


# --- the bounds (`lead_run`): too many names to search, the deadline, and a search for nothing -------------------------


def _removing(names: list[str]) -> str:
    return _diff("src/money.py", added=["def add(a, b):"], removed=[f"def {n}(a):" for n in names])


@pytest.mark.parametrize("over", [False, True])
def test_a_removal_with_more_names_than_a_search_takes_is_named_and_left_unsearched(tmp_path, monkeypatch, over):
    """Past `MAX_SEARCHED` names R1 is not searched and the run names it, rather than searching a tree for minutes. AT THE
    BOUND IT IS SEARCHED, and the lead a still-used name makes is found — the positive control."""
    monkeypatch.setattr(leads, "MAX_SEARCHED", 3)
    _write(tmp_path, {"src/money.py": "def add(a, b):\n", "src/caller.py": "print(compute_total_amount(1))\n"})
    names = ["compute_total_amount", "round_half_even", "split_into_parts"] + (["merge_ledgers"] if over else [])
    run = lead_run(_removing(names), LeadRepo(tmp_path))
    assert (("R1", "compute_total_amount") in [(it["kind"][:2], it["key"]) for it in run.items]) is (not over)
    assert run.unsearched == (("R1",) if over else ()) and run.cut is False


@pytest.mark.parametrize("over", [False, True])
def test_too_many_added_keys_is_no_key_lead_at_all_rather_than_every_key_found_nowhere(tmp_path, monkeypatch, over):
    """An unsearched key would read as "found nowhere else", so past the bound R2 holds nothing. AT THE BOUND the key that
    nothing reads IS a lead — the positive control."""
    monkeypatch.setattr(leads, "MAX_SEARCHED", 2)
    _write(tmp_path, {"deploy/app.env": "x\n"})
    keys = ["NEW_FEATURE_FLAG", "OTHER_FEATURE_FLAG"] + (["THIRD_FEATURE_FLAG"] if over else [])
    run = lead_run(_diff("deploy/app.env", added=[f"{k}=1" for k in keys]), LeadRepo(tmp_path))
    assert (("R2", "NEW_FEATURE_FLAG") in [(it["kind"][:2], it["key"]) for it in run.items]) is (not over)
    assert run.unsearched == (("R2",) if over else ())


@pytest.mark.parametrize("passed", [False, True])
def test_a_stage_past_its_deadline_sends_no_leads_and_says_it_was_cut(tmp_path, passed):
    """The clock is read as the stage reads; once it says the deadline has passed, the stage stops with no items and
    `cut`. A DEADLINE NOT REACHED leaves the leads as they were — the positive control."""
    _write(tmp_path, {"src/money.py": "def add(a, b):\n", "src/caller.py": "print(compute_total_amount(1))\n"})
    run = lead_run(_removing(["compute_total_amount"]), LeadRepo(tmp_path), deadline=100.0,
                   clock=lambda: 100.0 if passed else 99.0)
    assert run.cut is passed
    assert (run.items == []) is passed
    assert (("R1", "compute_total_amount") in [(it["kind"][:2], it["key"]) for it in run.items]) is (not passed)


def test_the_search_itself_stops_once_the_deadline_has_passed(tmp_path):
    """The search over the tree is where a large pull request spends its time, so it asks the clock as it reads rather than
    leaving the question to the steps around it. POSITIVE CONTROL: a deadline not passed finds the name."""
    _write(tmp_path, {"src/a.py": "some_name()\n"})
    repo = LeadRepo(tmp_path)
    assert repo.sites({"some_name"}, past=lambda: False) == {"some_name": [("src/a.py", 1, "some_name()")]}
    with pytest.raises(leads._Cut):
        repo.sites({"some_name"}, past=lambda: True)


def test_a_search_for_no_names_reads_no_file(tmp_path, monkeypatch):
    """An empty search used to read every line of the tree to find nothing. POSITIVE CONTROL: a search for one name reads
    the files, so the counter below is the one a search goes through."""
    _write(tmp_path, {"src/a.py": "x = 1\n", "src/b.py": "y = 2\n"})
    repo = LeadRepo(tmp_path)
    read = []
    real = LeadRepo.text
    monkeypatch.setattr(LeadRepo, "text", lambda self, rel: read.append(rel) or real(self, rel))
    assert repo.sites(set()) == {} and read == []
    repo.sites({"some_name"})
    assert sorted(read) == ["src/a.py", "src/b.py"]


def _plain(tokens: set[str]) -> "re.Pattern[str]":
    return re.compile("|".join(map(re.escape, sorted(tokens, key=len, reverse=True))))


def test_the_tree_pattern_matches_what_the_sorted_alternation_matched():
    """`longest_first` is a faster spelling of the alternation the measured dossier compiled, and must find exactly what it
    found: the same strings, in the same order, on random tokens that share beginnings and end inside one another. Seeded,
    so a failure names the same case every run."""
    rng = random.Random(7)
    alphabet = "ab.-/_c"
    for _ in range(2000):
        tokens = {"".join(rng.choice(alphabet) for _ in range(rng.randint(1, 6))) for _ in range(rng.randint(1, 12))}
        line = "".join(rng.choice(alphabet + " x") for _ in range(rng.randint(0, 40)))
        assert longest_first(tokens).findall(line) == _plain(tokens).findall(line), (tokens, line)


def test_a_tree_too_deep_to_compile_is_the_alternation_itself():
    """1,500 nested branch points exceed the recursion a tree is written and compiled with, and the pattern falls back to
    the alternation, which matches the same. POSITIVE CONTROL: a shallow set compiles as a tree, not as the alternation."""
    deep = {"-" + "x" * i + "y" for i in range(1500)}
    assert longest_first(deep).pattern == _plain(deep).pattern
    line = "-xxxxy -xy -" + "x" * 900 + "y"
    assert longest_first(deep).findall(line) == _plain(deep).findall(line) != []
    shallow = {"--oss", "--outtype", ".gitignore"}
    assert longest_first(shallow).pattern != _plain(shallow).pattern
