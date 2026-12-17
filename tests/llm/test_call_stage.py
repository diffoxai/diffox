import ast
import pathlib
import re
from concurrent.futures import ThreadPoolExecutor

from diffox.llm import call_stage
from diffox.llm.call_stage import current_stage, stage


def test_default_stage_is_unknown_not_empty():
    """A missing key is read downstream as a value: `anchor_method` was absent
    for one arm, the reader's counter fell back to its default, and the run read
    as 100% unanchored when 84% of it was exact."""
    assert current_stage() == "unknown"


def test_stage_is_per_thread_not_shared():
    """The client is SHARED by the threads that call it at once. Writing the
    stage on a field of the class would be the defect class of `_call_and_read`
    taking its retry decision from `self.usage[-1]`: the decision was often
    another call's."""
    def worker(name: str) -> str:
        with stage(name):
            return current_stage()

    with ThreadPoolExecutor(max_workers=2) as pool:
        got = list(pool.map(worker, ["lens", "corridor"]))
    assert got == ["lens", "corridor"]
    assert current_stage() == "unknown"


def test_nested_stage_restores_the_outer_value():
    with stage("corridor"):
        with stage("lens"):
            assert current_stage() == "lens"
        assert current_stage() == "corridor"


def test_decorator_covers_the_serial_call_path_too():
    """A worker called both serially and from a pool. A `with` at one call site
    would leave the other path open; the decorator covers both."""
    @call_stage.decorate("lens")
    def worker():
        return call_stage.current_stage()

    assert worker() == "lens"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: worker(), range(2))) == ["lens", "lens"]

    assert call_stage.current_stage() == "unknown"


def test_openrouter_usage_row_records_the_live_stage(monkeypatch):
    """The column EXISTING is not enough: an implementation that wrote a fixed
    string would fill it too. This test makes two calls in two DIFFERENT stages
    and expects two different values, so it asks whether `current_stage()` is
    really read."""
    from diffox.llm import call_stage, openrouter

    def fake_post(self, body):
        return {"choices": [{"message": {"content": "{}"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "provider": "TestProvider"}

    monkeypatch.setattr(openrouter.OpenRouterClient, "_post", fake_post)
    client = openrouter.OpenRouterClient.__new__(openrouter.OpenRouterClient)
    client.usage = []
    client.provider = None
    client.model = "m"
    client.retries = 0
    client.backoff = 0

    with call_stage.stage("lens"):
        client._call({"model": "m", "messages": []})
    with call_stage.stage("corridor"):
        client._call({"model": "m", "messages": []})

    assert [u["stage"] for u in client.usage] == ["lens", "corridor"]


# --- fix round 5: the record covered 2 of the review's LLM call paths ----------
# `decorate`'s docstring claimed wrapping the FUNCTION is what prevents "a hole
# in the measurement itself", while `infer_intent` and `semantic_dedup` — about
# 2 calls per PR — were unwrapped and would have recorded `unknown`. These pin
# the wrapping so the module docstring's stage list stays a description.


def _pack():
    """Minimal pack with one added line in `a.py`, enough for both call paths."""
    from diffox.models import ContextPack, GitContext, Hunk, ReviewInput

    return ContextPack(
        review_input=ReviewInput(diff="@@ -1,0 +1 @@\n+x = 1\n",
                                 file_context={"a.py": "x = 1\n"}),
        hunks=[Hunk(file="a.py", old_start=1, old_lines=0, new_start=1, new_lines=1,
                    header="@@ -1,0 +1 @@", lines=["+x = 1"])],
        changed_ranges=[], changed_symbols=[], blast=[], git=GitContext(),
    )


def test_infer_intent_records_its_own_stage():
    """The UNDERSTAND stage is neither `lens` nor `corridor`, and a heuristic
    that inferred the stage from the tokens forced it into one of the two
    (thoughts=0 and a large input -> "lens"). A stage-serial lower bound ADDS the
    stages up, so a wrong label lowers the bound directly."""
    from diffox.understand.intent import infer_intent

    seen = []

    class FakeLLM:
        def complete_structured(self, **kwargs):
            seen.append(call_stage.current_stage())
            return {"summary": "s", "change_type": "bugfix"}

    infer_intent(_pack(), FakeLLM())
    assert seen == ["intent"]
    assert call_stage.current_stage() == "unknown"


# --- the module docstring's table of stages, held to the source ----------------

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "diffox"


def _opened_stages(source: str, where: str) -> set[str]:
    """Every stage `source` opens: the first argument of `call_stage.decorate(...)` or `call_stage.stage(...)`, under
    whatever name the module imported the module or the function as, a function-level import included. An argument
    written as a name is read off the module's own `NAME = "text"`; one that cannot be read comes back as
    `<unresolved ...>`, so the table cannot pass over a stage it never saw."""
    tree = ast.parse(source)
    modules, functions = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "diffox.llm":
            modules |= {a.asname or a.name for a in node.names if a.name == "call_stage"}
        elif isinstance(node, ast.ImportFrom) and node.module == "diffox.llm.call_stage":
            functions |= {a.asname or a.name for a in node.names if a.name in ("stage", "decorate")}
        elif isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == "diffox.llm.call_stage" and a.asname}
    constants = {t.id: node.value.value for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                 and isinstance(node.value.value, str) for t in node.targets if isinstance(t, ast.Name)}
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        f = node.func
        if not ((isinstance(f, ast.Attribute) and f.attr in ("stage", "decorate")
                 and isinstance(f.value, ast.Name) and f.value.id in modules)
                or (isinstance(f, ast.Name) and f.id in functions)):
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            found.add(arg.value)
        elif isinstance(arg, ast.Name) and arg.id in constants:
            found.add(constants[arg.id])
        else:
            found.add(f"<unresolved {where}:{node.lineno}>")
    return found


def _docstring_table() -> set[str]:
    """The stage names in the first column of the table under "THE STAGES THE ENGINE OPENS"."""
    doc = call_stage.__doc__
    section = doc[doc.index("THE STAGES THE ENGINE OPENS"):doc.index("The hosted service is not the engine")]
    return set(re.findall(r"^    ([a-z][\w-]*) {2,}\S", section, flags=re.M))


def test_the_docstring_lists_every_stage_the_engine_opens():
    """The table in `call_stage`'s docstring is status that is a function of the source, so it is asserted here rather
    than trusted. The hosted service opens stages of its own and is not the engine, so its folder is not read; the
    public tree does not hold it at all."""
    opened = set()
    for path in sorted(_SRC.rglob("*.py")):
        rel = path.relative_to(_SRC)
        if rel.parts[0] == "service" or rel.as_posix() == "llm/call_stage.py":
            continue
        opened |= _opened_stages(path.read_text(encoding="utf-8"), rel.as_posix())
    # POSITIVE CONTROL: the one stage opened by a decorator and the one opened by a name are both seen.
    assert {"intent", "look"} <= opened
    assert _docstring_table() == opened


def test_the_stage_reader_sees_every_spelling_and_nothing_else():
    """A discriminating fixture for `_opened_stages`: each way a module can open a stage counts once, a name it cannot
    read is reported, and a `stage(...)` that is not `call_stage`'s is not a stage."""
    source = '''
from diffox.llm import call_stage
from diffox.llm import call_stage as cs
import diffox.llm.call_stage as mod
LABEL = "named"

@call_stage.decorate("decorated")
def a(): ...

def b(kind):
    from diffox.llm.call_stage import stage as _stage
    with cs.stage("aliased"), mod.stage(LABEL), _stage("imported"):
        pass
    with call_stage.stage(kind):
        pass

def stage(x): ...
stage("not-a-stage")
other.stage("not-a-stage-either")
'''
    line = next(n for n, text in enumerate(source.splitlines(), 1) if "stage(kind)" in text)
    assert _opened_stages(source, "f.py") == {"decorated", "aliased", "named", "imported", f"<unresolved f.py:{line}>"}
