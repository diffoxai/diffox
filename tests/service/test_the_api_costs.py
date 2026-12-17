"""Maliyet through the API (`api_costs`, `costs`, `work_costs`): what an account's work cost on its own Anthropic key, end to
end against the real schema and a fake GitHub, in the world of `test_the_api_settings.py`: `mert` owns their own account
(11) and administers `acme` (21), and is a member of `beta` (22). Its five reviews ran on the operator's key, and none of
them is a cost of the account's.

`acme`'s month (`_month`): `arda`'s merged pull request, reviewed for $0.42; an automatic account's, for $0.10; an open
pull request reviewed on diffox ultra for $1.20, a floor (its bill closed early); one nobody could price; one that ran on
the operator's key for $9.99, which is no cost of the account's; one forty days ago, before the period, for $0.50 — the
first work the account ran on its key. `Zeynep` asked a question ($0.05), `deniz` asked for a code scan ($0.30) and the
schedule scanned `acme/web` ($0.20); the diary wrote one sentence ($0.002).
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

import pytest

from diffox import pricing
from diffox.service import (api_costs, ask_store, code_scan_store, costs, diary_access, diary_store, github, products,
                            records, work_costs)
from diffox.service import db as db_module
from diffox.service.bill import Bill
from diffox.service.identity import console_code_scan_id
from tests.service.api_console import refused
from tests.service.test_the_api_settings import ME, _signed_in

pytestmark = pytest.mark.usefixtures("_database_gate")

SCHEMA = Path(__file__).resolve().parents[2] / "src" / "diffox" / "service" / "schema.sql"
ULTRA = pricing.tag_for(Decimal("1"), pricing.book_for_arm(products.ARM_OF[products.ULTRA]))
NORMAL = pricing.tag_for(Decimal("1"), pricing.book_for_arm("look"))
assert products.review_product(ULTRA) == products.NAMES[products.ULTRA] != products.review_product(NORMAL)


def _review(db, iid: int, review_id: str, repo: str, rid, pr: int, *, dollars, hours_ago: float, key="customer",
            tag=NORMAL, partial=False, unpriced_stage=False) -> None:
    """A review that settled: its bill's stages, its figure, its product's tag and whose key it ran on."""
    stages = {"engine": {"dollars": None if unpriced_stage or dollars is None else float(dollars), "calls": 3}}
    usage = {"stages": stages, **({"stages_partial": True} if partial else {})}
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, repository_id, pr, head_sha, funnel, completed, created_at, "
        "dollars, usage, key_owner, price_version) VALUES (%s, %s, %s, %s, %s, %s, '{}'::jsonb, true, "
        "now() - make_interval(secs => %s), %s, %s::jsonb, %s, %s)",
        (review_id, iid, repo, rid, pr, f"head-{review_id}", hours_ago * 3600,
         None if dollars is None else str(dollars), json.dumps(usage), key, tag))


def _merged(db, iid: int, repo: str, pr: int, author: str, *, bot=False, additions=30, deletions=10, files=4) -> str:
    """A merged pull request as the diary records it (its own writer), by its author; its sha."""
    sha = f"{iid:04x}{pr:036x}"
    diary_store.write_change(db, diary_store.Change(
        installation_id=iid, repository_id=_RID[repo], repo=repo, sha=sha,
        branch="main", kind="pr", state="final", source="live", pr_number=pr, pending_pr=None, title=f"pr {pr}",
        author_login=author, author_name=None, author_is_bot=bot, merged_by_login=None,
        occurred_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1), utc_offset=None, files_changed=files,
        additions=additions, deletions=deletions, paths=("src/app.py",), change_kind="feat", review_id=None))
    return sha


#: The repositories by the ids the fake GitHub gives them (`_signed_in`).
_RID = {"acme/api": 501, "acme/web": 502, "acme/vault": 503, "beta/site": 601, "beta/secret": 602}


def _question(db, iid: int, repo: str, rid: int, login: str, cost: float, *, key="customer") -> int:
    """A question asked and answered, through the store's own writers."""
    qid, _conversation = ask_store.ask(db, installation_id=iid, repository_id=rid, repo=repo, asked_by_id=900,
                                       asked_by_login=login, question="what does this do?", lang="en")
    ask_store.settle(db, ask_store.one(db, qid), answer="it does a thing", source="text", translated=False, revised=None,
                     cited=None, branch="main", head_sha="a" * 40,
                     counts={"tool_calls": 1, "searches": 0, "files_read": 1, "changes_read": 0}, cost_usd=cost,
                     seconds=3.0, book=pricing.ASK, key_owner=key)
    return qid


def _scan(db, iid: int, repo: str, rid: int, *, by=None, cost: float, key="customer") -> int:
    """A code scan asked for by `by` (its request filed in the settings history, as `scan_writes` files it) or by the
    schedule, and settled."""
    sid = code_scan_store.queue_code_scan(db, installation_id=iid, repository_id=rid, repo=repo, product="normal",
                                          lang="en", trigger="manual" if by else "auto", requested_by=901 if by else None)
    if by:
        records.record_action(db, actor_kind="customer", actor_login=by, actor_github_id=901, installation_id=iid,
                              action="code_scan_requested", target=repo, after={"repository_id": rid, "scan_id": sid})
    code_scan_store.settle(db, code_scan_store.get(db, sid), findings=[], dropped=0, branch="main", head_sha="c" * 40,
                           model="a-model", calls=3, cost_usd=cost, seconds=2.0, key_owner=key)
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_code_scan_id(sid),))
    return sid


def _sentence(db, iid: int, repo: str, sha: str, cost: float) -> None:
    """The diary's one sentence about a change, one call, on the account's key."""
    db.execute(
        "INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, model, lang, "
        "input_tokens, output_tokens, cost_usd, seconds, key_owner) VALUES (%s, %s, %s, 'pr', 'live', 1, 'ok', 'm', 'en', "
        "10, 5, %s, 1.0, 'customer')", (iid, _RID[repo], sha, str(cost)))


def _month(db) -> None:
    sha = _merged(db, 21, "acme/api", 1, "arda")
    _review(db, 21, "c-arda", "acme/api", 501, 1, dollars="0.42", hours_ago=48)
    _merged(db, 21, "acme/api", 2, "dependabot[bot]", bot=True)
    _review(db, 21, "c-bot", "acme/api", 501, 2, dollars="0.10", hours_ago=72)
    _review(db, 21, "c-open", "acme/web", 502, 3, dollars="1.20", hours_ago=24, tag=ULTRA, partial=True)
    _review(db, 21, "c-unpriced", "acme/web", 502, 4, dollars=None, hours_ago=24)
    _review(db, 21, "c-operator", "acme/api", 501, 5, dollars="9.99", hours_ago=24, key=None)
    _review(db, 21, "c-old", "acme/api", 501, 6, dollars="0.50", hours_ago=40 * 24)
    _question(db, 21, "acme/api", 501, "Zeynep", 0.05)
    _scan(db, 21, "acme/api", 501, by="deniz", cost=0.30)
    _scan(db, 21, "acme/web", 502, cost=0.20)
    _sentence(db, 21, "acme/api", sha, 0.002)


def _costs(the, token: str, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/costs", headers={"Authorization": f"Bearer {token}"}, params=query)


@pytest.fixture
def month(db):
    the, token = _signed_in(db)
    _month(db)
    return the, token


# ---- what is counted, and how --------------------------------------------------------------------------------------------


def test_the_period_counts_the_work_that_ran_on_the_account_s_key_and_nothing_else(month, db):
    the, token = month
    body = _costs(the, token, 21, days="30").json()
    assert db.execute("SELECT dollars FROM reviews WHERE review_id = 'c-operator'").fetchone()[0] == Decimal("9.99"), \
        "control: the review on the operator's key is there"
    assert body["kinds"] == {
        "reviews": {"usd": 1.72, "n": 4, "at_least": True},
        "questions": {"usd": 0.05, "n": 1, "at_least": False},
        "scans": {"usd": 0.5, "n": 2, "at_least": False},
        "summaries": {"usd": 0.002, "n": 1, "at_least": False},
    }, body["kinds"]
    assert body["total"] == {"usd": 2.272, "n": 8, "at_least": True}
    assert (body["days"], body["repository"], body["login"], body["scope"]) == (
        30, None, None, {"kind": "account", "state": "ok"})


def test_the_days_add_up_to_the_period_and_each_is_a_day_on_the_key(month):
    the, token = month
    body = _costs(the, token, 21, days="30").json()
    days = body["by_day"]
    assert len(days) == 31 and days[0]["day"] == body["since"] and days[-1]["day"] == body["until"]
    assert all(value is not None for day in days for value in (day[k] for k in costs.KINDS)), \
        "the account's work first ran on its key forty days ago, so every day of the period is a day on the key"
    for kind in costs.KINDS:
        assert round(sum(day[kind] for day in days), 4) == body["kinds"][kind]["usd"], kind
    assert sum(1 for day in days if any(day[k] for k in costs.KINDS)) >= 2, "a floor: the month's work is on its days"


def test_a_question_a_scan_or_a_call_that_spent_nothing_is_no_job(db):
    """Each had the account's key written before it spent anything: a question and a scan that failed on a key Anthropic
    refused, and a sentence's call the API refused. None is a job. One that failed after spending is, and one that ran
    and could not be priced is a job and a floor."""
    asked = []
    for login, cost in (("refused", None), ("spent", 0.01)):
        qid, _c = ask_store.ask(db, installation_id=21, repository_id=501, repo="acme/api", asked_by_id=900,
                                asked_by_login=login, question="why?", lang="en")
        assert ask_store.fail(db, qid, error="key_refused", cost_usd=cost, key_owner="customer")
        asked.append(qid)
    _question(db, 21, "acme/api", 501, "unpriced", None)
    sid = code_scan_store.queue_code_scan(db, installation_id=21, repository_id=502, repo="acme/web", product="normal",
                                          lang="en", trigger="auto")
    assert code_scan_store.fail(db, sid, "model:key_refused", cost_usd=None, key_owner="customer")
    sha = _merged(db, 21, "acme/api", 1, "arda")
    db.execute(
        "INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, reason, model, "
        "lang, key_owner) VALUES (21, 501, %s, 'pr', 'live', 1, 'refused', 'bad_request', 'm', 'en', 'customer')", (sha,))
    read = costs.read(db, 21, days=7)
    assert read["kinds"]["questions"] == {"usd": 0.01, "n": 2, "at_least": True}, "the spent one and the unpriced one"
    assert read["kinds"]["scans"]["n"] == 0 and read["kinds"]["summaries"]["n"] == 0
    assert read["on_key_since"] is not None, "control: a job ran on the key"
    assert db.execute("SELECT count(*) FROM work_costs WHERE kind IN ('question', 'scan') AND key_owner = 'customer'"
                      ).fetchone()[0] == 4, "control: the refused ones are kept, and only not counted"


def test_the_first_day_on_the_key_is_the_first_job_s(db):
    """A review whose key was refused long before the first one that ran does not open the account's days on the key."""
    _review(db, 11, "own-refused", "mert/site", 11_001, 1, dollars=None, hours_ago=6 * 24)
    db.execute("UPDATE reviews SET completed = false, funnel = '{\"settled\": \"key_refused\"}'::jsonb "
               "WHERE review_id = 'own-refused'")
    assert costs.read(db, 11, days=7)["on_key_since"] is None, "a refused review is no first job"
    _review(db, 11, "own-1", "mert/site", 11_001, 2, dollars="0.30", hours_ago=2 * 24)
    days = costs.read(db, 11, days=7)["by_day"]
    assert [row["reviews"] is None for row in days].count(True) >= 4, "the days before the review that ran are off the key"


def test_a_review_whose_bill_was_never_settled_is_a_floor(db):
    """The engine's share is written to `dollars` before the settlement (`records.complete`); a worker that died between
    the two left that share and no stages. It is what the engine cost, and at least what the review did."""
    _review(db, 21, "c-engine", "acme/api", 501, 1, dollars="0.30", hours_ago=2)
    db.execute("UPDATE reviews SET usage = '{\"lens_failures\": []}'::jsonb WHERE review_id = 'c-engine'")
    assert costs.read(db, 21, days=7)["kinds"]["reviews"] == {"usd": 0.3, "n": 1, "at_least": True}
    db.execute("UPDATE reviews SET usage = NULL WHERE review_id = 'c-engine'")
    assert costs.read(db, 21, days=7)["kinds"]["reviews"]["at_least"] is True, "no usage at all is no settled bill either"


def test_a_review_that_spent_nothing_is_no_job(month, db):
    """A review whose key Anthropic refused ended without running (`records.settle`), and one still running has no ending:
    neither cost anything yet, and neither is a job with no price. A review that ran and could not be priced still is."""
    the, token = month
    before = _costs(the, token, 21, days="30").json()["kinds"]["reviews"]
    _review(db, 21, "c-refused", "acme/api", 501, 8, dollars=None, hours_ago=5)
    db.execute("UPDATE reviews SET completed = false, funnel = '{\"settled\": \"key_refused\"}'::jsonb "
               "WHERE review_id = 'c-refused'")
    _review(db, 21, "c-running", "acme/api", 501, 9, dollars=None, hours_ago=0.1)
    db.execute("UPDATE reviews SET completed = false, funnel = '{\"queued\": true}'::jsonb WHERE review_id = 'c-running'")
    assert _costs(the, token, 21, days="30").json()["kinds"]["reviews"] == before == {"usd": 1.72, "n": 4, "at_least": True}
    assert db.execute("SELECT count(*) FROM reviews WHERE review_id = 'c-unpriced' AND dollars IS NULL AND completed"
                      ).fetchone()[0] == 1, "control: the review that ran and was not priced is counted, as a floor"


def test_a_day_with_a_job_nobody_priced_says_its_figure_is_a_floor(month):
    the, token = month
    days = {day["day"]: day for day in _costs(the, token, 21, days="30").json()["by_day"]}
    floors = [day for day, row in days.items() if row["at_least"]]
    assert len(floors) == 1, floors
    assert days[floors[0]]["at_least"] == ["reviews"], "the reviews' figure is the floor that day, and only it"
    assert days[floors[0]]["reviews"] == 1.2, "the floor's day holds the open pull request's review and the unpriced one"
    assert sum(1 for row in days.values() if not row["at_least"] and any(row[k] for k in costs.KINDS)) >= 2, \
        "control: days with whole costs say none"


def test_a_day_before_the_key_is_not_a_day_of_no_cost(db):
    """The person's own account first ran a review on its key two days ago."""
    the, token = _signed_in(db)
    _review(db, 11, "own-1", "mert/site", 11_001, 1, dollars="0.30", hours_ago=2 * 24)
    body = _costs(the, token, 11, days="7").json()
    first = dt.date.fromisoformat(body["on_key_since"][:10])
    drawn = {dt.date.fromisoformat(day["day"]): day for day in body["by_day"]}
    assert [day for day, row in drawn.items() if row["reviews"] is None] == [d for d in drawn if d < first] != []
    assert all(row["reviews"] is not None for day, row in drawn.items() if day >= first)
    assert body["before"] is None, "the week before was not on the key, so it is compared with nothing"


def test_the_period_before_is_answered_only_when_it_was_all_on_the_key(month, db):
    the, token = month
    assert _costs(the, token, 21, days="30").json()["before"] is None, \
        "the thirty days before began before the first work on the key (forty days ago)"
    _review(db, 21, "c-ten", "acme/api", 501, 7, dollars="0.25", hours_ago=10 * 24)
    week = _costs(the, token, 21, days="7").json()
    assert week["before"] == {"usd": 0.25, "n": 1, "at_least": False}, week["before"]


def test_the_repositories_are_the_dearest_first_and_add_up_to_the_period(month):
    the, token = month
    body = _costs(the, token, 21, days="30").json()
    rows = body["repositories"]
    assert [row["repository"]["full_name"] for row in rows] == ["acme/web", "acme/api"]
    assert [row["repository"]["repository_id"] for row in rows] == [502, 501]
    assert rows[0]["total"] == {"usd": 1.4, "n": 3, "at_least": True}
    assert rows[1]["reviews"] == {"usd": 0.52, "n": 2, "at_least": False}
    for kind in (*costs.KINDS, "total"):
        source = body["kinds"][kind] if kind != "total" else body["total"]
        assert round(sum(row[kind]["usd"] for row in rows), 4) == source["usd"], kind
        assert sum(row[kind]["n"] for row in rows) == source["n"], kind


def test_people_are_named_in_the_order_of_their_names_and_the_rest_is_said_as_what_it_is(month, db):
    the, token = month
    _question(db, 21, "acme/web", 502, "yusuf", 2.00)
    body = _costs(the, token, 21, days="30").json()
    assert [p["login"] for p in body["people"]] == ["arda", "deniz", "yusuf", "Zeynep"], \
        "by name, never by cost: yusuf's is the dearest and arda's the second"
    by = {p["login"]: p for p in body["people"]}
    assert by["arda"]["reviews"] == {"usd": 0.42, "n": 1, "at_least": False}
    assert by["Zeynep"]["questions"]["usd"] == 0.05 and by["deniz"]["scans"]["usd"] == 0.3
    assert body["automatic"]["reviews"] == {"usd": 0.1, "n": 1, "at_least": False}
    assert body["unnamed"]["reviews"] == {"usd": 1.2, "n": 2, "at_least": True}, "the open pull requests' reviews"
    assert body["account"]["scans"] == {"usd": 0.2, "n": 1, "at_least": False}, "the scheduled scan"
    assert body["account"]["summaries"]["n"] == 1
    lines = [*body["people"], *(body[w] for w in costs.OTHERS)]
    assert round(sum(line["total"]["usd"] for line in lines), 4) == body["total"]["usd"]


def test_the_products_and_the_dearest_reviews(month):
    the, token = month
    body = _costs(the, token, 21, days="30").json()
    assert body["products"] == {"diffox": {"usd": 0.52, "n": 3, "at_least": True},
                                "ultra": {"usd": 1.2, "n": 1, "at_least": True}}
    dear = body["dearest"]
    assert [(d["review_id"], d["usd"], d["at_least"], d["product"]) for d in dear] == [
        ("c-open", 1.2, True, "ultra"), ("c-arda", 0.42, False, "diffox"), ("c-bot", 0.1, False, "diffox")], \
        "a review nobody priced has no place among the dearest, nor one before the period or on another key"
    assert (dear[1]["lines"], dear[1]["files"], dear[0]["lines"]) == (40, 4, None), "a size where the diary read one"
    assert dear[1]["repository"] == {"repository_id": 501, "full_name": "acme/api"} and dear[1]["pr"] == 1


def test_one_repository_and_one_person_are_asked_never_widened(month):
    the, token = month
    web = _costs(the, token, 21, days="30", repository="acme/web").json()
    assert web["repository"] == "acme/web" and [r["repository"]["full_name"] for r in web["repositories"]] == ["acme/web"]
    assert web["total"]["usd"] == 1.4
    arda = _costs(the, token, 21, days="30", login="ARDA").json()
    assert arda["login"] == "ARDA" and [p["login"] for p in arda["people"]] == ["arda"]
    assert arda["total"] == {"usd": 0.42, "n": 1, "at_least": False}
    assert all(arda[w] is None for w in costs.OTHERS), "nobody's work is nobody's person"
    nobody = _costs(the, token, 21, days="30", login="nobody-here").json()
    assert nobody["total"] == {"usd": 0.0, "n": 0, "at_least": False} and nobody["people"] == []
    refused(_costs(the, token, 21, days="14"), 400, "invalid_window")


# ---- who reads -------------------------------------------------------------------------------------------------------------


def test_a_member_reads_the_costs_only_when_named_and_only_what_github_shows_them(db):
    the, token = _signed_in(db)
    _review(db, 22, "b-site", "beta/site", 601, 1, dollars="0.70", hours_ago=24)
    _review(db, 22, "b-secret", "beta/secret", 602, 2, dollars="5.00", hours_ago=24)
    refused(_costs(the, token, 22), 404, "not_found")
    assert {i["installation_id"]: i["oversees"] for i in the.accounts(token).json()["items"]}[22] is False
    records.update_installation_settings(db, 22, person_page_viewers=["mona", ME.upper()])
    body = _costs(the, token, 22).json()
    assert body["scope"] == {"kind": "visible", "state": "ok"}
    assert [r["repository"]["full_name"] for r in body["repositories"]] == ["beta/site"] and body["total"]["usd"] == 0.7, \
        "beta/secret is one GitHub does not show them"
    oversees = {item["installation_id"]: item["oversees"] for item in the.accounts(token).json()["items"]}
    assert oversees == {11: True, 21: True, 22: True}
    assert the.account(token, 22).json()["oversees"] is True
    records.update_installation_settings(db, 22, person_page_viewers=["mona"])
    refused(_costs(the, token, 22), 404, "not_found")
    assert the.account(token, 22).json()["oversees"] is False


def test_a_member_reads_their_own_work_and_nobody_else_s(db):
    the, token = _signed_in(db)
    _merged(db, 22, "beta/site", 8, ME)
    _review(db, 22, "b-mine", "beta/site", 601, 8, dollars="0.33", hours_ago=24)
    mine = _costs(the, token, 22, login=ME)
    assert mine.status_code == 200 and mine.json()["people"][0]["login"] == ME, mine.text
    refused(_costs(the, token, 22, login="mona"), 404, "not_found")
    for bad in ("", " ", "x" * (api_costs.LOGIN_MOST + 1), "a\x00b"):
        refused(_costs(the, token, 21, login=bad), 404, "not_found")


def test_a_list_github_did_not_give_counts_nothing(db):
    the, token = _signed_in(db)
    records.update_installation_settings(db, 22, person_page_viewers=[ME])
    the.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    body = _costs(the, token, 22).json()
    assert body["scope"]["state"] == "unreadable" and all(body[k] is None for k in api_costs.FIGURES), body
    the.github.listing_refusal = None
    diary_access._CACHE.clear()
    assert _costs(the, token, 22).json()["total"] is not None, "control"


def test_every_figure_named_is_one_the_read_answers(month, db):
    the, token = month
    assert set(_costs(the, token, 21).json()) == {"scope", "days", "repository", "login", *api_costs.FIGURES}


# ---- a floor ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stages, partial", [
    ({"engine": 0.4}, False),
    ({"engine": 0.4}, True),
    ({"engine": 0.4, "titles": None}, False),
    ({"engine": 0}, False),
])
def test_a_floor_is_what_the_settlement_calls_one(db, stages, partial):
    """`costs._JOBS` reads a review's figure as a floor exactly where the settlement withholds it from the comment
    (`records.settle_price`'s answer carries no cost): the bill closed early, or a stage of it has no price."""
    rid = records.remember_review(db, records._ReviewKey(installation_id=21, repo="acme/api", pr=7, head_sha="f" * 40))
    bill = Bill()
    for stage, dollars in stages.items():
        bill.add(stage, dollars, 1)
    bill.partial = partial
    settled = records.settle_price(db, rid, bill, book=pricing.NORMAL)
    db.execute("UPDATE reviews SET key_owner = 'customer' WHERE review_id = %s", (rid,))
    read = costs.read(db, 21, days=7)["kinds"]["reviews"]
    assert read["n"] == 1 and read["at_least"] is (settled.cost is None), (read, settled)
    assert (settled.cost is None) is (partial or None in stages.values()), "control: the cases are the ones named"


# ---- what outlives its row ---------------------------------------------------------------------------------------------------


def test_a_question_and_a_scan_keep_what_they_cost_after_their_rows_go(db):
    qid = _question(db, 21, "acme/api", 501, "Zeynep", 0.05)
    failed, _c = ask_store.ask(db, installation_id=21, repository_id=501, repo="acme/api", asked_by_id=900,
                               asked_by_login="mona", question="and this?", lang="en")
    assert ask_store.fail(db, failed, error="model", cost_usd=0.01, key_owner="customer")
    first = _scan(db, 21, "acme/web", 502, by="deniz", cost=0.30)
    second = _scan(db, 21, "acme/web", 502, cost=0.20)
    stopped = code_scan_store.queue_code_scan(db, installation_id=21, repository_id=501, repo="acme/api",
                                              product="normal", lang="en", trigger="auto")
    assert code_scan_store.fail(db, stopped, "clone", cost_usd=None)
    kept = {(kind, job): row for kind, job, *row in db.execute(
        "SELECT kind, job_id, repo, login, cost_usd, key_owner FROM work_costs WHERE installation_id = 21").fetchall()}
    assert kept == {
        ("question", qid): ["acme/api", "Zeynep", Decimal("0.05"), "customer"],
        ("question", failed): ["acme/api", "mona", Decimal("0.01"), "customer"],
        ("scan", first): ["acme/web", "deniz", Decimal("0.3"), "customer"],
        ("scan", second): ["acme/web", None, Decimal("0.2"), "customer"],
        ("scan", stopped): ["acme/api", None, None, None],
    }, kept
    assert db.execute("SELECT count(*) FROM code_scans WHERE scan_id = %s", (first,)).fetchone()[0] == 0, \
        "the later scan of the repository deleted the first one's row"
    db.execute("UPDATE console_questions SET asked_at = now() - interval '40 days'")
    assert ask_store.forget_old(db) == 2
    assert db.execute("SELECT count(*) FROM work_costs WHERE installation_id = 21").fetchone()[0] == 5
    assert costs.read(db, 21, days=90)["kinds"]["scans"] == {"usd": 0.5, "n": 2, "at_least": False}


def test_a_sentence_s_cost_outlives_the_change_the_diary_deletes(db):
    """A pending commit folded into its pull request goes with its ledger rows (`diary_store._delete_changes`); what its
    sentence cost stays, and is counted once a change, from the ledger or from `work_costs`, never from both."""
    sha = _merged(db, 21, "acme/api", 1, "arda")
    _sentence(db, 21, "acme/api", sha, 0.002)
    db.execute(
        "INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, model, lang, "
        "input_tokens, output_tokens, cost_usd, seconds, key_owner) VALUES (21, 501, %s, 'pr', 'live', 2, 'ok', 'm', 'en', "
        "10, 5, 0.003, 1.0, 'customer'), (21, 501, %s, 'pr', 'live', 0, 'skipped', NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
        (sha, sha))
    before = costs.read(db, 21, days=7)["kinds"]["summaries"]
    assert before == {"usd": 0.005, "n": 1, "at_least": False}, "two calls about one change are one sentence"
    assert diary_store._delete_changes(db, "repository_id = %s AND sha = %s", (501, sha)) == 1
    assert db.execute("SELECT count(*) FROM summary_calls WHERE sha = %s", (sha,)).fetchone()[0] == 0, "the ledger went"
    kept = db.execute("SELECT job_id, repo, cost_usd, key_owner, change_sha FROM work_costs WHERE kind = 'summary' "
                      "ORDER BY job_id").fetchall()
    assert [(repo, cost, key, change) for _id, repo, cost, key, change in kept] == [
        ("acme/api", Decimal("0.002"), "customer", sha), ("acme/api", Decimal("0.003"), "customer", sha)], \
        "the two calls are kept and the skip, which cost nothing on nobody's key, is not"
    assert costs.read(db, 21, days=7)["kinds"]["summaries"] == before


def test_a_sentence_retried_after_midnight_is_one_sentence_on_the_day_of_its_first_call(db):
    sha = _merged(db, 21, "acme/api", 1, "arda")
    db.execute(
        "INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, model, lang, "
        "input_tokens, output_tokens, cost_usd, seconds, key_owner, created_at) VALUES "
        "(21, 501, %(sha)s, 'pr', 'live', 1, 'invalid', 'm', 'en', 10, 5, 0.002, 1.0, 'customer', "
        " date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' - interval '1 minute'), "
        "(21, 501, %(sha)s, 'pr', 'live', 2, 'ok', 'm', 'en', 10, 5, NULL, 1.0, 'customer', "
        " date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' + interval '1 minute')", {"sha": sha})
    read = costs.read(db, 21, days=7)
    assert read["kinds"]["summaries"] == {"usd": 0.002, "n": 1, "at_least": True}, "one sentence, its second call unpriced"
    drawn = [(row["day"], row["summaries"], row["at_least"]) for row in read["by_day"] if row["summaries"]]
    assert drawn == [(read["by_day"][-2]["day"], 0.002, ["summaries"])], "on the day of its first call, yesterday"


def test_an_ending_written_again_keeps_the_later_cost(db):
    qid = _question(db, 21, "acme/api", 501, "Zeynep", 0.05)
    db.execute("UPDATE console_questions SET cost_usd = 0.07 WHERE question_id = %s", (qid,))
    work_costs.keep_question(db, qid)
    assert db.execute("SELECT cost_usd, login FROM work_costs WHERE kind = 'question' AND job_id = %s",
                      (qid,)).fetchone() == (Decimal("0.07"), "Zeynep")


def test_the_migration_fills_the_table_with_what_is_still_there(db):
    """What was there before the table is filled by the same two statements the endings write by (`work_costs.fill`), which
    the migration runs as it runs every data repair, and not by `schema.sql`, which is DDL."""
    # THE SEARCH, WITH ITS CONTROL: it finds the statement where the statement is, and not in the schema
    assert "INSERT INTO work_costs" in work_costs.QUESTIONS and "INSERT INTO work_costs" in work_costs.SCANS
    assert "INSERT INTO work_costs" not in SCHEMA.read_text(encoding="utf-8")
    qid = _question(db, 21, "acme/api", 501, "Zeynep", 0.05)
    sid = _scan(db, 21, "acme/api", 501, by="deniz", cost=0.30)
    db.execute("DELETE FROM work_costs")
    db_module.migrate(db)
    assert sorted(db.execute("SELECT kind, job_id, login, ran FROM work_costs").fetchall()) == [
        ("question", qid, "Zeynep", True), ("scan", sid, "deniz", True)]
    db.execute("UPDATE work_costs SET cost_usd = 9 WHERE kind = 'question'")
    assert work_costs.fill(db) == 0, "a row already kept is left as it is"
    assert db.execute("SELECT cost_usd FROM work_costs WHERE kind = 'question'").fetchone()[0] == 9


def test_a_sum_not_one_job_of_which_was_priced_is_unknown_and_never_zero(db):
    """The account's one review ran and nobody could price it: its cost is not $0, it is not known."""
    _review(db, 11, "own-unpriced", "mert/site", 11_001, 1, dollars=None, hours_ago=2)
    read = costs.read(db, 11, days=7)
    assert read["kinds"]["reviews"] == {"usd": None, "n": 1, "at_least": True}
    assert read["total"] == {"usd": None, "n": 1, "at_least": True}
    assert read["repositories"][0]["total"]["usd"] is None
    # THE REVIEW'S OWN DAY, AS THE DATABASE PUTS IT: two hours ago is yesterday for the first two hours of a UTC day
    its_day = db.execute("SELECT ((now() - interval '2 hours') AT TIME ZONE 'UTC')::date").fetchone()[0].isoformat()
    that = next(row for row in read["by_day"] if row["day"] == its_day)
    assert (that["reviews"], that["at_least"], that["questions"]) == (None, ["reviews"], 0.0), \
        "the day's reviews are unknown, and the list says so; the questions are a measured nothing"
    _review(db, 11, "own-priced", "mert/site", 11_001, 2, dollars="0.20", hours_ago=1)
    assert costs.read(db, 11, days=7)["kinds"]["reviews"] == {"usd": 0.2, "n": 2, "at_least": True}, \
        "control: with one priced, the sum is the least it cost"
