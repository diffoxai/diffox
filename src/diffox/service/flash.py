"""One flash for both panels (premium panels S1, Task 19; spec §4.3, D20 narrowed to the account switch).

A FLASH IS A KEY OF ONE FIXED TABLE, NEVER FREE TEXT. A writer that wants the next page to confirm something sends the
reader to it with `done=<key>`, and the page draws the sentence this module has for that key; any other value draws
nothing, so the address can never make a panel print words of its own. A key joins `TABLE` in the slice whose writer
redirects with it (S2's settings errors bring the first `bad` notice).

THE ONE KEY S1 WRITES IS `switched`: the account menu's rows that are not the current account carry it
(`account_menu.build`), and the page they open names the account it stands in — "<hesap> hesabına geçildi". It is
the account the page RENDERS that is named, read from GitHub's list, not from the address. The operator surface
names no account, so it passes none and draws nothing. There is no "Operasyon açıldı": that toast would need a
query string on the Yetki link or a render that reads the hat cookie, and §4.3 forbids both (requirement 6).

THE SETTINGS WRITERS redirect with the key of what they stored (`console_settings.SAVED_WHAT`): `saved-product` and
`saved-lang` are one toast, "Setting saved: …", each naming the value the PAGE read back, and
`saved-limits` says only that the ceilings were stored — the page that read them hands a marker, so a copied link says
nothing anywhere else. `limits-invalid` is a `field`: the sentence under the ceiling boxes a refused post named (`bad=` in
the address, each of `console_settings.CEILINGS`' own tokens), drawn by that page and no other. `not-saved` is `bad`: a
refusal is not a toast that fades but the page's one notice (`kit.bad_notice`), and the shell draws toasts alone. The
operator's Ayarlar tab is their writer since the console this server drew left (2026-12-11); the customer's settings are
written through the console's API, which says its own words.

S4'S "YENİDEN DENE" (Task 6) is the operator's first writer here: `requeued` and `requeue-queued` are toasts — the delivery
went back in the queue, or it was already there (a second press, a stale tab) — and `requeue-refused` is `bad`, İş kuyruğu's
one notice (`kit.bad_notice`, the one copy every page draws). It is `queue.requeue`'s refusal, which is four things
(`queue._REQUEUE`): the state moved on from `failed`, the body is no longer kept, the delivery names no installation, or its
kind is one the queue does not put back (`states.NOT_REQUEUED_KINDS`, a repo-diary backfill chunk, which runs again only when
the diary branch moves). The sentence names three of them — the state, the body and the diary job — and leaves out the
third, a delivery that names no installation: `admin_queue.requeue_form` draws no button for it (nor for the diary job),
so it reaches only a hand-made POST.

S4'S ONAYLA (Task 11) redirects with `approved` and the account's id (`i=`); the page draws the toast, naming the account,
only when that account has an `approve` row (`panel._approved_said`): a key in the address alone names no account, so it
draws nothing. `approve-stale` is `bad`, the list's one notice: the account no longer waited (another hand, the gate, a
stale tab), so nothing was written. THE TOAST NAMES NO MONEY (cleanup 8b of the own-key program): no admission gives a credit,
so the variants that named the signup credit or the operator's amount, the dialog's amount refusals, and Kredi ekle's toast
and refusals (Task 12) left with it.

S4'S AYARLAR (Task 18) is the operator's settings tab, and its writers answer where they were pressed. `saved-internal` is the
one toast of `saved` (the value is the page's: Dahili hesap açık or kapalı, read from how Growth counts the account). `stopped`,
`restarted` and `set-pending` are toasts that name the account, and `status-gone` is `bad`: the installation GitHub uninstalled
cannot be allowed (`records.InstallationGone`), said as the page's one notice. EACH IS DRAWN ONLY FOR A `value` THE OPERATOR'S
PAGE HANDS IN — and the page hands it only while the stored standing is what the key claims
(`admin_account.standing_said`), so a link carrying `done=stopped` for an account that runs says nothing.

THE OPERATOR'S KEYS ARE A TABLE OF THEIR OWN (Task 19b): `OPERATOR_TABLE`, and `OPERATOR_KEYS` derived from it. The Task 18
review found that `approved-taken`, gated on the account alone, still drew on the customer's console of that day, which passed
`account=` on every page — the same shape the standing keys had been closed for, one key at a time. THE CLASS IS CLOSED AT THE
ONE DOOR: `message` returns nothing for a key of that table unless the caller passes `operator=True`, which only the operator's
pages do. The `value` gates above stay as the second lock, the page's own read of the record. `stop-unnamed` is a
`field`: the line under the name typed in the stop dialog, which the address opens again (`#stop`), and which no console page draws;
what was typed rides back cut at `TYPED_CHARS`.
`status-changed` is `bad`, the page's one notice: a "Yeniden başlat" drawn for a paused account found it in another standing and
the writer moved nothing (`records.StandingChanged`); it names the account the page hands in.

THE KEYS ONLY THE CONSOLE THIS SERVER DREW WROTE LEFT WITH IT (2026-12-11): its questions', its security checks' and its code
scan's refusals, a code finding closed or opened again, Depolar's repository and branch refusals, and the Anthropic key card's
toasts and refusals. The console's API answers each of those as a problem document of its own, and the console words it.

THE TOAST IS MARKUP, DRAWN ON THE SERVER, and it goes by CSS alone (`ui.css`'s `.toast`), so it works without a
script. `SCRIPT` only takes `done` back out of the address bar, so a reload or a copied link does not say it again.

A LEAF MODULE: it imports `language` and nothing of `ui`, `console` or `panel` (`test_the_flash.py`).
"""
from __future__ import annotations

import html
from typing import NamedTuple, Optional

from diffox.service.language import tx

#: Every key a panel draws, and the kind of flash it is. Nothing outside this table is ever drawn. A `toast` is the
#: shell's (`render`); a `bad` one is the page's one notice (`kit.bad_notice`); a `field` one is the line under the
#: control that was refused (premium panels S3, Task 6), drawn by the page that owns the control and by no other — so a
#: refused value is one sentence, beside the control it came from, and not also a notice behind it.
CUSTOMER_TABLE: dict[str, str] = {"switched": "toast",
                                  "saved-product": "toast", "saved-lang": "toast",
                                  "saved-limits": "toast",
                                  "not-saved": "bad",
                                  "limits-invalid": "field"}

#: THE OPERATOR'S KEYS: sentences about an account that only an operator's page may say (Task 19b, item 21). `message` draws
#: none of them unless the caller says it is an operator page (`operator=True`), so no other page that hands an account can
#: print one from a crafted address. A key joins THIS table when its writer is
#: the operator's (requeue, Onayla, Ayarlar' standing writers), and `OPERATOR_KEYS` is derived from it, so a test walks the set
#: and a new key is covered the day it is added.
OPERATOR_TABLE: dict[str, str] = {"requeued": "toast", "requeue-queued": "toast", "requeue-refused": "bad",
                                  "approved": "toast", "approve-stale": "bad",
                                  "saved-internal": "toast", "stopped": "toast", "restarted": "toast",
                                  "set-pending": "toast", "stop-unnamed": "field", "status-gone": "bad",
                                  "status-changed": "bad"}
OPERATOR_KEYS = frozenset(OPERATOR_TABLE)

TABLE: dict[str, str] = {**CUSTOMER_TABLE, **OPERATOR_TABLE}

#: HOW MUCH OF A REFUSED FIELD'S TEXT RIDES THE ADDRESS BACK to its dialog (the stop dialog's name; Task 12's review, for the
#: amounts Onayla and Kredi ekle once took): what a person types is a few characters; a paste is cut here — and still escaped
#: where it is drawn — so a refusal's `Location` stays an address and not a copy of whatever was pasted.
TYPED_CHARS = 32

#: THE KEYS THAT SAY "SETTING SAVED: <what the page read back>": the account's product and language, and whether Growth
#: counts it as internal.
SAVED_VALUE = ("saved-product", "saved-lang", "saved-internal")


class Flash(NamedTuple):
    """A flash to draw: its kind (`TABLE`'s value) and its sentence, already in the reader's language."""
    kind: str
    text: str


#: Takes `done`, and only `done`, out of the address bar once the page has drawn it — a module constant, so a later CSP
#: can hash it. Inside `try`: an old browser without `URL` keeps the address as it was, and the page as drawn.
SCRIPT = ("try{var u=new URL(window.location.href);if(u.searchParams.has('done')){u.searchParams.delete('done');"
          "history.replaceState(history.state,'',u.pathname+u.search+u.hash);}}catch(e){}")


def read(request) -> Optional[str]:
    """The request's `done` value if it is a key of `TABLE`, else `None`: what the address says is never echoed."""
    value = request.query_params.get("done")
    return value if value in TABLE else None


def message(key: Optional[str], *, account: Optional[str] = None, value: Optional[str] = None,
            operator: bool = False) -> Optional[Flash]:
    """The flash `key` draws on a page standing in `account` (its GitHub login), or `None`. `switched` names the
    account, so a page that stands in none — the accounts list, the operator surface — draws nothing for it. A key of
    `SAVED_VALUE` names `value`, what the page itself stored, so a page that hands none draws nothing for it.

    `operator` IS THE OPERATOR'S PAGES' ALONE (Task 19b): a key of `OPERATOR_KEYS` draws for no caller that does not say it is
    one, whatever else it hands. The console of that day handed the account on every page, so before this gate
    `?done=approved-taken` printed an operator's sentence about the account to the customer it was about, and `?done=requeued`
    and `?done=stop-unnamed` drew on it from the key alone. The gate is a keyword and not a `value` because some of the keys quote nothing a
    page could hand (a requeue, a refused name); a test walks the set (`test_the_flash.py`)."""
    if key in OPERATOR_KEYS and not operator:
        return None
    if key == "switched":
        return Flash(TABLE[key], tx("Switched to {account}", account=account)) if account else None
    if key in SAVED_VALUE:
        return Flash(TABLE[key], tx("Setting saved: {value}", value=value)) if value else None
    if key == "saved-limits":
        return Flash(TABLE[key], tx("Limits saved")) if value else None
    if key == "not-saved":
        return Flash(TABLE[key], tx("The setting was not saved. Reload the page and try again."))
    if key == "limits-invalid":
        return Flash(TABLE[key], tx("Enter a number of 1 or more."))
    if key == "requeued":
        return Flash(TABLE[key], tx("Delivery put back in the queue"))
    if key == "requeue-queued":
        return Flash(TABLE[key], tx("The delivery is already in the queue"))
    if key == "requeue-refused":
        return Flash(TABLE[key], tx("This delivery cannot be tried again: its state has changed, its body is no "
                                    "longer kept, or it is a diary history job, which runs again only when the "
                                    "repository's diary branch moves."))
    # ONAYLA'S OUTCOMES (premium panels S4, Task 11): the account is the PAGE'S, handed in only when the account has an
    # `approve` row — so the address alone draws neither. No credit is offered, so the toast names none (cleanup 8b).
    if key == "approved":
        return Flash(TABLE[key], tx("{account} approved", account=account)) if account else None
    if key == "approve-stale":
        return Flash(TABLE[key], tx("{account} is no longer waiting for approval; nothing changed.",
                                    account=account)) if account else None
    # AYARLAR'S STANDING WRITERS (premium panels S4, Task 18): the account AND a `value` are the PAGE'S — the operator's page
    # hands both only while the account's standing is what the key claims (`admin_account.standing_said`), so the address
    # alone names nothing.
    if key == "stopped":
        return Flash(TABLE[key], tx("Reviews stopped for {account}", account=account)) if account and value else None
    if key == "restarted":
        return Flash(TABLE[key], tx("Reviews restarted for {account}", account=account)) if account and value else None
    if key == "set-pending":
        return (Flash(TABLE[key], tx("{account} put back to waiting for approval", account=account))
                if account and value else None)
    if key == "stop-unnamed":
        # THE ROUTE'S OWN SENTENCE, translated (`panel._set_status`'s plain-text 400, which a POST without `back` still gets):
        # the rename is named because the page and the gate read `account_login` at two different moments on purpose.
        return Flash(TABLE[key], tx("Blocking asks for the account's own name, and the name typed did not match. Nothing "
                                    "changed. If the account was renamed since this page was drawn, reload it and use "
                                    "the new name."))
    if key == "status-gone":
        return Flash(TABLE[key], tx("This installation was removed; reviews cannot be restarted.")) if value else None
    # A STALE "YENİDEN BAŞLAT" (final review M4): the writer found the row in another standing than the form was drawn for and
    # moved nothing. The account is the PAGE'S; the sentence does not say what the row is now, which the page beside it does.
    if key == "status-changed":
        return Flash(TABLE[key], tx("The standing of {account} changed since this page was drawn; nothing changed.",
                                    account=account)) if account else None
    return None


def render(f: Flash) -> str:
    """The toast and its address-bar tidy. The sentence is text: the account's login reaches it from GitHub, so it is
    escaped as `ui.e` escapes (Review Focus 3)."""
    return f'<div class="toast" role="status">{html.escape(str(f.text), quote=True)}</div><script>{SCRIPT}</script>'
