# tests/service/proto_sample.py
"""The approved prototype's sample world, read from its own files — never typed again here.

`SAMPLE` (below) holds the three files of the approved prototype these readers need: two prose files, `sample-data.md`
and `sample-traffic.md`, and the customers page's own script (`operasyon-musteriler.js`), which spreads the smaller
customers over seeded weights. The prototype itself is kept frozen elsewhere, with its checksums. The copy is its bytes
less the parts no reader here parses, and a test there holds it to exactly that, so the copy is never a second
authority. Every reader below parses one of those statements; the seed (`proto_seed.py`, `proto_traffic.py`) writes
what they return, so a figure the files change is a figure the seed changes.

A STATEMENT A READER CANNOT FIND IS AN ERROR, NOT AN EMPTY RESULT: every pattern must match exactly once
(`_one`), so a reworded line fails the seed loudly instead of seeding a world with a zero where the figure was.

THE FILES' TURKISH WORDS ARE MAPPED TO KEYS THROUGH THE PRODUCT'S OWN WORDS — a class through `x.sev_<class>`, a
category through `c.<category>` (`diffox.comment.i18n`, Turkish) — so a class or a category is never a second table
here. Some of the sample's category words are not the product's: the sample says "Güvenilirlik" where the product
says "sağlamlık" (`reliability`) and "Bakım" where it says "bakım kolaylığı" (`maintainability`). Those, and only
those, are named in `_SAMPLE_CATEGORY_WORDS`, and each is checked to still differ from the product's word, so the
entry fails the day the product's word and the sample's agree and the entry is no longer a departure.
"""
from __future__ import annotations

import datetime as dt
import math
import pathlib
import re
from dataclasses import dataclass
from decimal import Decimal

from diffox.comment import i18n
from diffox.comment.badges import BLOCKING, LITE_CATEGORIES, MINOR, SEVERITY_WORDS, SUGGESTION

#: The approved prototype's three sample files, beside the tests that read them (see the module docstring).
SAMPLE = pathlib.Path(__file__).with_name("prototype")

_MONTHS = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım",
           "Aralık")

#: The sample's category words that are not the product's Turkish `c.<category>` word, each with the key it names.
#: See the module docstring: `_category_key` refuses an entry the product has come to agree with.
_SAMPLE_CATEGORY_WORDS = {"Güvenilirlik": "reliability", "Bakım": "maintainability"}

#: What a cell of the day table says for a day the counter did not run, and for a figure that day has none of.
_NOT_COUNTED = ("sayılmadı", "—")


def _read(name: str) -> str:
    return (SAMPLE / name).read_text(encoding="utf-8")


def _one(pattern: str, text: str, flags: int = re.MULTILINE) -> re.Match:
    """The one match of `pattern` in `text`; none, or more than one, is an error naming the pattern."""
    found = list(re.finditer(pattern, text, flags))
    assert len(found) == 1, f"{len(found)} matches of {pattern!r}"
    return found[0]


def _section(text: str, heading: str) -> str:
    """The body under the one heading line that starts with `heading`, up to the next heading of its level or above."""
    level = len(heading) - len(heading.lstrip("#"))
    start = _one("^" + re.escape(heading) + ".*$", text).end()
    stop = re.compile("^#{1,%d} " % level, re.MULTILINE).search(text, start)
    return text[start:stop.start() if stop else len(text)]


def _table(text: str) -> list[list[str]]:
    """The data rows of the first Markdown table in `text`, each a list of stripped cells (header and rule dropped)."""
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith("|")]
    assert len(lines) >= 2 and set(lines[1]) <= set("|-: "), "no table"
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def tr_int(text: str) -> int:
    """`1.284` -> 1284: a Turkish integer, the dot grouping thousands."""
    return int(text.strip().replace(".", ""))


def tr_money(text: str) -> Decimal:
    """`$1.486,20` -> Decimal("1486.20"): Turkish dollars, the dot grouping thousands and the comma the cents."""
    return Decimal(text.strip().lstrip("$").replace(".", "").replace(",", "."))


def _tr_date(text: str) -> dt.date:
    """The first `<day> <Turkish month>[ <year>]` in `text`, in TODAY's year unless the text names one."""
    month_words = "|".join(_MONTHS)
    match = re.search(r"(\d{1,2}) (%s)(?: (\d{4}))?" % month_words, text)
    assert match, text
    year = int(match.group(3)) if match.group(3) else TODAY.year
    return dt.date(year, _MONTHS.index(match.group(2)) + 1, int(match.group(1)))


_DATA = _read("sample-data.md")
_TRAFFIC = _read("sample-traffic.md")
_ROSTER_JS = _read("operasyon-musteriler.js")

_TODAY = _one(r'"bugün" = (\d{1,2}) (\w+) (\d{4})', _DATA)
#: "bugün" in sample-data.md, the day every relative date of the sample counts back from.
TODAY: dt.date = dt.date(int(_TODAY.group(3)), _MONTHS.index(_TODAY.group(2)) + 1, int(_TODAY.group(1)))


def _back(when: str) -> int:
    """Days before TODAY of a date as the product writes one: "bugün 14:32", "dün", then the day ("21 Ekim")."""
    if when.startswith("bugün"):
        return 0
    if when.startswith("dün"):
        return 1
    return (TODAY - _tr_date(when)).days


def _class_key(word: str) -> str:
    """The class key whose Turkish badge word (`x.sev_<class>`) is `word`."""
    keys = [key for key in SEVERITY_WORDS if i18n.t(f"x.sev_{key}", "tr") == word]
    assert len(keys) == 1, word
    return keys[0]


def _category_key(word: str) -> str:
    """The `LITE_CATEGORIES` key whose Turkish word (`c.<category>`) is `word`, or the sample's own word for it."""
    keys = [key for key, msg in LITE_CATEGORIES.items() if i18n.t(msg, "tr").casefold() == word.casefold()]
    if word in _SAMPLE_CATEGORY_WORDS:
        assert not keys, f"{word!r} is the product's word now: drop it from _SAMPLE_CATEGORY_WORDS"
        return _SAMPLE_CATEGORY_WORDS[word]
    assert len(keys) == 1, word
    return keys[0]


@dataclass(frozen=True)
class Example:
    key: str
    repo: str
    pr: int
    title: str
    back: int
    partial: bool
    written: int
    held: int
    charge: Decimal


@dataclass(frozen=True)
class Waiting:
    example: str
    severity: str
    category: str
    file: str
    line: int
    text: str


@dataclass(frozen=True)
class Account:
    """One row of the operator's customers list. An account waiting for approval has no figures yet: its counts and
    its balance are zero (no welcome credit is granted before the approval) and its runway is `None`, as is the runway
    of an account the prototype prints none for (approved this week, no review yet)."""
    name: str
    personal: bool
    waiting: bool
    reviews: int
    charged: Decimal
    cost: Decimal
    balance: Decimal
    runway: int | None


@dataclass(frozen=True)
class TrafficDay:
    back: int
    arrivals: int | None        # None = "sayılmadı": the counter did not run that day
    views: int | None
    presses: int | None


def daily() -> tuple[tuple[int, ...], tuple[Decimal, ...]]:
    """acme's reviews and spend per day over the window, oldest first; the last is today."""
    reviews = _one(r"^- Reviews per day, last 30 days \([^)]*\): ([0-9 ]+)$", _DATA).group(1).split()
    spend = _one(r"^- Daily spend, last 30 days \([^)]*\): ([0-9. ]+)$", _DATA).group(1).split()
    return tuple(int(n) for n in reviews), tuple(Decimal(s) for s in spend)


def examples() -> tuple[Example, ...]:
    """The seven example reviews r1–r7, newest first, as the table lists them."""
    out = []
    for key, repo, pr, title, when, result, counts, cost in _table(_section(_DATA, "## acme — örnek incelemeler")):
        written, held = (int(n) for n in counts.split("/"))
        assert result == "Tamamlandı" or result.startswith("Kısmi"), result
        out.append(Example(key=key, repo=repo, pr=int(pr.lstrip("#")), title=title, back=_back(when),
                           partial=result.startswith("Kısmi"), written=written, held=held, charge=tr_money(cost)))
    return tuple(out)


def _by_class(label: str) -> dict[str, int]:
    """`- <label>: Kritik 6 · Uyarı 35 (= 41)` as {class key: n}, checked against the line's own `(= N)`."""
    match = _one(r"^\s*- %s: ([^(]+)\(= (\d+)\)" % re.escape(label), _DATA)
    counted = {_class_key(word): int(n) for word, n in re.findall(r"(\w+) (\d+)", match.group(1))}
    assert sum(counted.values()) == int(match.group(2)), label
    return counted


def classes() -> dict[str, tuple[int, int]]:
    """{BLOCKING/MINOR/SUGGESTION: (written, held)} over the window. A class a line does not list has none of that
    line's: "written by class" names only Kritik and Uyarı because acme writes no Öneri."""
    written = _by_class("written by class")
    held = _by_class("held by class")
    out = {}
    for key in (BLOCKING, MINOR, SUGGESTION):
        out[key] = (written[key] if key in written else 0, held[key] if key in held else 0)
    return out


def categories() -> dict[str, int]:
    """{LITE_CATEGORIES key: proposed findings} in the file's order."""
    listed = _one(r"^- Categories of the [0-9.]+: (.+)\.$", _DATA).group(1)
    out = {}
    for item in listed.split(", "):
        word, n = item.rsplit(" ", 1)
        out[_category_key(word)] = tr_int(n)
    return out


def waiting() -> tuple[Waiting, ...]:
    """The five example held findings the prototype lists as waiting, each on the example review its PR names."""
    by_pr = {(e.repo, e.pr): e.key for e in examples()}
    out = []
    for word, category, where, text, repo_pr, _when in _table(_section(_DATA, "## acme — findings waiting")):
        repo, pr = repo_pr.split(" #")
        path, line = where.rsplit(":", 1)
        out.append(Waiting(example=by_pr[(repo, int(pr))], severity=_class_key(word), category=_category_key(category),
                           file=path, line=int(line), text=text))
    return tuple(out)


def reactions() -> tuple[int, int]:
    """(👍, 👎) on acme's written findings over the window."""
    match = _one(r"👍 \*\*([0-9.]+)\*\* · 👎 \*\*([0-9.]+)\*\*", _section(_DATA, "## acme, son 30 gün"))
    return tr_int(match.group(1)), tr_int(match.group(2))


def changed_before_merge() -> int:
    """How many of acme's written findings had their line changed before the pull request merged."""
    return tr_int(_one(r"^- Changed before merge \([^)]*\): \*\*([0-9.]+)\*\*", _DATA).group(1))


def balances() -> dict[str, Decimal]:
    """{installation: balance} from the console's accounts table (acme, beta, mina)."""
    section = _section(_DATA, "## People and accounts")
    header = [cell.strip() for cell in _one(r"^\s*\| name \|.*$", section).group(0).strip().strip("|").split("|")]
    column = header.index("balance")
    out = {}
    for row in _table(section):
        out[row[0]] = tr_money(_one(r"\$[0-9.,]+", row[column]).group(0))
    return out


def repo_counts() -> dict[str, int]:
    """{repository: reviews} over the window, from "on 4 repos: acme/api 18, acme/web 12, …"."""
    listed = _one(r"^- Reviews: .* on \d+ repos: (.+)\.$", _DATA).group(1)
    out = {}
    for item in listed.split(", "):
        repo, n = item.rsplit(" ", 1)
        out[repo] = tr_int(n)
    return out


def held_by_setting_repo() -> tuple[str, int]:
    """The repository set to write less than the account, and how many warnings it held: ("acme/infra", 3)."""
    match = _one(r"(\S+) is set to \*\*[^*]+\*\* \(its (\d+) held (\w+) findings", _DATA)
    assert _class_key(match.group(3)) == MINOR, match.group(0)
    return match.group(1), int(match.group(2))


def _js_round(x: float, dec: int) -> float:
    """`Math.round(x * f) / f` with `f = 10 ** dec`: JavaScript rounds half up, which is `floor(y + 0.5)`."""
    f = 10 ** dec
    return math.floor(x * f + 0.5) / f


def _dollars(x: float) -> Decimal:
    """A JavaScript amount already rounded to cents, as the Decimal it prints as."""
    return Decimal(f"{x:.2f}")


def roster() -> tuple[Account, ...]:
    """The operator's customers list, in the page's order: the waiting first, then by charged (most first, stable).

    The fixed accounts are the script's `ACCTS` literal; the smaller ones are its `NAMES`, spread by the script's
    `spread(total, dec)` — the script's descending weights `W`, each share rounded half up, the last name taking the
    remainder — over the totals the script itself names in its `R`, `CH` and `CO` calls, with a balance of
    `round(pace * run * 100) / 100` at `pace = CH[i] / 30`, `run = 9 + (i * 7) % 61`, and every fifth one from the
    fourth a personal account. Ported in floats, because the figures are what the page's floats print."""
    fixed = []
    for entry in re.finditer(r"\{ n: '(\w+)', k: '([^']+)'(.*?) \}", _one(r"var ACCTS = \[(.*?)\n\];", _ROSTER_JS,
                                                                           re.DOTALL).group(1)):
        name, kind, rest = entry.groups()
        fields = dict(re.findall(r"(\w+): ([0-9.]+|true)", rest))
        is_waiting = "wait" in fields
        fixed.append(Account(
            name=name, personal=kind == "Kişisel hesap", waiting=is_waiting,
            reviews=0 if is_waiting else int(fields["r"]),
            charged=Decimal("0.00") if is_waiting else _dollars(float(fields["ch"])),
            cost=Decimal("0.00") if is_waiting else _dollars(float(fields["co"])),
            balance=Decimal("0.00") if is_waiting else _dollars(float(fields["bal"])),
            runway=int(fields["run"]) if "run" in fields else None))
    names = re.findall(r"'(\w+)'", _one(r"var NAMES = \[(.*?)\];", _ROSTER_JS, re.DOTALL).group(1))
    totals = _one(r"var R = spread\(([0-9.]+), 0\), CH = spread\(([0-9.]+), 2\), CO = spread\(([0-9.]+), 2\);",
                  _ROSTER_JS).groups()
    weights = [32 - i for i in range(len(names))]
    whole = sum(weights)

    def spread(total: float, dec: int) -> list[float]:
        acc = 0.0
        out = []
        for i, w in enumerate(weights):
            if i == len(weights) - 1:
                v = _js_round(total - acc, dec)
            else:
                v = _js_round(total * w / whole, dec)
            acc += v
            out.append(v)
        return out

    reviews, charged, cost = spread(float(totals[0]), 0), spread(float(totals[1]), 2), spread(float(totals[2]), 2)
    spread_accounts = []
    for i, name in enumerate(names):
        pace = charged[i] / 30
        run = 9 + (i * 7) % 61
        spread_accounts.append(Account(
            name=name, personal=i % 5 == 3, waiting=False, reviews=int(reviews[i]), charged=_dollars(charged[i]),
            cost=_dollars(cost[i]), balance=_dollars(_js_round(pace * run, 2)), runway=run))
    every = fixed + spread_accounts
    rest = sorted((a for a in every if not a.waiting), key=lambda a: -a.charged)
    return tuple([a for a in every if a.waiting] + rest)


def traffic_days() -> tuple[TrafficDay, ...]:
    """"The last 30 days, day by day", today first; a day the counter did not run reads `None`, never 0."""
    def count(cell: str) -> int | None:
        return None if cell in _NOT_COUNTED else tr_int(cell)

    out = []
    for day, arrivals, views, presses, *_rest in _table(_section(_TRAFFIC, "### The last 30 days, day by day")):
        out.append(TrafficDay(back=(TODAY - _tr_date(day)).days, arrivals=count(arrivals), views=count(views),
                              presses=count(presses)))
    return tuple(out)


def traffic_totals() -> dict[int, tuple[int, int, int]]:
    """{window days: (Gelen ziyaret, Sayfa görüntüleme, GitHub ile devam)} for each "### Son N gün" section."""
    out = {}
    for match in re.finditer(r"^### Son (\d+) gün$", _TRAFFIC, re.MULTILINE):
        figures = {row[0]: row[1] for row in _table(_section(_TRAFFIC, match.group(0)))}
        out[int(match.group(1))] = (tr_int(figures["Gelen ziyaret"]), tr_int(figures["Sayfa görüntüleme"]),
                                    tr_int(figures["GitHub ile devam"]))
    assert out, "no window sections"
    return out


# ---- the per-window sections of `sample-traffic.md`: channels, groups, pages, languages, posts, conversion ----------

def _window_section(days: int) -> str:
    return _section(_TRAFFIC, f"### Son {days} gün")


def _after(body: str, prefix: str) -> str:
    """The first non-empty line after the one line that starts with `prefix`: the doc states a list on the line below
    its label."""
    lines = body.splitlines()
    at = [i for i, line in enumerate(lines) if line.startswith(prefix)]
    assert len(at) == 1, f"{len(at)} lines start with {prefix!r}"
    rest = [line for line in lines[at[0] + 1:] if line.strip()]
    assert rest, prefix
    return rest[0]


_CHANNEL_ROW = re.compile(r"^(?P<name>.+) (?P<a>[0-9.]+) / (?P<v>[0-9.]+) / (?P<p>[0-9.]+) / [0-9,]+$")
_FOLDED_ROW = re.compile(r"^(?P<head>.*) · Diğer · (?P<n>\d+) site (?P<a>[0-9.]+) / (?P<v>[0-9.]+) / (?P<p>[0-9.]+) / "
                         r"[0-9,]+$")


def traffic_channels(days: int) -> tuple[list[tuple[str, int, int, int]], tuple[int, int, int, int]]:
    """The window's "Kanallar" line: the named rows `(name, arrivals, views, presses)` in the doc's order, and its
    "Diğer · N site" row as `(N, arrivals, views, presses)`. The doc writes the last row with a " · " inside it, so
    the folded row is cut off the line first."""
    line = _after(_window_section(days), "Kanallar (")
    folded = _one(_FOLDED_ROW.pattern, line)
    named = []
    for item in folded.group("head").split(" · "):
        row = _one(_CHANNEL_ROW.pattern, item)
        named.append((row.group("name"), tr_int(row.group("a")), tr_int(row.group("v")), tr_int(row.group("p"))))
    return named, (int(folded.group("n")), tr_int(folded.group("a")), tr_int(folded.group("v")),
                   tr_int(folded.group("p")))


_GROUP_WORDS = {"arama": "search", "yapay": "ai", "sosyal": "social"}


def traffic_groups(days: int) -> dict[str, int]:
    """`Groups: arama motorları %33 · yapay zekâ araçları %8 · sosyal ağlar ve topluluklar %23` as
    {search|ai|social: percent}."""
    body = _window_section(days)
    line = _one(r"^Groups: (.+)$", body).group(1)
    out = {}
    for item in line.split(" · "):
        word, percent = _one(r"^(\w+) .* %(\d+)$", item).groups()
        out[_GROUP_WORDS[word]] = int(percent)
    return out


def traffic_pages(days: int) -> list[tuple[str, int, int, int]]:
    """The doc's top pages, `(path, arrivals, views, presses)` in its order."""
    line = _after(_window_section(days), "Sayfalar (")
    return [(path, tr_int(a), tr_int(v), tr_int(p)) for path, a, v, p in
            re.findall(r"`([^`]+)` ([0-9.]+) / ([0-9.]+) / ([0-9.]+) / [0-9,]+ / ", line)]


def traffic_languages(days: int) -> dict[str, int]:
    """`Dil (views): en 1.420 (%53,6) · …` as {language: views}."""
    line = _one(r"^Dil \(views\): (.+)$", _window_section(days)).group(1)
    return {code: tr_int(n) for code, n in re.findall(r"(\w\w) ([0-9.]+) \(%", line)}


def traffic_blog(days: int) -> list[tuple[str, int, int, int]]:
    """The window's "Blog yazıları" list as `(title, arrivals, views, presses)` in the doc's order. A title may hold a
    colon, so the figures are what the line is cut at: the first `: <number> · `."""
    body = _window_section(days)
    lines = body.splitlines()
    start = [i for i, line in enumerate(lines) if line.startswith("Blog yazıları (")]
    assert len(start) == 1
    out = []
    for line in lines[start[0] + 1:]:
        if not line.startswith("- "):
            if out:
                break
            continue
        row = _one(r"^- \d+ \S+ (.+?): ([0-9.]+) · ([0-9.]+) · ([0-9.]+) · ", line)
        out.append((row.group(1), tr_int(row.group(2)), tr_int(row.group(3)), tr_int(row.group(4))))
    return out


def traffic_conversion(days: int) -> tuple[int, int]:
    """The "Basıştan kuruluma" row, `25 → 5`, as (presses, installs)."""
    figures = {row[0]: row[1] for row in _table(_window_section(days))}
    presses, installs = _one(r"^([0-9.]+) → ([0-9.]+)$", figures["Basıştan kuruluma"]).groups()
    return tr_int(presses), tr_int(installs)
