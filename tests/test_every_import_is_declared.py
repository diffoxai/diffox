"""Every third-party module the package imports is a distribution `pyproject.toml` declares.

🔴 A LIBRARY THAT ARRIVED THROUGH ANOTHER ONE BROKE THE FRONT DOOR'S WHEEL (2026-11-26). A module of the hosted
service imports `httpx`, which nothing declared: it came with `anthropic`, until `anthropic` 2.x depended on
`httpx2` instead. The box installs the lock and still had it; the release's wheel job installs unpinned, and the
front door it started could not import that module. A transitive dependency is somebody else's decision, and the
day they change it the import fails.

SO EACH `import`/`from … import` IN `src/diffox`, LAZY ONES INCLUDED, is read off the source (`ast`), its top module mapped
to the distribution that installs it (`importlib.metadata.packages_distributions`), and that distribution must be in
`dependencies` or an extra. The standard library and the package itself are not third-party.

NEEDS EVERY EXTRA INSTALLED to map a module to its distribution, which is what CI runs (`--extra dev --extra service`);
an environment without the service extra skips rather than reporting the service's imports as undeclared.
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys
import tomllib
from importlib.metadata import packages_distributions

import pytest

pytest.importorskip("fastapi")

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Imported by name and not declared, each for a reason that is not "it happens to arrive".
#: `starlette`: FastAPI is built on it and pins it, so no FastAPI this package accepts comes without it; declaring it again
#: would be a second version constraint on one framework.
ARRIVES_WITH = {"starlette": "fastapi"}


def _name(spec: str) -> str:
    """A requirement's distribution name, normalized (`PyJWT[crypto]>=2.9` → `pyjwt`)."""
    return re.split(r"[<>=!~\[ ;]", spec, maxsplit=1)[0].lower().replace("_", "-")


def _declared() -> set[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    specs = list(project["dependencies"]) + [s for extra in project["optional-dependencies"].values() for s in extra]
    return {_name(s) for s in specs}


def _imported(tree: pathlib.Path = ROOT / "src" / "diffox", ours: frozenset[str] = frozenset({"diffox"})) -> dict[str, set[str]]:
    """`{top-level module: files}` for every absolute import under `tree` that is neither stdlib nor one of `ours`, the
    packages the same wheel carries."""
    found: dict[str, set[str]] = {}
    for path in sorted(tree.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".", 1)[0]
                if top not in sys.stdlib_module_names and top not in ours:
                    found.setdefault(top, set()).add(path.relative_to(ROOT).as_posix())
    return found


def test_every_third_party_import_is_a_declared_distribution():
    imported = _imported()
    # THE FLOOR: the scan found the package's own imports, so an empty answer below is not an empty scan.
    assert {"anthropic", "fastapi", "httpx"} <= set(imported), sorted(imported)
    undeclared = _undeclared(imported)
    assert not undeclared, f"imported and not declared in pyproject.toml: {undeclared}"


def _undeclared(imported: dict[str, set[str]]) -> dict[str, tuple[list[str], list[str]]]:
    """The modules of `imported` no declared distribution installs, each with its owners and up to three files."""
    declared, owners = _declared(), packages_distributions()
    undeclared = {}
    for module, files in sorted(imported.items()):
        if module in ARRIVES_WITH:
            assert ARRIVES_WITH[module] in declared, (module, ARRIVES_WITH[module])
            continue
        distributions = {_name(d) for d in owners.get(module, [])}
        if not distributions & declared:
            undeclared[module] = (sorted(distributions) or ["not installed"], sorted(files)[:3])
    return undeclared
