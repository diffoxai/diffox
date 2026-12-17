"""İşlem geçmişi (`/admin/actions`), the operator's record of changes, and the ONE home of an audit row's sentence (premium panels S5, Task 15).

A LEAF MODULE: it imports none of `ui`, `console`, `panel`, so a page body is a pure renderer of what the route read and handed over.

THE SENTENCE (`sentence`) IS THE ONE PLACE AN `actions` ROW BECOMES WORDS. One sentence per action, in the prototype's shape ("{label}:
“{old}” yerine “{new}”."), never a raw kind, a JSON key or a Python literal: a kind this build has no sentence for is `unknown()`, and
`SENTENCES` is held equal to `records.ACTIONS` by a test, so a kind added to the tuple without a sentence fails there and not on a
page. A review setting's words stay as the row recorded them (`tier_words`), each inside `<span data-recorded-setting>` — this page
is the one place the level's words live (spec §4.6 a).

THE WINDOW IS FIXED (`AUDIT_DAYS`) and named in the lede. TIMES ARE UTC and the page says so. Not every state change is an `actions` row
(the automatic gate and `diffox-installations --set` write none), so the lede says "the changes
made", never "every change".
"""
from __future__ import annotations

import datetime as dt
from typing import Callable, NamedTuple, Optional
from urllib.parse import quote

from diffox.comment.badges import agent_of
from diffox.service import admin_account, admin_queue, fmt, kit, language, products, records, tier_words
from diffox.service.language import tx

ROUTE = "operasyon-gecmis"
#: The one window the page reads, named in its lede. A call on a table written by people whose volume was never measured (§7.4 lists no read).
AUDIT_DAYS = 90
#: How many rows the list opens with and each "Daha fazla göster" adds.
BATCH = kit.PAGE_ROWS
#: HOW MANY BATCHES THE LIST WILL SHOW AT MOST, a call (as Geri bildirim's feed): a reader who keeps asking for more gets this many and no
#: more, so `?n=999999999` cannot make the page read the whole 90 days of a table nobody measured. `ceiling()` is read live.
MAX_BATCHES = 50

#: The kinds the chip row leads with, in the prototype's order (Krediler, Onaylar, Ayarlar); every other kind follows in `records.ACTIONS`'
#: own order, so a kind added there appears without anyone remembering to add it here.
_FIRST = ("credit", "approve", "settings")
KIND_ORDER = _FIRST + tuple(kind for kind in records.ACTIONS if kind not in _FIRST)

#: The address's actor filter: the rows written through the shared password, which carry no name.
BY_PASSWORD = "password"


# --- kinds: the chip's plural and the row pill's singular ---------------------------------------------------------------

def kind_word(kind: str) -> str:
    """A kind as its chip names it ("Krediler"). A kind this build does not know, a newer build's after a rollback, reads
    "Diğer" — the stored word never reaches a page."""
    words = {"credit": tx("Credits"), "top_up": tx("Top-ups"), "approve": tx("Approvals"), "status": tx("Standing"),
             "settings": tx("Settings"), "agents": tx("Agents"), "internal": tx("Internal count"),
             "requeue": tx("Retries"), "publish": tx("Publishes"), "key_saved": tx("Keys saved"),
             "key_removed": tx("Keys removed"), "rule_check_requested": tx("Rule checks"),
             "code_scan_requested": tx("Code scans"), "code_finding_closed": tx("Issues closed"),
             "code_finding_reopened": tx("Issues reopened"), "diary_backfill_requested": tx("History reads"),
             "question_asked": tx("Questions")}
    return words[kind] if kind in words else tx("Other")


def kind_pill(kind: str) -> str:
    """A kind as a row's pill names it ("Kredi"), the singular of `kind_word`; "Diğer" for a kind this build does not know."""
    words = {"credit": tx("Credit"), "top_up": tx("Top-up"), "approve": tx("Approval"), "status": tx("Standing"),
             "settings": tx("Setting"), "agents": tx("Agent"), "internal": tx("Internal count"),
             "requeue": tx("Retry"), "publish": tx("Publish"), "key_saved": tx("Key saved"),
             "key_removed": tx("Key removed"), "rule_check_requested": tx("Rule check"),
             "code_scan_requested": tx("Code scan"), "code_finding_closed": tx("Issue closed"),
             "code_finding_reopened": tx("Issue reopened"), "diary_backfill_requested": tx("History read"),
             "question_asked": tx("Question")}
    return words[kind] if kind in words else tx("Other")


# --- the settings' words (moved from `panel`, where `_set_settings` still names the keys it can write) -----------------

#: `settings`'s own keys, worded — never the column name itself (CLAUDE.md: no raw internal key reaches the page). Every one of
#: `panel._SETTINGS_KEYS`, `_set_settings`'s own knobs, AND every one of `console._KNOBS`, the customer's: the feed reads both doors'
#: rows, and `change_notes` (2026-10-13) is the one knob only the customer's door writes. A coverage test holds this equal to the two.
SETTINGS_LABEL = {"lang": "language",
                  "daily_review_cap": "daily cap", "weekly_review_cap": "weekly cap",
                  "pr_review_cap": "per-PR cap",
                  "default_product": "default product",
                  "change_notes": "change overview",
                  # THE ONE KNOB ONLY THE API WRITES (2026-12-10): who else may open a person's page in the new console.
                  "person_page_viewers": "person page readers"}

#: A knob no surface writes any more, still worded, because `actions` keeps every change a customer or an operator made while it
#: could be: a `settings` row from before 2026-09-21 that moved `summary_mode` is history, and history must not reach the page as a
#: column name.
RETIRED_SETTINGS_LABEL = {"summary_mode": "summary", "publish_floor": "publishing floor",
                          # THE LEVEL AND ITS MODE, RETIRED 2026-10-27: both doors wrote them until then.
                          "sensitivity": "sensitivity", "sensitivity_auto": "sensitivity management"}


def setting_label(key: str) -> str:
    """A settings key in words — a knob that can be set today, or one that once could; and "a retired setting" for a key in
    neither table. A KNOB THAT CAN BE SET TODAY NEVER REACHES THAT FALLBACK: `SETTINGS_LABEL` is held equal to the writers' keys by
    the coverage test, so an unlabelled one fails CI before it reaches a page."""
    # THE WORD IS ASKED FOR IN THE READER'S LANGUAGE, one `tx` a label: the two tables above stay the record of WHICH keys are
    # labelled (the coverage test reads them), and this is what each label says.
    words = {"language": tx("language"), "daily cap": tx("daily cap"), "weekly cap": tx("weekly cap"),
             "per-PR cap": tx("per-PR cap"), "sensitivity": tx("sensitivity"),
             "default product": tx("default product"), "sensitivity management": tx("sensitivity management"),
             "change overview": tx("change overview"), "summary": tx("summary"), "publishing floor": tx("publishing floor"),
             "person page readers": tx("person page readers")}
    if key in SETTINGS_LABEL:
        return words.get(SETTINGS_LABEL[key], SETTINGS_LABEL[key])
    # A KEY IN NEITHER TABLE IS STILL NOT PRINTED AS ITSELF: the page's promise is words.
    if key in RETIRED_SETTINGS_LABEL:
        return words.get(RETIRED_SETTINGS_LABEL[key], RETIRED_SETTINGS_LABEL[key])
    return tx("a retired setting")


def settings_value(key: str, value, *, family: Optional[str] = None) -> str:
    """One settings knob's value in words. `None` is the columns' real third state — "follow the deployment default" for `lang`,
    "no cap" for a ceiling — never the bare word a raw read would print. `family` is the one the row recorded beside a review
    setting (`tier_words.FAMILY_KEY`), or `None` for a row from before it was recorded."""
    # THE PRODUCT IS A NAME EITHER WAY: NULL is the box's own, and that has one (`products.NAMES`). A WORD THIS CODE NO LONGER KNOWS IS
    # SHOWN AS IT WAS STORED: the feed is history, and a product renamed since — or added by a release that was rolled back — must not
    # take the page down.
    if key == "default_product":
        stored = value or ""
        return products.NAMES[stored] if stored in products.NAMES else str(stored)
    if key == "sensitivity_auto":
        return tx("Automatic") if value is True else tx("Manual") if value is False else tx("not captured")
    # THE CHANGE OVERVIEW'S NULL IS ON (`records.change_notes`): the console stores On as NULL and Off as false.
    if key == "change_notes":
        return tx("Off") if value is False else tx("On")
    # WHO ELSE MAY OPEN A PERSON'S PAGE: the logins named, and NULL is nobody (`schema.sql`), never "the deployment default".
    if key == "person_page_viewers":
        return ", ".join(str(login) for login in value) if value else tx("nobody")
    # HISTORY SINCE 2026-10-27: the level left the product, and the rows that moved it stay. A NULL names no position; it says "the
    # deployment default". A chosen level is said IN THE FAMILY THE ROW RECORDED (`tier_words.audit_word`).
    if key == "sensitivity":
        if value is None:
            return tx("the deployment default")
        return tier_words.audit_word(value, family)
    if value is not None:
        return str(value)
    # THE FLOOR'S NULL IS NOT A DEFAULT, it is a position: everything is published.
    if key == "publish_floor":
        return tx("everything")
    return tx("no cap") if key.endswith("_cap") else tx("the deployment default")


def repository_value(field: str, own: dict, *, family: Optional[str] = None) -> str:
    """One field of a repository's own settings in the console's words: a field the repository does not set follows the account, and
    a stored word this code no longer knows is shown as it was stored (the feed is history). The sensitivity is said in the family the
    row recorded (`family`, the repository dict's own key), as `settings_value` says an account's.

    THE BRANCHES TO SKIP FOLLOW NOTHING: the account has no such setting, so a repository that stores none skips none."""
    if field == "skip_branches":
        names = own.get(field)
        return ", ".join(str(n) for n in names) if isinstance(names, list) and names else tx("none")
    if field not in own:
        return tx("Account setting")
    value = own[field]
    if field == "sensitivity":
        return tier_words.audit_word(value, family) if isinstance(value, str) else str(value)
    words = {"mode": {"automatic": tx("Automatic"), "manual": tx("Manual")},
             "product": {name: products.NAMES["" if name == "diffox" else name]
                         for name in ("diffox", *products.ARM_OF)}}
    return words.get(field, {}).get(value, str(value)) if isinstance(value, str) else str(value)


def recorded(text: str, family: Optional[str]) -> str:
    """A review setting's words in an audit sentence, as HTML: bare when the row recorded the band family, and marked
    `data-recorded-setting` when it recorded the threshold family or none (spec §4.6 a). The threshold's words — "duyarlılık", "Yüksek",
    and the band-first pair of a row that recorded none — are this history's own, and the mark says where they are; on a value and its
    label, never on a sentence, so a band-family line stays an ordinary one."""
    return kit.e(text) if family == "units" else f"<span data-recorded-setting>{kit.e(text)}</span>"


# --- who, and what the sentence needs from the route --------------------------------------------------------------------

class Ctx(NamedTuple):
    """What a sentence needs that is not on its own row, read by the route once for the whole page: `reviews` is `{review_id: (repo,
    pr)}` for the `publish` targets, `payments` is `{transaction_id: status}` for the `top_up` targets, `now` the page's clock."""

    reviews: dict
    payments: dict
    now: dt.datetime


def actor(row: dict) -> str:
    """Who made the change, in the two facts the row carries (a name, and the door that has none): "mina, operatör" / "ortak parola,
    operatör" / "ece, müşteri". `actor_login IS NULL` happens on exactly one door — the shared password — which
    `actions_identity_is_whole` guarantees never happens by accident. No role word beyond these three."""
    login = row["actor_login"]
    if row["actor_kind"] == "customer":
        return tx("{name}, customer", name=login or "—")
    if login:
        return tx("{name}, operator", name=login)
    return tx("shared password, operator")


# --- the sentences ------------------------------------------------------------------------------------------------------

def unknown() -> str:
    """The sentence for a kind this build has no words for, a function because a module-level `tx()` is bound to the language the
    module was imported in and would print English on a Turkish page."""
    return kit.e(tx("An action this version has no words for."))


def _lead(text: str) -> str:
    """`text` with its first letter a capital, the way the language writes it: Turkish has two i's."""
    if not text:
        return text
    first = {"i": "İ", "ı": "I"}.get(text[0], text[0].upper()) if language.current() == "tr" else text[0].upper()
    return first + text[1:]


def _money(value) -> str:
    return kit.e(fmt.usd(value))


def _moved(label: str, old: Optional[str], new: str) -> str:
    """One thing that moved, as the prototype's sentence: `label`, `old` and `new` are MARKUP the caller escaped. `old` is `None` when
    the row kept no before."""
    if old is None:
        return tx("{label}: set to “{new}”.", label=label, new=new)
    return tx("{label}: “{new}” in place of “{old}”.", label=label, old=old, new=new)


def _credit(row: dict, ctx: Ctx) -> str:
    after = row["after"] or {}
    # THE OPERATOR'S NOTE, WHEN THEY WROTE ONE: Kredi ekle promises it is "shown only in the audit log". Text a person typed, escaped.
    said = tx("{amount} credit added.", amount=_money(after["amount_usd"] if "amount_usd" in after else None))
    if "note" in after and after["note"]:
        # THE SENTENCE ENDS IN ITS OWN PERIOD: a note that already ends in one does not get a second.
        note = after["note"]
        said += " " + tx("Note: {note}.", note=kit.e(note[:-1] if note.endswith(".") else note))
    return said


def _top_up(row: dict, ctx: Ctx) -> str:
    """A `top_up` row is written when a checkout STARTED, not when money landed: it says so, until its payment is credited."""
    after = row["after"] or {}
    amount = _money(after["amount_usd"] if "amount_usd" in after else None)
    landed = row["target"] is not None and ctx.payments.get(row["target"]) == "credited"
    return tx("{amount} added to the balance.", amount=amount) if landed else tx("{amount} balance top-up started.", amount=amount)


def _approve(row: dict, ctx: Ctx) -> str:
    """Every approval says only that the account was approved, as Onayla's toast does: no admission gives a credit (cleanup 8b
    of the own-key program), and a row written before that named a welcome credit or an amount says the same — its money is
    the ledger's to show, not this feed's."""
    return tx("Customer approved.")


def _standing(status) -> str:
    return kit.e(admin_account.standing_word(status, False)[0])


def _status(row: dict, ctx: Ctx) -> str:
    before, after = row["before"] or {}, row["after"] or {}
    new = after["status"] if "status" in after else None
    old = before["status"] if "status" in before else None
    if new is None:
        return tx("The account's standing changed.")
    if old is None:
        return tx("The account's standing is now “{new}”.", new=_standing(new))
    return tx("The account's standing changed: “{new}” in place of “{old}”.", old=_standing(old), new=_standing(new))


def _internal(row: dict, ctx: Ctx) -> str:
    """What Growth now counts the account as. READ WITH `in`: a row without the key is a row that did not keep it, and reading it as
    False would word an absence as "a customer"."""
    after = row["after"] or {}
    if "internal" not in after or after["internal"] is None:
        return tx("How Growth counts the account changed.")
    return tx("Account counted as internal.") if after["internal"] else tx("Account counted as a customer.")


def _requeue(row: dict, ctx: Ctx) -> str:
    before = row["before"] or {}
    guid = kit.e(row["target"] or "—")
    if "attempts" in before and before["attempts"] is not None:
        return tx("Delivery put back in the queue: {guid} (tries reset from {n}).", guid=guid, n=kit.e(fmt.number(before["attempts"])))
    return tx("Delivery put back in the queue: {guid}.", guid=guid)


def _account_settings(before: dict, after: dict) -> str:
    # THE FAMILY A REVIEW SETTING'S WORDS WERE IN (`tier_words.FAMILY_KEY`, as `tier_words.recorded` wrote it until 2026-11-24),
    # read with `in` and never printed as a sentence of its own: it says how to word the sensitivity, and on a units arm the
    # setting is "posted findings". ONE FAMILY PER ROW, the arm's after the write.
    family = after[tier_words.FAMILY_KEY] if tier_words.FAMILY_KEY in after else None
    parts = []
    for key in sorted(after):
        if key == tier_words.FAMILY_KEY:
            continue
        label = tx("posted findings") if key == "sensitivity" and family == "units" else setting_label(key)

        def say(text: str, key=key) -> str:
            return recorded(text, family) if key == "sensitivity" else kit.e(text)
        old = say(settings_value(key, before[key], family=family)) if key in before else None
        parts.append(_moved(say(_lead(label)), old, say(settings_value(key, after[key], family=family))))
    return " ".join(parts) or tx("A setting changed.")


def _repository_settings(target: Optional[str], before: dict, after: dict) -> str:
    """ONE REPOSITORY'S OWN SETTINGS (`console._save_repository`): `{"repository": {...}}` on both sides, the repository named by `target`.
    Each field the customer can set is worded as the console's control words it, and a field the repository does not set follows the
    account — never the dict a raw read would print."""
    was, now = before.get("repository") or {}, after.get("repository") or {}
    family = now["family"] if "family" in now else None
    parts = []
    for field, label in (("mode", tx("review mode")), ("product", tx("product")),
                         ("sensitivity", tx("posted findings") if family == "units" else tx("sensitivity")),
                         ("skip_branches", tx("branches to skip"))):
        if (was[field] if field in was else None) == (now[field] if field in now else None):
            continue

        def say(text: str, field=field) -> str:
            return recorded(text, family) if field == "sensitivity" else kit.e(text)
        parts.append(_moved(say(_lead(label)), say(repository_value(field, was, family=family)),
                            say(repository_value(field, now, family=family))))
    if not parts:
        return (tx("No setting of {repo} changed.", repo=kit.e(target)) if target else tx("No repository setting changed."))
    return (kit.e(target) + " · " if target else "") + " ".join(parts)


def _settings(row: dict, ctx: Ctx) -> str:
    before, after = row["before"] or {}, row["after"] or {}
    if set(after) == {"repository"} and set(before) <= {"repository"}:
        return _repository_settings(row["target"], before, after)
    return _account_settings(before, after)


def _agents(row: dict, ctx: Ctx) -> str:
    """A PAST `agents` ACTION, READ AS IT WAS WRITTEN: the console wrote them until the agents' switches left on 2026-11-06, and
    nothing writes one now. TWO HALVES, EITHER OF WHICH CAN BE THE WHOLE CHANGE: the quiet list, and since the Automatic / On /
    Off form the stored choice per agent. Each half that moved is said; a half that did not is left out."""
    before, after = row["before"] or {}, row["after"] or {}
    lang = language.current()

    def name(agent: str) -> str:
        return kit.e(agent_of(agent, lang)[0])
    parts = []
    if "quiet" in after:
        was = {q["agent"] for q in (before.get("quiet") or [])}
        now = {q["agent"] for q in (after.get("quiet") or [])}
        quieted, woke = sorted(now - was), sorted(was - now)
        if quieted and woke:
            parts.append(tx("Which agents are quiet changed: {names}.", names=", ".join(name(a) for a in quieted + woke)))
        elif quieted:
            parts.append(tx("Agents quieted: {names}.", names=", ".join(name(a) for a in quieted)))
        elif woke:
            parts.append(tx("Agents turned back on: {names}.", names=", ".join(name(a) for a in woke)))
    if "preferences" in after:
        # ABSENT IS AUTOMATIC: the stored choices held only what was not.
        modes = {"auto": tx("Automatic"), "on": tx("On"), "off": tx("Off")}
        was, now = before.get("preferences") or {}, after.get("preferences") or {}
        moved = []
        for title in sorted(set(was) | set(now)):
            old_mode, new_mode = was.get(title, "auto"), now.get(title, "auto")
            if old_mode != new_mode:
                moved.append(_moved(name(title), kit.e(modes.get(old_mode, str(old_mode))), kit.e(modes.get(new_mode, str(new_mode)))))
        if moved:
            parts.append(tx("Agent preferences changed: {changes}", changes=" ".join(moved)))
    return " ".join(parts) or tx("Agent preferences changed.")


def _publish(row: dict, ctx: Ctx) -> str:
    """A held finding published by hand. NO WRITER WRITES `publish` ANY MORE; the rows written before are history,
    named by where the finding landed — which lives on `reviews`, not on `actions`."""
    review_id, sep, seq = (row["target"] or "").rpartition("#")
    where = ctx.reviews.get(review_id) if sep else None
    if where and seq.isdigit():
        return tx("Held finding published: {repo} #{pr} · finding {seq}.", repo=kit.e(where[0]), pr=int(where[1]), seq=seq)
    return tx("Held finding published, in a review no longer on record.")


def _key_saved(row: dict, ctx: Ctx) -> str:
    """The account's own Anthropic key stored (`key_writes.keep`): by its last four characters, and the ones it replaced.
    READ WITH `in`, so a row that did not keep a tail is worded without one rather than as "None"."""
    before, after = row["before"] or {}, row["after"] or {}
    new = after["tail"] if "tail" in after else None
    old = before["tail"] if "tail" in before else None
    if new is None:
        return tx("Anthropic key saved.")
    if old is None:
        return tx("Anthropic key saved, ending in “{new}”.", new=kit.e(new))
    return tx("Anthropic key replaced: ending in “{new}” in place of “{old}”.", new=kit.e(new), old=kit.e(old))


def _key_removed(row: dict, ctx: Ctx) -> str:
    """The account's own Anthropic key deleted (`key_writes.forget`), by the last four characters it had."""
    before = row["before"] or {}
    if "tail" in before and before["tail"] is not None:
        return tx("Anthropic key removed, ending in “{old}”.", old=kit.e(before["tail"]))
    return tx("Anthropic key removed.")


def _rule_check_requested(row: dict, ctx: Ctx) -> str:
    """A rule check asked for by hand (`scan_writes.request_rule_check`), by the repository it is of."""
    return tx("Rule check requested for {repo}.", repo=kit.e(row["target"] or ""))


def _code_scan_requested(row: dict, ctx: Ctx) -> str:
    """A code scan asked for by hand or from the question box (`scan_writes.request_code_scan`), by its repository."""
    return tx("Code scan requested for {repo}.", repo=kit.e(row["target"] or ""))


def _code_finding_closed(row: dict, ctx: Ctx) -> str:
    """One issue of a code scan closed by a reader (`scan_writes.close_finding`), by its repository."""
    return tx("Code scan issue closed in {repo}.", repo=kit.e(row["target"] or ""))


def _code_finding_reopened(row: dict, ctx: Ctx) -> str:
    """A closed issue of a code scan opened again (`scan_writes.reopen_finding`), by its repository."""
    return tx("Code scan issue reopened in {repo}.", repo=kit.e(row["target"] or ""))


def _diary_backfill_requested(row: dict, ctx: Ctx) -> str:
    """A repository's history asked to be read (`diary_writes.request_history`): by a visit to today's Depo günlüğü, or the
    API's write. By its repository."""
    return tx("History read requested for {repo}.", repo=kit.e(row["target"] or ""))


def _question_asked(row: dict, ctx: Ctx) -> str:
    """A question asked of the question box (`ask_writes.ask`), by its repository. NEVER ITS TEXT, which the row does not
    hold."""
    return tx("Question asked about {repo}.", repo=kit.e(row["target"] or ""))


#: ONE SENTENCE PER KIND THE PRODUCT WRITES. `test_the_audit_page.py` holds the keys equal to `records.ACTIONS`.
SENTENCES: dict[str, Callable[[dict, Ctx], str]] = {
    "credit": _credit, "top_up": _top_up, "approve": _approve, "status": _status, "internal": _internal,
    "requeue": _requeue, "settings": _settings, "agents": _agents, "publish": _publish, "key_saved": _key_saved,
    "key_removed": _key_removed, "rule_check_requested": _rule_check_requested, "code_scan_requested": _code_scan_requested,
    "code_finding_closed": _code_finding_closed, "code_finding_reopened": _code_finding_reopened,
    "diary_backfill_requested": _diary_backfill_requested, "question_asked": _question_asked}


def sentence(row: dict, ctx: Ctx) -> str:
    """One action as ONE sentence, as markup with every value escaped (a level's words inside `<span data-recorded-setting>`). Never a raw
    kind: a kind with no sentence here is `unknown()`."""
    say = SENTENCES.get(row["action"])
    return say(row, ctx) if say is not None else unknown()


# --- the page -----------------------------------------------------------------------------------------------------------

def ceiling() -> int:
    """The most rows one page shows, however much `?n=` asks and the filter holds: `MAX_BATCHES` batches."""
    return BATCH * MAX_BATCHES


def shown_of(asked: str, total: int) -> int:
    """How many rows an address asks for: `BATCH` unless `?n=` names a positive number, and never more than the `total` the filter holds
    or the `ceiling()` (`admin_queue.shown_of`'s one reading)."""
    return admin_queue.shown_of(asked, min(total, ceiling()), batch=BATCH)


def resolve(asked_kind: str, asked_by: str, counts: dict) -> tuple[str, bool]:
    """`(kind, no_name)` the address asks for: the password filter wins over a kind (the chip row is one choice), and a kind the window
    holds no rows of — a typo, a kind from nowhere — reads as all, `""`. The same set the chips are drawn from, so a lit chip always exists."""
    if asked_by == BY_PASSWORD:
        return "", True
    return (asked_kind if asked_kind in counts["by_kind"] else ""), False


def total_of(counts: dict, kind: str, no_name: bool) -> int:
    """How many rows the filter holds in the window: the lit chip's own count."""
    if no_name:
        return counts["no_name"]
    return counts["by_kind"][kind] if kind else counts["total"]


def _chip_kinds(counts: dict) -> list[str]:
    """Every kind with rows: `KIND_ORDER`'s first, then the kinds this build does not know, in the order of their stored words."""
    held = counts["by_kind"]
    return [k for k in KIND_ORDER if k in held] + sorted(k for k in held if k not in KIND_ORDER)


def chips(counts: dict, *, kind: str, no_name: bool, base: str) -> str:
    """Tümü, a chip per kind that has rows (counted by SQL over the window), and "Parola ile" last. One choice: each chip's address
    carries only its own filter."""
    page = f"{base}/admin/actions"
    items = [(tx("All"), page, not kind and not no_name, counts["total"])]
    for k in _chip_kinds(counts):
        items.append((kind_word(k), f"{page}?kind={quote(k, safe='')}", k == kind and not no_name, counts["by_kind"][k]))
    items.append((tx("With password"), f"{page}?by={BY_PASSWORD}", no_name, counts["no_name"]))
    return kit.chips(items, label=tx("Kind of change"))


def _day_label(day: dt.date, now: dt.datetime) -> str:
    today = fmt.utc_day(now)
    if day == today:
        return tx("Today")
    if day == today - dt.timedelta(days=1):
        return tx("Yesterday")
    stamp = dt.datetime.combine(day, dt.time(), dt.timezone.utc)
    return language.day_month(stamp) if day.year == today.year else language.abs_date(stamp)


def _row(row: dict, logins: dict, ctx: Ctx, base: str) -> str:
    """One change: its sentence, the account (a link, or the bare id of one that left), the id and who, and at the right the kind and the
    UTC time."""
    iid = int(row["installation_id"])
    login = logins.get(iid)
    account = f'<a href="{kit.e(base)}/admin/i/{iid}">{kit.e(login)}</a> · ' if login else ""
    sub = f"{account}{iid} · {kit.e(actor(row))}"
    at = row["at"]
    stamp = (at.astimezone(dt.timezone.utc) if at.tzinfo else at).strftime("%H:%M")
    time = f'<span class="lrow-sub gec-time" title="{kit.e(stamp)} UTC">{stamp}<span class="sr"> UTC</span></span>'
    return kit.lrow(sentence(row, ctx), sub_html=sub, wrap=True, meta=kit.pill(kind_pill(row["action"])) + time)


def _tip() -> str:
    return tx("Times are in UTC, which is three hours behind Türkiye. A change made with the shared password carries no name. Not "
              "every change leaves a row here: the automatic approval and a change made on the command line are not recorded.")


def audit_page(*, rows: list, logins: dict, ctx: Ctx, counts: dict, kind: str, no_name: bool, shown: int, now: dt.datetime,
               base: str) -> str:
    """İşlem geçmişi, top to bottom: the title and its lede (window named, its (i) the times and the two doors), the chips, and the list
    card — grouped by UTC day, newest first, `shown` of the `rows` the route read. (Its head carried the window's balance movement,
    `counts["money_moved"]`, until every revenue view went: cleanup 8d of the own-key program.)
    `counts` is `records.action_counts`; `kind` is `""` for all."""
    lede = tx("The changes the operator and the customers made in the last {days} days.", days=fmt.number(AUDIT_DAYS))
    heading = (kit.h1(tx("Audit history")) + '<p class="lede">' + kit.e(lede) + " "
               + kit.info(_tip(), name=tx("What does this page list?")) + "</p>")
    lines, last = [], None
    for r in rows[:shown]:
        day = fmt.utc_day(r["at"])
        if day != last:
            lines.append(kit.group_head(_day_label(day, now)))
            last = day
        lines.append(_row(r, logins, ctx, base))
    if lines:
        total = total_of(counts, kind, no_name)
        page = f"{base}/admin/actions"
        keep = f"&by={BY_PASSWORD}" if no_name else f"&kind={quote(kind, safe='')}" if kind else ""
        body = ('<div class="list">' + "".join(lines) + "</div>"
                + kit.more(f"{page}?n={shown + BATCH}{keep}" if shown < min(total, ceiling()) else None, label=tx("Show more")))
    else:
        body = kit.empty(tx("No change was made with the shared password in the last {days} days.", days=fmt.number(AUDIT_DAYS))
                         if no_name else tx("Nothing has changed in the last {days} days.", days=fmt.number(AUDIT_DAYS)),
                         icon="scroll-text")
    head = kit.card_head(tx("Changes"))
    card = kit.card(body, head=head, kind="list")
    section = (f'<section class="sec" aria-label="{kit.e(tx("Changes"))}">'
               f'<div class="toolbar">{chips(counts, kind=kind, no_name=no_name, base=base)}</div>{card}</section>')
    return kit.page(ROUTE, kit.title_row(heading) + section)
