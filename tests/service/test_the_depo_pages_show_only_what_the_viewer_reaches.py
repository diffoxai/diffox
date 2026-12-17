"""Every Depo route draws only what the viewer reaches (repo diary P3, Task 8; spec §6.1).

The per-page tests each hold their own page's scope. This file is the sweep across them: one viewer who reaches `acme/web`
and not `acme/api`, every route of the Depo group walked, and on each page the same question asked of the whole body: is
anything of `acme/api` drawn? A hidden repository's name, sha, title, account or path anywhere on a page (a figure's label, a
link, a search box's echo, a `<title>`) is a leak, and the fix for one goes in the module that draws it.

EACH ROUTE CARRIES ITS OWN POSITIVE CONTROL, because the routes draw different things and an absence on a page that draws
nothing of the kind proves nothing. For this viewer the page must draw what `acme/web` alone holds (so a viewer whose list was
lost, or a page that drew nothing, is not a pass). And the same route for a viewer who reaches BOTH repositories must draw some
of the hidden strings, so the set the sweep looks for is one that route can show. The list of repositories a viewer reaches is
kept for a while within one test, so each reading is its own test.
"""
from __future__ import annotations

import functools
import html as _html
import re
import urllib.parse
from datetime import datetime, timezone

import pytest

from tests.service import diary_seed, proto_seed
from tests.service.test_the_repo_overview import analysis_over_seed
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

WEB, API = "acme/web", "acme/api"


@functools.lru_cache(maxsize=None)
def facts_at(now: datetime):
    """What the prototype's seed wrote, from the JSON alone: the seed's own answer, with no database."""
    return diary_seed.facts([(proto_seed.repo_id(n), n) for n in diary_seed.PROTO_REPOS], now)


#: The seed's spacing is the JSON's, so a clock moves every time and none of the strings: the routes below are built before
#: any test has a clock, and `test_the_routes_are_built_from_what_the_seed_wrote` holds that to the cast's own.
FACTS = facts_at(datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc))
API_ONLY_TITLES = tuple(t for t in FACTS.titles[API] if t not in FACTS.titles[WEB])
API_TITLE, API_SHA, WEB_SHA = API_ONLY_TITLES[0], FACTS.shas[API][0], FACTS.shas[WEB][0]


def words_of(html: str) -> str:
    """What a reader reads of the page: tags gone, entities unescaped."""
    return _html.unescape(re.sub(r"<[^>]+>", " ", html))


#: How many strings `acme/api` alone holds may be left out of the sweep for being part of something `acme/web` holds. The cast has
#: three (file names that also end a path of `acme/web`); a fourth or fifth is a cast that grew, and a sixth is a short path
#: that quietly stopped being looked for, so the count is held rather than trusted.
MOST_EXCLUDED = 3

#: The length of the sha the product prints for a change (`sha[:7]`): a page SAYS this, where an address carries the whole sha.
SHA_WORD = 7


def _api_only(facts) -> tuple:
    """`(hidden, words_only, excluded)`: what only `acme/api` holds and no page of a viewer of `acme/web` alone may draw
    anywhere; the seven-character form of each of its shas, which only its WORDS may not say (a short hex run is a fair
    substring of markup, so an attribute is not searched for it); and what was left out because it also occurs inside something
    `acme/web` holds (the name `Dockerfile` in `apps/web/Dockerfile`, which a page may rightly draw as the file's name), which
    cannot say whose it is."""
    corpus = "\n".join([*facts.titles[WEB], *facts.paths[WEB], *facts.authors[WEB], *facts.shas[WEB]])
    api_only = ({*facts.shas[API]} | (set(facts.titles[API]) - set(facts.titles[WEB]))
                | (facts.authors[API] - facts.authors[WEB]) | (facts.paths[API] - facts.paths[WEB]))
    prefixes = {sha[:SHA_WORD] for sha in facts.shas[API]} - {sha[:SHA_WORD] for sha in facts.shas[WEB]}
    kept = {h for h in api_only if h not in corpus}
    words = {h for h in prefixes if h not in corpus}
    return {API} | kept, words, (api_only - kept) | (prefixes - words)


def hidden_of(facts) -> set:
    """What only `acme/api` holds, and what no page of a viewer of `acme/web` alone may draw."""
    return _api_only(facts)[0]


def hidden_words_of(facts) -> set:
    """The seven-character form of each of `acme/api`'s shas: what only a page's WORDS are searched for."""
    return _api_only(facts)[1]


def excluded_of(facts) -> set:
    return _api_only(facts)[2]


def leaked(html: str, hidden, words_only=()) -> list:
    """The hidden strings on the page, in its words or in its markup (an address carries a sha, an attribute a name), and the
    `words_only` ones in its words alone (the page prints `sha[:7]`)."""
    words = words_of(html)
    return sorted([h for h in hidden if h in words or h in html or urllib.parse.quote(h, safe="") in html]
                  + [h for h in words_only if h in words])


# --- the routes -----------------------------------------------------------------------------------------------------------


def non_automatic(proto, repo: str, days: int) -> int:
    """How many non-automatic changes the diary holds for `repo` ("" = every repository) in the page's `days`: the page's own
    figure, counted by the functions the page calls over the rows the seed wrote."""
    return len(analysis_over_seed(proto, days=days, repo=repo).real)


def test_a_short_sha_is_looked_for_in_the_words_and_not_in_the_markup():
    """The sweep's planted violation: the seven-character form of a hidden sha, said in a sentence, is a leak; the same run of
    characters inside an attribute (a class, an id, a colour) is not what the sweep is asking about."""
    short = API_SHA[:SHA_WORD]
    assert short in hidden_words_of(FACTS) and short not in hidden_of(FACTS)
    assert leaked(f"<p>Merged as {short} today</p>", hidden_of(FACTS), hidden_words_of(FACTS)) == [short]
    assert leaked(f'<p data-x="{short}">Merged today</p>', hidden_of(FACTS), hidden_words_of(FACTS)) == []


def test_the_routes_are_built_from_what_the_seed_wrote(proto):
    """The sweep names its hidden strings before any test has a clock, so it is held to the cast the tests read."""
    assert facts_at(proto.cast.now) == FACTS
    assert len(API_ONLY_TITLES) > 50 and len(hidden_of(FACTS)) > 500, "floor: there is a great deal hidden to look for"
    assert len(hidden_words_of(FACTS)) > 50, "floor: the printed short shas are looked for"
    assert 0 < len(excluded_of(FACTS)) <= MOST_EXCLUDED, sorted(excluded_of(FACTS))
    assert non_automatic(proto, WEB, 90) != non_automatic(proto, "", 90), "floor: the two repositories' figures differ, so a count says whose"


# --- the working zone ---------------------------------------------------------------------------------------------------


# --- the reviews ----------------------------------------------------------------------------------------------------------


# --- the opening page ------------------------------------------------------------------------------------------------------
