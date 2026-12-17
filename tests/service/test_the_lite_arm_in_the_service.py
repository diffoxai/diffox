"""What the lite arm brought to the service and the look's arms keep, E11 and O1 of
the lite and ultra-lean engines' design. The lite and ultra-lean arms were deleted on
2026-11-23; every test below that ran on one runs on the look's arm that took its place (`arms.DEFAULT`,
`arms.ULTRA_DEFAULT`).

THE READER SEAT FOLLOWS THE ARM: every reader stage of a review on the look runs on Haiku 5.5, and a Turkish installation's
findings from it, which carry no reader text of their own (E1), are translated by that seat.

(A BOOK OF ITS OWN was held here too — a review priced by the look's book counted by that book on the operator's page — until
the page and the price left with the charge: cleanup 8d of the own-key program.)
"""
from __future__ import annotations


import pytest

from diffox import arms, naming
from diffox.service.bill import Bill

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service import test_handler as th  # noqa: E402

seeded = th.seeded
HAIKU = "claude-haiku-5-5"
#: THE ARMS WITH A READER SEAT OF THEIR OWN (`arms.READER_SEATS`): diffox's and diffox ultra's, both on the look.
LOOK, LOOK_ULTRA = arms.DEFAULT, arms.ULTRA_DEFAULT
#: ARMS OF THIS FILE'S OWN (`_probe_arms`), since every arm the registry holds brings a reader seat: the look's recipe
#: with no reader seat of its own, and one with every engine seat on the gateway. The board arm, `sonnet-5.5` and `luna`
#: stood for them until the lens arms were deleted on 2026-11-24.
NO_SEAT, ON_THE_GATEWAY = "probe-look-with-no-reader-seat", "probe-every-seat-on-the-gateway"
VAR = naming.name("SENSITIVITY")


@pytest.fixture(autouse=True)
def _probe_arms(monkeypatch):
    monkeypatch.setitem(arms.ARMS, NO_SEAT, dict(arms.ARMS[LOOK]))
    monkeypatch.setitem(arms.ARMS, ON_THE_GATEWAY, {"finder_model": "openai/gpt-5.6-luna",
                                                    "verify_model": "openai/gpt-5.6-luna",
                                                    "mechanical_model": "openai/gpt-5.6-luna"})
    assert arms.reader_seat_of(NO_SEAT) is None and arms.reader_seat_of(ON_THE_GATEWAY) is None, "fixture: no seat"


# --- one resolution of the level ------------------------------------------------------------------------------------

def test_the_startup_gate_demands_the_key_of_every_served_arm_s_reader_seat(monkeypatch):
    """`provider_keys_needed` is the set the worker refuses to start without; the arm's reader seat is a seat the
    review spends. An arm whose engine seats are on the gateway, given an Anthropic reader seat, isolates it."""
    from diffox.config import Config
    from diffox.service.handler import provider_keys_needed

    on_the_gateway = th._Settings(reader_model="openai/gpt-6-luna", arm_repos=(("acme/widgets", ON_THE_GATEWAY),))
    assert "claude-sonnet-5-5" not in provider_keys_needed(Config(), on_the_gateway)["ANTHROPIC_API_KEY"], \
        "POSITIVE CONTROL: no seat of this box is on Anthropic"
    monkeypatch.setitem(arms.READER_SEATS, ON_THE_GATEWAY, "claude-sonnet-5-5")
    assert "claude-sonnet-5-5" in provider_keys_needed(Config(), on_the_gateway)["ANTHROPIC_API_KEY"]


def test_the_haiku_reader_seat_is_anthropics_api_direct():
    """Built as every reader seat is since 2026-10-23: Anthropic's own API and nothing behind it — the gateway call that
    used to follow a failed one, pinned to Anthropic, is gone with the fallback."""
    from diffox.llm.client import LLMClient
    from diffox.service import handler

    client, model = handler._mechanical_client(anthropic_api_key="a", model=arms.reader_seat_of(LOOK))
    assert type(client) is LLMClient and model == HAIKU
    assert client.config.effort == handler.READER_EFFORT and client.config.finder_model == HAIKU


def test_a_look_capture_on_a_turkish_installation_is_translated_whole_by_the_seat_it_is_given(tmp_path, monkeypatch):
    """E1: the look writes no reader text, as lite did not, so its capture takes the MODEL path for every published row —
    not the finder's free path, which would leave them in English. The capture is written by the real writer
    (`learn/capture`)."""
    import dataclasses
    import json

    from diffox.learn import capture
    from diffox.look.findings import LENS_PREFIX, to_finding
    from diffox.service import handler

    finding = to_finding({"file": "a.py", "start_line": 1, "end_line": 1, "category": "reliability",
                          "severity": "high", "message": "The call is never retried"},
                         {"file_context": {"a.py": "call()\n"}, "base_file_context": {}, "diff": ""})
    path = tmp_path / "capture.jsonl"
    path.write_text(json.dumps(dataclasses.asdict(capture._record("r", finding, True))) + "\n", encoding="utf-8")
    asked: dict = {}

    def _model(rows, lang, *, only, model, **_kw):
        asked.update(rows=rows, lang=lang, only=only, model=model)
        return {"lang": lang}

    monkeypatch.setattr(handler, "_model_translations", _model)
    handler._translations(path, "tr", bill=Bill(), model=HAIKU)
    assert asked["model"] == HAIKU and asked["lang"] == "tr" and asked["only"] is None
    assert [row["finding"]["lens"] for row in asked["rows"]] == [LENS_PREFIX + "reliability"]


def test_every_reader_stage_of_a_look_review_runs_on_haiku(seeded, tmp_path, monkeypatch):
    seen = _reader_seats(seeded, tmp_path, monkeypatch, arm=LOOK)
    assert {"translator", "titler", "suggester"} <= set(seen) and set(seen.values()) == {HAIKU}, seen


def test_a_review_on_an_arm_with_no_reader_seat_keeps_the_box_s(seeded, tmp_path, monkeypatch):
    seen = _reader_seats(seeded, tmp_path, monkeypatch, arm=NO_SEAT)
    assert {"translator", "titler", "suggester"} <= set(seen), seen
    assert set(seen.values()) == {"vendor/the-reader-seat"}, seen


@pytest.mark.parametrize("arm", [LOOK, LOOK_ULTRA, NO_SEAT])
def test_no_reader_stage_is_told_by_the_arm_whether_to_name_the_language_last(seeded, tmp_path, monkeypatch, arm):
    """The titles' and the translator's "Write every … in …" line (`comment/titles.prompt`, `translate/fields._prompt`) was
    measured on lite's own seat, so it was asked only of an arm that brings one (`language_last`, from the same
    `reader_seat_of(arm)` as the seat), until 2026-11-25: both arms left bring one, so the line is the prompt's own on every
    review and no stage is handed the flag — on an arm with no seat of its own either. POSITIVE CONTROL: each stage was
    called, and with its seat."""
    titler: dict = {}
    translator: dict = {}
    seen = _reader_seats(seeded, tmp_path, monkeypatch, arm=arm, titler=titler, translator=translator)
    assert "seat" in titler and "model" in translator and {"titler", "translator"} <= set(seen), (titler, translator)
    assert "language_last" not in titler and "language_last" not in translator, arm


def _reader_seats(conn, work, monkeypatch, *, arm, titler: "dict | None" = None,
                  translator: "dict | None" = None) -> dict:
    """The seat each reader stage of one review on `arm` is handed; `titler` and `translator`, when given, are filled
    with every keyword that stage was called with."""
    from diffox.service import handler

    seen: dict = {}

    def _translations(*_a, **kw):
        seen["translator"] = kw["model"]
        if translator is not None:
            translator.update(kw)

    def _titles(*_a, **kw):
        seen["titler"] = kw["seat"]
        if titler is not None:
            titler.update(kw)
        return {}

    def _suggester(*_a, **kw):
        seen["suggester"] = kw["seat"]

    def _change_sentence(*_a, **kw):
        from diffox.comment import change_line

        seen["change line"] = kw["seat"]
        return change_line.Sentence(attempted=False, why_not="no_client")

    def _no_client(*_a, **_kw):
        raise RuntimeError("no reader client is built in this test: every reader stage is replaced")

    monkeypatch.setattr(handler, "_mechanical_client", _no_client)
    monkeypatch.setattr(handler, "_change_sentence", _change_sentence)
    monkeypatch.setattr(handler, "_translations", _translations)
    monkeypatch.setattr(handler, "_titles", _titles)
    monkeypatch.setattr(handler, "_suggester", _suggester)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
    th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE, posted=lambda *a, **k: 4242,
               diagnostics=[th._PLACEABLE], payload=th._PAYLOAD, anthropic_api_key="sk-ant-not-a-real-key",
               settings=th._Settings(default_lang="tr", reader_model="vendor/the-reader-seat",
                                     arm_repos=(("acme/widgets", arm),)))
    return seen


# --- the level through the service ------------------------------------------------------------------------------------

def _price_tag(conn) -> str:
    from diffox.service.records import _ReviewKey, review_id_for_delivery

    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    return conn.execute("SELECT price_version FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]


# --- the console --------------------------------------------------------------------------------------------------------

def _look_usage(tmp_path, monkeypatch) -> dict:
    """The usage report `diffox review` writes on the look's arm — RUN, not imagined (`CLAUDE.md`: a fixture is verified
    against a real artifact): the CLI over the look's own scripted model (`tests/look/review_fixtures.py`'s `Looker`,
    the seat a real run holds on Anthropic) on a real exported head (`pr_on_a_head`)."""
    import inspect
    import json
    import re

    from diffox.harness import cli
    from diffox.llm.router import RoutingClient
    from tests.look.review_fixtures import Looker, comment, pr_on_a_head

    for suffix in set(re.findall(r'naming\.spellings\("([A-Z_]+)"\)', inspect.getsource(cli))):
        for spelling in naming.spellings(suffix):
            monkeypatch.delenv(spelling, raising=False)
    pr = pr_on_a_head(tmp_path)
    looker = Looker({"comments": [comment("src/a.py", 1, "grave", severity="high")]})
    monkeypatch.setattr(cli, "build_client", lambda config: RoutingClient(config, {"claude-": looker}))
    payload, usage = tmp_path / "pr.json", tmp_path / "usage.json"
    payload.write_text(json.dumps({"diff": pr.diff, "pr_description": pr.pr_description, "file_context": pr.file_context,
                                   "base_file_context": {}, "repo_root": pr.repo_root, "head_sha": pr.head_sha}),
                       encoding="utf-8")
    assert cli.main(["review", "--arm", LOOK, "--usage", str(usage), str(payload)]) == 0
    assert looker.asked is not None, "POSITIVE CONTROL: the look ran"
    return json.loads(usage.read_text(encoding="utf-8"))


def test_a_look_review_s_verification_reads_as_not_recorded_and_partial_is_its_failures_alone(tmp_path, monkeypatch):
    """The stage the look never runs is `None` in its usage report, so the console says nothing about a verification (not
    "completed"), and `partial` is decided by `lens_failures` alone. (Lite's units were held to the same, until lite was
    deleted on 2026-11-23.)"""
    from diffox.service import panel, records

    usage = _look_usage(tmp_path, monkeypatch)
    assert usage["corridor_failures"] is None
    assert panel._verified(usage["corridor_failures"], usage["funnel"]) is None
    # AND THE FUNNEL SAYS IT TOO, since manifest "23": `after_corridor` is `None` on a look review, so not even an empty
    # list of the corridor's failures reads as a verification that ran.
    assert usage["funnel"]["after_corridor"] is None
    assert panel._verified([], usage["funnel"]) is None
    assert panel._verified([], {**usage["funnel"], "after_corridor": 1}) is True, \
        "POSITIVE CONTROL: the same funnel with a corridor's count under an empty list reads as a verification that ran"
    assert records.completion(usage)["partial"] is False
    assert records.completion({**usage, "lens_failures": [["look", "ValueError: boom"]]})["partial"] is True
