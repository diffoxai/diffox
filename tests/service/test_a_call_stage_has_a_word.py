"""Every stage a ledger call can carry has a word (premium panels S5, Task 5; map-models D6).

A call's `stage` is written by `llm/call_stage.py` (the engine's own, one decorator or `stage(...)` per seat) and by the
hosted handler (`translation`, `titles`, `suggestions`, `summary`, the bill's stages). Model maliyetleri folds the
engine's into the bill's one word and prints no key; the fold is DERIVED from `Bill.STAGES`, so a stage added there is a
group of its own and a stage added to the engine is the engine's. The scan below reads the source for every key written,
so a key nobody folded cannot appear unnoticed.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from diffox.service import admin_models, language, metrics, price_words
from diffox.service.bill import Bill
from tests.service import preview_seed

pytestmark = pytest.mark.usefixtures("_database_gate")

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox"


def _constants(tree: ast.AST) -> dict[str, str]:
    """The module's `NAME = "text"` assignments, for a stage written as a name (`look/pipeline.LABEL`)."""
    return {t.id: node.value.value for node in ast.walk(tree)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
            for t in node.targets if isinstance(t, ast.Name)}


def _called(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _written_stages() -> dict[str, set[str]]:
    """Every stage key the source writes, with the files that write it: the argument of `call_stage.decorate(...)`, of
    `call_stage.stage(...)` / `_stage(...)` / `stage(...)`, and `stage="..."` of `_take_stage_calls`."""
    found: dict[str, set[str]] = {}
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = _constants(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            keys: list[ast.expr] = []
            if _called(node.func) in ("decorate", "stage", "_stage") and node.args:
                keys.append(node.args[0])
            if _called(node.func) == "_take_stage_calls":
                keys += [kw.value for kw in node.keywords if kw.arg == "stage"]
            for arg in keys:
                key = arg.value if isinstance(arg, ast.Constant) else names.get(arg.id) if isinstance(arg, ast.Name) else None
                if isinstance(key, str):
                    found.setdefault(key, set()).add(str(path.relative_to(_SRC)))
    return found


def test_every_stage_the_source_writes_folds_to_the_engine_or_a_bill_stage():
    written = _written_stages()
    # THE ENGINE'S STAGES ARE THE LOOK'S since the lens engine's (`lens`, `k1` and the rest) went with it on 2026-11-24
    # (step 6b-3): the floor is the controls themselves, each one a key the source must still write.
    controls = {"look", "intent", "translation", "titles", "suggestions", "summary"}
    assert len(written) >= len(controls), f"floor: {sorted(written)}"
    assert controls <= set(written), f"positive control: {sorted(controls - set(written))} not found"
    for key in written:
        assert price_words.call_stage_group(key) != "unknown", ("a key the source writes is never the unnamed group", key, written[key])
        assert price_words.call_stage_group(key) in set(Bill.STAGES), (key, written[key])


def test_the_engine_s_stages_are_the_engine_and_the_bill_s_are_themselves():
    for key in ("lens", "judge", "k1", "k2", "k3", "corridor", "dedup", "repo_check", "reanchor", "intent", "look", "lite",
                "ultra-lean-first", "ultra-lean-second"):
        assert price_words.call_stage_group(key) == "engine", key
    for key in set(Bill.STAGES) - {"engine"}:
        assert price_words.call_stage_group(key) == key
    assert price_words.call_stage_group("engine") == "engine"
    assert price_words.call_stage_group("unknown") == "unknown"
    assert price_words.call_stage_group("a-stage-nobody-wrote") == "engine", "documented: a made-up key is the engine's"


def test_a_stage_in_words_never_prints_its_key():
    with language.speaking("tr"):
        assert price_words.call_stage_word("lens") == price_words.stage_word("engine")
        assert price_words.call_stage_word("unknown") == "Bilinmeyen"
        assert price_words.call_stage_word("translation") == price_words.stage_word("translation")
        for key in ("lens", "ultra-lean-first", "unknown", "titles"):
            assert key not in price_words.call_stage_word(key), key


def test_the_folded_stage_groups_add_up_to_the_model_spend(db):
    """The fold is the page's own (`admin_models.stage_groups`, Model maliyetleri's "Aşamaya göre"), not a loop of this test's.
    Over the example world's ledger (`preview_seed`), whose calls reach the engine and two of the bill's stages: the
    prototype's whole cast was seeded for this module's two reads of it."""
    preview_seed.seed(db)
    usage = metrics.models_usage(db, days=admin_models.MODELS_DAYS)
    folded = admin_models.stage_groups(usage["by_stage"])
    assert {g for g, _s, _c in folded} >= {"engine", "translation", "titles"}, "floor: the seed's calls reach three groups"
    assert sum(s for _g, s, _c in folded if s is not None) == pytest.approx(
        sum(s for _m, s, _c, _t in usage["by_model"] if s is not None), abs=0.005)
    assert sum(c for _g, _s, c in folded) == usage["now"]["calls"], "every call is in a group"
    assert all(g == "unknown" or g in Bill.STAGES for g, _s, _c in folded)


def test_a_group_whose_rows_are_all_unpriced_stays_none(db):
    preview_seed.seed(db)
    db.execute("UPDATE llm_calls SET cost = NULL WHERE stage = 'titles'")
    usage = metrics.models_usage(db, days=admin_models.MODELS_DAYS)
    titles = [spend for stage, spend, calls in usage["by_stage"] if stage == "titles"]
    assert titles and titles == [None]
    assert [spend for group, spend, _c in admin_models.stage_groups(usage["by_stage"]) if group == "titles"] == [None]
