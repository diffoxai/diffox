# tests/conftest.py
"""What every test in the suite starts from: no environment name, FastAPI cache or key switch left by the one before.

THE RANK ISOLATION THAT OPENED THIS FILE WENT WITH THE LENS ENGINE on 2026-11-24 (step 6b-3 of the one-engine removal):
`calibrate/rank.py` kept its switches as module globals, and an autouse fixture here restored them around every test
(with `--isolate-rank-globals` to prove it was load-bearing, held by a test of its own). The module, its tests and that
guard were deleted together; the look keeps no module-level switch for a test to move.
"""
import os

import pytest

from diffox.llm.envfile import HARNESS_NAMES


def _loaded_names() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name in HARNESS_NAMES}


def _restore_loaded_names(before: dict[str, str]) -> None:
    for name in [name for name in os.environ if name in HARNESS_NAMES]:
        if name not in before:
            del os.environ[name]
    os.environ.update(before)


#: What the environment carried before any test module was imported. Taken HERE, at
#: the import of this conftest, because the first leak was a collection-time one: a
#: tool outside the package called `load_env()` at module level, and dozens of test
#: modules reached it through their `from tools... import`, so the keys were in the
#: environment before the first test's own snapshot could be taken. That tool went
#: with the lens engine's tools on 2026-11-23; the guard stays for whichever module
#: loads at import next.
_BEFORE_COLLECTION = _loaded_names()


def pytest_collection_finish(session):
    """Take back what importing the test modules loaded — see `_BEFORE_COLLECTION`."""
    _restore_loaded_names(_BEFORE_COLLECTION)


#: FASTAPI'S CALLABLE CACHES, the three LRUs of 4,096 in `fastapi.dependencies.models` that hold every route's
#: endpoint — and an endpoint's closure holds its app (`blog.mount_blog`'s docstring, traced on 2026-10-14). So
#: the suite keeps the last 4,096 endpoints' apps alive, and HOW MANY APPS that is depends on how many routes an
#: app has: at 2,876 routes, one or two; when one picture route replaced 2,610 (2026-10-22), about fifteen, and
#: CI's 1.5 GB ceiling killed the run at 36% with every test green. Measured locally over 30 apps: +40 MB on
#: `dev`, +79 MB with the one picture route, nothing at all with the caches emptied after each app.
#: Looked up WITHOUT A DEFAULT: if a FastAPI upgrade renames them, this file fails to import and says which name
#: is gone, instead of the suite quietly growing back to the ceiling. Empty when the `service` extra is missing,
#: because then no test builds an app.
try:
    from fastapi.dependencies import models as _fastapi_models
except ImportError:
    _FASTAPI_CACHES: tuple = ()
else:
    _FASTAPI_CACHES = tuple(getattr(_fastapi_models, name) for name in (
        "_is_gen_callable_cached", "_is_async_gen_callable_cached", "_is_coroutine_callable_cached"))


@pytest.fixture(autouse=True)
def _no_app_outlives_its_test():
    """Empty FastAPI's callable caches after every test, so no test's app is kept alive into the next."""
    yield
    for cache in _FASTAPI_CACHES:
        cache.cache_clear()


@pytest.fixture(autouse=True)
def _no_key_switch_outlives_its_test():
    """Put the process back on the first Anthropic key after every test.

    `llm/client._KEYS` is the PROCESS's choice of key, on purpose — a process stays on the
    backup once it switched — and the suite is one process. A test that failed a call over
    would otherwise leave every later test's clients on the backup, in an order the shuffled
    CI run changes. `tests/llm/test_a_refused_key_hands_the_call_to_the_backup.py` fails over
    on purpose and checks the switch is still there inside the same test."""
    from diffox.llm import client  # noqa: PLC0415

    client._KEYS.reset()
    yield
    client._KEYS.reset()


@pytest.fixture(autouse=True)
def _no_loaded_name_outlives_its_test():
    """Take back every name `load_env()` may have written, the way `monkeypatch` would.

    `load_env()` writes with `os.environ.setdefault`, outside `monkeypatch`, so a
    `.env` in the checkout reached every test after the one that loaded it — and the
    service tests made real OpenRouter calls with those keys. Two doors, both measured
    on 2026-09-13: a service test ran the CLI in-process, and importing a tool outside
    the package loaded the file at collection until that tool was deleted
    (`pytest_collection_finish` above takes that one back).

    Scoped to `HARNESS_NAMES` — every name either `load_env` call site can write — and not
    to the whole environment, because a session fixture that exports its own variable
    must survive the first test that uses it.
    """
    before = _loaded_names()
    yield
    _restore_loaded_names(before)
