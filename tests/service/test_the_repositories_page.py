"""Depolar (premium panels S3, Task 9; spec §0, §4.4 `konsol-ayarlar-depolar`, §5.1, D9; Review Focus 1, 3 and 5).

THE LIST IS GITHUB'S: `GET /user/installations/{id}/repositories` with the READER'S token, a hundred to a page and at most
`github.REPO_PAGES` pages, stored nowhere, and the page fetches nothing from a third party. Each control saves by itself, and
ONLY what it carries: the switch posts `mode` alone and leaves the product as it was. A repository is matched to its settings
by GitHub's id, so a rename keeps them; another installation's id finds nothing and writes nothing. An address posted as
`back` is never where the form goes. A read-only member sees the controls disabled and writes nothing by any door.

"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.service import console, github
from diffox.service.settings import Settings

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_a_row_no_repository_can_name_is_left_out_and_journalled(capsys):
    """A review recorded under a name that is not `owner/name` has no settings to draw: the page leaves it out and the journal
    says which, beside the rows it did draw."""
    box = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1")
    at = dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc)
    rows = console.repository_rows(None, [("acme/api", None, 1, at), ("not a name", None, 1, at)], (None, None, {}), box)
    assert [r.name for r in rows] == ["acme/api"], "control: the valid one is drawn"
    assert "diffox: Depolar left out 'not a name', which is not an owner/name repository" in capsys.readouterr().err


# --- the reader's call, on its own ---------------------------------------------------------------------------------------

def _page(n: int, count: int = 100, *, start: int = 0) -> tuple:
    return 200, {"total_count": 1000 + n, "repositories": [{"id": 1 + start + i, "full_name": f"o/r{start + i}", "private": i % 2 == 0}
                                                           for i in range(count)]}


def test_the_call_reads_pages_until_a_short_one_and_keeps_each_id_once():
    asked = []

    def request(method, path, *, token, timeout=None, **kw):
        asked.append((method, path, token, timeout))
        n = int(path.rsplit("=", 1)[1])
        return (200, {"total_count": 130, "repositories": [{"id": 1 + i, "full_name": f"o/r{i}"} for i in range(100)]}) if n == 1 \
            else (200, {"total_count": 130, "repositories": [{"id": 1 + i, "full_name": f"o/r{i}"} for i in range(95, 125)]})

    got = github.installation_repositories("ghu_x", 55, request=request)
    repos, cut = got
    assert cut is False and len(repos) == 125 and {r["id"] for r in repos} == set(range(1, 126)), "ids 96-100 kept once"
    assert [a[1] for a in asked] == ["/user/installations/55/repositories?per_page=100&page=1",
                                     "/user/installations/55/repositories?per_page=100&page=2"]
    assert {a[2] for a in asked} == {"ghu_x"} and {a[3] for a in asked} == {github.REPO_PAGE_TIMEOUT_S}


def test_the_call_stops_at_its_page_budget_and_says_the_list_went_on():
    calls = []

    def request(method, path, **kw):
        calls.append(path)
        return _page(len(calls), start=100 * (len(calls) - 1))

    repos, cut = github.installation_repositories("t", 5, request=request)
    assert len(calls) == github.REPO_PAGES and len(repos) == github.REPO_PAGES * 100 and cut is True


def test_a_list_of_exactly_the_budget_is_not_cut_when_githubs_count_says_so():
    def request(method, path, **kw):
        n = int(path.rsplit("=", 1)[1])
        status, body = _page(n, start=100 * (n - 1))
        return status, {**body, "total_count": github.REPO_PAGES * 100}

    repos, cut = github.installation_repositories("t", 5, request=request)
    assert len(repos) == github.REPO_PAGES * 100 and cut is False


def test_the_call_stops_asking_once_its_time_budget_has_gone():
    clock = iter([0.0, 1.0, github.REPO_LIST_BUDGET_S + 1.0, 99.0, 99.0])
    calls = []

    def request(method, path, **kw):
        calls.append(path)
        return _page(len(calls), start=100 * (len(calls) - 1))

    repos, cut = github.installation_repositories("t", 5, request=request, clock=lambda: next(clock))
    assert len(calls) == 2 and len(repos) == 200 and cut is True, "a slow GitHub costs the budget and no more"


def test_each_page_waits_at_most_what_the_budget_has_left_and_none_is_asked_once_it_is_spent():
    budget, wait = github.REPO_LIST_BUDGET_S, github.REPO_PAGE_TIMEOUT_S
    late = budget - wait / 2                                       # the third page starts with half a page's wait left
    clock = iter([0.0, 1.0, late, float(budget)])                  # started, then each page from the second on
    asked: list = []

    def request(method, path, *, token, timeout=None, **kw):
        asked.append(timeout)
        return _page(len(asked), start=100 * (len(asked) - 1))

    repos, cut = github.installation_repositories("t", 5, request=request, clock=lambda: next(clock))
    assert asked == [wait, wait, budget - late], "the last page waits what was left, not a page's whole wait"
    assert len(repos) == 300 and cut is True, "and at the budget's end nothing more is asked"


def test_a_page_that_does_not_answer_in_what_was_left_is_where_the_list_stopped(capsys):
    budget, wait = github.REPO_LIST_BUDGET_S, github.REPO_PAGE_TIMEOUT_S

    def slow_second(method, path, *, token, timeout=None, **kw):
        if path.endswith("page=2"):
            raise TimeoutError("timed out")
        return _page(1)

    repos, cut = github.installation_repositories("t", 5, request=slow_second, clock=iter([0.0, budget - wait / 2]).__next__)
    assert len(repos) == 100 and cut is True, "the page read before it is shown, and the list said to go on"
    assert "page 2 of an installation's repository list was not read in the time left" in capsys.readouterr().err
    # CONTROL: the same silence on a page given its whole wait is a list that failed.
    assert github.installation_repositories("t", 5, request=slow_second, clock=iter([0.0, 1.0]).__next__) is None


@pytest.mark.parametrize("answer", [(502, {}), (200, {}), (200, {"repositories": "x"}), (200, {"repositories": None})])
def test_the_call_answers_none_for_anything_but_a_list(answer):
    assert github.installation_repositories("t", 5, request=lambda *a, **k: answer) is None


def test_the_call_drops_what_it_cannot_use_and_asks_nothing_for_a_bad_installation():
    body = {"total_count": 4, "repositories": [{"id": 1, "full_name": "o/ok"}, {"id": True, "full_name": "o/bool"},
                                               {"id": 3, "full_name": "../x"}, {"id": 4, "full_name": "a b/c"}, "junk",
                                               {"id": -5, "full_name": "o/neg"}]}
    repos, cut = github.installation_repositories("t", 5, request=lambda *a, **k: (200, body))
    assert [r["full_name"] for r in repos] == ["o/ok"] and cut is False
    for bad in (0, -1, True, "5", None):
        assert github.installation_repositories("t", bad, request=lambda *a, **k: pytest.fail("asked")) is None


def test_a_timeout_and_a_502_are_both_a_list_that_failed():
    def timed_out(*a, **k):
        raise TimeoutError("timed out")

    def refused(*a, **k):
        raise github.GitHubError("failed", status=502)

    assert github.installation_repositories("t", 5, request=timed_out) is None
    assert github.installation_repositories("t", 5, request=refused) is None
    with pytest.raises(AssertionError):
        github.installation_repositories("t", 5, request=lambda *a, **k: (_ for _ in ()).throw(AssertionError("tripwire")))
