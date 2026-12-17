"""Which repositories the diary shows a viewer: only those GitHub shows THEM, kept ten minutes, failing closed.

Pure: GitHub is a stub `read` and the clock is a hand-wound counter, so nothing here needs the database or the network
(spec §6.1, a security requirement: console access is per installation, so without this anyone who can open one
repository of an installation would read every private repository's titles, summaries, authors and paths).
"""
from __future__ import annotations

import pytest

from diffox.service import diary, diary_access
from diffox.service.diary_access import visible_repositories, visible_repository_ids


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Reads:
    """A stand-in for `github.installation_repositories` that counts its calls and records what it was asked."""

    def __init__(self) -> None:
        self.count = 0
        self.asked: list[tuple] = []

    def answer(self, ids, *, cut=False):
        def read(token, installation_id):
            self.count += 1
            self.asked.append((token, installation_id))
            return [{"id": i, "full_name": f"o/r{i}", "private": True} for i in ids], cut
        return read

    def failing(self):
        def read(token, installation_id):
            self.count += 1
            return None
        return read

    def raising(self, exc):
        def read(token, installation_id):
            self.count += 1
            raise exc
        return read


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def reads():
    return Reads()


def test_the_answer_is_cached_for_ten_minutes(clock, reads):
    assert diary.VISIBLE_TTL_S == 600
    assert visible_repository_ids("tok-a", 7, read=reads.answer([501, 502]), clock=clock) == {501, 502}
    clock.advance(diary.VISIBLE_TTL_S - 1)
    assert visible_repository_ids("tok-a", 7, read=reads.answer([999]), clock=clock) == {501, 502}
    assert reads.count == 1
    clock.advance(2)
    assert visible_repository_ids("tok-a", 7, read=reads.answer([999]), clock=clock) == {999}
    assert reads.count == 2


def test_the_answer_is_an_immutable_set_of_ids(clock, reads):
    got = visible_repository_ids("tok-a", 7, read=reads.answer([501, 501, 502]), clock=clock)
    assert isinstance(got, frozenset) and got == {501, 502}


def test_a_failed_read_is_None_and_is_not_cached(clock, reads):
    assert visible_repository_ids("tok-b", 7, read=reads.failing(), clock=clock) is None
    assert visible_repository_ids("tok-b", 7, read=reads.answer([501]), clock=clock) == {501}
    assert reads.count == 2


def test_a_failed_read_after_a_good_one_does_not_serve_the_old_answer_past_its_ttl(clock, reads):
    visible_repository_ids("tok-b", 7, read=reads.answer([501]), clock=clock)
    clock.advance(diary.VISIBLE_TTL_S + 1)
    assert visible_repository_ids("tok-b", 7, read=reads.failing(), clock=clock) is None


def test_an_installation_with_no_repositories_is_an_empty_set_and_not_None(clock, reads):
    got = visible_repository_ids("tok-e", 7, read=reads.answer([]), clock=clock)
    assert got == frozenset() and got is not None


def test_another_viewer_or_installation_is_another_answer_and_the_token_is_not_the_key(clock, reads):
    visible_repository_ids("tok-c", 7, read=reads.answer([1]), clock=clock)
    assert visible_repository_ids("tok-d", 7, read=reads.answer([2]), clock=clock) == {2}
    assert visible_repository_ids("tok-c", 8, read=reads.answer([3]), clock=clock) == {3}
    assert len(diary_access._CACHE) == 3
    assert not any("tok-c" in repr(k) or "tok-d" in repr(k) for k in diary_access._CACHE)


def test_the_read_is_made_with_the_viewers_own_token_and_installation(clock, reads):
    visible_repository_ids("tok-f", 42, read=reads.answer([1]), clock=clock)
    assert reads.asked == [("tok-f", 42)]


def test_a_cut_list_answers_what_was_read_and_says_it_was_cut(clock, reads):
    shown = visible_repositories("tok-g", 7, read=reads.answer([1, 2], cut=True), clock=clock)
    assert shown is not None and shown.ids == {1, 2} and shown.cut is True
    # the same answer, from the cache, still says it was cut, and the ids-only door still narrows to what was read
    again = visible_repositories("tok-g", 7, read=reads.answer([1, 2, 3]), clock=clock)
    assert again == shown and reads.count == 1
    assert visible_repository_ids("tok-g", 7, read=reads.answer([9]), clock=clock) == {1, 2}


def test_a_complete_list_is_not_marked_cut(clock, reads):
    shown = visible_repositories("tok-h", 7, read=reads.answer([1]), clock=clock)
    assert shown is not None and shown.cut is False


@pytest.mark.parametrize("token", ["", None, 5])
def test_no_usable_token_is_None_and_asks_nobody(clock, reads, token):
    assert visible_repository_ids(token, 7, read=reads.answer([1]), clock=clock) is None
    assert reads.count == 0
    assert len(diary_access._CACHE) == 0


def test_a_programming_error_in_the_read_is_raised_and_not_read_as_no_repositories(clock, reads):
    with pytest.raises(AssertionError):
        visible_repository_ids("tok-i", 7, read=reads.raising(AssertionError("tripwire")), clock=clock)
    assert len(diary_access._CACHE) == 0


def test_the_cache_is_bounded(clock, reads):
    for i in range(diary.VISIBLE_CACHE_MAX + 88):
        visible_repository_ids(f"t{i}", 7, read=reads.answer([i]), clock=clock)
    assert len(diary_access._CACHE) <= diary.VISIBLE_CACHE_MAX
    assert len(diary_access._CACHE) >= diary.VISIBLE_CACHE_MAX - 1  # a floor: a sweep that empties it is not a bound


def test_on_overflow_the_entry_closest_to_expiry_goes_and_the_newest_stays(clock, reads):
    for i in range(diary.VISIBLE_CACHE_MAX):
        visible_repository_ids(f"t{i}", 7, read=reads.answer([i]), clock=clock)
        clock.advance(1)
    visible_repository_ids("newcomer", 7, read=reads.answer([-1]), clock=clock)
    before = reads.count
    # the oldest (t0) was evicted, a middle one and the newcomer are still served from the cache
    assert visible_repository_ids("t200", 7, read=reads.answer([0]), clock=clock) == {200}
    assert visible_repository_ids("newcomer", 7, read=reads.answer([0]), clock=clock) == {-1}
    assert reads.count == before
    assert visible_repository_ids("t0", 7, read=reads.answer([0]), clock=clock) == {0}
    assert reads.count == before + 1


def test_expired_entries_are_dropped_before_a_live_one_is_evicted(clock, reads):
    for i in range(diary.VISIBLE_CACHE_MAX - 1):
        visible_repository_ids(f"old{i}", 7, read=reads.answer([i]), clock=clock)
    clock.advance(diary.VISIBLE_TTL_S + 1)
    visible_repository_ids("live1", 7, read=reads.answer([1]), clock=clock)
    visible_repository_ids("live2", 7, read=reads.answer([2]), clock=clock)
    visible_repository_ids("live3", 7, read=reads.answer([3]), clock=clock)
    assert len(diary_access._CACHE) == 3


def test_the_default_read_is_looked_up_when_the_call_is_made(monkeypatch, clock):
    seen = []

    def fake(token, installation_id):
        seen.append((token, installation_id))
        return [{"id": 5, "full_name": "o/r", "private": False}], False

    monkeypatch.setattr(diary_access.github, "installation_repositories", fake)
    assert visible_repository_ids("tok-j", 3, clock=clock) == {5}
    assert seen == [("tok-j", 3)]


def test_the_visible_list_carries_each_repository_s_name_and_default_branch(clock):
    """Through the real `github.installation_repositories` over the answer of `diary_rest_installation_repositories.json`."""
    import json
    import pathlib

    from diffox.service import github
    from diffox.service.diary_access import Repo

    recorded = json.loads((pathlib.Path(__file__).parent / "diary_rest_installation_repositories.json").read_text())
    asked = []

    def request(method, path, **kw):
        asked.append(path)
        return 200, recorded

    def read(token, installation_id):
        return github.installation_repositories(token, installation_id, request=request)

    shown = visible_repositories("tok-names", 7, read=read, clock=clock)
    assert asked and shown is not None
    assert shown.repos == (Repo(5721380098, "K9-Meadow/k9-meadow", "main"), Repo(652286311, "pell/notebark", "main")), \
        "sorted by name, the recorded answer's own ids, names and branches"
    assert shown.ids == {r.id for r in shown.repos} == {652286311, 5721380098}
    # a branch GitHub did not state as a string is not guessed
    for n, odd in enumerate((None, 5, ["main"])):
        body = {"total_count": 1, "repositories": [{**recorded["repositories"][0], "default_branch": odd}]}
        got = github.installation_repositories("t", 7, request=lambda *a, **k: (200, body))
        assert "default_branch" not in got[0][0], odd
        seen = visible_repositories(f"tok-odd-{n}", 7, read=lambda t, i: got, clock=clock)
        assert seen.repos == (Repo(652286311, "pell/notebark", None),), odd
    # and a reader that hands the list over with something else in that place is not believed either
    seen = visible_repositories("tok-odd-direct", 7, clock=clock,
                                read=lambda t, i: ([{"id": 4, "full_name": "o/r", "default_branch": 5}], False))
    assert seen.repos == (Repo(4, "o/r", None),)
