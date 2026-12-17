"""The supported way to run the front door as a process.

WHAT THIS DOES AND DOES NOT CLOSE. The deferred-C-B record's §6(ii) said "NOTHING
STARTS THE WEBHOOK APP AT ALL ... The service is a library with a test suite and no way
to be running." The second half was too strong, and the correction is measured rather
than argued: `create_app` is a valid ASGI factory, so
`uvicorn.Config(create_app, factory=True)` already serves it — driven that way the
server starts and `/webhook` answers 400 to an unsigned request, which is the refusal
the front door is supposed to make. What was actually missing was a NAMED, tested
invocation rather than any invocation at all.

So this module is the API half: it serves the front door, records deliveries and queues
them. The other half is separate processes: `diffox-worker` takes deliveries off the
queue and reviews them (`worker.main`), and `diffox-reconcile` asks GitHub for what it
sent and counts what is stuck (`deliveries.main`, which calls `reconcile()` and
`scan_stranded`).

WHY THE ARGUMENT ASSEMBLY IS A FUNCTION OF ITS OWN. `uvicorn` lives behind the `service`
extra, which CI installs and a plain `--extra dev` environment does not. Importing it at
module scope would put this module — and every test of it — behind an `importorskip`,
which is how the server's tests came to have 86 tests that never ran on the machine that
gates merges. `_uvicorn_kwargs` imports nothing, so what this module DECIDES is testable
everywhere and only the one line that actually starts a server is not.
"""
from __future__ import annotations

import argparse
from typing import Any, Optional, Sequence

#: Loopback, not `0.0.0.0`. Caddy terminates TLS and proxies to this process, so binding
#: a public interface would publish an unencrypted `/webhook` beside the encrypted one —
#: and the signature check is a check on the BODY, not on who could reach it.
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def _uvicorn_kwargs(argv: Optional[Sequence[str]] = None) -> dict[str, Any]:
    """Everything `uvicorn.run` is called with, decided without importing it."""
    parser = argparse.ArgumentParser(
        prog="diffox-service",
        description="Serve the webhook front door.",
    )
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    # One worker, and this is a real constraint rather than a default nobody revisited:
    # `webhook` writes the delivery row before it checks anything and settles it eight
    # steps later, and the row lock is what makes a second pass answer `replay` instead
    # of re-queuing. That is correct across processes — it is enforced in PostgreSQL, not
    # in memory — so more workers are safe. The number stays 1 because §5.1's ten-second
    # budget has never been measured against a production process at all, and adding
    # concurrency before the first measurement would change what is being measured.
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args(argv)
    return {
        "app": "diffox.service.app:create_app",
        "factory": True,
        "host": args.host,
        "port": args.port,
        "workers": args.workers,
        # GitHub sees a delivery as failed after ten seconds and retries nothing, so a
        # request that is still running when the process is asked to stop is a review
        # that is lost for good. The default is 30; this is deliberately longer than
        # §5.1's budget so a shutdown never becomes the reason a delivery failed.
        "timeout_graceful_shutdown": 30,
        # Caddy sits in front, so the client address and scheme arrive in headers. A
        # process that does not read them logs every request as coming from the proxy.
        "proxy_headers": True,
        "forwarded_allow_ips": "127.0.0.1",
        # The access log is one line per delivery and says nothing the delivery row does
        # not already say — and the row survives the process, which the log does not.
        "access_log": False,
    }


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Start the server. Imports `uvicorn` HERE, for the reason the docstring gives."""
    import uvicorn  # noqa: PLC0415

    uvicorn.run(**_uvicorn_kwargs(argv))
