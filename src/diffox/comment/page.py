"""The redrawn pull-request comment: one summary for the pull request's whole life (spec 2026-11-02, R1 and R2).

Behind `settings.comment_v2`. `summary.render` draws the summary every other repository gets, and the two read one
derivation of what is open (`summary._round_rows`), what it cost (`summary._priced`) and what the account needs to hear
(`summary._particulars`), so they cannot count a pull request two ways.

TOP TO BOTTOM (R2): the details button; the head — the fox, the headline, one line; the open findings as a list, each
a pill, its title linked to where it stands and its place; the fixed ones in a closed fold; the prompt for an
assistant; what the change is — on a release, the pull requests it brings —
and the picture of what it touches, open; the commands, under a heading and a
one-line hint; and last the commit the review read, in small type. The account's line (ultra not served) is in the head, under
the cost, and there is no fold for it. Every section heading is `###`, the headline's
own size.

THE HEAD IS A MARKED SECTION (`HEAD_OPEN` … `HEAD_CLOSE`) because a later push changes only it: the round that starts
puts the searching head over the summary of the round before (`searching_over`), and keeps that round's head in the
body (`_WAS`) so an ending that publishes nothing puts it back (`searching_down`). Everything under the head stays what
the round before wrote — its findings are still the open ones until this round says otherwise — and the findings
heading says which commit they are for.

PICTURES ONLY WITH A ROOT. A comment names its pictures by absolute address (`images.url`); a render with no public
root (the CLI) draws the same words as text, so nothing on the page points at an address nobody serves.

A RELEASE THAT IS NOT REVIEWED AGAIN HAS A PAGE OF ITS OWN (`release_seen`): the head, what the release brings and the
commands, and nothing of a review — no round ran.
"""
from __future__ import annotations

import base64
import binascii
import html
import json
import re
from typing import NamedTuple, Optional

from diffox.comment import i18n, images
from diffox.comment.badges import is_blocking, is_suggestion
from diffox.comment.i18n import t
from diffox.comment.summary import (
    CHANGE_SENTENCE_MAX, MARKER, PENDING_MARKER, _ai_prompt, _blob_url, _bounded, _change_line, _discussion_url,
    _files_anchor, _findings_section,
    _last_round_line, _particulars, _priced, _round_rows, _summary_section, _touch_section, _type_word,
    _declined_count, _declined_here, _declined_line, _footer, _upper_first, prints_nothing, read_since, sha_marker,
    upgrade_marker,
)
from diffox.comment.untrusted import md_code, md_text

class Page(NamedTuple):
    """That a review is drawn as this page (`settings.comment_v2`), and the public root its pictures are named under —
    `None` for a deployment with no public address, whose page draws the words as text."""

    root: Optional[str]


HEAD_OPEN = "<!-- diffox:head -->"
HEAD_CLOSE = "<!-- /diffox:head -->"
#: The line before the findings heading, so a searching round can say which commit the list under it is for.
FINDINGS_MARK = "<!-- diffox:findings -->"
#: In a head a round is drawing over the summary: "being reviewed". `searching_down` takes only this one down.
SEARCHING_MARK = "<!-- diffox:searching -->"
#: The head of the summary a searching or paused head stands over, base64 so no `--` can close the comment early.
_WAS = re.compile(r"<!-- diffox:was:([A-Za-z0-9+/=]*) -->")
_HEAD = re.compile(re.escape(HEAD_OPEN) + r".*?" + re.escape(HEAD_CLOSE), re.S)
#: THE ROWS THE PAGE LISTS, CARRIED IN THE PAGE ITSELF (2026-12-16), base64 for `_WAS`'s reason. A thread somebody
#: resolves between two rounds moves its finding from the open list to the closed fold (`regroup`), and what that needs
#: of each row — its pill, its place, its thread, its title — is here, under the head. IN THE PAGE AND NOT IN THE
#: DATABASE: the record stores no model prose (`schema.sql`, the `findings` table's header), and a title is some. The
#: page already shows every title it carries, on the customer's own repository.
_ROWS = re.compile(r"<!-- diffox:rows:([A-Za-z0-9+/=]*) -->")
#: The closed fold's first line, so `regroup` finds the fold it replaces. A page with no fold carries none: its tail is
#: the commands and the commit line, byte for byte as before.
CLOSED_MARK = "<!-- diffox:closed -->"
_PREVIOUS = re.compile(r" <sub>[^\n]*</sub>$")
TITLE_LIMIT = 120
#: How much of a row's title the stamp keeps: more than `_item` draws, so the cut the reader sees is `_item`'s own.
STAMP_TITLE = 2 * TITLE_LIMIT
#: The hidden id a command box carries, `review` or `ultra` (R6). The box's words are the reader's language; this is
#: what the webhook reads.
COMMAND = "<!-- diffox:cmd={} -->"
COMMANDS = ("review", "ultra")
_BOX = re.compile(r"^- \[(?P<mark>[ xX])\] .*<!-- diffox:cmd=(?P<cmd>[a-z]+) -->[ \t]*$", re.M)


def boxes(body: "str | None") -> dict:
    """`{command: ticked}` for every command box in `body`."""
    return {m["cmd"]: m["mark"] != " " for m in _BOX.finditer(body or "") if m["cmd"] in COMMANDS}


def ticked(before: "str | None", after: "str | None") -> Optional[str]:
    """The command a person asked for by ticking a box — one that was unticked in `before` and is ticked in `after` —
    or `None`. Both at once (two ticks in one save) is ultra: the dearer ask is the one somebody reached for last."""
    was, now = boxes(before), boxes(after)
    asked = [cmd for cmd in COMMANDS if cmd in was and not was[cmd] and now.get(cmd) is True]
    return "ultra" if "ultra" in asked else (asked[0] if asked else None)


def unticked(body: str) -> str:
    """`body` with every command box drawn empty again — what the next searching head shows, so a tick is an ask once."""
    return _BOX.sub(lambda m: m.group(0).replace(f"- [{m['mark']}]", "- [ ]", 1), body)


def _kind(severity) -> str:
    """A row's severity as the pill that draws it — `badges`' one rule (`is_blocking`, `is_suggestion`)."""
    return "blocking" if is_blocking(severity) else "suggestion" if is_suggestion(severity) else "minor"


def _chip(root: Optional[str], kind: str, lang: str) -> str:
    """A pill or the button as a picture, or — with no root to name it by — its word in bold."""
    if root:
        return images.picture(root, kind, lang)
    word = t("g.details", lang) if kind == "details" else t(images.PILLS[kind][0], lang)
    return f"**{word}**"


def _head(fox: str, headline: str, lines: "list[str]", root: Optional[str], *, searching: bool = False) -> "list[str]":
    """The marked head: the fox floated left of a `###` headline and the lines under it, closed by `<br clear>`. A blank
    line after each HTML line, so GitHub reads the markdown between them as markdown."""
    out = [HEAD_OPEN] + ([SEARCHING_MARK] if searching else [])
    if root:
        out += [images.fox(root, fox), ""]
    out += [f"### {headline}", ""]
    for line in lines:
        out += [line, ""]
    if root:
        out += ['<br clear="left">', ""]
    return out + [HEAD_CLOSE]


def _headline(open_n: int, fixed_n: int, first_round: "bool | None") -> str:
    if open_n:
        return " · ".join([t("g.open", n=open_n)] + ([t("g.fixed", n=fixed_n)] if fixed_n else []))
    if fixed_n:
        return f'{t("g.no_open")} · {t("g.fixed_n", n=fixed_n)}'
    return t("s.no_findings_lead") if first_round is True else t("g.no_open")


def _item(row: dict, root: Optional[str], lang: str, repo: "str | None", pr: "int | None", *,
          sha: "str | None" = None, unplaced: "list | tuple" = (), tag_new: bool = True) -> str:
    """One open finding: its pill › its title, linked to where it stands, · `file:line`, and "new" on this round's
    when `tag_new` (`_render` sets it only for a list that holds both new and older rows: where every row is new the
    pill tells the reader nothing, and it wrapped a long path onto a second line).

    AN EARLIER FINDING LINKS TO ITS THREAD (`comment_id`), where it has stood since its round. THIS ROUND'S LINKS TO
    ITS LINE ON THE FILES TAB (`_files_anchor`): the summary is written before the inline review is posted, so the
    comments' own ids do not exist yet, and the line lands the reader on the comment under it. A ROW WHOSE THREAD IS ON
    ITS FILE (`row["on_file"]`, a line no hunk prints) LANDS ON THE FILE, where that thread is drawn; and a row no
    thread carries (`unplaced`, the very rows `_render` lists under `g.h_unplaced`) LINKS TO THE FILE AT THE REVIEWED
    COMMIT (`_blob_url`), because the Files tab draws nothing for a line outside the diff."""
    title = md_text(row.get("title") or row.get("claim") or "", limit=TITLE_LIMIT) or "—"
    path, line = row.get("path"), row.get("line")
    link = None
    if repo and pr:
        if isinstance(row.get("comment_id"), int):
            link = _discussion_url(repo, pr, row["comment_id"])
        elif isinstance(path, str) and path:
            if any(row is other for other in unplaced):
                link = _blob_url(repo, sha, path, line)
            else:
                link = _files_anchor(repo, pr, path, None if row.get("on_file") else line)
    shown = f"[{title}]({html.escape(link, quote=True)})" if link else title
    where = f" · `{md_code(path or '', limit=200)}{':' + str(int(line)) if line else ''}`" if path else ""
    new = f" {_chip(root, 'new', lang)}" if tag_new and row.get("new") else ""
    return f"- {_chip(root, _kind(row.get('severity')), lang)} › {shown}{where}{new}"


def _fixed_item(item: dict, root: Optional[str], lang: str) -> str:
    title = md_text(item.get("title") or "", limit=TITLE_LIMIT) or "—"
    sha = item.get("sha")
    at = f" · `{md_code(sha[:7], limit=40)}`" if isinstance(sha, str) and sha else ""
    return f"- {_chip(root, 'fixed', lang)} ~~{title}~~{at}"


def _listed(release) -> "tuple[list, int] | None":
    """What a release brings, the list a release that is not reviewed again is handed (`release_seen`): its listed pull
    requests and how many more there are, or `None` for no list. An entry with no number is no pull request."""
    if not isinstance(release, dict):
        return None
    pulls = release["pulls"] if "pulls" in release and isinstance(release["pulls"], list) else []
    more = release["more"] if "more" in release else 0
    return ([pull for pull in pulls if isinstance(pull, dict) and type(pull.get("number")) is int and pull["number"] > 0],
            more if type(more) is int and more > 0 else 0)


def _release_items(pulls: list, more: int) -> "list[str]":
    """`- **<type>** · #<n> · <text>` for each pull request, without the type where it has no word and without the text
    where it prints nothing, then the count of the rest; nothing for a release that lists none. The text is the diary's
    sentence or the title, both written by somebody else, so it is escaped and kept to the change line's own limit."""
    items = []
    for pull in pulls:
        word = _type_word(pull.get("type"))
        text = pull.get("text")
        shown = md_text(" ".join(text.split()), limit=CHANGE_SENTENCE_MAX) if isinstance(text, str) else ""
        items.append("- " + " · ".join(([f"**{word}**"] if word else []) + [f"#{pull['number']}"]
                                       + ([] if prints_nothing(shown) else [shown])))
    if items and more:
        items.append(f"- {t('g.release_more', n=more)}")
    return items + [""] if items else []


def _closed_fold(closed: "list | None", root: Optional[str], lang: str, repo: "str | None",
                 pr: "int | None", *, marked: bool = False) -> "list[str]":
    """The findings somebody closed by hand that no check called fixed (`handler._closed_rows`), as ONE QUIET LINE AT
    THE PAGE'S FOOT, closed: "2 bulgu kapatıldı" in small type, opening on each finding as an open one is drawn —
    its pill, its title linked to its thread, its file. NOT IN THE HEADLINE AND NOT A SECTION: the reader closed them,
    and the page only keeps them findable. Nothing for none."""
    rows = [row for row in (closed or ()) if isinstance(row, dict)]
    if not rows:
        return []
    # `marked`: the fold's first line is `CLOSED_MARK`, so a redraw finds the fold it replaces (`regroup`).
    return ([CLOSED_MARK] if marked else []) + _fold(f"<sub>{t('g.closed_n', n=len(rows))}</sub>",
                                                     [_item(row, root, lang, repo, pr, tag_new=False) for row in rows])


def _rank(row: dict) -> int:
    """Where a row stands in the open list: blocking first, suggestions last, stable within each."""
    return 0 if is_blocking(row.get("severity")) else 2 if is_suggestion(row.get("severity")) else 1


def _open_section(order: list, root: Optional[str], lang: str, repo: "str | None", pr: "int | None", *,
                  sha: "str | None", unplaced: list) -> "list[str]":
    """The open findings under their heading (`FINDINGS_MARK`), in `order` — or nothing for none. ONE DRAWING FOR THE
    ROUND'S PAGE (`_render`) AND A RESOLVED THREAD'S REDRAW (`regroup`), so the two cannot list a finding two ways."""
    if not order:
        return []
    # "NEW" DISTINGUISHES ONLY IN A MIXED LIST: some rows new this round, some already open before it.
    mixed = any(row.get("new") for row in order) and not all(row.get("new") for row in order)
    return [FINDINGS_MARK, f"### {t('g.h_findings')}", "",
            *[_item(row, root, lang, repo, pr, sha=sha, unplaced=unplaced, tag_new=mixed) for row in order], ""]


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


#: A stamp row's fields and what each must be, read back by `_unstamp`. `key` is a round's own finding's join key
#: (`summary._finding_rows`' `key`): the summary is written before the round's inline comments exist, so its own rows
#: carry no thread yet and are joined to theirs through the record (`records.posted_ids`, by bare id). THE KEY AND NOT
#: THE ID: two findings on one line in one category share the id, the record cannot tell which of them a comment is,
#: and a twin's key (`fingerprint.twin_key`) is never a bare id — so a twin stays where its round drew it.
_STAMP_ROW = {"severity": (str, type(None)), "path": (str, type(None)), "line": (int, type(None)),
              "comment_id": (int, type(None)), "key": (str, type(None)), "title": (str,), "new": (bool,),
              "on_file": (bool,), "unplaced": (bool,)}


def _shaped(row: dict, *, unplaced: bool) -> dict:
    """One open or closed row as the stamp carries it: only what `_item` draws a row from, and its key."""
    title = row.get("title") or row.get("claim") or ""
    return {"severity": row["severity"] if isinstance(row.get("severity"), str) else None,
            "path": row["path"] if isinstance(row.get("path"), str) and row["path"] else None,
            "line": row["line"] if _whole(row.get("line")) else None,
            "comment_id": row["comment_id"] if _whole(row.get("comment_id")) else None,
            "key": row["key"] if isinstance(row.get("key"), str) and row["key"] else None,
            "title": title[:STAMP_TITLE] if isinstance(title, str) else "",
            "new": row.get("new") is True, "on_file": row.get("on_file") is True, "unplaced": unplaced}


def _encoded(data: dict) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"<!-- diffox:rows:{base64.b64encode(raw).decode('ascii')} -->"


def _stamp(*, lang: str, root: Optional[str], repo: str, pr: int, sha: "str | None", fixed: int, opened: list,
           closed: list, unplaced: list, last: bool) -> str:
    """The rows this page lists, open in the order drawn and closed, with what draws them again (`_ROWS`). `last` is
    whether the head carries a last round's line, which decides where the blocking advice stands in it (`_advise`)."""
    return _encoded({"lang": lang, "root": root, "repo": repo, "pr": pr, "sha": sha, "fixed": fixed, "last": last,
                     "open": [_shaped(row, unplaced=any(row is other for other in unplaced)) for row in opened],
                     "closed": [_shaped(row, unplaced=False) for row in closed]})


def _unstamp(encoded: str) -> "dict | None":
    """The stamp read back, or `None` when any part of it is not what `_stamp` writes. THE WHOLE STAMP OR NOTHING: a
    person who can edit our comment can edit the stamp too, and a row read half would be drawn as a finding nobody made."""
    try:
        data = json.loads(base64.b64decode(encoded, validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("repo"), str) or not data["repo"] \
            or not _whole(data.get("pr")):
        return None
    if not all(isinstance(data.get(name), (str, type(None))) for name in ("lang", "root", "sha")):
        return None
    if not (isinstance(data.get("fixed"), int) and not isinstance(data["fixed"], bool) and data["fixed"] >= 0):
        return None
    if not isinstance(data.get("last"), bool):
        return None
    for name in ("open", "closed"):
        rows = data.get(name)
        if not isinstance(rows, list):
            return None
        for row in rows:
            if not isinstance(row, dict) or set(row) != set(_STAMP_ROW):
                return None
            for field, kinds in _STAMP_ROW.items():
                value = row[field]
                if not isinstance(value, kinds) or (int in kinds and value is not None
                                                    and (isinstance(value, bool) or not _whole(value))):
                    return None
    return data


def regroup(body: str, *, resolved: "dict[int, bool]", ids: "dict[str, int]") -> Optional[str]:
    """The page with every finding whose thread somebody resolved moved from the open list to the closed fold, and every
    one whose thread was opened again moved back — or `None` when nothing moves or the page cannot be redrawn here.

    `resolved` IS GITHUB'S ANSWER, `{a thread's first comment id: whether it is resolved}`; a thread it does not name
    leaves its row where it is. `ids` joins a round's own rows to their threads (`_STAMP_ROW`'s `key`).

    WHAT IS REDRAWN is what the open set decides: the headline and the fox, the open list, the closed fold, and the
    stamp. The rest of the head — the last round's line, its cost — is about that round and stays as it was written. So
    does the prompt for an assistant, which a round writes from findings' prose this page does not carry.

    `None` FOR A PAGE A ROUND STANDS OVER (`_WAS`: searching or paused), whose own head is not the one shown, and for a
    page with no stamp (written before 2026-12-16, a release seen, the CLI's) or a stamp `_unstamp` refuses: the next
    round redraws it whole, as every round always has."""
    if not isinstance(body, str) or _WAS.search(body) is not None or is_searching(body):
        return None
    head, stamped = _HEAD.search(body), _ROWS.search(body)
    if head is None or stamped is None:
        return None
    data = _unstamp(stamped.group(1))
    if data is None:
        return None
    shut: list = []
    back: list = []
    for row in data["closed"]:
        if row["comment_id"] is not None and resolved.get(row["comment_id"]) is False:
            back.append({**row, "new": False})
        else:
            shut.append(row)
    kept: list = []
    for row in data["open"]:
        thread = row["comment_id"] if row["comment_id"] is not None else ids.get(row["key"]) if row["key"] else None
        if thread is not None and resolved.get(thread) is True:
            shut.append({**row, "comment_id": thread, "new": False})
        else:
            kept.append(row)
    if not back and len(kept) == len(data["open"]):
        return None
    # STABLE, so the open rows keep the order the round drew them in and a reopened one follows them in its severity.
    order = sorted(kept + back, key=_rank)
    unplaced = [row for row in order if row["unplaced"]]
    code = i18n.for_tenant(data["lang"])
    root, repo, pr, sha = data["root"], data["repo"], data["pr"], data["sha"]
    with i18n.speaking(code):
        drawn = body[head.start():head.end()].split("\n")
        for i, line in enumerate(drawn):
            if line.startswith("### "):
                # A REDRAW IS NEVER A FIRST ROUND'S CLEAN VERDICT: something was found, and somebody closed it.
                drawn[i] = f"### {_headline(len(order), data['fixed'], False)}"
                break
        if root:
            state = "found" if order else "done"
            drawn = [images.fox(root, state) if line in (images.fox(root, "found"), images.fox(root, "done"))
                     else line for line in drawn]
        drawn = _advise(drawn, blocking=any(is_blocking(row["severity"]) for row in order), last=data["last"])
        text = body[:head.start()] + "\n".join(drawn) + body[head.end():]
        lines = text.replace(stamped.group(0), _encoded({**data, "open": order, "closed": shut}), 1).split("\n")
        section = _open_section(order, root, code, repo, pr, sha=sha, unplaced=unplaced)
        if FINDINGS_MARK in lines:
            start = end = lines.index(FINDINGS_MARK)
            end += 3
            while end < len(lines) and lines[end].startswith("- "):
                end += 1
            if end < len(lines) and lines[end] == "":
                end += 1
            lines[start:end] = section
        else:
            # WHERE `_render` DRAWS IT: after the head and its one blank line.
            after = lines.index(HEAD_CLOSE) + 1
            after += 1 if after < len(lines) and lines[after] == "" else 0
            lines[after:after] = section
        # THE FOLD STANDS BETWEEN THE COMMANDS AND THE COMMIT LINE, the page's last (`_render`): the fold that is
        # there, from its mark to the blank line after it, or the one blank line before the commit line where there is
        # none. A last line that is not the commit line is a page `_bounded` cut, and nothing here guesses where the
        # fold went.
        if len(lines) < 2 or not (lines[-1].startswith("<sub>") and lines[-1].endswith("</sub>")) or lines[-2] != "":
            return None
        if CLOSED_MARK in lines:
            start = end = lines.index(CLOSED_MARK)
            while end < len(lines) - 1 and lines[end] != "</details>":
                end += 1
            end += 2
        else:
            start, end = len(lines) - 2, len(lines) - 1
        lines[start:end] = _closed_fold(shut, root, code, repo, pr, marked=True) or [""]
        return _bounded("\n".join(lines))


def _advise(head: "list[str]", *, blocking: bool, last: bool) -> "list[str]":
    """The head's lines with the blocking advice where `summary.verdict_head` puts it — under a headline over a blocking
    finding still open, and nowhere else — for a redraw (`regroup`). WHERE IN THE TEXT COLUMN is `_render`'s order: after
    the last round's line and the account's (`last`), or straight under the headline where there is no last line."""
    advice = _upper_first(t("s.advice_blocking")) + "."
    if advice in head and not blocking:
        at = head.index(advice)
        return head[:at] + head[at + (2 if at + 1 < len(head) and head[at + 1] == "" else 1):]
    if blocking and advice not in head:
        if last:
            at = head.index('<br clear="left">') if '<br clear="left">' in head else head.index(HEAD_CLOSE)
        else:
            at = next(i for i, line in enumerate(head) if line.startswith("### ")) + 2
        return head[:at] + [advice, ""] + head[at:]
    return head


def _fold(summary: str, body: "list[str]") -> "list[str]":
    """A closed `<details>`, its body between blank lines so the markdown in it renders."""
    return ["<details>", f"<summary>{summary}</summary>", "", *body, "", "</details>", ""]


def _details(details_url: "str | None", root: Optional[str], lang: str) -> "list[str]":
    """The details button over the page, to the review's console page — or nothing, with no page to point at."""
    if not details_url:
        return []
    return [f'<a href="{html.escape(details_url, quote=True)}">{_chip(root, "details", lang)}</a>', ""]


def _commands(mention: "str | None", *, ultra: bool) -> "list[str]":
    """THE COMMANDS ARE BOXES (R6): a person who can edit this comment ticks one and GitHub sends the edit, which
    `webhook._box_route` reads as the mention it stands for. Only where the App knows its own name (`mention`): the
    webhook tells our comment from anybody else's by that name, and a box it could not answer would be a dead control.
    `ultra` is the round's `ultra_hint` (`handler._name_the_product`): the box that buys the other product.

    THEY STAND UNDER A HEADING AND A ONE-LINE HINT, drawn here and nowhere else — for every page
    that carries them, a release that is not reviewed again included (`release_seen`): a heading over no box would name a
    section that is not there. Neither line starts with `- [`, which is all `_BOX` anchors on, so the boxes below them are
    read as they always were."""
    if not mention:
        return []
    out = ["---", "", f"### {t('g.h_commands')}", f"<sub>{t('g.commands_hint')}</sub>", "",
           f"- [ ] {t('g.cmd_review')} {COMMAND.format('review')}"]
    if ultra:
        out.append(f"- [ ] {t('g.cmd_ultra')} {COMMAND.format('ultra')}")
    return out


def render(report: dict, n_comments: int, *, root: Optional[str], lang: Optional[str] = None,
           diagnostics: "list | None" = None, repo: "str | None" = None, sha: "str | None" = None,
           touch: "dict | None" = None, diagram: "dict | None" = None, inline_placed: "set | None" = None,
           mention: "str | None" = None, pr: "int | None" = None, titles: "dict | None" = None,
           previous: "dict | None" = None, details_url: "str | None" = None,
           change: "dict | None" = None, carried: "list | None" = None, first_round: "bool | None" = True,
           changed_under: "int | None" = None, fixed: "list | None" = None, inline_on_file: "set | None" = None,
           closed: "list | None" = None, closed_again: "dict | None" = None) -> str:
    """The summary at a round's end: found (findings open) or done (none open). `inline_on_file` is the positions of
    `diagnostics` whose thread stands on its file (`handler._inline_comments`). `closed_again` maps the positions of
    `diagnostics` that somebody had closed by hand to that thread's comment (`handler._closed_again`): each is drawn in
    the closed fold under it, and counted open nowhere.

    A REPORT THAT NAMES THE PULL REQUEST A RELEASE WAS SEEN IN (`release_seen`, `handler._release_seen`) is that release's
    page and nothing else: no round ran, so there is nothing of a round's to draw."""
    code = i18n.for_tenant(lang)
    seen = report["release_seen"] if "release_seen" in report else None
    if type(seen) is int and seen > 0:
        return release_seen(pr=seen, release=report["release"] if "release" in report else None, lang=code, root=root,
                            details_url=details_url, mention=mention, ultra=report.get("ultra_hint") is True)
    with i18n.speaking(code):
        return _render(report, n_comments, root=root, lang=code, diagnostics=diagnostics, repo=repo, sha=sha,
                       touch=touch, diagram=diagram, inline_placed=inline_placed, mention=mention, pr=pr,
                       titles=titles, previous=previous, details_url=details_url,
                       change=change, carried=carried, first_round=first_round, changed_under=changed_under,
                       fixed=fixed, on_file=inline_on_file, closed=closed, closed_again=closed_again)


def _render(report, n_comments, *, root, lang, diagnostics, repo, sha, touch, diagram, inline_placed, mention, pr,
            titles, previous, details_url, change, carried, first_round, changed_under, fixed, on_file,
            closed=None, closed_again=None) -> str:
    rows, earlier, _changed, later = _round_rows(diagnostics, diagram, titles, carried, repo, pr, first_round,
                                                 previous, None, on_file)
    # A FINDING FOUND AGAIN THAT SOMEBODY CLOSED BY HAND leaves this round's rows before anything counts them, and joins
    # the closed fold under the thread it was closed in. `rows` is one row per diagnostic, in order (`_finding_rows`), so
    # a position IS its row, and `inline_placed` is read against the positions before any row leaves.
    again = {at: cid for at, cid in (closed_again or {}).items() if 0 <= at < len(rows)}
    listed = [r for i, r in enumerate(rows) if i not in again and (inline_placed is None or i not in inline_placed)]
    reclosed = [{**rows[at], "comment_id": cid, "new": False} for at, cid in sorted(again.items())]
    rows = [r for i, r in enumerate(rows) if i not in again]
    # AND THE COUNT OF THIS ROUND'S FINDINGS LOSES THEM TOO: with no row left it is all the verdict reads, and a count
    # over no rows says the severities never arrived (`summary.verdict_head`), under a head that says none is open.
    n_comments = max(0, n_comments - len(again))
    opened = rows + earlier
    done = [item for item in (fixed or ()) if isinstance(item, dict)]
    out = [MARKER + sha_marker(sha) + upgrade_marker(report.get("upgrade"))] + _details(details_url, root, lang)

    # THE HEAD: the headline counts every open finding, the earlier ones included (K1a), and the fixed ones; under it
    # the last round's line on a later round, then what changes the headline's meaning — a review that is not whole,
    # files left unread (`_summary_section`'s sentences, its own `###` heading left out: the headline is this one).
    meaning = [line for line in _summary_section(diagram, opened, n_comments, report, details_url=details_url)[2:]
               if line]
    # THIS ROUND'S CLOSES are the fixed rows the handler marked `now` (`_fixed_rows`): the ones this round's check
    # closed, and not an earlier round's of the same commit.
    fixed_now = sum(1 for item in done if item.get("now") is True)
    # AND NO "LINES CHANGED" CLAUSE, whatever `changed_under` says: on this page a finding whose lines
    # changed is fixed when the check closed it and open when it did not, and both are already said.
    last = (_last_round_line(rows, sha=sha, changed_under=None, fixed=fixed_now)
            if later and (opened or fixed_now) else [])
    # WHAT THE REVIEW COST AND HOW LONG IT TOOK, IN THE HEAD, computed ONCE and written ONCE: it stood in the info fold
    # (spec R2, item 6) and could not be found there, as on 2026-10-11 (`_footer`); the fold is gone (2026-11-04) and
    # the commit it held is the page's last line. IT ENDS THE
    # LAST-ROUND LINE ("Son tur: … · **$0.30 · 1dk 35sn**") when there is one, and is a line of its own after the meaning
    # when there is not — always a line of the head's TEXT COLUMN: a line of its own after three others was taller than
    # the fox and wrapped under it at the left edge. A round's searching head (`_swap_head`) takes it down with the rest
    # while the round runs, and the restored head brings it back.
    #
    # THE ACCOUNT'S LINES FOLLOW THE COST, in the same text column: ultra not served was the
    # fold's, closed, where nobody read it. TWO ORDERS, WITH A COST LINE OR NOT: with a last round's line, the account's
    # lines follow it, and the meaning follows them; without one, the account's lines follow the cost's own line, which
    # follows the meaning. (A release reviewed without a charge said why in a fact beside "not charged", until nothing was
    # charged: cleanup 8d of the own-key program.)
    priced = _priced(report, (diagram or {}).get("dollars"))
    lines = [line for line in last if line]
    account = [line for line in _particulars(report) if line]
    if lines:
        if priced:
            lines[0] += f" · **{priced}**"
        text = lines + account + meaning
    else:
        text = meaning + ([f"**{priced}**"] if priced else []) + account
    out += _head("found" if opened else "done", _headline(len(opened), len(done), first_round), text, root) + [""]

    order = sorted(opened, key=_rank)
    shut = [row for row in (closed or ()) if isinstance(row, dict)] + reclosed
    # THE ROWS, CARRIED ON THE PAGE'S FIRST LINE beside its other marks, for a resolved thread's redraw (`regroup`) — only
    # where a row can be linked at all. THE FIRST LINE because `_bounded` cuts a long page from its end, and because
    # nothing may stand between the head and the open list but one blank line.
    if repo and pr:
        out[0] += _stamp(lang=lang, root=root, repo=repo, pr=pr, sha=sha, fixed=len(done), opened=order, closed=shut,
                         unplaced=listed, last=bool(lines))
    out += _open_section(order, root, lang, repo, pr, sha=sha, unplaced=listed)
    declined = _declined_count(report)
    if declined:
        here = _declined_here(report, declined)
        if declined - here:
            out += [_declined_line(declined - here, report), ""]
        if here:
            out += [t("w.declined_here", n=here), ""]
    # THE FINDINGS NO THREAD CARRIES, as the page's own `###` section and in its own words:
    # a finding on a line the diff does not print, in a file it touches, has a thread on its FILE and is not here.
    # What is here is what `inline_placed` left out, whatever kept it out.
    out += _findings_section(listed, repo, sha, heading=t("g.h_unplaced"), level=3)
    if done:
        out += _fold(t("g.h_fixed", n=len(done)), [_fixed_item(item, root, lang) for item in done])
    out += _ai_prompt(rows)
    if out[-1] != "":
        out += [""]
    # A RELEASE LISTS WHAT IT BRINGS WHERE EVERY OTHER ROUND SAYS WHAT THE CHANGE IS, and what it touches stays under it.
    # A list the change overview's switch keeps off lists none
    # (`handler._release_shown`) and draws neither section, the switch's own words ("neither is written"). A release that
    # brings no pull request is handed no list at all (`handler._release_round`): its round is any round's, and so is its
    # change line.
    release = _listed(report["release"] if "release" in report else None)
    brings = _release_items(*release) if release is not None else []
    if brings:
        out += [f"### {t('g.h_release')}", "", *brings, *_touch_section(touch, rows)]
    else:
        what = _change_line(change) + _touch_section(touch, rows)
        if what:
            out += [f"### {t('g.h_change')}", "", *what]
    out += _commands(mention, ultra=report.get("ultra_hint") is True)
    out += _closed_fold(shut, root, lang, repo, pr, marked=bool(repo and pr))
    # THE COMMIT THE REVIEW READ IS THE PAGE'S LAST LINE, in small type, and LAST SO THAT `_bounded` CUTS IT FIRST on a page too
    # long for GitHub (a finding is worth more). WITHOUT THE DETAILS LINK: the button over the page already goes there. A
    # BLANK LINE BEFORE IT, as every `<sub>` of ours has, so its backticks render. Without a commit there is no line to draw.
    if sha:
        out += ([] if out[-1] == "" else [""]) + [_footer(sha=sha, priced=None, mention=None, details_url=None,
                                                          since=read_since(report))]
    return _bounded("\n".join(out))


def release_seen(*, pr: int, release: "dict | None", lang: Optional[str], root: Optional[str],
                 details_url: "str | None", mention: "str | None" = None, ultra: bool = False) -> str:
    """The page of a release that is not reviewed again: it brings one pull request, `pr`, reviewed at its final head. The
    details button; the head — the fox at rest, `g.release_seen`, the one sentence that says why, and no cost or duration,
    because nothing ran; what the release brings, at the page's section level, only where the change overview's switch
    lets the list stand (`release` lists none then: `handler._release_shown`); and the commands, as every round draws them
    (`_commands`, `ultra` the box for the other product), so a review somebody wants after all is one tick away.

    NOTHING OF A REVIEW: no price, no balance line, no commit line — and no commit stamp (`summary.sha_marker`), because
    a round somebody asks for on this commit would read a stamped page as its own review already posted. `MARKER` stays:
    the page is ours, so a later round writes its summary over it where the record names it as the pull request's
    summary, and folds it where it does not (`supersede_summaries`).

    AND NOTHING ABOUT MONEY: nothing is charged (cleanup 8d of the own-key program; it said "not charged" to an account
    without a key of its own until then). A review prints what it cost (`summary._money`, 2026-12-01), and this page ran
    no review, so it has no cost to print."""
    code = i18n.for_tenant(lang)
    with i18n.speaking(code):
        out = [MARKER] + _details(details_url, root, code)
        said = [t("g.release_one", pr=pr)]
        out += _head("done", t("g.release_seen"), said, root) + [""]
        brings = _release_items(*(_listed(release) or ([], 0)))
        if brings:
            out += [f"### {t('g.h_release')}", "", *brings]
        out += _commands(mention, ultra=ultra)
        return _bounded("\n".join(out))


def pending(*, lang: Optional[str], root: Optional[str], ultra: bool = False) -> str:
    """A first push's comment while the round runs: the searching head and nothing else. It is the PLACEHOLDER
    (`PENDING_MARKER`) and the round's end writes the summary into it — the one comment the pull request keeps."""
    code = i18n.for_tenant(lang)
    with i18n.speaking(code):
        return "\n".join(_searching_head(root, ultra=ultra) + ["", PENDING_MARKER])


def _searching_head(root: Optional[str], *, ultra: bool) -> "list[str]":
    # NO COMMIT IN THE HEADLINE: it says what is happening; the commit is the page's last line.
    headline = t("g.searching_ultra" if ultra else "g.searching")
    return _head("searching", headline, [t("g.searching_line")], root, searching=True)


def _was(body: str) -> Optional[str]:
    found = _WAS.search(body)
    return None if found is None else base64.b64decode(found.group(1)).decode("utf-8")


def _swap_head(body: str, head: "list[str]", *, previous: "str | None") -> Optional[str]:
    """`body` with `head` in its head's place, the head it stood over kept in `_WAS` (the oldest one, when a head
    already stands over it: a second push's searching head over the first's still keeps the summary's own), and the
    findings heading saying which commit its list is for (`previous`). `None` for a body that is not this page."""
    found = _HEAD.search(body)
    if found is None:
        return None
    kept = _was(body)
    original = kept if kept is not None else found.group(0)
    stamp = f"<!-- diffox:was:{base64.b64encode(original.encode('utf-8')).decode('ascii')} -->"
    rest = _WAS.sub("", body[found.end():]).lstrip("\n")
    rest = unticked(_mark_findings(rest, previous))
    return body[:found.start()] + "\n".join(head) + "\n" + stamp + "\n\n" + rest


def _mark_findings(rest: str, previous: "str | None") -> str:
    lines = rest.split("\n")
    for i, line in enumerate(lines[:-1]):
        if line == FINDINGS_MARK:
            heading = _PREVIOUS.sub("", lines[i + 1])
            if previous:
                heading += f" <sub>{t('g.previous')}</sub>"
            lines[i + 1] = heading
            break
    return "\n".join(lines)


def searching_over(body: str, *, old: "str | None", lang: Optional[str], root: Optional[str],
                   ultra: bool = False) -> Optional[str]:
    """A later push's round starts: the searching head over the summary the round before wrote (`old` the commit
    that summary is for), or `None` when `body` is not this page — a summary from before the switch, which the round
    leaves alone and announces with a placeholder instead."""
    code = i18n.for_tenant(lang)
    with i18n.speaking(code):
        return _swap_head(body, _searching_head(root, ultra=ultra), previous=old)


_BOLD_LEAD = re.compile(r"^[^*]*\*\*(?P<head>.+?)\*\*\s*(?P<rest>.*)$", re.S)


def paused_over(body: str, *, banner: str, lang: Optional[str], root: Optional[str]) -> Optional[str]:
    """A push past the pull request's ceiling: the pause in the head, the fox at rest, and the findings under it left
    as they are. `banner` is `summary.banner_paused`'s one line — a mark, a bold sentence, the rest — and its bold
    sentence is the headline, the rest the line under it; a banner of any other shape is the line, under no headline
    of its own invention."""
    code = i18n.for_tenant(lang)
    with i18n.speaking(code):
        found = _BOLD_LEAD.match(banner.strip())
        headline, rest = (found["head"].strip(), found["rest"].strip()) if found else ("⏸️", banner.strip())
        return _swap_head(body, _head("done", headline, [rest] if rest else [], root), previous=None)


def is_searching(body: str) -> bool:
    return SEARCHING_MARK in (body or "")


def searching_down(body: str, *, ending_line: "str | None" = None) -> Optional[str]:
    """The round ended without publishing (failed, gave up): the summary's own head back where the searching one
    stood, with `ending_line` — what happened — under its headline. `None` when no searching head is up: a pause and
    an ending already say how something ended, and the next round replaces them (`block.end_banner`'s rule)."""
    if not is_searching(body):
        return None
    original = _was(body)
    found = _HEAD.search(body)
    if original is None or found is None:
        return None
    if ending_line:
        original = original.replace('<br clear="left">', f'{ending_line}\n\n<br clear="left">', 1) \
            if '<br clear="left">' in original else original.replace(HEAD_CLOSE, f"{ending_line}\n\n{HEAD_CLOSE}")
    rest = _WAS.sub("", body[found.end():]).lstrip("\n")
    return body[:found.start()] + original + "\n\n" + _mark_findings(rest, None)
