"""What counts as a visit to the site, and where it came from — the rules, the tally that holds their counts, and the
middleware and beacon that feed it.

THE RULES ARE PURE ON PURPOSE. Every function here is decided by its arguments: no request, no connection,
no clock. A rule that read a request itself could not be tested without one, and could not be the one copy
that the page view, the beacon (a page shown, or a share link pressed) and the sign-in door all read and so
agree on. `Tally` is the one stateful thing in the file, and it is GIVEN its clock and its connection instead
of reaching for them, so it is tested with a clock a test moves and a connection a test rolls back. `count_at_door`, `Middleware` and
`mount_traffic`, at the bottom, are the only code here that sees a request: they read it, hand the rules what
they ask for, and add to the tally.

THE PRIVACY LINE IS A PROPERTY OF THIS FILE'S INPUTS, not a promise about its callers
(2026-09-21, extended 2026-10-22 by one field). Of everything a request carries, the rules below
read the user agent, two cookies' PRESENCE and a prefetch header to decide whether to count — and,
since 2026-10-27, whether what is counted is a person's page or one an AI assistant fetched for
its user (`ASSISTANT`), and since 2026-11-07 which machine a self-declared one is (`bot_name`) — and
the `Referer`'s host and path to decide what to call the source and the page. They return a channel's
name, a boolean and a path — nothing that identifies a visitor leaves this module, so nothing downstream
has one to store. The assistant's channel is one fixed name and not the agent it was read from, and a
machine's name is a row of a fixed table and never a piece of its agent, so each adds a count and no field.

ONE TABLE NAMES EVERY CHANNEL (`normalise`). It is the only place a source name is derived: a
`ref` tag, a `utm_source` and a `Referer` host all pass through it, and the page's own script
sends the raw value so that it never normalises on the client. Written in two places the table
would disagree, and the page that compares channels would split one of them in two.

A COUNTED PATH IS ONE `indexing.indexable` ACCEPTS (`countable_path`). That is the predicate `robots.txt`,
the sitemap and each page's own `<meta>` already read, so "a public page" stays one rule and not a
second list here with no rule for merging the two. It tests an address's SHAPE AND PREFIX and nothing
more: that the address names a page which exists is checked against the route table by the code that
counts, because a path a visitor typed or a `Referer` carried can be anything.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
from collections.abc import Callable, Mapping
from typing import Any, ContextManager, Iterable, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI, Request, Response

from diffox.service import indexing
from diffox.service.language import _serves

#: The networks a post can be shared to. `KINDS` is derived from it, so a third network arrives in the view with no
#: second list to keep, and in the table's check with one: `schema.sql`'s list, which
#: `test_every_kind_the_code_writes_is_one_the_table_takes` holds to `KINDS`. A network here is a kind the site writes
#: the moment a share link is pressed, so the rollback `KINDS` describes is the reason that list is re-added `NOT VALID`.
NETWORKS: tuple[str, ...] = ("x", "linkedin")

#: What a row of the daily count can be: a page opened, a visit that arrived from elsewhere, the
#: sign-in button pressed, a page the browser SHOWED and said so (`shown`, and `shown_arrival` when that page
#: arrived), a page a self-declared machine fetched (`bot`, its source the machine's name), and a share link
#: pressed per network.
#:
#: `shown` IS WHAT TELLS A PERSON FROM A MACHINE THAT DOES NOT SAY IT IS ONE (the bots are to be
#: known, and none of them blocked). A view is counted when the page is SERVED; the page's own script reports
#: when the page is SHOWN (`mount_traffic`). A client that fetches pages and runs no script — a scraper in a
#: browser's clothes — is served and never shown, so a day's views less its shown pages are those clients' pages.
#: An estimate and named one: a person with scripts off reads as such a client, a machine that runs them as a person.
#:
#: `install` IS AN INSTALL OF THE APP THAT STARTED HERE (installs per channel), under the channel the
#: visit arrived by, which rode the sign-in's return address and the install link's `state` to the install's end
#: (`count_install`). It names no account: the row is a day, a channel and a count.
#:
#: 🔴 A ROLLBACK PUTS THE OLDER RELEASE'S NARROWER LIST BACK OVER ROWS OF THE NEWER KINDS, which is why `schema.sql`
#: re-adds the table's check `NOT VALID`. Without it, Postgres checks every row already in the table when the older list
#: is added: one row of a newer kind and the rollback's schema step fails, and a deploy whose schema step fails leaves
#: the API and the workers STOPPED (the box's deploy script). Found on 2026-11-08, replayed then with two
#: releases' files: the older list went back over a table with no `install` row and was refused over a table with one.
#: v0.130's file is one that scans, so `install` joined the check in v0.131, which wrote none, and is written from
#: the release after it. `schema.sql`'s comment says which rollbacks that leaves, and `test_traffic_tally` replays one.
KINDS: tuple[str, ...] = (("view", "arrival", "press", "shown", "shown_arrival", "bot", "install")
                          + tuple(f"share_{n}" for n in NETWORKS))

#: The source of a visit that names none: no tag, and no `Referer` from another host.
DIRECT = "direct"

#: WHERE EVERY SOURCE THAT IS NOT A NAME OF THEIR OWN IS COUNTED. A source name is a visitor's to choose — a `?ref=`
#: or the host of a `Referer` — so a day's names are bounded where they are counted (`Tally.add`) and the ones past
#: the bound are counted here instead: the count is kept and the name is not. The brackets are what make it safe:
#: `normalise` can only produce what `_NAME` admits, which holds no bracket, so nothing a visitor sends can be
#: called this, and a real channel can never be mistaken for the fold.
OVERFLOW = "(other)"

#: THE CHANNEL A PAGE IS COUNTED UNDER WHEN AN AI ASSISTANT FETCHED IT FOR THE PERSON WHO ASKED — `Claude-User`,
#: `ChatGPT-User` and the others `_ASSISTANT` names (the SEO plan found AI agents' visits counted as people's:
#: a channel of its own, neither a page view nor dropped). No person opened
#: the page, so it is NEVER A `view`: it is one `arrival` under this name (`_count_assistant`), and the Traffic view
#: keeps it out of every visitor figure (`traffic_page`). The brackets are `OVERFLOW`'s argument: `_NAME` admits none,
#: so no `?ref=`, `utm_source` or `Referer` can be called this, and a person's tagged link can never be counted as an
#: assistant's fetch, nor an assistant's as theirs.
ASSISTANT = "(ai-assistant)"

#: How many names outside the table `Tally.add` admits for one UTC day, per tally. A tally is a process, so a
#: restart starts the count again and each worker keeps its own: the bound is on how fast a stranger can grow the
#: table, not a promise about its size.
MAX_NEW_SOURCES_PER_DAY = 200

#: The widest a counted page's path and a channel's name can be: the table's own `CHECK`s, read here so that
#: a count the table would refuse is recognised before it is written. `test_traffic_tally.py` asks the table
#: itself where its limits are, so the copy in `schema.sql` and this one cannot drift apart unnoticed.
MAX_PATH = 512
MAX_SOURCE = 64

#: A tag or a host is a channel's name only in this shape. It is what keeps markup, a query string
#: and a megabyte of noise out of a column the Growth page prints. IT SAYS NOTHING ABOUT HOW MANY NAMES THERE
#: ARE: every string of this shape is a name, so `MAX_NEW_SOURCES_PER_DAY` is what `Tally.add` bounds them by.
#: `_` IS IN IT because `utm_source=linkedin_ads` is how a campaign tag is commonly spelt and the page's script
#: carries it to every link as it is: refused here, the first view was credited to the referrer and every later
#: page to `direct`.
_NAME = re.compile(rf"[a-z0-9._-]{{1,{MAX_SOURCE}}}")


def _under(*domains: str) -> str:
    """A pattern for each domain AND EVERYTHING UNDER IT: `linkedin.com` is also `m.linkedin.com`, and
    `bing.com` is also `cn.bing.com`. The dot is part of the match, so `notlinkedin.com` is not under it."""
    return r"(?:.+\.)?(?:" + "|".join(re.escape(domain) for domain in domains) + ")"


def _exactly(*hosts: str) -> str:
    """A pattern for each host and nothing under it — for a row that itself names a subdomain or an app."""
    return "|".join(re.escape(host) for host in hosts)


#: THE TABLE, IN THE ORDER IT IS READ — the first row that matches names the channel. Order is
#: meaning: `gemini.google.com` is a Google address and must be claimed by its own row before the
#: `google` row below it can. A host in no row is its own name.
#:
#: A DOMAIN FOLDS ITS SUBDOMAINS (`_under`), because a referrer is as often `m.linkedin.com`,
#: `mobile.twitter.com` or `gist.github.com` as the bare name, and each would otherwise be a channel of
#: its own. A ROW THAT ITSELF NAMES A SUBDOMAIN STAYS EXACT (`_exactly`): `news.ycombinator.com` is
#: Hacker News but `ycombinator.com` is not, and `chat.openai.com` is ChatGPT but `openai.com`
#: is not. An Android app's referrer is `android-app://<package>/`, which arrives here as the package
#: name, so the apps that matter are rows of their own, exact.
#:
#: `google` IS A GOOGLE ADDRESS (`google.com`, `google.com.tr`, `google.co.uk`, `google.de`, and any
#: host under one), NOT ANY NAME CONTAINING THE WORD: `google.evil.example` is not Google's, and
#: `com.google.android.apps.maps` is an app of theirs that is no search. A looser pattern would count
#: both as the search engine, the channel this comparison most needs to get right.
_GOOGLE = r"(?:.+\.)?google\.(?:com?\.)?[a-z]{2,3}"

_CHANNELS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), channel) for pattern, channel in (
        (_exactly("gemini.google.com"), "gemini"),
        (_GOOGLE, "google"),
        (_exactly("com.google.android.googlequicksearchbox"), "google"),
        (_exactly("com.google.android.gm"), "gmail"),
        (_under("bing.com"), "bing"),
        (_under("duckduckgo.com"), "duckduckgo"),
        (_under("t.co", "x.com", "twitter.com"), "x"),
        (_under("linkedin.com", "lnkd.in"), "linkedin"),
        (_exactly("com.linkedin.android"), "linkedin"),
        (_exactly("news.ycombinator.com"), "hackernews"),
        (_under("reddit.com"), "reddit"),
        (_under("github.com"), "github"),
        (_under("chatgpt.com"), "chatgpt"),
        (_exactly("chat.openai.com"), "chatgpt"),
        (_under("perplexity.ai"), "perplexity"),
        (_under("claude.ai"), "claude"),
        (_exactly("copilot.microsoft.com"), "copilot"),
    ))

#: EVERY NAME THE TABLE CAN GIVE A SOURCE, derived from the table so that a row added above is admitted without a
#: second edit. `Tally.add` always admits these (and `DIRECT`): they are the channels the Growth page compares,
#: and a flood of invented names must not be able to crowd one of them into `OVERFLOW`.
CHANNELS: frozenset[str] = frozenset(channel for _, channel in _CHANNELS)

#: A user agent that declares itself a machine: a crawler, a link previewer, a monitor, a headless
#: browser or an HTTP library. Only what a client SAYS about itself is read; a client that lies is
#: counted, which at this site's volume is noise and not a measurement worth fingerprinting for.
#:
#: THE PREVIEWERS THAT DO NOT SAY "bot" ARE NAMED ONE BY ONE: WhatsApp, Mastodon (through `http.rb`), Bluesky's
#: `Cardyb`, Google's snippet renderer and Search Console's inspection tool, Iframely — each fetches a page to
#: draw a card the moment a link is pasted, and each fetch would be a view and an arrival nobody made. So are the
#: Node libraries. `node` IS MATCHED ONLY AS `node/`, a product token: a bare `node` would be a substring of any
#: word that holds it, and a browser that said so would stop being counted.
_MACHINE = re.compile(
    r"bot|crawl|spider|slurp|preview|facebookexternalhit|embedly|curl|wget|python-requests|"
    r"python-urllib|httpx|aiohttp|go-http-client|okhttp|java/|libwww|headless|lighthouse|"
    r"pagespeed|uptime|monitor|whatsapp|http\.rb|mastodon|cardyb|google-pagerenderer|iframely|"
    r"inspectiontool|axios|node-fetch|undici|\bnode/", re.IGNORECASE)

#: AN AI ASSISTANT FETCHING A PAGE BECAUSE ITS USER ASKED FOR IT, by the product token each vendor documents for its
#: user-triggered fetcher. NEVER ITS CRAWLER: `ClaudeBot`, `Claude-SearchBot`, `GPTBot`, `OAI-SearchBot`,
#: `PerplexityBot` and `MistralAI-Index` (whose string ends in `docs.mistral.ai/robots`) each say "bot", and
#: `_MACHINE` keeps them out as it did. The token is matched whole, so `Claude-SearchBot` is not `Claude-User`.
#:
#: * `Claude-User` — https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler
#:   names the token and gives no full string. Claude Code's WebFetch sends
#:   `Claude-User (claude-code/2.1.310; +https://support.anthropic.com/)`, read off a header echo on 2026-10-27.
#: * `ChatGPT-User` — https://developers.openai.com/api/docs/bots: `…compatible; ChatGPT-User/1.0; +https://openai.com/bot`.
#: * `Perplexity-User` — https://docs.perplexity.ai/guides/bots:
#:   `…compatible; Perplexity-User/1.0; +https://perplexity.ai/perplexity-user`.
#: * `MistralAI-User` — https://docs.mistral.ai/robots: `…compatible; MistralAI-User/1.0; +https://docs.mistral.ai/robots`.
#:
#: READ BEFORE `_MACHINE`, NOT INSTEAD OF IT (`assistant_fetch`, `excluded`): OpenAI's string ends in `openai.com/bot`
#: and Mistral's in `docs.mistral.ai/robots`, so `_MACHINE` already left those two out and would leave them out of
#: this channel too, while `Claude-User` and `Perplexity-User` say neither and were counted as people.
_ASSISTANT = re.compile(r"\b(?:claude|chatgpt|perplexity|mistralai)-user\b", re.IGNORECASE)

#: THE NAME A SELF-DECLARED MACHINE'S PAGE IS COUNTED UNDER (`bot_name`, owner 2026-11-07: "kaç tane bot gelmiş, bir
#: engelleme yapmayalım"). Nothing is refused: the page is served as to anyone, and counted as a `bot` instead of a view.
#:
#: THE TABLE IS READ IN ORDER and the first row whose pattern is FOUND in the agent names it. Our own checks come first:
#: their agents say "bot" on purpose (`diffox-release-check-bot`, so that `_MACHINE` keeps them out of the visitors) and
#: must be told apart from everyone else's. Then the crawlers, by the token each vendor documents; the link previewers;
#: the tools a script fetches with; and `OTHER_BOT` for a machine in no row. A NAME IS A STRING OF THIS TABLE, never a
#: piece of the agent: a stranger chooses the agent, and must not be able to choose a row of the table. That is also why
#: `Tally._admit` always admits these names — there are only ever as many as the table has.
#:
#: Only an agent `_MACHINE` already reads as a machine is named here; an agent that does not say what it is, is a
#: person's, as it always was, and the page's own script is what tells the two apart (`KINDS`, `shown`).
OUR_CHECKS = "diffox"
#: The tools a script fetches with and the monitors, under one name: none of them is a reader of the site.
SCRIPTS = "(script)"
#: A self-declared machine in no row of the table. Bracketed, as `OVERFLOW` is: `_NAME` admits no bracket, so no
#: stored channel can be called this.
OTHER_BOT = "(other-bot)"
_BOTS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), name) for pattern, name in (
        (r"diffox", OUR_CHECKS),
        (r"googlebot|google-inspectiontool|googleother|storebot-google|adsbot-google|google-pagerenderer|"
         r"feedfetcher-google|mediapartners-google|apis-google", "google"),
        (r"bingbot|bingpreview|msnbot|adidxbot", "bing"),
        (r"applebot", "apple"),
        (r"duckduckbot|duckassistbot", "duckduckgo"),
        (r"yandex", "yandex"),
        (r"baiduspider", "baidu"),
        (r"gptbot", "gptbot"),
        (r"oai-searchbot", "oai-searchbot"),
        (r"claude-searchbot", "claude-searchbot"),
        (r"claudebot|anthropic-ai|claude-web", "claudebot"),
        (r"perplexitybot", "perplexitybot"),
        (r"meta-externalagent|meta-externalfetcher", "meta-ai"),
        (r"bytespider", "bytespider"),
        (r"amazonbot", "amazonbot"),
        (r"ccbot", "ccbot"),
        (r"ahrefs", "ahrefs"),
        (r"semrush|siteauditbot", "semrush"),
        (r"mj12bot", "majestic"),
        (r"facebookexternalhit|facebookcatalog|facebookbot", "facebook"),
        (r"linkedinbot", "linkedin"),
        (r"telegrambot", "telegram"),                  # BEFORE X: Telegram's agent is "TelegramBot (like TwitterBot)"
        (r"twitterbot", "x"),
        (r"slack", "slack"),
        (r"discordbot", "discord"),
        (r"whatsapp", "whatsapp"),
        (r"mastodon|http\.rb", "mastodon"),
        (r"cardyb", "bluesky"),
        (r"curl|wget|python-|httpx|aiohttp|go-http-client|okhttp|java/|libwww|axios|node-fetch|undici|\bnode/|"
         r"headless|lighthouse|pagespeed|uptime|monitor", SCRIPTS),
    ))
#: Every name `bot_name` can give, derived from the table so a row added above needs no second edit.
BOTS: frozenset[str] = frozenset(name for _, name in _BOTS) | {OTHER_BOT}


def _bare(host: str) -> str:
    """A host as the rules compare it: lowercase, and without a leading `www.` (it is the same site)."""
    host = host.lower()
    return host[4:] if host.startswith("www.") else host


def host_of(url: Optional[str]) -> Optional[str]:
    """The host a URL names — lowercase, no port, no `www.` — or `None` when it names none.

    ONE DERIVATION FOR EVERY HOST COMPARED: `https://WWW.Diffox.ai:443/pricing` and `diffox.ai` are
    one site, and the first function to compare them without this would call the visitor's own
    next page an arrival. `None` and not `""` for what cannot be read, because a `Referer` that is
    malformed is a missing measurement and the caller decides what to make of it.
    """
    if not url:
        return None
    try:
        host = urlsplit(url).hostname
    except ValueError:                       # an unclosed `[`, a netloc that does not normalise
        return None
    return _bare(host) if host else None


def own_hosts(host_header: Optional[str], public_url: str) -> frozenset[str]:
    """The hosts that are this site: the one the request was addressed to, and the one we publish.

    BOTH, BECAUSE EITHER CAN BE THE ONE A VISITOR'S OWN CLICK CARRIES. Behind the proxy `Host` is the
    address the visitor typed and `public_url` is what every canonical link says; a deployment
    reachable at both must not count a click between its two names as a visit from elsewhere.
    """
    hosts = {host_of("//" + host_header) if host_header else None, host_of(public_url)}
    return frozenset(host for host in hosts if host is not None)


def normalise(raw: Optional[str]) -> Optional[str]:
    """A tag or a host, as the channel's name — or `None` when it is not a name at all.

    Lowercased and stripped; a full address is reduced to its host; `www.` is dropped; then it must
    fit `_NAME`. What passes is looked up in `_CHANNELS`, and a value in no row is its own name,
    which is how `?ref=check-2026-10-24` becomes a row of its own on the page — until the day's budget of
    such names is spent (`Tally.add`), after which it is counted under `OVERFLOW`.
    """
    if raw is None:
        return None
    value = raw.strip().lower()
    value = host_of(value) if "://" in value else _bare(value)
    if value is None or not _NAME.fullmatch(value):
        return None
    for pattern, channel in _CHANNELS:
        if pattern.fullmatch(value):
            return channel
    return value


def resolve_source(ref: Optional[str], utm: Optional[str], referer: Optional[str],
                   own: frozenset[str]) -> tuple[str, bool]:
    """`(source, arrival)` for a counted view, resolved once and in one order.

    The source is the first of: a `ref` tag, a `utm_source` tag (ChatGPT appends it to the links it
    cites), the `Referer`'s host when it is another site, and `direct`. A tag that is not a name is
    IGNORED AND NOT TRUSTED — it falls through to the next, so a garbled tag cannot hide a real
    referrer. `referer` is the whole header value.

    AN ARRIVAL IS A VIEW THAT DID NOT COME FROM THIS SITE: its `Referer` is absent, unreadable or
    names another host. That is decided by the `Referer` alone, and NOT by the source — a visitor
    carried between our own pages with `ref=linkedin` is still `linkedin`, and is not arriving.
    """
    host = host_of(referer)
    arrival = host is None or host not in own
    for tag in (ref, utm):
        named = normalise(tag)
        if named is not None:
            return named, arrival
    if arrival and host is not None:
        named = normalise(host)
        if named is not None:
            return named, True
    return DIRECT, arrival


def _agent(headers: Mapping[str, str]) -> str:
    """The user agent a request declares, or `""`. THE ONE READ OF IT IN THIS FILE: `excluded` and `assistant_fetch`
    both ask it here, so what the agent decides is decided from one value and the header is named once."""
    return headers.get("user-agent", "")


def _preload_or_signed_in(headers: Mapping[str, str], cookies: Mapping[str, str]) -> bool:
    """A PRELOAD, which is not a visit — the visit is the beacon's, when the page is shown — or a browser that has
    signed in, as a customer (`diffox_session`) or as the operator (`diffox_hat`, which outlives the session by a
    year, so it is what keeps the operator out of the table the morning after). `excluded` and `assistant_fetch`
    both refuse these, so neither a person's count nor an assistant's can hold one.

    THE COOKIES' PRESENCE IS ALL THAT IS READ — never a value — and nothing is set. Their names are
    imported from `login`, not retyped: a renamed cookie would otherwise stop excluding without a
    test noticing. The import is local because `login` imports `panel` at module level and `panel`
    imports `login` locally for that reason: a module `panel` reaches must not import it at the top.
    """
    from diffox.service.login import HAT_COOKIE, SESSION_COOKIE  # noqa: PLC0415 - see above

    if any("prefetch" in headers.get(name, "").lower() for name in ("sec-purpose", "purpose")):
        return True
    return SESSION_COOKIE in cookies or HAT_COOKIE in cookies


def excluded(headers: Mapping[str, str], cookies: Mapping[str, str]) -> bool:
    """Whether a request is one the counter must not count AS A PERSON. `headers` are keyed in lowercase.

    A machine by its own account (`_MACHINE`, or no user agent at all), which the middleware counts by its name
    instead (`bot_name`) and the beacon and the sign-in door count for nothing; an AI assistant's fetch for its user
    (`_ASSISTANT`), which is no person's page view — the middleware counts it under `ASSISTANT` instead
    (`assistant_fetch`), and the beacon and the sign-in door, which only count people, count it for nothing; and
    a preload or a signed-in browser (`_preload_or_signed_in`).
    """
    agent = _agent(headers)
    if not agent.strip() or _MACHINE.search(agent) or _ASSISTANT.search(agent):
        return True
    return _preload_or_signed_in(headers, cookies)


def bot_name(headers: Mapping[str, str]) -> Optional[str]:
    """The name a request's page is counted under as a MACHINE (`_BOTS`), or `None` for one that does not declare itself
    a machine. `headers` are keyed in lowercase.

    A MACHINE BY ITS OWN ACCOUNT, as `excluded` reads one: an agent `_MACHINE` finds, or no agent at all (which is a
    script's, and counted as one). NEVER AN AI ASSISTANT: two of those say "bot" in their address (`_ASSISTANT`), and
    an assistant's fetch for its user is a channel of its own (`assistant_fetch`), counted elsewhere and never here. No
    cookie is read: a machine is named by what it says, whatever it carries."""
    agent = _agent(headers)
    if not agent.strip():
        return SCRIPTS
    if not _MACHINE.search(agent) or _ASSISTANT.search(agent):
        return None
    for pattern, name in _BOTS:
        if pattern.search(agent):
            return name
    return OTHER_BOT


def assistant_fetch(headers: Mapping[str, str], cookies: Mapping[str, str]) -> bool:
    """Whether a request is a page an AI assistant fetched because its user asked for it (`_ASSISTANT`), and so one
    the middleware counts under `ASSISTANT` and never as a view. `headers` are keyed in lowercase.

    ASKED BEFORE `excluded`, which refuses the same request as a person's: two of these agents also say "bot"
    (`_ASSISTANT`). A preload, or a request that carries a sign-in cookie, is refused here as it is there: such a
    request is never counted, whichever agent sent it.
    """
    return bool(_ASSISTANT.search(_agent(headers))) and not _preload_or_signed_in(headers, cookies)


def fetched_as_page(headers: Mapping[str, str]) -> bool:
    """Whether the browser fetched this request to show it as a page: `Sec-Fetch-Dest` is `document`, or absent.
    `headers` are keyed in lowercase.

    ANOTHER SITE CAN MAKE ITS VISITORS' BROWSERS GET OUR PAGES — a no-cors `fetch` (`empty`), an `<iframe>`
    (`iframe`) — and each would be a view, or a press at a door, that nobody made. The header is the browser's own
    account and a script cannot set it. A browser that sends none is judged by everything else (`excluded`), as
    a request without `Sec-Fetch-Site` is at the beacon. A prerender says `document`; `excluded` is what refuses it.

    NOT ASKED OF THE BEACON, whose destination is `empty` by its nature: `/seen` has `Sec-Fetch-Site` instead
    (`mount_traffic`).
    """
    dest = headers.get("sec-fetch-dest")
    return dest is None or dest.strip().lower() == "document"


def countable_path(path: str) -> bool:
    """Whether a view of `path` is counted: whether `indexing.indexable` accepts it, the predicate `robots.txt`
    and the sitemap read. A test of shape and prefix, not of existence: the code that counts checks the
    path against the route table, and this function says nothing about whether a page is there."""
    return indexing.indexable(path)


def press_page(referer: Optional[str], own: frozenset[str]) -> Optional[str]:
    """The counted page of ours that a press of the sign-in button was made on, or `None`.

    Read from the same-origin `Referer`: its host must be ours and its path a counted one. The query
    is dropped — it may carry the tag, and the page is the path. `None` for another site's page, for
    one of ours that is not counted (`/console`), and for no `Referer` at all: a press with no page
    to credit is not a press this design can attribute, and is not guessed.
    """
    if not referer or host_of(referer) not in own:
        return None
    path = urlsplit(referer).path or "/"          # `host_of` read it above, so it parses
    return path if countable_path(path) else None


# ------------------------------------------------------------------------------------- the tally

logger = logging.getLogger(__name__)


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


_Key = tuple[dt.date, str, str, str]


def _fits_text(value: str) -> bool:
    """Whether Postgres can hold `value` in a `text` column at all, which the table's CHECKs do not ask.

    A NUL cannot be stored, and a string that does not encode to UTF-8 (a lone surrogate) cannot even be sent;
    either one fails the whole `executemany`. `indexing.indexable` accepts a path with a NUL in it (it tests prefix
    and shape), so a visitor can put one in a batch, and a key the batch cannot write is put back and
    retried every interval, starving every other count behind it."""
    if "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True

#: Added to what is already there, and never written over it: two flushes of one day, or two workers',
#: are both counts. `n = EXCLUDED.n` would keep whichever flushed last and call the other lost.
_UPSERT_COUNT = (
    "INSERT INTO site_traffic (day, kind, path, source, n) VALUES (%s, %s, %s, %s, %s) "
    "ON CONFLICT (day, kind, path, source) DO UPDATE SET n = site_traffic.n + EXCLUDED.n")
_UPSERT_DAY = (
    "INSERT INTO site_traffic_days (day, lost) VALUES (%s, %s) "
    "ON CONFLICT (day) DO UPDATE SET lost = site_traffic_days.lost + EXCLUDED.lost")


class Tally:
    """The day's counts, held in memory and added to the table once an interval — never on the response's path.

    `add` is a dictionary increment under a lock and touches no database; `flush` is the only thing that
    does, and `kick` is how a request asks for one without waiting for it. `opener()` is a context manager
    that yields a connection and COMMITS WHEN IT EXITS CLEANLY (`db.connect`), which is why `flush` never
    commits itself: the same function runs against a connection a test rolls back.

    WHAT IT HOLDS IS WHAT THE TABLE HOLDS: a day, a kind, a page's path, a channel's name and a count.
    Nothing that names a visitor is ever passed to `add`, so there is none to keep in memory either.

    THE NAMES ARE BOUNDED TOO, AND THAT IS WHAT BOUNDS THE TABLE: `max_keys` bounds memory for one interval and
    nothing prunes a row, so a stranger who can choose a source name (`?ref=`, or a beacon posted from anywhere)
    could add rows for good. Past `MAX_NEW_SOURCES_PER_DAY` names a day, a new one is counted under `OVERFLOW`.

    A RESTART LOSES UP TO ONE INTERVAL OF COUNTS, AND THAT LOSS IS NOT COUNTED AS `lost`. The counts live
    in this process until the next flush and nothing outside it knows what they were, so the number the
    Growth page prints for `lost` is the counts the tally KNEW it could not keep and is not a bound on
    what is missing. A failed flush is the other case, and that one is kept: the batch is put back and
    goes out with the next, and only what would not fit under `max_keys` is recorded as lost.

    THE CEILING (`max_keys`) IS WHAT KEEPS A FLOOD OF DISTINCT PATHS FROM GROWING THE PROCESS: a key already
    pending always counts, and an increment that would need a new key past it is added to that day's
    `lost`. So is a count the table would refuse (`_storable`: its CHECKs, and text Postgres cannot hold): one
    such key in a batch would fail every flush after it, and a batch that cannot be written is never emptied.
    """

    def __init__(self, opener: Optional[Callable[[], ContextManager[Any]]], *,
                 clock: Callable[[], dt.datetime] = _utc_now, every_s: float = 60.0,
                 max_keys: int = 10_000) -> None:
        self._opener = opener
        self._clock = clock
        self._every_s = every_s
        self._max_keys = max_keys
        self._lock = threading.Lock()          # the two dictionaries below
        self._kick_lock = threading.Lock()     # held for as long as a kicked flush is running
        self._pending: dict[_Key, int] = {}
        self._lost: dict[dt.date, int] = {}
        self._names: set[str] = set()          # the names admitted today outside the table: ONLY today's
        self._names_day: Optional[dt.date] = None
        self._last = clock()

    def _today(self) -> dt.date:
        """The clock's day at UTC, which is the day boundary the Growth page counts in."""
        now = self._clock()
        if now.tzinfo is not None:
            now = now.astimezone(dt.timezone.utc)
        return now.date()

    @staticmethod
    def _storable(kind: str, path: str, source: str) -> bool:
        return (kind in KINDS and len(path) <= MAX_PATH and len(source) <= MAX_SOURCE
                and _fits_text(path) and _fits_text(source))

    def _credit(self, key: _Key, n: int) -> None:
        """Add `n` to a key, or to its day's `lost` when that would need a new key past the ceiling.
        The caller holds `_lock`: `add` and the put-back after a failed flush share this one rule."""
        if key in self._pending:
            self._pending[key] += n
        elif len(self._pending) < self._max_keys and self._storable(*key[1:]):
            self._pending[key] = n
        else:
            self._lost[key[0]] = self._lost.get(key[0], 0) + n

    def _admit(self, day: dt.date, source: str) -> str:
        """The name `source` is counted under: itself, or `OVERFLOW` when the day has used its names.

        THE ONE SINK EVERY CALLER SHARES, so the middleware, the beacon and the sign-in door cannot each grow
        the table by a route of their own. A name in the table, a machine's name (`BOTS`), `DIRECT` and `ASSISTANT`
        always pass. Any other is admitted while fewer than `MAX_NEW_SOURCES_PER_DAY` distinct ones have been, and
        keeps its own row afterwards; a new one is folded. Only the day's names are held — the set is replaced when
        the day changes, not added to — and a source the table would refuse takes no place in it: that count is lost
        (`_credit`), as it always was. The caller holds `_lock`."""
        if (source in CHANNELS or source in BOTS or source in (DIRECT, ASSISTANT) or len(source) > MAX_SOURCE
                or not _fits_text(source)):
            return source
        if day != self._names_day:
            self._names, self._names_day = set(), day
        if source in self._names:
            return source
        if len(self._names) < MAX_NEW_SOURCES_PER_DAY:
            self._names.add(source)
            return source
        return OVERFLOW

    def add(self, kind: str, path: str, source: str) -> None:
        day = self._today()
        with self._lock:
            self._credit((day, kind, path, self._admit(day, source)), 1)

    def pending(self) -> dict[_Key, int]:
        """What has been counted and not yet written: a copy, so a reader cannot change the count."""
        with self._lock:
            return dict(self._pending)

    def due(self) -> bool:
        """Whether `every_s` has passed since this tally was made or last tried to flush.

        A flush that FAILED counts as tried: a database that is down is asked once an interval and not once
        a request, which is the difference between a counter that waits and a request path that hammers."""
        return (self._clock() - self._last).total_seconds() >= self._every_s

    def flush(self) -> None:
        """Add the pending counts to the table in one transaction. NEVER RAISES: a counter must not take a
        request, a thread or a shutdown down with it, so a failure is put back and logged.

        Today's row in `site_traffic_days` is written even when there is nothing to add, and so is every day
        the batch holds counts for: that row is the record that the day was counted at all, which a quiet day
        and a dead counter would otherwise share. With no `opener` it writes nothing and keeps the counts."""
        if self._opener is None:
            return
        with self._lock:
            batch, lost = self._pending, self._lost
            self._pending, self._lost = {}, {}
            self._last = self._clock()
        try:
            days = {key[0] for key in batch} | set(lost) | {self._today()}
            with self._opener() as conn, conn.cursor() as cur:
                # sorted, so that two workers flushing at once take their row locks in one order
                cur.executemany(_UPSERT_COUNT, [(*key, n) for key, n in sorted(batch.items())])
                cur.executemany(_UPSERT_DAY, [(day, lost.get(day, 0)) for day in sorted(days)])
        except Exception as exc:  # noqa: BLE001 - the contract is that nothing escapes; the batch is kept
            with self._lock:
                for key, n in batch.items():
                    self._credit(key, n)
                for day, n in lost.items():
                    self._lost[day] = self._lost.get(day, 0) + n
            logger.warning("site traffic flush failed, %d counts kept for the next one: %s: %s",
                           sum(batch.values()), type(exc).__name__, exc)

    def kick(self) -> None:
        """Flush on a daemon thread when `due`, unless one is already running — the request that calls this
        waits for nothing. A second lock, taken without blocking, is what keeps two flushes from overlapping."""
        if self._opener is None or not self.due():
            return
        if not self._kick_lock.acquire(blocking=False):
            return
        try:
            threading.Thread(target=self._flush_then_release, name="traffic-flush", daemon=True).start()
        except Exception as exc:  # noqa: BLE001 - no thread to run on is a missed flush, not a failed request
            self._kick_lock.release()
            logger.warning("site traffic flush could not start: %s: %s", type(exc).__name__, exc)

    def _flush_then_release(self) -> None:
        try:
            self.flush()
        finally:
            self._kick_lock.release()


# --------------------------------------------------------------------------------------- the wire

#: How many fields a query or a beacon's body may carry before it is read as carrying none. A real beacon has
#: three; the limit is what keeps a body of a million `a=&` from costing a request a million dictionary entries.
_MAX_FIELDS = 32

#: The most a beacon's body may be, in bytes. A real one — a path, a tag and a host — is under 200, so a body past
#: this is not one, and it is refused BEFORE it is parsed: `BodyCeiling`'s MiB is a bound for every route, and a
#: MiB of `parse_qs` is work on the event loop that `/webhook` shares under its ten-second budget.
_MAX_BEACON = 2048


async def _beacon_body(request: Request) -> Optional[bytes]:
    """The body of a `POST /seen`, or `None` when it is larger than `_MAX_BEACON`.

    A DECLARED LENGTH IS A FAST PATH AND NOT THE GATE, as in `BodyCeiling`: a streamed body declares none. The gate
    is the count of what was read, and the read stops at the first chunk that crosses the limit, so a large body
    is never held whole and never parsed."""
    declared = request.headers.get("content-length", "").strip()
    if declared.isdigit() and int(declared) > _MAX_BEACON:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_BEACON:
            return None
    return bytes(body)


def served(app: FastAPI, path: str) -> bool:
    """Whether `app` answers GET at exactly `path`, read off the route table.

    THE BEACON AND THE SIGN-IN PRESS BOTH ASK IT, because `countable_path` is a test of shape and a visitor
    can send any shape: `/nope` is a countable path and a page nobody serves, and a count for it is a row
    the Growth page would print as a page of ours. It is `language._serves` and not a second
    reading of `app.routes` — the same question, asked by the language door so that it never lands a reader
    on an address nothing serves — so the two cannot come to disagree about what is served.
    """
    return _serves(app, path)


#: Where the module that draws share links says which pages carry them: `app.state.share_pages`, a predicate on a
#: path. Per app, for the reason `seo._LASTMOD` gives: a test builds many apps in one process.
_SHARE_PAGES = "share_pages"


def declare_share_pages(app: FastAPI, carries: Callable[[str], bool]) -> None:
    """Say which of `app`'s pages carry share links: `carries(path)` answers it, asked per beacon.

    THE MODULE THAT DRAWS THE LINKS ANSWERS, because it is the one that knows: `blog.mount_blog` declares the posts
    out today, at the addresses their pages are served at — the one derivation it also draws them from — so a post
    that waits for its day, the index, a topic page and a page shaped like a post that is none are all refused,
    which a test of the path's shape could not tell apart. Declared after this module's routes may already exist,
    as `seo.declare_embargo` is; an app that declares nothing has no page a share can be counted on.
    """
    setattr(app.state, _SHARE_PAGES, carries)


def carries_share_links(app: FastAPI, path: str) -> bool:
    """Whether `path` is a page of `app`'s that carries share links (`declare_share_pages`). `False` when nothing
    was declared. What the declaration raises is the caller's to absorb (`_count_share`)."""
    carries = getattr(app.state, _SHARE_PAGES, None)
    return carries is not None and bool(carries(path))


def _cookie_names(header: str) -> dict[str, str]:
    """The cookies a `Cookie` header carries, by name. THE VALUES ARE NOT KEPT: `excluded` asks whether a
    sign-in cookie is PRESENT, and a value held for a request is a value that could be logged by one."""
    return {name: "" for name in (part.strip().partition("=")[0] for part in header.split(";")) if name}


def _fields(raw: str) -> dict[str, str]:
    """The first value of each field of a query string or a form body. More than `_MAX_FIELDS` of them is
    read as none: what a visitor sent that way is not a visit this counter can vouch for."""
    try:
        found = parse_qs(raw, max_num_fields=_MAX_FIELDS)
    except ValueError:
        return {}
    return {name: values[0] for name, values in found.items()}


def _is_html(raw_headers: Optional[Iterable[tuple[bytes, bytes]]]) -> bool:
    """Whether a response's own `content-type` says it is a page. Read from what the app SENT, because a
    path's shape says nothing about what answered: `/stats` is as countable a path as `/pricing`."""
    for name, value in raw_headers or ():
        if name.lower() == b"content-type":
            return value.lstrip().lower().startswith(b"text/html")
    return False


def _count_view(tally: Tally, path: str, ref: Optional[str], utm: Optional[str], referer: Optional[str],
                own: frozenset[str]) -> None:
    """One counted view of `path`, and an arrival when it did not come from this site. NEVER RAISES: it runs
    on the response's path and under a beacon, and a counter that fails must cost a count and not a page.

    ONLY THE EXCEPTION'S TYPE IS LOGGED. Its message can quote the `Referer` it choked on, and a visitor's
    address in the journal is exactly what this counter exists not to keep."""
    try:
        source, arrival = resolve_source(ref, utm, referer, own)
        tally.add("view", path, source)
        if arrival:
            tally.add("arrival", path, source)
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed request
        logger.warning("site traffic could not count a view: %s", type(exc).__name__)


def _count_shown(tally: Tally, path: str, ref: Optional[str], referer: Optional[str], own: frozenset[str]) -> None:
    """One page of `path` that the browser SHOWED and its script reported: a `shown`, and a `shown_arrival` when it did
    not come from this site — the same channel and the same arrival `_count_view` resolves for the page, from the same
    tag and the same referrer, so a shown page and its view are one page told twice. NEVER RAISES, for `_count_view`'s
    reason, and only the exception's type is logged."""
    try:
        source, arrival = resolve_source(ref, None, referer, own)
        tally.add("shown", path, source)
        if arrival:
            tally.add("shown_arrival", path, source)
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed beacon
        logger.warning("site traffic could not count a page shown: %s", type(exc).__name__)


def _count_bot(tally: Tally, path: str, name: str) -> None:
    """One page of `path` a self-declared machine fetched, under its name (`bot_name`): a `bot`, and NEVER A VIEW. No tag
    or `Referer` is read: the name is the machine's account of itself. NEVER RAISES, for `_count_view`'s reason."""
    try:
        tally.add("bot", path, name)
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed request
        logger.warning("site traffic could not count a machine's fetch: %s", type(exc).__name__)


def _count_assistant(tally: Tally, path: str) -> None:
    """One page of `path` that an AI assistant fetched for its user: an `arrival` under `ASSISTANT`, and NEVER A VIEW.
    NEVER RAISES, for `_count_view`'s reason.

    AN ARRIVAL, BECAUSE THAT IS WHAT THE FETCH IS TO THIS SITE: one page asked for from outside it, with no
    `Referer` (an arrival's rule in `resolve_source`). No tag or `Referer` is read: the channel is the agent's
    account of itself, and a fetch that carried `?ref=linkedin` is still the assistant's and not LinkedIn's."""
    try:
        tally.add("arrival", path, ASSISTANT)
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed request
        logger.warning("site traffic could not count an assistant's fetch: %s", type(exc).__name__)


def _count_share(tally: Tally, app: FastAPI, path: str, network: str, ref: Optional[str],
                 own: frozenset[str]) -> None:
    """One press of a post's share link for `network`, on the page at `path`, under the channel the page carried.
    NEVER RAISES, for `_count_view`'s reason, and because `carries_share_links` asks code that is not this module's.

    A SHARE IS NEVER A VIEW OR AN ARRIVAL. The page it was pressed on was counted when it was served, and a press is
    not a page shown, so a beacon that carries a non-empty `share` is this count or none — whatever else it carries
    (a blank `share=` is read as absent, by `_fields`, and the body is judged as a view). The network
    must be one of `NETWORKS`, by exact name: a row of the table can hold no other (`KINDS`), and a name it cannot
    hold would be counted as lost and printed on the Growth page as a failure of the counter's. The page must carry
    share links (`carries_share_links`). The source is the carried `ref` resolved the way a press's is
    (`resolve_source`), and `direct` without one; no `Referer` is read, because the page already resolved the
    channel it carries and the beacon's own `Referer` is the page itself.

    ONLY THE EXCEPTION'S TYPE IS LOGGED, for `_count_view`'s reason."""
    try:
        if network in NETWORKS and carries_share_links(app, path):
            tally.add(f"share_{network}", path, resolve_source(ref, None, None, own)[0])
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed beacon
        logger.warning("site traffic could not count a share: %s", type(exc).__name__)


def door_channel(request: Request, public_url: str) -> str:
    """The channel a request to one of our doors arrived by: the `ref` the page's script carried, resolved as a view's
    is, and `direct` without one. THE ONE DERIVATION of a press's channel (`count_at_door`), which is also the one the
    sign-in carries on to the install, so the two can never name one visit differently."""
    return resolve_source(request.query_params.get("ref"), None, None,
                          own_hosts(request.headers.get("host"), public_url))[0]


#: THE PREFIX OF THE `state` AN INSTALL LINK CARRIES. GitHub hands an install link's `state` back
#: where the install ends — its Setup URL (`login`'s `/welcome`), or `/callback` when the App asks for the person's
#: authorisation during the install — and `/callback` reads a `state` as a sign-in's. A sign-in's is
#: `secrets.token_urlsafe`, whose alphabet holds no colon, and so is `_NAME`'s: a state that opens with this is a
#: channel and never a sign-in's, and neither can be taken for the other.
CHANNEL_STATE = "ch:"


def channel_state(channel: str, seal: str) -> str:
    """The `state` an install link carries: the channel, and the seal the sign-in gave it for the person installing
    (`login._ref_seal`), which the install's end checks against whoever is signed in there (`login.install_channel`).
    Neither a channel's name (`_NAME`) nor a seal (hex) holds a colon, so the three parts read back apart."""
    return f"{CHANNEL_STATE}{channel}:{seal}"


def channel_of_state(state: Optional[str]) -> Optional[tuple[str, str]]:
    """`(channel, seal)` from an install's `state`, or `None` when it carries neither: a sign-in's state, a stranger's, a
    channel with no seal, nothing. The channel is read through `normalise` as every channel's name is, because what comes
    back from GitHub is a URL anyone can type; THE SEAL IS NOT CHECKED HERE — the caller knows the secret and who is
    signed in (`login.install_channel`), and this only says what the state is shaped like."""
    if not state or not state.startswith(CHANNEL_STATE):
        return None
    channel, colon, seal = state[len(CHANNEL_STATE):].rpartition(":")
    named = normalise(channel) if colon else None
    return (named, seal) if named is not None and seal else None


def install_link(url: Optional[str], channel: Optional[str], seal: Optional[str]) -> Optional[str]:
    """The App's install address (`landing.install_url_for`, which holds no query of its own) carrying `channel` and its
    seal as the install's `state`, or the address as it is when there is no sealed channel to carry — and `None` when
    there is no address."""
    if not url or not channel or not seal:
        return url
    return f"{url}?{urlencode({'state': channel_state(channel, seal)})}"


def count_install(tally: Tally, request: Request, channel: Optional[str], setup_action: str) -> None:
    """One install of the App that started here, under the channel its link carried (`channel_of_state`). NEVER RAISES:
    the install's end is a redirect the person is waiting on, and a counter that fails costs a count and not that.

    ITS GATE IS ITS OWN, AND THE OPPOSITE OF A VIEW'S ON ONE POINT. A GET; `setup_action` "install" (not an update of the
    repositories it reaches, nor a request an organisation's owner has yet to approve); a channel whose seal held for the
    person signed in at the install's end (`login.install_channel`, which the caller asks); not a machine by its own
    account; and a browser that IS signed in. ONLY THE EXCEPTION'S TYPE IS LOGGED, for `_count_view`'s reason."""
    from diffox.service.login import SESSION_COOKIE  # noqa: PLC0415 - `_preload_or_signed_in` says why it is local

    try:
        agent = _agent(request.headers)
        if (request.method != "GET" or setup_action != "install" or channel is None or not agent.strip()
                or _MACHINE.search(agent) or SESSION_COOKIE not in request.cookies):
            return
        tally.add("install", "/welcome", channel)
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed redirect
        logger.warning("site traffic could not count an install: %s", type(exc).__name__)


def count_at_door(tally: Tally, request: Request, public_url: str, kind: str,
                  page_for: Callable[[frozenset[str]], Optional[str]]) -> Optional[str]:
    """Count one press at a door — today the sign-in's, `kind` "press" — when the request is one a visitor made, and
    answer the channel it was counted under, or `None` when it counted nothing. NEVER RAISES: a door runs before a
    redirect the visitor is waiting on, and a counter that fails must cost a count and not their sign-in.

    THE ANSWER IS WHAT THE SIGN-IN CARRIES ON TO THE INSTALL (`login._login`): the install of a visit is counted under
    the channel its press was, and only when its press was — two halves of one operation, from one resolved value, so a
    press this door refused (no page to credit, a signed-in browser, a machine) brings no install under a channel.

    THE GATE A DOOR'S PRESS GOES THROUGH. A GET only — `create_app` derives HEAD for every GET route, so a HEAD
    reaches a door's handler and is not a press — opened as a document, as a click on a link is, and not fetched
    or framed by another site (`fetched_as_page`), by a visitor and not a machine, a preload or a signed-in browser
    (`excluded`; both are the rules a view is held to, and the door still redirects for the others, it just counts
    them for nothing). The source is the channel the page's script carried (`ref`), resolved the way a view's is,
    and `direct` when none came. It was written for two doors, and the share links' door is gone (the
    links go straight to the networks and the page reports the
    press): a share is counted at `/seen` now (`_count_share`), whose gate is the beacon's, `Sec-Fetch-Site`
    where this one reads `Sec-Fetch-Dest`, because a beacon is no document.

    `page_for` IS WHAT STAYS THE DOOR'S OWN: given the hosts that are this site, the page to credit or `None` for
    a request that is no press. The sign-in's reads the same-origin `Referer` and the route table (`press_page`,
    `served`). It runs after the gate, and under the same guard, so a rule of a door that fails costs a count as
    well.

    ONLY THE EXCEPTION'S TYPE IS LOGGED, for `_count_view`'s reason: its message can quote the `Referer` it choked
    on, and a visitor's address in the journal is exactly what this counter exists not to keep.
    """
    try:
        if (request.method != "GET" or not fetched_as_page(request.headers)
                or excluded(request.headers, request.cookies)):
            return None
        page = page_for(own_hosts(request.headers.get("host"), public_url))
        if page is None:
            return None
        channel = door_channel(request, public_url)
        tally.add(kind, page, channel)
        return channel
    except Exception as exc:  # noqa: BLE001 - see above: a missed count, never a failed redirect
        logger.warning("site traffic could not count a %s: %s", kind, type(exc).__name__)
        return None


class Middleware:
    """Pure ASGI: counts a page as it is served, and asks the tally for its flush after every request.

    NOT `BaseHTTPMiddleware`, for the reason `language._Middleware` gives: that class runs the app in a task of
    its own and buffers its response, and `/webhook` shares this process with a ten-second budget. This adds
    a method comparison to every request, a header parse and a dictionary increment to the pages it counts,
    and nothing to the response — it never sets a cookie and never changes a status, a header or a byte.

    A VIEW IS DECIDED IN TWO HALVES. Before the app runs, from the request: a GET, of a path a page can have
    (`countable_path`), fetched to be shown and not by another site's script or frame (`fetched_as_page`), by a
    client that is not a machine, a preload or a signed-in browser (`excluded`). After
    it answers, from the response: a 200 whose `content-type` is HTML. A `HEAD`, a redirect, a 404 and a file
    all fail one half, so what is counted is a page that was shown. A preloaded page is not shown when it is
    fetched, which is why it is the beacon's to count (`POST /seen`) and `excluded` refuses the fetch.

    AN AI ASSISTANT'S FETCH PASSES THE SAME TWO HALVES AND IS COUNTED APART (`assistant_fetch`): one `arrival` under
    `ASSISTANT` and no view (`_count_assistant`). It is one of the two counts this middleware makes that `/seen` and the
    sign-in door never make — they count people, and `excluded` refuses the assistant for them — and a fetcher
    runs no script, so no beacon of its own counts the page a second time.

    A SELF-DECLARED MACHINE IS THE OTHER (`bot_name`, owner 2026-11-07): it passes the same two halves and is counted
    as one `bot` under its name, and never as a view. It is served exactly as anyone is; nothing here refuses it.

    `kick` RUNS FOR EVERY REQUEST, COUNTED OR NOT, AND AFTER IT: a day with no counted view must still
    flush, or the row that records that the day was counted would be written by nothing on the quietest days.
    """

    def __init__(self, app, *, tally: Tally, public_url: str) -> None:
        self.app = app
        self.tally = tally
        self.public_url = public_url

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self._serve(scope, receive, send)
        finally:
            self.tally.kick()

    async def _serve(self, scope, receive, send):
        if scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "") or ""
        root = scope.get("root_path", "") or ""
        if root and path.startswith(root):
            path = path[len(root):] or "/"
        if not countable_path(path):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        cookies = _cookie_names(headers.get("cookie", ""))
        by_assistant = assistant_fetch(headers, cookies)
        machine = None if by_assistant else bot_name(headers)
        if not fetched_as_page(headers) or (not by_assistant and machine is None and excluded(headers, cookies)):
            await self.app(scope, receive, send)
            return

        async def _send(message):
            if (message["type"] == "http.response.start" and message["status"] == 200
                    and _is_html(message.get("headers"))):
                if by_assistant:
                    _count_assistant(self.tally, path)
                elif machine is not None:
                    _count_bot(self.tally, path, machine)
                else:
                    query = _fields((scope.get("query_string") or b"").decode("latin-1"))
                    _count_view(self.tally, path, query.get("ref"), query.get("utm_source"),
                                headers.get("referer"), own_hosts(headers.get("host"), self.public_url))
            await send(message)

        await self.app(scope, receive, _send)


def mount_traffic(app: FastAPI, tally: Tally, *, public_url: str) -> None:
    """The middleware, the beacon, and a last flush at shutdown.

    `POST /seen` IS HOW A PRELOADED PAGE IS COUNTED WHEN IT IS SHOWN. The page's own script posts the path it
    is on, the raw `ref` tag it carries and the host of `document.referrer` — OURS INCLUDED, because which hosts
    are ours is decided here (`own_hosts`) and an empty `from` is no referrer, which is an arrival; the rules
    below are the ones the middleware applies to a served page, so a view counted either way is one view.

    AND EVERY PAGE SAYS IT WAS SHOWN. The script reports each page it shows, and the page's own
    record of whether it was served says which count it adds: `served=1` is a page the middleware counted when it
    served it, and is counted as `shown` (and `shown_arrival` when it arrived) and nothing else; a body without it is a
    preloaded page, counted as the view it was not counted as when it was fetched, and as shown. So a day's views less
    its shown pages are the pages served to a client that ran no script (`KINDS`). The script does not report a page
    the browser took from its own cache, as back and forward do: that page was not served, so it was not counted.

    WHAT IT TAKES FROM A VISITOR IS CHECKED AS IT IS TAKEN: the path must be a counted one AND one the route
    table serves (`served`), and the sender must not be excluded. Anything else is dropped, and the answer is
    the same 204 either way, so the beacon cannot be used to probe which paths exist.

    THE BODY MUST BE URL-ENCODED (`application/x-www-form-urlencoded`: `sendBeacon` with a `URLSearchParams`).
    It is read with `parse_qs` and not a form parser, whatever `Content-Type` it carries, so a `FormData` — which
    is multipart — parses to no fields and counts nothing, and a dependency for three fields is one more thing
    to fail. A body past `_MAX_BEACON` is no beacon and is answered before it is parsed (`_beacon_body`).

    A BROWSER THAT SAYS THE REQUEST CAME FROM ANOTHER ORIGIN IS NOT COUNTED. `Sec-Fetch-Site` is set by the
    browser and cannot be set by a script, so a third-party page that makes its visitors' browsers post here
    is refused; a request that carries none (a browser without the header, `curl`) is judged as any other.
    `from` is a bare host, which gets a scheme, or a whole address, which is used as it is.

    A BODY THAT CARRIES A NON-EMPTY `share` IS A SHARE LINK PRESSED, AND NOTHING ELSE (`_count_share`). The share
    links go straight to the networks, so the press never reaches this
    server and the page's script reports it here: the page's path, the channel it carries as `ref`, and the
    network. Every rule above holds for it as for a view — the size, the origin, the sender, a counted path the
    route table serves — and two more are its own: the network is one the table has a row for, and the page is one
    that carries share links (`carries_share_links`). It is never a view, and `from` is not read for it.
    """
    app.add_middleware(Middleware, tally=tally, public_url=public_url)

    async def _seen(request: Request) -> Response:
        headers = request.headers
        site = headers.get("sec-fetch-site")
        if site is not None and site.strip().lower() != "same-origin":
            return Response(status_code=204)
        body = await _beacon_body(request)
        if body is None:
            return Response(status_code=204)
        fields = _fields(body.decode("utf-8", errors="replace"))
        path = fields.get("path", "")
        if (countable_path(path) and served(app, path)
                and not excluded(headers, _cookie_names(headers.get("cookie", "")))):
            own = own_hosts(headers.get("host"), public_url)
            if "share" in fields:
                _count_share(tally, app, path, fields["share"], fields.get("ref"), own)
            else:
                origin = fields.get("from")
                referer = (origin if "://" in origin else "https://" + origin) if origin else None
                if fields.get("served") != "1":
                    _count_view(tally, path, fields.get("ref"), None, referer, own)
                _count_shown(tally, path, fields.get("ref"), referer, own)
        return Response(status_code=204)

    app.add_api_route("/seen", _seen, methods=["POST"], include_in_schema=False, response_class=Response)
    app.router.on_shutdown.append(tally.flush)
