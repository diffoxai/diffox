"""The front door's two doors to the console's security checks (`webhook._record_push`, `_record_installation`): a push to
the default branch queues a scan of that repository, and an installation created or given repositories queues the start
job that scans them — for an ALLOWED installation and a repository the switch (`DIFFOX_SCAN_REPOS`) names, and nothing
otherwise. The door commits, so every test removes what it committed under its own installation ids.
"""
from __future__ import annotations

import copy
import itertools
import json
import pathlib

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import states  # noqa: E402 - after the importorskip, on purpose
from tests.service.test_webhook import _client, _delivery_row, _install, _installation, _settings  # noqa: E402
from tests.service.test_webhook import _post as _post_one  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

_PUSH = json.loads((pathlib.Path(__file__).parent / "diary_push_payload.json").read_text())
_IDS = itertools.count(1)
_SENT: list = []


def _push(installation_id, *, ref, repository_id=611, default_branch="main"):
    payload = copy.deepcopy(_PUSH)
    payload["installation"]["id"] = installation_id
    payload["repository"]["id"] = repository_id
    payload["repository"]["default_branch"] = default_branch
    payload["ref"] = ref
    return payload


def _post(client, payload, **kw):
    delivery, response = _post_one(client, payload, delivery=f"scan-door-{next(_IDS)}", **kw)
    _SENT.append(delivery)
    return delivery, response


class _owning:
    def __init__(self, db, *installations):
        self.db, self.installations = db, installations

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.rollback()
        for inst in self.installations:
            self.db.execute("DELETE FROM code_scans WHERE installation_id = %s", (inst,))
            self.db.execute("DELETE FROM repo_scans WHERE installation_id = %s", (inst,))
            self.db.execute("DELETE FROM webhook_deliveries WHERE installation_id = %s", (inst,))
            self.db.execute("DELETE FROM diary_branches WHERE installation_id = %s", (inst,))
            self.db.execute("DELETE FROM installations WHERE installation_id = %s", (inst,))
        self.db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = ANY(%s)", (list(_SENT),))
        _SENT.clear()
        self.db.commit()


def _scans(db, inst):
    return db.execute("SELECT repository_id, state FROM repo_scans WHERE installation_id = %s ORDER BY scan_id",
                      (inst,)).fetchall()


def _starts(db, inst):
    return db.execute("SELECT delivery_id, body FROM webhook_deliveries WHERE installation_id = %s AND kind = %s",
                      (inst, states.KIND_CONSOLE_SCAN_START)).fetchall()


def test_a_push_to_the_default_branch_queues_one_scan_and_another_branch_none(db):
    inst = 12_301
    with _owning(db, inst):
        _install(db, inst, "allowed")
        client = _client(db, settings=_settings(scan_repos=("*",)))
        _post(client, _push(inst, ref="refs/heads/main"), event="push")
        assert _scans(db, inst) == [(611, "pending")]
        _post(client, _push(inst, ref="refs/heads/main"), event="push")
        assert len(_scans(db, inst)) == 1, "one scan waits per repository"
        _post(client, _push(inst, ref="refs/heads/feat/x"), event="push")
        _post(client, _push(inst, ref="refs/tags/v1"), event="push")
        assert len(_scans(db, inst)) == 1, "only the default branch is scanned"


def test_without_the_switch_or_for_a_pending_installation_no_scan_is_queued(db):
    with _owning(db, 12_302, 12_303):
        _install(db, 12_302, "allowed")
        d, _ = _post(_client(db, settings=_settings()), _push(12_302, ref="refs/heads/main"), event="push")
        assert _scans(db, 12_302) == [] and _delivery_row(db, d)["kind"] == "diary_push", "positive control: the diary"
        _install(db, 12_303, "pending")
        _post(_client(db, settings=_settings(scan_repos=("*",))), _push(12_303, ref="refs/heads/main"), event="push")
        assert _scans(db, 12_303) == []


def test_an_installation_created_or_given_repositories_queues_a_start(db):
    inst = 12_304
    with _owning(db, inst):
        _install(db, inst, "allowed")
        client = _client(db, settings=_settings(scan_repos=("*",)))
        created, _ = _post(client, _installation(inst, action="created"), event="installation")
        added = _installation(inst, action="added")
        added["repositories_added"] = [{"id": 701, "node_id": "R_701", "name": "r", "full_name": "acme/r",
                                        "private": False}]
        given, _ = _post(client, added, event="installation_repositories")
        starts = {d: json.loads(bytes(b)) for d, b in _starts(db, inst)}
        assert starts == {f"console-scan-start:{inst}:{created}": {"installation": {"id": inst}, "repositories": None},
                          f"console-scan-start:{inst}:{given}": {"installation": {"id": inst}, "repositories": [701]}}


def test_without_the_switch_an_installation_queues_no_start(db):
    inst = 12_305
    with _owning(db, inst):
        _install(db, inst, "allowed")
        _post(_client(db, settings=_settings()), _installation(inst, action="created"), event="installation")
        assert _starts(db, inst) == []


def _code_scans(db, inst):
    return db.execute("SELECT repository_id, trigger, state FROM code_scans WHERE installation_id = %s", (inst,)).fetchall()


def _code_jobs(db, inst):
    return db.execute("SELECT delivery_id FROM webhook_deliveries WHERE installation_id = %s AND kind = %s",
                      (inst, states.KIND_CONSOLE_CODE_SCAN)).fetchall()


def test_no_door_queues_a_code_scan_even_with_every_switch_open(db):
    """A CODE SCAN DRAWS THE CUSTOMER'S CREDIT, SO NOTHING STARTS ONE BUT THE CUSTOMER. The rule: a customer may turn it
    on in its settings or press the button; nothing automatic draws credit as an account opens. The installation and the
    push are the two doors an account's opening and its first days go through; with the security checks' switch AND the code
    scan's both naming every repository, they queue the free rule checks and not one code scan or job of one."""
    inst = 12_306
    with _owning(db, inst):
        _install(db, inst, "allowed")
        client = _client(db, settings=_settings(scan_repos=("*",), code_scan_repos=("*",)))
        _post(client, _installation(inst, action="created"), event="installation")
        _post(client, _push(inst, ref="refs/heads/main"), event="push")
        assert _scans(db, inst) == [(611, "pending")] and len(_starts(db, inst)) == 1, \
            "positive control: both doors did queue the rule checks"
        assert _code_scans(db, inst) == [] and _code_jobs(db, inst) == []
