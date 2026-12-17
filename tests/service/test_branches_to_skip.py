"""A repository's branches to skip.

A team whose `develop` → `staging` → `main` pull requests carried one change three times asked for a way to stop the second
and third reviews, without a branch name written into the product. So each repository on Depolar has a field of its own:
a pull request whose BASE is one of the names typed there is not reviewed on its own, a mention still reviews it, and the
only thing the pull request shows is diffox's status row saying so — no comment in the conversation.

Four layers, each held here: the names (`preferences.skip_branches_of`, `skipped_by`), the store (`set_repository`, which a
switch or a select must not move them through), the page (Depolar's column, its save, its toast and its refusal) and the
worker's gate (`handler.review`, beside the ceiling's).
"""
from __future__ import annotations

import re

import pytest

from diffox.comment.i18n import t
from diffox.service import handler, preferences
from diffox.service.identity import ReviewTarget

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service import test_handler as th  # noqa: E402 - after the importorskip
from tests.comment.status_words import REFUSED_STATUS_WORDS  # noqa: E402

seeded = th.seeded
_USAGE = th._USAGE


# --- the names --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("typed, names", [
    ("staging, main", ["staging", "main"]),
    ("staging,main", ["staging", "main"]),
    ("  staging \n main\t", ["staging", "main"]),
    ("main, release/*, main", ["main", "release/*"]),        # each once, in the order typed
    ("", []),
    (" , ,", []),
    ("feature/ç-1;x", ["feature/ç-1;x"]),                      # what git allows is kept as typed
    ("a\xa1b", ["a\xa1b"]),                                     # the first character past the C1 controls
])
def test_what_is_typed_becomes_names_split_on_commas_and_whitespace(typed, names):
    assert preferences.skip_branches_of(typed) == names


@pytest.mark.parametrize("typed", ["a?", "a[b]", "x~1", "a^", "a:b", "a\\b", "ok, a\x07b", "a\x80b", "a\x90b", "a\x9fb",
                                   "x" * (preferences.MAX_SKIP_BRANCH_LENGTH + 1),
                                   ",".join(f"b{i}" for i in range(preferences.MAX_SKIP_BRANCHES + 1))])
def test_a_name_that_cannot_be_a_branch_or_a_list_past_the_limits_is_refused(typed):
    with pytest.raises(ValueError):
        preferences.skip_branches_of(typed)


def test_a_paste_of_many_names_is_refused_at_once():
    """The console reads the field on its event loop, and deduplicating a list that grew past the limit
    was a walk of all of it per name — a 270 KB paste of distinct names took three seconds, quadratic beyond. The name past
    the limit is refused where it is met. Asked with a paste near the request body's own ceiling."""
    import time  # noqa: PLC0415
    paste = ",".join(f"b{i}" for i in range(150_000))
    assert len(paste) > 1_000_000
    started = time.perf_counter()
    with pytest.raises(ValueError):
        preferences.skip_branches_of(paste)
    assert time.perf_counter() - started < 0.5
    repeated = ",".join(["main"] * 150_000)
    assert preferences.skip_branches_of(repeated) == ["main"], "CONTROL: one name repeated is one name, not past the limit"


def test_the_limits_themselves_are_kept():
    """The positive control of the refusals above: exactly at each limit is a list that saves."""
    longest = "x" * preferences.MAX_SKIP_BRANCH_LENGTH
    assert preferences.skip_branches_of(longest) == [longest]
    most = [f"b{i}" for i in range(preferences.MAX_SKIP_BRANCHES)]
    assert preferences.skip_branches_of(",".join(most)) == most


@pytest.mark.parametrize("base, names, skipped", [
    ("staging", ["staging", "main"], "staging"),
    ("main", ["staging", "main"], "main"),
    ("develop", ["staging", "main"], None),
    ("Main", ["main"], None),                                 # case kept, as git keeps it
    ("mainline", ["main"], None),                             # a whole name, never a prefix
    ("release/1.2", ["release/*"], "release/1.2"),
    ("release/1/hotfix", ["release/*"], "release/1/hotfix"),   # `*` crosses `/`
    ("prerelease/1", ["release/*"], None),
    ("a.b", ["a*b"], "a.b"),
    ("axb", ["a.b"], None),                                    # `.` is itself, never "any character"
    (None, ["main"], None),                                    # a base nobody named
    ("main", [], None),
])
def test_a_base_is_skipped_only_by_a_name_that_spells_it(base, names, skipped):
    assert preferences.skipped_by(base, names) == skipped


def _as_regex(name: str, base: str) -> bool:
    """The obvious reading of a `*` pattern, as a regex: the reference `skipped_by` is held to, on inputs small enough for it."""
    return re.fullmatch(".*".join(re.escape(part) for part in name.split("*")), base) is not None


def test_the_match_is_the_regex_reading_of_every_small_pattern_over_every_small_base():
    """Every pattern of up to five characters over `a`, `b`, `/` and `*`, against every base of up to five characters over
    `a`, `b` and `/`: the one-pass match answers what the regex reading answers, on each of the pairs."""
    import itertools  # noqa: PLC0415
    patterns = ["".join(p) for n in range(1, 6) for p in itertools.product("ab/*", repeat=n)]
    bases = ["".join(b) for n in range(1, 6) for b in itertools.product("ab/", repeat=n)]
    checked = 0
    for name in patterns:
        for base in bases:
            assert (preferences.skipped_by(base, [name]) == base) == _as_regex(name, base), (name, base)
            checked += 1
    assert checked == len(patterns) * len(bases) > 300_000, checked


def test_a_pattern_of_many_stars_against_a_long_base_it_does_not_match_answers_at_once():
    """As nested `.*`, twelve stars against 28 characters took half a second and each star more multiplies
    it; the field allows a hundred stars and a branch name runs to 255 characters. Asked at the field's own limits."""
    import time  # noqa: PLC0415
    name = ("*a" * (preferences.MAX_SKIP_BRANCH_LENGTH // 2))[:preferences.MAX_SKIP_BRANCH_LENGTH - 2] + "*b"
    assert len(name) == preferences.MAX_SKIP_BRANCH_LENGTH and name.count("*") > 90
    started = time.perf_counter()
    assert preferences.skipped_by("a" * 255, [name] * preferences.MAX_SKIP_BRANCHES) is None
    assert time.perf_counter() - started < 0.5
    assert preferences.skipped_by("a" * 254 + "b", [name]) == "a" * 254 + "b", "CONTROL: the same pattern still matches"


def test_an_empty_list_stores_nothing_and_a_list_is_its_own_rule():
    plain = {"mode": "inherit", "product": "inherit"}
    assert preferences.validate_repository({**plain, preferences.SKIP_BRANCHES: []}) == {}
    assert preferences.validate_repository({**plain, preferences.SKIP_BRANCHES: ["main"]}) == {"skip_branches": ["main"]}
    for bad in ("main", ["a b"], [1], None):
        with pytest.raises(ValueError):
            preferences.validate_repository({**plain, preferences.SKIP_BRANCHES: bad})


def test_the_review_reads_what_was_stored_and_nothing_else():
    """`resolve_row` is the one derivation the page and the review share; a stored value that is not a list of names is
    none, never a crash in the worker."""
    def row(own: dict) -> tuple:
        return (None, None, {"acme/api": {"repository": "acme/api", **own}})

    assert preferences.resolve_row(row({"skip_branches": ["staging", "main"]}), "acme/api").skip_branches == ("staging", "main")
    assert preferences.resolve_row(row({}), "acme/api").skip_branches == ()
    for stored in ("main", 7, [None, "", "main"]):
        assert preferences.resolve_row(row({"skip_branches": stored}), "acme/api").skip_branches in ((), ("main",)), stored


# --- the store --------------------------------------------------------------------------------------------------------

def _installation(conn) -> None:
    conn.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (7, 'acme', 'allowed') "
                 "ON CONFLICT (installation_id) DO NOTHING")


def _set(conn, **choices) -> None:
    preferences.set_repository(conn, 7, "acme/widgets", {"mode": "inherit", "product": "inherit", **choices})


def test_only_their_own_field_moves_the_branches(seeded):
    """A switch or a select posts the other choices and not this one: what the store keeps is what was typed, until the
    field itself is saved again — empty included."""
    _installation(seeded)
    _set(seeded, skip_branches=["staging", "main"])
    _set(seeded, mode="manual")
    own = preferences.repository_settings(seeded, 7)["acme/widgets"]
    assert own["skip_branches"] == ["staging", "main"] and own["mode"] == "manual", own
    _set(seeded, mode="manual", skip_branches=[])
    assert "skip_branches" not in preferences.repository_settings(seeded, 7)["acme/widgets"]


# --- the page ---------------------------------------------------------------------------------------------------------


# --- the worker's gate ------------------------------------------------------------------------------------------------

def _ran(conn, work, monkeypatch, **kw) -> "tuple[bool, list, list]":
    """Did the engine run, what did the status rows say (state, description, link), and which notices were posted."""
    ran, rows, notices = [], [], []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return th._runner(work, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    th._review(conn, work, monkeypatch=monkeypatch, usage=_USAGE, posted=lambda *a, **k: 1, run_override=_run,
               status=lambda *a, **k: rows.append((k.get("state"), k.get("description"), k.get("target_url"))),
               notice=lambda *a, **k: notices.append(k) or 1, **kw)
    return bool(ran), rows, notices


def test_a_pull_request_into_a_skipped_branch_is_not_reviewed_and_only_the_row_says_why(seeded, tmp_path, monkeypatch,
                                                                                       capsys):
    _installation(seeded)
    _set(seeded, skip_branches=["staging", "release/*"])
    ran, rows, notices = _ran(seeded, tmp_path, monkeypatch, body=th._body(base="release/2.0"))
    assert not ran, "a pull request into a skipped branch was reviewed on its own"
    state, description, link = rows[-1]
    assert state == "success"
    assert description == t("d.branch_skip", "en", mention="@diffox-ai", branch="release/2.0"), description
    assert link == handler.repositories_url_for("https://diffox.ai", 7), "the row links the field that skipped it"
    assert notices == [], "a skipped branch posts nothing in the conversation"
    assert ("not reviewed — pull requests into release/2.0 are skipped in the repository's settings"
            in capsys.readouterr().err)
    assert th._settled(seeded) == "paused", "the row says which ending this was, as a pause's does"


def test_a_branch_nobody_named_is_reviewed(seeded, tmp_path, monkeypatch):
    """The control: the same setting, a pull request into another branch."""
    _installation(seeded)
    _set(seeded, skip_branches=["staging"])
    ran, _rows, _notices = _ran(seeded, tmp_path, monkeypatch, body=th._body(base="develop"))
    assert ran


def test_a_mention_reviews_a_pull_request_into_a_skipped_branch(seeded, tmp_path, monkeypatch):
    """A mention is a person asking, and its payload names no base: the skip is for automatic reviews only, as the
    ceiling is. The stub resolves the base the mention path learns from GitHub, and that base is the one skipped here."""
    _installation(seeded)
    _set(seeded, skip_branches=[th._RESOLVED_BASE])
    ran, _rows, _notices = _ran(seeded, tmp_path, monkeypatch, event="issue_comment", body=th._mention_body())
    assert ran, "a mention was refused by a setting that is only for automatic reviews"


def test_automatic_review_switched_off_is_the_wider_fact_and_keeps_its_own_sentence_and_notice(seeded, tmp_path,
                                                                                             monkeypatch):
    """Manual mode and a skipped branch at once: the row says automatic review is off, and the notice that ending posts is
    posted — the positive control that the notice seam above sees a notice when one is posted."""
    _installation(seeded)
    _set(seeded, mode="manual", skip_branches=["staging"])
    ran, rows, notices = _ran(seeded, tmp_path, monkeypatch, body=th._body(base="staging"))
    assert not ran
    assert rows[-1][1] == t("d.auto_off", "en", mention="@diffox-ai"), rows[-1]
    assert notices, "automatic review switched off posts its notice"


def _target() -> ReviewTarget:
    return ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123", base_ref="main")


@pytest.mark.parametrize("lang", ["en", "tr", "de", "fr", "es", "it"])
@pytest.mark.parametrize("mention", ["@diffoxai", None])
def test_a_name_too_long_for_the_row_is_shortened_and_the_rest_of_the_sentence_kept(lang, mention):
    """GitHub keeps at most 140 characters of a status's description and refuses a longer one, so a long branch name would
    cost the row itself. The name gives way; what a reader acts on — the handle — stays."""
    rows = []
    long_name = "release/" + "x" * 190
    handler._label_paused(_target(), token="t", reviewed=0, lang=lang, mention=mention, skipped_branch=long_name,
                          status=lambda *a, **k: rows.append(k["description"]))
    (description,) = rows
    assert len(description) == handler._STATUS_MOST, (len(description), description)
    assert "release/xx" in description and "…" in description
    assert (mention or "") in description
    short = []
    handler._label_paused(_target(), token="t", reviewed=0, lang=lang, mention=mention, skipped_branch="main",
                          status=lambda *a, **k: short.append(k["description"]))
    assert short == [t("d.branch_skip" if mention else "d.branch_skip_anon", lang, mention=mention, branch="main")]
    assert "…" not in short[0], "CONTROL: a name that fits is drawn whole"


def test_every_language_says_the_skip_with_the_branch_and_the_way_back_and_never_a_block():
    """The Turkish row was approved word for word, so it is pinned as written. Every language names
    the branch and the way back, and none says a merge is stopped (`REFUSED_STATUS_WORDS`): the row is `success`."""
    assert t("d.branch_skip", "tr", mention="@diffoxai", branch="main") == (
        "main dalına açılanlar kendiliğinden incelenmiyor · incelemek için @diffoxai yazın")
    for lang in ("en", "tr", "de", "fr", "es", "it"):
        with_handle = t("d.branch_skip", lang, mention="@diffoxai", branch="staging")
        anon = t("d.branch_skip_anon", lang, branch="staging")
        assert "staging" in with_handle and "@diffoxai" in with_handle and "staging" in anon, lang
        assert with_handle != t("d.auto_off", lang, mention="@diffoxai"), lang
        for text in (with_handle, anon):
            assert not [w for w in REFUSED_STATUS_WORDS if w in text.lower()], (lang, text)
