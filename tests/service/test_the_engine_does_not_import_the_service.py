"""The dependency arrow points one way, and a grep cannot check it.

`pyproject.toml` puts `fastapi`, `uvicorn` and `psycopg` in an optional extra on the
argument that a consumer of the review library should not install a web server. That
argument is worth exactly as much as the import graph behind it: one `from
diffox.service...` anywhere under the engine and the extra is decorative, because
the engine stops importing without it.

RUN IN A SUBPROCESS, and that is the whole method. By the time any assertion in this
package executes, THIS process has already imported `diffox.service.settings` —
so an in-process check of `sys.modules` would pass no matter what the engine does. A
test that cannot fail is the defect class this repository pays for most.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap

_PROBE = textwrap.dedent(
    """
    import sys

    import diffox.review  # noqa: F401

    leaked = sorted(
        name
        for name in sys.modules
        if name == "diffox.service" or name.startswith("diffox.service.")
        or name.split(".")[0] in {"fastapi", "uvicorn", "psycopg", "starlette"}
    )
    print(",".join(leaked))
    """
)


def test_importing_the_engine_pulls_in_neither_the_service_nor_its_dependencies():
    done = subprocess.run(
        [sys.executable, "-c", _PROBE],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "", (
        "importing diffox.review dragged in: " + done.stdout.strip()
    )
