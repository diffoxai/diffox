"""An over-cap file reaches the engine elided, and an under-cap one is untouched.

The bound under test is `prepare._MAX_FILE_CHARS`, which DROPPED the file before this
change: `src/diffox/service/landing.html` passed 400,000 characters at `926c88f7`, so
every pull request touching it since got no content for it at any budget, and
`verify/corridor` then passed its findings through K1 with `deferred: no source`.
"""
from __future__ import annotations

import subprocess

import pytest

from diffox.context.elide import carries_marker
from diffox.harness.prepare import _MAX_FILE_CHARS, build_payload


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True)


def _git_out(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout


def _oversized(payload_chars: int, tail: str, letter: str = "A") -> str:
    """A file over the cap whose bulk is one data URI, like the real landing page."""
    return (
        '<img src="data:image/webp;base64,' + letter * payload_chars + '">\n'
        + tail
    )


_BIG = _MAX_FILE_CHARS + 1000
#: The under-cap file: a small embedded image, edited around it.
_UNDER = '<img src="data:image/webp;base64,' + "U" * 5000 + '">\n<p>x</p>\n'
#: The file whose bulk is real source: no data URI, so eliding it changes nothing.
_SOURCE = "x = 1\n" * (_MAX_FILE_CHARS // 3)
#: The asymmetric file: an unchanged image `P` on both sides, and a huge image `Q` on the head side only.
_PAYLOAD_P = "P" * 5000
_PAYLOAD_Q = "Q" * _BIG
_IMAGE_P = f'<img src="data:image/webp;base64,{_PAYLOAD_P}">'
_ASYM_BEFORE = f"{_IMAGE_P}\n<p>before</p>\n"
_ASYM_AFTER = f"{_IMAGE_P}\n<img src=\"data:image/webp;base64,{_PAYLOAD_Q}\">\n<p>after</p>\n"
#: Beside `big.html` in one diff: a small file whose payload must survive.
_SMALL = '<img src="data:image/png;base64,' + "S" * 5000 + '">\n<p>x</p>\n'

#: EVERY SHAPE IN ONE REPOSITORY, `path: (base, head)` (`None`: absent on that side). Each shape has its own path and its
#: own payload letter, and every assertion about the DIFF that another file's section could satisfy reads that file's
#: section only (`_section`), so sharing the repository and the payload weakens none of them.
_SHAPES = {
    "big.html": (_oversized(_BIG, "<p>before</p>\n"), _oversized(_BIG, "<p>after</p>\n")),
    "under.html": (_UNDER, _UNDER.replace("<p>x</p>", "<p>y</p>")),
    "source.html": (_SOURCE, _SOURCE + "y = 2\n"),
    "asym.html": (_ASYM_BEFORE, _ASYM_AFTER),
    "small.html": (_SMALL, _SMALL.replace("<p>x</p>", "<p>y</p>")),
    "gone.html": (_oversized(_BIG, "<p>gone</p>\n", "G"), None),
    "fö.html": (_oversized(_BIG, "<p>before</p>\n", "F"), _oversized(_BIG, "<p>after</p>\n", "F")),
}


@pytest.fixture(scope="module")
def shapes(tmp_path_factory):
    """`(raw git diff, prepare's payload)` of the one repository holding every shape. Read-only, so built once."""
    repo = tmp_path_factory.mktemp("oversized") / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    for side, message in ((0, "first"), (1, "second")):
        for name, bodies in _SHAPES.items():
            if bodies[side] is None:
                (repo / name).unlink()
            else:
                (repo / name).write_text(bodies[side])
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", message)
    return _git_out(repo, "diff", "HEAD~1", "HEAD"), build_payload(str(repo), "HEAD~1", head="HEAD")


@pytest.fixture(scope="module")
def payload(shapes):
    return shapes[1]


def _section(diff: str, path: str) -> str:
    """`path`'s own section of the diff (`path` as git spells it in the header, C-quoting included)."""
    sections = ["diff --git " + part for part in diff.split("diff --git ")[1:]]
    (only,) = [s for s in sections if s.splitlines()[0].rstrip('"').endswith(f"b/{path}")]
    return only


def test_an_OVER_CAP_file_arrives_ELIDED_instead_of_absent(payload):
    assert "big.html" in payload["file_context"], (
        "the file was dropped: this is the defect the change exists to fix"
    )
    body = payload["file_context"]["big.html"]
    assert carries_marker(body)
    assert "<p>after</p>" in body, "the reviewable part must survive whole"
    assert "A" * 1000 not in body, "the payload must be gone"


def test_the_BASE_side_and_the_DIFF_carry_THE_SAME_marker(payload):
    """One resolved value, three consumers. Two surfaces disagreeing is the
    class `prepare`'s merge-base/branch-tip defect belongs to, and it would make
    every finding on such a line unanchored."""
    head_line = next(l for l in payload["file_context"]["big.html"].splitlines()
                     if carries_marker(l))
    base_line = next(l for l in payload["base_file_context"]["big.html"].splitlines()
                     if carries_marker(l))
    assert head_line == base_line
    section = _section(payload["diff"], "big.html")
    assert carries_marker(section)
    assert head_line.strip() in section


def test_an_UNDER_CAP_file_is_handed_over_BYTE_FOR_BYTE(payload):
    """The scope gate. Without it the rule reached every file in every
    repository, which is not the bound this change was approved for.

    A POSITIVE CONTROL, not evidence of the fix: this file is under the cap on
    both sides, so it never enters `elided` and both the old and the amended
    `build_payload` treat it identically. Mutation-verified as such — reverting
    `should_elide`'s call to `if False` (the equivalent of the old code's dead
    gate) left this test green, which is what proves it exercises the
    untouched path rather than the changed one."""
    assert payload["file_context"]["under.html"] == _SHAPES["under.html"][1]
    assert not carries_marker(payload["file_context"]["under.html"])
    assert not carries_marker(_section(payload["diff"], "under.html"))


def test_a_file_STILL_over_the_cap_after_elision_is_dropped_as_before(payload):
    """The cap is evaluated on the ELIDED text. A file whose bulk is real source
    is not rescued by this change, and must stay in the old state rather than
    arriving half-measured.

    A POSITIVE CONTROL, not evidence of the fix: this file has no data URI, so
    eliding it changes nothing and it is dropped under the old rule and the
    amended one alike. It stays in this suite because it proves the drop path
    the change must NOT disturb still fires — not because it exercises the
    new gate."""
    assert "source.html" not in payload["file_context"]


def test_an_ASYMMETRIC_file_elides_THE_SAME_PAYLOAD_on_every_surface(payload):
    """The defect Finding 1 named: `elided` was resolved once over both raw sides,
    but `admit` used to re-derive its own decision from whichever single body it
    was handed, so a path over the cap on the HEAD side only and under it on the
    BASE side got elided in the diff (gated by the correct shared set) while the
    base body — re-checked against its own, small, length — came back RAW.

    An unchanged embedded image (`_PAYLOAD_P`) sits in both revisions; only HEAD
    also carries a second, huge image (`_PAYLOAD_Q`) that pushes HEAD over the cap
    while BASE stays comfortably under it. `_PAYLOAD_P` never changes, so its
    marker must be byte-identical wherever it appears: the head body, the base
    body, and the diff's context line for it. Before the fix, the base body
    showed `_PAYLOAD_P` raw while the diff showed it elided — two surfaces
    disagreeing about the one line that did not even change.
    """
    assert len(_ASYM_BEFORE) <= _MAX_FILE_CHARS, "the base side must stay under the cap"
    assert len(_ASYM_AFTER) > _MAX_FILE_CHARS, "the head side must be over the cap"

    assert "asym.html" in payload["file_context"]
    head_body = payload["file_context"]["asym.html"]
    base_body = payload["base_file_context"]["asym.html"]
    assert carries_marker(head_body)
    assert carries_marker(base_body), (
        "the base side must be elided too: it shares a path with an over-cap "
        "head side, and one gate must answer for both"
    )

    marker_p = next(l for l in base_body.splitlines() if carries_marker(l))
    assert marker_p in head_body.splitlines(), (
        "the unchanged payload must produce the SAME marker on both bodies"
    )
    assert marker_p.strip() in _section(payload["diff"], "asym.html"), (
        "and the diff must show that identical marker too — not a raw copy of "
        "the payload the base body just elided"
    )
    assert _PAYLOAD_P not in payload["diff"]
    assert _PAYLOAD_Q not in payload["diff"]


def test_ONLY_the_over_cap_path_is_elided_in_the_diff(payload):
    """The diff is one text covering every file. Eliding it wholesale would
    elide a SMALL file's payload while its body stayed raw — the two surfaces
    disagreeing, which is the thing this design is built to prevent."""
    assert "S" * 5000 in payload["diff"], (
        "the small file's payload must survive in the diff: its body did"
    )
    assert "A" * 5000 not in payload["diff"]


def test_a_WHOLE_FILE_DELETION_of_an_oversized_file_is_still_elided_in_the_diff(payload):
    """Finding 2, bullet 1. A deleted file's `+++` header is `/dev/null`, not
    `+++ b/<path>` — a splitter reading only the `+++` line never resolves a
    target for this section and leaves the full raw payload in the diff, for
    exactly the file this task exists to shrink. The surviving identity is the
    `--- a/<path>` line, which is what `context/diff._header_path`'s fallback
    (and `parse_diff`'s hunk) already carries.
    """
    assert "gone.html" in payload["base_file_context"]
    assert carries_marker(payload["base_file_context"]["gone.html"])
    section = _section(payload["diff"], "gone.html")
    assert "/dev/null" in section, "the deletion header must survive untouched"
    assert carries_marker(section), (
        "the deleted file's section must be elided even though its only "
        "surviving path is on the `--- a/` line, not `+++ b/`"
    )
    assert "G" * 1000 not in payload["diff"]


def test_a_C_QUOTED_non_ascii_path_is_still_elided_in_the_diff(shapes, payload):
    """Finding 2, bullet 2. `core.quotePath` is on by default, so a non-ASCII
    filename's `+++` header reads `+++ "b/f\\303\\266.html"` — a plain
    `startswith("+++ b/")` never matches it, and the oversized file it names
    ships raw in the diff. `context/diff._unquote_c_path` (reached through
    `parse_diff`) is what decodes it back to the real name.
    """
    # POSITIVE CONTROL: git really quoted the path here, so a splitter that
    # matches only the unquoted spelling would truly miss it.
    raw = _section(shapes[0], "f\\303\\266.html")
    assert raw.startswith('diff --git "a/f\\303\\266.html"'), (
        f"git did not quote the non-ASCII path as expected; the section began {raw[:80]!r}"
    )

    assert "fö.html" in payload["file_context"]
    assert carries_marker(payload["file_context"]["fö.html"])
    assert carries_marker(_section(payload["diff"], "f\\303\\266.html")), (
        "the C-quoted path's section must still be elided"
    )
    assert "F" * 1000 not in payload["diff"]
