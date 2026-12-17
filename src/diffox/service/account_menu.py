"""The account menu, built once for both panels (premium panels S1, spec §4.3; `account-menu-spec.md`).

ONE MENU, THREE TRIGGERS: the open sidebar's, the collapsed rail's — both in the sidebar's foot, so the menu opens
from one corner in either state — and the phone bar's avatar. Each is an `<a href="#account-menu">`, so the menu
opens by address without script, and all three point at the one menu element. `build` returns the three triggers,
the menu and its keyboard script as already-rendered strings (`Menu`), and the frame (`ui.page`) only places them:
`ui` never imports this module, so the shell cannot grow a second idea of who may see what.

THE PERMISSION SECTION IS A PYTHON `if`. "Yetki" — the switch between a customer's console and the operator
surface — is written into the HTML for an operator and is absent, not hidden, from everybody else's
(`account-menu-spec.md`, requirement 2). Who is an operator is the caller's question, answered by
`login.is_operator` on the session's GitHub id; this module takes the answer and draws nothing else from it.

EVERY NAME FROM GITHUB IS TEXT. A login and an account name reach the menu's text, its `aria-label`, its tooltip
attribute and the glyph's letter, and each goes through `html.escape(str(v), quote=True)` — the call `ui.e` makes —
so a login written as markup is printed, not parsed.

THE MENU CLAIMS NO ROLE WITHOUT SCRIPT. `role="menu"`, `menuitem`, `menuitemradio` and `aria-checked` are added by
`SCRIPT`, which also carries the keyboard contract (COMPONENTS §7 "Account menu"); without it the menu is a plain
list of links, a `<details>` for Yasal and a sign-out form, and every one of them works — and the two theme buttons,
which only a script can make do anything, as the theme always was.

THE THEME IS A ROW OF THE MENU (the design of 2026-11-14): "Tema", and the two themes side by side. The frame's
`ui._THEME_SCRIPT` binds the buttons by `data-theme-set` and says which is in force; this module draws them and
gives them their place in the menu's keyboard order.

INSIDE AN ACCOUNT ITS FIRST ROW IS THE ACCOUNT'S SETTINGS (the design of 2026-11-14, slice 7): "Ayarlar" with what it holds
(`Places`), where the reader's own preferences and language stood — they are Ayarlar's Kişisel card now. Outside any
account, and on the operator's surface, there is no account's Ayarlar to open, so those two rows stay. A PERSON WITH TWO ACCOUNTS OR MORE is given one quiet row
under the account rows, "Tüm hesaplar", which asks the console for the list itself (`?i=` from inside an account, `list=1`
from outside one), as Hesaplarım did from the sidebar.

A LEAF MODULE: it imports `fmt`, `language`, `sprite` and `theme` (the theme control's table) and nothing of `ui`,
`console` or `panel`
(`test_the_account_menu.py`).
"""
from __future__ import annotations

import html
from typing import NamedTuple, Optional
from urllib.parse import quote

from diffox.comment.i18n import LANGUAGE_NAMES
from diffox.service import fmt, language, theme
from diffox.service.language import tx
from diffox.service.sprite import use


def _e(v) -> str:
    """Anything, as text that is text and not markup (attribute-safe): the call `ui.e` makes."""
    return html.escape(str(v), quote=True)


def role_label(meta: dict) -> str:
    """What an account is to the person, in one line: "Organizasyon · Yönetici", "Organizasyon · Üye (salt okunur)",
    "Kişisel hesap · Hesap sahibi". A kind or a role GitHub did not name in these words gives "" — a label the
    product cannot vouch for is left out rather than guessed."""
    if meta.get("type") == "Organization":
        if meta.get("role") == "admin":
            return f'{tx("Organization")} · {tx("Administrator")}'
        if meta.get("role") == "member":
            return f'{tx("Organization")} · {tx("Member (read-only)")}'
        return ""
    if meta.get("type") == "User":
        return f'{tx("Personal account")} · {tx("Account owner")}'
    return ""


def glyph_tone(installation_id: int) -> str:
    """The account glyph's colour step: `accent` for an odd id, `neutral` for an even one, so two accounts side by
    side rarely share one and the same account keeps its colour on every page."""
    return "accent" if installation_id % 2 else "neutral"


class Row(NamedTuple):
    """One account in the menu: its id, its GitHub login, its `role_label` and its attention line (or None)."""
    installation_id: int
    login: str
    label: str
    attention: Optional[str]


class Places(NamedTuple):
    """Where the utility row leads from inside an account on the console: its Ayarlar (`settings_href`). NO BALANCE ROW: the
    console has no page of money since step 6 of the own-key program (PR 3), and the row and its amount left with it
    (cleanup 8c)."""
    settings_href: str


class Menu(NamedTuple):
    """The menu, rendered: the sidebar foot's trigger, the rail's, the phone's, the menu element, and its script."""
    foot: str
    rail: str
    phone: str
    panel: str
    script: str


#: The menu's keyboard contract (COMPONENTS §7 "Account menu"), a module constant so a later CSP can hash it.
#: Enter or Space on a trigger opens the menu and focuses its first item; ArrowUp/ArrowDown wrap, Home/End jump;
#: ArrowRight, Enter or Space on Yasal opens its submenu and focuses its first link, ArrowLeft or Escape there closes
#: it and refocuses Yasal; Escape, Tab and the header's close link close the menu and refocus the trigger; a pointer
#: outside closes it. Arrows skip a row that is not drawn (the close link on a desk). It
#: marks the open menu `data-open` (the frame's sheet styles it) and adds the menu roles, which it alone claims.
#: A ROW OF RADIOS (`data-menu-radios`: Tema) becomes a group named by its own label, and each `data-radio` in it a
#: `menuitemradio` in the arrows' order — whose `aria-checked` is its owner's to say (`ui._THEME_SCRIPT`), not this
#: script's — and a click on one leaves the menu open: only a link that leads away closes it.
SCRIPT = (
    "(function(){var m=document.getElementById('account-menu');if(!m)return;"
    "var ts=[].slice.call(document.querySelectorAll('.acct-trigger')),by=null,"
    "sub=m.querySelector('details'),sm=sub&&sub.querySelector('summary'),sl=sub&&sub.querySelector('.submenu'),"
    "cx=m.querySelector('[data-menu-close]');"
    "m.setAttribute('role','menu');"
    "[].forEach.call(m.querySelectorAll('[data-menu-group]'),function(g){g.setAttribute('role','group');"
    "var h=g.querySelector('.menu-gh');if(h)g.setAttribute('aria-label',h.textContent);});"
    "[].forEach.call(m.querySelectorAll('.mi'),function(it){if(it.hasAttribute('data-radio')){"
    "it.setAttribute('role','menuitemradio');it.setAttribute('aria-checked',it.getAttribute('aria-current')==='true'?'true':'false');}"
    "else{it.setAttribute('role','menuitem');}});"
    "[].forEach.call(m.querySelectorAll('[data-menu-radios]'),function(g){var h=g.querySelector('.mi-text');"
    "g.setAttribute('role','group');if(h){g.setAttribute('aria-label',h.textContent);h.setAttribute('aria-hidden','true');}"
    "[].forEach.call(g.querySelectorAll('[data-radio]'),function(b){b.setAttribute('role','menuitemradio');});});"
    "if(sm){sm.setAttribute('aria-haspopup','menu');sm.setAttribute('aria-expanded','false');"
    "sub.addEventListener('toggle',function(){sm.setAttribute('aria-expanded',sub.open?'true':'false');});}"
    "if(sl)sl.setAttribute('role','menu');if(cx)cx.setAttribute('role','menuitem');"
    "function items(root){return[].slice.call(root.querySelectorAll('.mi,[data-menu-radios] [data-radio],[data-menu-close]'))"
    ".filter(function(it){"
    "return(root===sl||!sl||!sl.contains(it))&&it.getClientRects().length>0;});}"
    "function subOpen(f){if(!sub)return;sub.open=true;sm.setAttribute('aria-expanded','true');if(f){var a=items(sl);if(a[0])a[0].focus();}}"
    "function subClose(f){if(!sub||!sub.open)return;sub.open=false;sm.setAttribute('aria-expanded','false');if(f)sm.focus();}"
    "function open(t){by=t;m.setAttribute('data-open','');ts.forEach(function(x){x.setAttribute('aria-expanded',x===t?'true':'false');});"
    "var a=items(m).filter(function(it){return it!==cx;});if(a[0])a[0].focus();}"
    "function close(f){if(!by)return;var t=by;by=null;subClose(false);m.removeAttribute('data-open');t.setAttribute('aria-expanded','false');if(f)t.focus();}"
    "function toggle(t){if(by===t){close(true);}else{close(false);open(t);}}"
    "ts.forEach(function(t){t.addEventListener('click',function(e){e.preventDefault();toggle(t);});"
    "t.addEventListener('keydown',function(e){if(e.key===' '||e.key==='Enter'){e.preventDefault();toggle(t);}});});"
    "function move(list,e){var n=list.length,i=list.indexOf(document.activeElement);if(!n)return false;"
    "if(e.key==='ArrowDown'){list[(i+1)%n].focus();}else if(e.key==='ArrowUp'){list[(i<=0?n:i)-1].focus();}"
    "else if(e.key==='Home'){list[0].focus();}else if(e.key==='End'){list[n-1].focus();}else{return false;}"
    "e.preventDefault();return true;}"
    "m.addEventListener('keydown',function(e){var here=document.activeElement;"
    "if(e.key==='Tab'){e.preventDefault();close(true);return;}"
    "if(sl&&sl.contains(here)){if(move(items(sl),e))return;"
    "if(e.key==='ArrowLeft'||e.key==='Escape'){e.preventDefault();subClose(true);}return;}"
    "if(move(items(m),e)){if(document.activeElement!==sm)subClose(false);return;}"
    "if(e.key==='Escape'){e.preventDefault();close(true);}"
    "else if(here===sm&&(e.key==='ArrowRight'||e.key==='Enter'||e.key===' ')){e.preventDefault();subOpen(true);}});"
    "if(cx)cx.addEventListener('click',function(e){if(by){e.preventDefault();close(true);}});"
    "m.addEventListener('click',function(e){if(e.target.closest&&e.target.closest('a.mi'))close(false);});"
    "document.addEventListener('pointerdown',function(e){if(by&&!m.contains(e.target)&&!by.contains(e.target))close(false);});"
    "})();"
)

_SEP = '<div class="sepl" role="separator"></div>'


def _lead(inner: str) -> str:
    return f'<span class="mi-lead" aria-hidden="true">{inner}</span>'


def _external() -> str:
    """The ↗ an item that opens a new tab carries, and the words a screen reader hears instead of it."""
    return (f'<span class="ext" aria-hidden="true">{use("arrow-up-right", size=16)}</span>'
            f'<span class="sr">{_e(tx(" (opens in a new tab)"))}</span>')


def _tick() -> str:
    return f'<span class="ok" aria-hidden="true">{use("check", size=16)}</span>'


def _glyph(login: str, installation_id: int) -> str:
    return f'<span class="av av-sq {glyph_tone(installation_id)}" aria-hidden="true">{_e(login[:1].upper())}</span>'


def _fox() -> str:
    return '<span class="av av-sq fox" aria-hidden="true"></span>'


def _current(on: bool) -> str:
    return ' aria-current="true"' if on else ""


def _account_row(base: str, row: Row, current_id: Optional[int]) -> str:
    """One account. A ROW THAT SWITCHES SAYS SO: every row but the current account's carries `?done=switched`, the one
    key `flash.TABLE` has for it, so the page it opens confirms the switch (`flash`); the current row is no switch."""
    attention = f'<span class="mi-attn">{_e(row.attention)}</span>' if row.attention else ""
    here = row.installation_id == current_id
    return (f'<a href="{_e(base)}/console/i/{int(row.installation_id)}{"" if here else "?done=switched"}" '
            f'data-menu-item="account" class="mi mi-2" data-radio'
            f'{_current(here)}>{_glyph(row.login, row.installation_id)}'
            f'<span class="mi-text"><span class="mi-name">{_e(row.login)}</span><span class="mi-sub">{_e(row.label)}</span>'
            f'{attention}</span>{_tick()}</a>')


def _aside(text: str) -> str:
    """A row's small line at its right (the design's `.menu-i small`): muted, on the row's own line."""
    return f'<span class="mi-aside">{_e(text)}</span>'


def _all_accounts(base: str, accounts: list[Row], current_id: Optional[int]) -> str:
    """"Tüm hesaplar", the quiet row under the account rows of a person GitHub lists two accounts or more for: the console's
    list of them all, with how many there are. IT ASKS FOR THE LIST ITSELF, as Hesaplarım's row did (`console._nav`): from
    inside an account by that account (`?i=`), from outside one by `list=1` — a bare `/console` is the door, which opens on
    the account used last. `""` for one account, whose own row is the way to it."""
    if len(accounts) < 2:
        return ""
    asked = f"i={int(current_id)}" if current_id is not None else "list=1"
    n = len(accounts)
    words = tx("{n} accounts", n=fmt.number(n))
    return (f'<a href="{_e(base)}/console?{asked}" data-menu-item="all-accounts" class="mi">{_lead(use("layers"))}'
            f'<span class="mi-text">{_e(tx("All accounts"))}</span><span class="mi-aside" aria-hidden="true">'
            f'{_e(fmt.number(n))}</span><span class="sr">, {_e(words)}</span></a>')


def _accounts(*, base: str, accounts: list[Row], current_id: Optional[int], install_url: Optional[str],
              surface: str) -> str:
    """The Hesaplar group: one row per account on the console, and "Tüm hesaplar" under them for two or more
    (`_all_accounts`); on the operator surface the one row back to them.

    THE INSTALL ROW OUTLIVES THE ACCOUNT ROWS: a person GitHub lists no account for — the
    zero-account page, the 503 page — is the one who needs it most, so with a link it stays and only the rows and
    their Hesaplar heading go; with no rows and no link there is no group."""
    if surface == "admin":
        # THE LIST ITSELF, NOT THE CONSOLE'S DOOR: a bare `/console` opens on the account used last, so
        # the row back to the accounts asks for the list by name, as the console's own "Tüm hesaplar" does.
        rows = (f'<a href="{_e(base)}/console?list=1" data-menu-item="my-accounts" class="mi">{_lead(use("layers"))}'
                f'<span class="mi-text">{_e(language.t("nav.your_installations"))}</span></a>')
    else:
        rows = "".join(_account_row(base, row, current_id) for row in accounts) + _all_accounts(base, accounts, current_id)
    install = (f'<a href="{_e(install_url)}" data-menu-item="install" class="mi" target="_blank" rel="noopener">'
               f'{_lead(use("plus"))}<span class="mi-text">{_e(tx("Install on another account"))}</span>{_external()}</a>'
               if install_url else "")
    if not rows and not install:
        return ""
    heading = f'<div class="menu-gh" aria-hidden="true">{_e(tx("Accounts"))}</div>' if rows else ""
    return f'<div class="menu-group" data-menu-group="accounts">{heading}{rows}{install}</div>'


def _permission(base: str, *, on: bool) -> str:
    """Yetki: the one way between the console and the operator surface. A link to `/admin` and nothing else —
    `panel._guard` keeps every `/admin` request's authority where it was (`account-menu-spec.md`, requirement 3)."""
    return (f'{_SEP}<div class="menu-group" data-menu-group="permission"><div class="menu-gh" aria-hidden="true">'
            f'{_e(tx("Permission"))}</div>'
            f'<a href="{_e(base)}/admin" data-menu-item="permission" class="mi mi-2" data-radio{_current(on)}>'
            f'<span class="av av-sq neutral" aria-hidden="true">{use("shield-check", size=16)}</span>'
            f'<span class="mi-text"><span class="mi-name">{_e(tx("Operations"))}</span>'
            f'<span class="mi-sub">{_e(tx("Platform operator"))}</span></span>{_tick()}</a></div>')


def _places(places: Places) -> str:
    """Ayarlar, the first utility row inside an account: a link to the account's own page, with what it holds as its small
    line at its right."""
    return (f'<a href="{_e(places.settings_href)}" data-menu-item="settings" class="mi">{_lead(use("settings"))}'
            f'<span class="mi-text">{_e(language.t("nav.settings"))}</span>{_aside(tx("repositories, review, language"))}</a>')


def _theme() -> str:
    """Tema: the themes of `theme.THEMES` side by side, each a button that sets its own (`theme.sets`, which
    `ui._THEME_SCRIPT` binds). The row is no menu item itself: with a script it is a group named "Tema" holding two
    radios (`SCRIPT`), and without one a label beside two buttons. Its icon is the theme in force — the sun on
    light, the moon on dark — as the front door's button draws it; `ui.css` picks one from the root's `data-theme`."""
    icon = f'<span class="ic-light">{use("sun")}</span><span class="ic-dark">{use("moon")}</span>'
    parts = theme.buttons(lambda key: _e(language.t(key)), more="data-radio")
    return (f'<div class="mi-row" data-menu-item="theme" data-menu-radios>{_lead(icon)}'
            f'<span class="mi-text">{_e(language.t("theme.label"))}</span><span class="mi-seg">{parts}</span></div>')


#: THE SITE'S PAGES THE CLOSING ROWS CAN LINK, by English address: the home page is diffox.ai ↗'s, the guide is Yardım,
#: and the other three are Yasal's. A server links the ones its site serves (`site_plugin.menu_pages`), and a server with
#: no site none of them: its own short home page answers `/` alone, in English, so a row leading to the reader's
#: language root would be a dead link, and a row named diffox.ai would name a site that server does not serve.
SITE_PAGES: frozenset[str] = frozenset({"/", "/help", "/privacy", "/terms", "/pricing"})


def _closing_rows(base: str, site_pages: "frozenset[str] | set[str]" = frozenset()) -> str:
    """Tema, Yardım ↗, Yasal › (a `<details>`, so it opens without script) and diffox.ai ↗ — the rows every menu ends
    on, in that order: the theme is in the menu of whoever is signed in, by whichever door, because one builder
    writes it for both. Yardım is drawn when the site serves `/help`, Yasal when it serves one of its three
    documents, holding those it serves, and diffox.ai ↗ when it serves `/` (`site_pages`)."""
    code = language.current()
    legal = "".join(
        f'<a href="{_e(base)}{_e(language.address(path, code))}" class="mi" target="_blank" rel="noopener">'
        f'<span class="mi-text">{_e(name)}</span>{_external()}</a>'
        for path, name in (("/privacy", language.t("foot.privacy")), ("/terms", tx("Terms of use")),
                           # THE FOOTER'S WORD FOR THE PAGE, READ FROM THE FOOTER'S KEY ("Ücret"): it was a
                           # word of its own ("Fiyatlandırma") until the page stopped stating a price.
                           ("/pricing", language.t("foot.pricing")))
        if path in site_pages)
    help_row = (f'<a href="{_e(base)}{_e(language.address("/help", code))}" data-menu-item="help" class="mi" target="_blank" '
                f'rel="noopener">{_lead(use("circle-help"))}<span class="mi-text">{_e(language.t("foot.help"))}</span>'
                f'{_external()}</a>' if "/help" in site_pages else "")
    legal_row = (f'<details class="mi-more"><summary class="mi" data-menu-item="legal">{_lead(use("scale"))}'
                 f'<span class="mi-text">{_e(tx("Legal"))}</span>'
                 f'<span class="more" aria-hidden="true">{use("chevron-right", size=16)}</span></summary>'
                 f'<div class="submenu">{legal}</div></details>' if legal else "")
    home_row = (f'{_SEP}<a href="{_e(base)}{_e(language.address("/", code))}" data-menu-item="home" class="mi mi-2" '
                f'target="_blank" rel="noopener"><span class="mi-lead" aria-hidden="true"><span class="fox"></span></span>'
                f'<span class="mi-text"><span class="mi-name">{_e(tx("Go to diffox.ai"))}</span>'
                f'<span class="mi-sub">{_e(tx("home page"))}</span></span>{_external()}</a>' if "/" in site_pages else "")
    return f'{_theme()}{help_row}{legal_row}{home_row}'


def _panel(who: str, header: str, inner: str) -> str:
    """The one menu element. Its end marker is fixed, so a test can cut the menu out of a page.

    ITS HEADER CARRIES A CLOSE LINK TO `#` (`proto/index.html`'s sheet ×): a menu opened by its address, without a
    script, shuts by the address too, as the drawer does; with a script `SCRIPT` closes it in place. The sheet shows it
    always, a desk only when the address opened the menu (`ui.css`)."""
    close = (f'<a class="menu-x" href="#" data-menu-close aria-label="{_e(tx("Close menu"))}">'
             f'{use("x")}</a>')
    return (f'<div class="acct-menu" id="account-menu" aria-label="{_e(tx("Account menu: {who}", who=who))}">'
            f'<div class="menu-top"><div class="menu-h" aria-hidden="true">{_e(header)}</div>{close}</div>'
            f'{inner}</div><!--/account-menu-->')


def _triggers(*, who: str, account: str, glyph: str, low: bool, low_said: Optional[str] = None) -> tuple[str, str, str]:
    """The foot's, the rail's and the phone's trigger, each a link to the menu so it opens by address without script.
    The dot rides the two that show no words beside them: the rail's and the phone's.

    THE DOT'S WORDS ARE IN THE NAME OF THE TRIGGER THAT CARRIES IT. A trigger is named by its `aria-label`, which takes
    the place of the link's content in what a screen reader announces, so "balance low" written only inside the dot
    was never heard (Chrome's accessibility tree, S1 Tasks 17-18 review). `low_said` is what the dot is about when it is
    not the balance — "anahtar eklenmedi" (step 6, PR 3), the console's words —, and `None` is the balance's own "bakiye
    azaldı"."""
    name = tx("{who} · {account}, account menu", who=who, account=account)
    said = low_said if low_said is not None else tx("balance low")

    def attrs(label: str, cls: str = "acct-trigger") -> str:
        return (f'class="{cls}" href="#account-menu" aria-haspopup="menu" aria-expanded="false" '
                f'aria-controls="account-menu" aria-label="{_e(label)}" data-tip="{_e(who)} · {_e(account)}"')
    person = f'<span class="av av-round" aria-hidden="true">{_e(who[:1].upper())}</span>'
    dot = f'<span class="dot"><span class="sr">{_e(said)}</span></span>' if low else ""
    dotted = f'{name}, {said}' if low else name
    foot = (f'<a {attrs(name)} data-trigger="foot">{glyph}<span class="lbl"><b>{_e(who)}</b>'
            f'<small>{_e(account)}</small></span>{use("chevrons-up-down", size=16)}</a>')
    # THE RAIL'S IS THE SAME GLYPH ALONE, drawn in the foot's place where the labels are gone (`ui.css`). The phone's is
    # the person's round initial, an icon button shown on a phone alone: there the sidebar is a drawer, out of sight.
    return (foot, f'<a {attrs(dotted)} data-trigger="rail">{glyph}{dot}</a>',
            f'<a {attrs(dotted, "ib phone-only acct-trigger")} data-trigger="phone">{person}{dot}</a>')


def build(*, base: str, login: str, accounts: list[Row], current_id: Optional[int], install_url: Optional[str],
          operator: bool, surface: str, prefs_href: str, low: bool = False, places: Optional[Places] = None,
          low_said: Optional[str] = None, site_pages: "frozenset[str] | set[str]" = frozenset()) -> Menu:
    """The menu a GitHub session sees, on the console (`surface="console"`) or the operator surface (`"admin"`).

    In order: the header "<login> · GitHub ile"; Hesaplar (one row per account, the current one ticked, "Tüm hesaplar"
    for two or more, and the install row when there is a link — on the operator surface one row back to the accounts
    instead); Yetki for an operator alone, ticked on the operator surface; then, INSIDE AN ACCOUNT (`places`, which the
    console hands in there and nowhere else), Ayarlar — and OUTSIDE ONE (`places` is `None`: the
    zero-account page, the 503 page, the list, the operator's surface) Kişisel tercihler and Dil (`prefs_href`) —; Tema,
    Yardım ↗, Yasal ›, diffox.ai ↗; and Çıkış yap. With no account on the console the account rows and their Hesaplar
    heading are absent, the install row stays when there is a link, and the rest stays. `low` draws the triggers' dot and
    `low_said` is its words when it is not about the balance (`_triggers`). `site_pages` are the site's pages Yardım and
    Yasal link (`_closing_rows`): the server hands in what its site serves."""
    current = next((row for row in accounts if row.installation_id == current_id), None)
    if surface == "admin":
        account, glyph = tx("Operations"), _fox()
    elif current is not None:
        account, glyph = current.login, _glyph(current.login, current.installation_id)
    else:
        account, glyph = language.t("nav.your_installations"), _glyph(login, 0)
    inner = _accounts(base=base, accounts=accounts, current_id=current_id, install_url=install_url, surface=surface)
    if operator:
        inner += _permission(base, on=surface == "admin")
    name = LANGUAGE_NAMES[language.current()]
    own = (_places(places) if places is not None else
           f'<a href="{_e(prefs_href)}" data-menu-item="prefs" class="mi">{_lead(use("user"))}'
           f'<span class="mi-text">{_e(language.t("view.preferences"))}</span></a>'
           f'<a href="{_e(prefs_href)}#language" data-menu-item="language" class="mi">{_lead(use("languages"))}'
           f'<span class="mi-text">{_e(tx("Language · {name}", name=name))}</span></a>')
    inner += (f'{_SEP}<div class="menu-group" data-menu-group="utility">{own}'
              f'{_closing_rows(base, site_pages)}</div>'
              f'{_SEP}<div class="menu-group" data-menu-group="session"><form method="post" action="{_e(base)}/logout">'
              f'<button type="submit" class="mi" data-menu-item="sign-out">{_lead(use("log-out"))}'
              f'<span class="mi-text">{_e(language.t("shell.sign_out"))}</span></button></form></div>')
    foot, rail, phone = _triggers(who=login, account=account, glyph=glyph, low=low, low_said=low_said)
    panel = _panel(login, f"{login} · {language.t('shell.via_github')}", inner)
    return Menu(foot=foot, rail=rail, phone=phone, panel=panel, script=SCRIPT)


def password_door(*, base: str, next_path: str, site_pages: "frozenset[str] | set[str]" = frozenset()) -> Menu:
    """The menu of the operator signed in with the password: no GitHub identity, so no accounts, no permission
    switch, no personal preferences and no sign-out form — the header "admin · parola ile", the six languages
    through the language door back to `next_path`, Tema, Yardım ↗, Yasal › and diffox.ai ↗. Nothing else. Yardım
    and Yasal as `build` draws them, for the `site_pages` the server's site serves."""
    code = language.current()
    target = _e(quote(next_path, safe="/"))
    languages = "".join(
        f'<a href="{_e(base)}/lang/{lang}?next={target}" data-menu-item="lang" class="mi" lang="{lang}" hreflang="{lang}"'
        f'{_current(lang == code)}><span class="mi-text">{_e(LANGUAGE_NAMES[lang])}</span></a>'
        for lang in language.AVAILABLE)
    inner = (f'<div class="menu-group" data-menu-group="utility"><div class="menu-gh" aria-hidden="true">'
             f'{_e(language.t("lang.label"))}</div>{languages}{_SEP}{_closing_rows(base, site_pages)}</div>')
    foot, rail, phone = _triggers(who="admin", account=tx("Operations"), glyph=_fox(), low=False)
    return Menu(foot=foot, rail=rail, phone=phone, panel=_panel("admin", tx("admin · with the password"), inner),
                script=SCRIPT)
