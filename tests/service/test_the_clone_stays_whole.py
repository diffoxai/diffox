# tests/service/test_the_clone_stays_whole.py
"""The clone takes the full history, and that is a measured decision.

🔴 AN AUDIT WILL PROPOSE `--filter=blob:none` AND IT IS THE WRONG TRADE. Measured
2026-08-31 against this repository, cloned both ways over the real endpoint:

    git clone --no-tags                    14M    10.1s
    git clone --filter=blob:none            7.4M   7.0s     (47% smaller)
    git clone --single-branch --branch dev  12M   10.7s     (14% smaller)

The partial clone WORKS — `merge-base` resolves, and `prepare`'s exact diff command
returns a byte-identical 28,483-byte diff. It is not rejected on capability.

IT IS REJECTED BECAUSE OF WHO WOULD HAVE TO HOLD THE TOKEN. A partial clone fetches blobs
lazily, so every LATER git invocation must authenticate to the promisor remote. Run
without credentials against this private repository the failure is
`fatal: could not fetch <oid> from promisor remote` — and it works the moment
`engine.clone_env(token)` is supplied. But `engine.engine_env` deliberately hands the
engine subprocess `GOOGLE_API_KEY`, the service tier and a PATH and NO GitHub token: the
process that parses and reasons over a customer's untrusted repository content holds no
credential that can write to that customer's repository. Making the clone 47% smaller by
handing that process a live installation token with `issues:write`,
`pull_requests:write` and `statuses:write` is a security trade for a size win.

`--single-branch` buys 14% and introduces a failure mode the full clone does not have: a
pull request whose base branch has since been deleted fails at the CLONE rather than at
the base lookup, where the error can say what happened. `--depth` cannot work at all —
`prepare` needs the merge base, which needs history. `--no-tags` is already there and its
own comment says why.

WHAT ACTUALLY CLOSED THE EXPOSURE was not a cheaper clone: it was asking the daily cap
BEFORE cloning, so an unbounded number of clones is no longer reachable by anyone who can
comment. Size for a very large repository remains real, and the answer to that is a clone
REUSED across deliveries — which keeps the token in the handler where it is now.
"""
from __future__ import annotations

from diffox.service.engine import clone_command, engine_env
from diffox.service.identity import ReviewTarget

_TARGET = ReviewTarget(installation_id=1, repo="acme/api", pr=7, head_sha="abc")


def test_the_clone_is_whole_and_the_reason_is_in_this_file():
    argv = clone_command(_TARGET, "/tmp/x")

    assert "--filter" not in " ".join(argv), argv
    assert "--depth" not in " ".join(argv)
    assert "--single-branch" not in argv
    # THE ONE THAT STAYS, with its own reason at the call site.
    assert "--no-tags" in argv


def test_the_ENGINE_still_holds_no_github_token():
    """The property the decision above rests on. If a token ever reaches this env, the
    argument for a whole clone is gone — and so is the separation it protects."""
    env = engine_env(google_api_key="AIza-x", service_tier="standard", base_env={})

    joined = " ".join(f"{k}={v}" for k, v in env.items()).lower()
    for smell in ("ghs_", "github_token", "gh_token", "authorization", "http.extraheader"):
        assert smell not in joined, f"{smell} reached the engine's environment: {env}"
