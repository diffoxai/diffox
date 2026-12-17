"""Seeds and fakes the operator and console page tests share. They lived in test files that were deleted on 2026-12-03 (the
CI went from 39 minutes to five, and the design and copy tests went with it); the tests that still use them import them
from here.
"""
from __future__ import annotations

import json

import pytest

from diffox.comment.badges import AGENTS, agent_of, review_has_agents
from diffox.service import records, webhook
from tests.service import diary_github, proto_seed
from tests.service.priced import priced
from tests.service.test_webhook import _installation
from tests.stored_roster import LENSES, failure_label, unit_label
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

_GONE = 9_430_001


def _install_and_leave(db) -> int:
    """An installation that arrived, waited for approval, and was uninstalled before anyone let it in: through the
    front door, an `installation` `created` delivery and then a `deleted` one (`test_webhook.py`'s `_installation`).
    THE CAST HAS NO SUCH ROW, so this test writes one: the row the customers page folds away as gone, which a
    count that forgets `uninstalled_at` would still call waiting."""
    seeder = proto_seed._Seeder(db)
    for action in ("created", "deleted"):
        decision = seeder.deliver(f"leave-{action}", "installation",
                                  _installation(_GONE, action=action, login="came-and-went", account_id=_GONE))
        assert decision.state == webhook.STATE_INSTALLATION_RECORDED, (action, decision)
    status, gone = db.execute("SELECT status, uninstalled_at IS NOT NULL FROM installations "
                              "WHERE installation_id = %s", (_GONE,)).fetchone()
    assert (status, gone) == ("pending", True), "fixture: a pending account that is no longer installed"
    return _GONE


def _plant_review(proto, rid: str, artifact: dict) -> None:
    """A review of the window on the cast's acme, completed from `artifact` by the worker's own derivation
    (`records.completion`, which writes the funnel, `partial` and the whole artifact as `usage`) and priced through the
    real book (`priced`) — the shape a hosted review leaves."""
    proto.db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
                     "VALUES (%s, %s, 'acme/api', 9190, %s, '{\"queued\": true}'::jsonb)",
                     (rid, proto.cast.ids["acme"], f"sha-{rid}"))
    priced(proto.db, rid, "0.04", **records.completion(artifact))


def _lens_review(lens_failures: list) -> dict:
    """A lens review's artifact (`harness/cli`'s `usage.json`): its funnel's `units` is null — `badges.review_has_agents`
    reads it as a review that ran agents, the cast's own threshold review's shape (`proto_seed.history`) — and
    `lens_failures` is the engine's `[label, reason]` pairs."""
    artifact = {"funnel": {"units": None, "sensitivity": "high"}, "lens_failures": lens_failures}
    assert review_has_agents(artifact["funnel"]), "fixture: a lens review runs agents"
    return artifact


@pytest.fixture
def look_artifact(tmp_path) -> dict:
    """THE LOOK'S ARTIFACT FROM ITS OWN WRITER (v0.109; Task 9's review): a whole look review run on a real exported head
    with the look's own test's scripted model (`tests/look/review_fixtures.py`'s `pr_on_a_head`, `Looker`,
    `_config`), and the two keys of `harness/cli`'s `usage.json` these pages read off it — `funnel`, the manifest's (the
    CLI writes `out.manifest.funnel`), and `lens_failures`, the review's pairs — through JSON, as the row stores them."""
    from diffox.review import review
    from tests.look.review_fixtures import Looker, _config, comment, pr_on_a_head

    out = review(pr_on_a_head(tmp_path), Looker({"comments": [comment("src/a.py", 1, "found", severity="high")]}),
                 _config())
    return json.loads(json.dumps({"funnel": out.manifest.funnel,
                                  "lens_failures": [list(x) for x in out.lens_failures]}))


def _lite_review(dead: int) -> dict:
    """A lite review whose unit `dead` died: the funnel `lite/pipeline.run_lite` gives the manifest — the units it read, each
    run under its `unit_label` in `lens_yields`, the dead one's files in `dead_unit_files` — and the dead unit as a
    `[label, reason]` pair in `lens_failures`, the cast's own partial review's shape (`proto_seed.review`)."""
    label = unit_label(dead)
    return {"funnel": {"units": dead, "lens_yields": {unit_label(i): 1 for i in range(1, dead)},
                       "dead_unit_files": {label: ["src/web/lost.py"]}},
            "lens_failures": [[label, "503 from the vendor"]]}


def _an_agent_label() -> tuple[str, str]:
    """A lens's failure label as the hunt records it, and the roster name the page must say for it."""
    label = failure_label(LENSES[0])
    name, title = agent_of(label)
    assert title in AGENTS, "fixture: the label is an agent's"
    return label, name


def _with(*extra):
    """`proto_seed.github`, with `extra` ids added to `/user/installations` as organizations `mina` is an admin of."""
    logins = {f"extra-{iid}": iid for iid in extra}

    def github(method, path, **kw):
        bare = path.split("?")[0]
        if method == "GET" and bare.startswith("/user/memberships/orgs/") and \
                bare.removeprefix("/user/memberships/orgs/") in logins:
            return 200, {"role": "admin", "state": "active"}
        status, body = proto_seed.github(method, path, **kw)
        if (method, bare) == ("GET", "/user/installations"):
            more = [{"id": iid, "account": {"login": login, "type": "Organization"}} for login, iid in logins.items()]
            body = {"total_count": len(body["installations"]) + len(more), "installations": body["installations"] + more}
        return status, body
    class _Unlisted:
        """The extra accounts whose repositories the cast does not list (a test may list some itself, in `REPOSITORIES`)."""
        def __contains__(self, iid):
            return iid in logins.values() and iid not in proto_seed.REPOSITORIES

    return diary_github.with_repositories(github, only=_Unlisted())
