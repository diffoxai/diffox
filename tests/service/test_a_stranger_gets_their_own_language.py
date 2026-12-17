"""Every hosted review came out in Turkish, whatever anybody configured.

🔴 `handler.py` READ `getattr(settings, "lang", None)`. `Settings` has no `lang` — the
field is `default_lang`, and `default_summary` for the other one. So both arguments were
`None` on EVERY review, `engine_env` skipped `PROOFREAD_LANG` entirely, and the engine
fell through to `i18n.DEFAULT`, which is `"tr"`.

For a product whose whole point is being installed by strangers, that is the defect that
makes it unsellable — and `schema.sql` had warned about this exact outcome beside
`installations.lang`: "A column defaulted to 'tr' here would send a stranger's pull
request a Turkish review and report no error at all." It arrived through a different door.

`getattr` WITH A DEFAULT IS WHAT MADE IT SILENT: a plain attribute read raises on a
renamed field; `getattr(x, "typo", None)` returns the default forever and calls it a
value. The absent-key-read-as-value class, in the one place a customer can see it.
"""
from __future__ import annotations

from diffox import naming
import pathlib
import re

_HANDLER = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox" / "service"


def test_the_service_NEVER_reads_a_setting_through_getattr():
    """The class, not the instance. A field this service reads by name and `Settings` does
    not have is a value nobody set, returned forever with no error — and there is no
    reason to reach for `getattr` on a frozen dataclass whose fields are known at import
    time. Comments may name it; code may not.
    """
    # The public site's modules too: they read the server's settings the same way (`indexnow`'s timer run).
    for source in sorted(_HANDLER.glob("*.py")) + sorted((_HANDLER.parents[2] / "site" / "src" / "diffox_site").glob("*.py")):
        body = "\n".join(line for line in source.read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith("#"))
        found = re.findall(r"getattr\(\s*settings\s*,", body)
        assert not found, (
            f"{source.name} reads a setting through getattr, which turns a renamed field "
            f"into a silent default: {found}")


def test_the_fields_the_handler_reads_ACTUALLY_EXIST_on_Settings():
    """The positive control the test above cannot be. Forbidding `getattr` proves nothing
    if the direct reads name fields that are also absent — that would raise in production
    instead of lying, which is better but still broken.
    """
    import dataclasses

    from diffox.service.settings import Settings

    fields = {f.name for f in dataclasses.fields(Settings)}
    body = (_HANDLER / "handler.py").read_text(encoding="utf-8")
    read = set(re.findall(r"settings\.([a-z_]+)", body))
    assert read, "the handler reads no settings at all; this test proves nothing"
    missing = sorted(read - fields)
    assert not missing, f"the handler reads settings that do not exist: {missing}"


def test_a_review_with_NO_choice_runs_in_the_SERVICE_DEFAULT_not_Turkish(monkeypatch):
    from diffox.service import engine

    env = engine.engine_env(google_api_key="k", service_tier="standard", lang="en")
    assert env[naming.name("LANG")] == "en"


def test_the_engine_falls_through_to_TURKISH_when_nothing_is_passed():
    """The measurement that makes the defect above concrete rather than theoretical: with
    no `PROOFREAD_LANG` exported, the engine's own default decides, and it is `tr`."""
    from diffox.comment.i18n import DEFAULT

    from diffox.service import engine

    env = engine.engine_env(google_api_key="k", service_tier="standard")
    assert naming.name("LANG") not in env, (
        "the variable is exported anyway, so this defect had a different shape")
    assert DEFAULT == "tr", (
        "the engine default moved; the story in this file's docstring needs re-checking")


# The installation's choice reaching the engine is a WIRING fact, and it is asserted in
# `test_handler.py::test_the_LANGUAGE_REACHES_THE_ENGINE_and_NULL_means_the_service_default`
# — which runs the handler and reads the environment the engine was actually handed. A
# version of that assertion lived here and was `assert (chosen or default) == expected`:
# a test of Python's `or`, green against every possible defect in this repository.


# ---------------------------------------------------------------------------------------
# THE OTHER HALF, AND IT WAS STILL OPEN AFTER THE FIX ABOVE SHIPPED.
#
# Everything above asserts the environment the ENGINE SUBPROCESS is handed. The comment is
# not rendered there — `post_review` runs in the WORKER, and `i18n.lang()` read
# `os.environ` of whatever process asked. The worker's own environment has never carried
# `PROOFREAD_LANG`: the deployment does not set it, and `engine_env` writes it into a child's
# environment, not this one. So an installation set to `en` received English findings
# wrapped in Turkish headings, and nothing reported an error.
#
# It was invisible to us for the same reason the first half was: our own installation is
# `tr`, so both halves agreed — by coincidence, and only for us.
# ---------------------------------------------------------------------------------------

_REPORT = {
    "seconds": 159.0, "dollars": 0.355, "calls": 43,
    "models": {"finder": "gemini-3.7-flash"},
    "funnel": {"lenses_run": 15, "raw_candidates": 11, "after_corridor": 9, "published": 2,
               "sensitivity": "medium"},
    "coverage": {"files_in_diff": 4, "files_with_context": 2,
                 "files_without_context": ["x.py", "y.py"]},
    "held_by_you": 3,
}
_FINDING = {"message": "A claim\n\nA scenario\n\n<!-- diffox:f=" + "a" * 12 + " -->",
            "severity": "ERROR", "code": {"value": "cross_file"},
            "location": {"path": "a.py", "range": {"start": {"line": 4}}}}
#: THE WHOLE SURFACE, FOOTER INCLUDED. Since 2026-10-08 (the comment from scratch) the funnel and the coverage
#: lines are gone and the particulars live in the last line, so a render without a commit, a mention and the two
#: console links drew too little of either language to tell them apart — 5 Turkish fragments against a floor of 8.
_KW = {"sha": "0123456789abcdef0123456789abcdef01234567", "mention": "@diffoxai",
       "settings_url": "https://diffox.ai/console/i/7", "details_url": "https://diffox.ai/console/i/7/r/1"}


def _turkish_only_fragments() -> list[str]:
    """Every literal this surface prints in Turkish and not in English.

    DERIVED FROM THE TABLE, NOT LISTED. A label added tomorrow is covered without anybody
    remembering to add it here, which is the difference between a check and a snapshot.
    Format slots are cut out because `{n} bulgu` never appears verbatim, and a fragment
    English also uses is dropped because its presence would prove nothing about language.
    """
    from diffox.comment import i18n

    tr, en = i18n.TABLES["tr"], i18n.TABLES["en"]
    english = "\n".join(en.values())
    out = set()
    for key, value in tr.items():
        if value == en.get(key):
            continue
        for piece in re.split(r"\{[^}]*\}", value):
            piece = piece.strip()
            if len(piece) >= 6 and piece not in english:
                out.add(piece)
    return sorted(out)


def test_the_WORKERS_OWN_ENVIRONMENT_does_not_decide_a_CUSTOMERS_language(monkeypatch):
    """PRODUCTION, INVERTED: the box says Turkish and the installation says English.

    This is the exact arrangement that shipped — a worker whose environment names one
    language rendering for an installation that chose another. The environment must lose,
    because it describes the machine and the argument describes the customer.
    """
    from diffox.comment import summary as comment_summary

    monkeypatch.setenv("PROOFREAD_LANG", "tr")
    body = comment_summary.render(_REPORT, 1, diagnostics=[_FINDING], lang="en", **_KW)

    leaked = [s for s in _turkish_only_fragments() if s in body]
    assert not leaked, f"the worker's own environment reached the customer: {leaked}"


def test_and_the_SAME_render_in_turkish_IS_turkish(monkeypatch):
    """The positive control for the test above, with a floor.

    `assert not leaked` passes just as well when the renderer prints nothing at all, when
    the fragment list comes back empty, or when the fixture stopped producing a body. The
    floor is what separates "no Turkish leaked" from "nothing was checked".
    """
    from diffox.comment import summary as comment_summary

    monkeypatch.delenv("PROOFREAD_LANG", raising=False)
    body = comment_summary.render(_REPORT, 1, diagnostics=[_FINDING], lang="tr", **_KW)

    fragments = _turkish_only_fragments()
    assert len(fragments) >= 20, f"the table stopped distinguishing the languages: {len(fragments)}"
    present = [s for s in fragments if s in body]
    assert len(present) >= 8, (
        f"only {len(present)} Turkish fragments reached the body, so the test above cannot "
        f"fail and is not evidence of anything: {present}")


def test_an_installation_that_chose_NOTHING_does_not_shadow_the_service_default():
    """NULL means "has not chosen". An empty string is the same absence written differently
    — a column written as `''` rather than left NULL — and neither may be read as a choice.
    """
    from diffox.comment import i18n

    assert i18n.resolve("") == i18n.resolve(None)
    assert i18n.resolve("   ") == i18n.resolve(None)
    assert i18n.resolve("EN") == "en", "a language is not case-sensitive to the customer"
    assert i18n.resolve("klingon") == i18n.DEFAULT


def test_the_bound_language_does_not_OUTLIVE_the_render(monkeypatch):
    """A render in one language must not leave the next one speaking it.

    The worker renders in a loop, one delivery after another, in ONE process. A module
    global would have made the second customer inherit the first one's language, which is
    the same defect as the environment deciding — moved one layer in and harder to see.
    """
    from diffox.comment import i18n

    monkeypatch.setenv("PROOFREAD_LANG", "tr")
    with i18n.speaking("en") as spoken:
        assert spoken == "en" and i18n.lang() == "en"
    assert i18n.lang() == "tr", "the render leaked its language into the process"
