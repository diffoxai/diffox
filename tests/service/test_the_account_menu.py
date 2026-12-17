"""The account menu (premium panels S1, spec §4.3; `account-menu-spec.md`): one function builds it for both panels.

Pure functions, no database: `account_menu.build` and `password_door` return already-rendered strings, and these
tests read the markup contract the frame and the later tests cut out — the groups, the items, the current row, the
permission section an operator alone is given, and every name from GitHub kept as text.
"""
from __future__ import annotations

import ast
import re
from importlib import resources

import pytest

from diffox.service import account_menu, language

ROW_ACME = account_menu.Row(42, "acme", "Organization · Administrator", None)
ROW_BETA = account_menu.Row(43, "beta", "Organization · Member (read-only)", "balance ~3 days")


def _menu(**kw):
    args = dict(base="/p", login="mina", accounts=[ROW_ACME, ROW_BETA], current_id=42,
                install_url="https://github.com/apps/x/installations/new", operator=False, surface="console",
                prefs_href="/p/console/i/42?tab=settings&view=prefs",
                # THE MENU OF A SERVER WITH THE SITE INSTALLED, as diffox.ai's is: the default links no site page.
                site_pages=account_menu.SITE_PAGES)
    return account_menu.build(**{**args, **kw})


def test_yetki_is_drawn_only_for_an_operator():
    for surface in ("console", "admin"):
        html = "".join(_menu(surface=surface))
        assert 'data-menu-group="permission"' not in html
        for code in language.AVAILABLE:
            with language.speaking(code):
                assert language.tx("Permission") not in html
        op = "".join(_menu(surface=surface, operator=True))
        assert op.count('data-menu-group="permission"') == 1                    # positive control
        assert re.search(r'<a href="/p/admin" data-menu-item="permission"', op)
        group = op.split('data-menu-group="permission"', 1)[1].split("data-menu-group=", 1)[0]
        assert "<form" not in group and "/p/admin?" not in group


def test_the_tick_follows_the_surface_and_the_current_account():
    con = _menu(operator=True).panel
    assert re.search(r'href="/p/console/i/42"[^>]*aria-current="true"', con)
    assert 'data-menu-item="permission" aria-current' not in con
    adm = _menu(operator=True, surface="admin").panel
    assert re.search(r'data-menu-item="permission"[^>]*aria-current="true"', adm)
    assert 'data-menu-item="account"' not in adm and 'data-menu-item="my-accounts"' in adm


def test_account_rows_go_to_their_console_page_and_nowhere_else():
    """A ROW THAT SWITCHES SAYS SO (`flash`, Task 19): every row but the current account's carries `?done=switched`, so
    the page it opens confirms the switch; the current row carries nothing, because reopening it is no switch."""
    hrefs = re.findall(r'<a href="([^"]+)" data-menu-item="account"', _menu(operator=True).panel)
    assert len(hrefs) == 2 and all(re.fullmatch(r"/p/console/i/\d+(\?done=switched)?", h) for h in hrefs)
    assert hrefs == ["/p/console/i/42", "/p/console/i/43?done=switched"], "the current row has no done"


def test_an_account_row_carries_its_attention_line_only_when_it_has_one():
    panel = _menu().panel
    beta = re.search(r'href="/p/console/i/43[?"][^>]*data-menu-item="account".*?</a>', panel, re.S).group(0)
    acme = re.search(r'href="/p/console/i/42[?"][^>]*data-menu-item="account".*?</a>', panel, re.S).group(0)
    assert '<span class="mi-attn">balance ~3 days</span>' in beta and "mi-attn" not in acme


def test_the_password_door_has_exactly_its_rows():
    with language.speaking("tr"):
        door = account_menu.password_door(base="/p", next_path="/admin", site_pages=account_menu.SITE_PAGES).panel
    assert "admin · parola ile" in door
    assert re.findall(r'href="/p/lang/([a-z]{2})\?next=', door) == list(language.AVAILABLE)
    for absent in ('data-menu-group="accounts"', 'data-menu-group="permission"', 'data-menu-item="prefs"', "<form"):
        assert absent not in door, absent
    github = _menu(operator=True, surface="admin").panel                       # positive control
    assert all(p in github for p in ('data-menu-group="permission"', 'data-menu-item="prefs"', 'action="/p/logout"'))


def test_the_install_row_is_absent_without_a_link():
    assert 'data-menu-item="install"' in _menu().panel
    assert 'data-menu-item="install"' not in _menu(install_url=None).panel


@pytest.mark.parametrize("meta,tr", [({"type": "Organization", "role": "admin"}, "Organizasyon · Yönetici"),
                                     ({"type": "Organization", "role": "member"}, "Organizasyon · Üye (salt okunur)"),
                                     ({"type": "User"}, "Kişisel hesap · Hesap sahibi"), ({"type": "Enterprise"}, "")])
def test_one_role_label_for_three_kinds(meta, tr):
    with language.speaking("tr"):
        assert account_menu.role_label(meta) == tr


def test_names_from_github_stay_text_everywhere_the_menu_puts_them():          # Review Focus 3
    evil = '"><img src=x onerror=alert(1)>'
    menu = account_menu.build(base="/p", login=evil, accounts=[account_menu.Row(42, evil, "x", None)], current_id=42,
                              install_url=None, operator=False, surface="console", prefs_href="/p/x")
    html = "".join(menu)
    assert "<img" not in html and "onerror=alert(1)>" not in html and "&quot;&gt;&lt;img" in html


def test_the_low_dot_rides_the_rail_and_phone_triggers_only_when_low():
    with language.speaking("tr"):
        low, calm = _menu(low=True), _menu(low=False)
    assert all('class="dot"' in t and "bakiye azaldı" in t for t in (low.rail, low.phone))
    assert 'class="dot"' not in low.foot and 'class="dot"' not in "".join(calm)


def test_the_low_dot_s_words_are_in_the_name_of_the_trigger_that_carries_it():
    """THE DOT'S TEXT ALTERNATIVE IS PART OF ITS TRIGGER'S NAME (spec §4.1, "bakiye azaldı"). Every trigger is named by
    its `aria-label`, and an `aria-label` takes the place of a link's content in the name a screen reader announces, so
    words that sit only inside the dot are never heard: Chrome named the rail's and the phone's trigger on beta's low
    page "mina · beta, hesap menüsü" while the dot's words were in the markup (S1 Tasks 17-18 review). The foot's
    trigger carries no dot, and a calm menu's triggers say nothing of the balance."""
    with language.speaking("tr"):
        low, calm = _menu(low=True), _menu(low=False)

    def name(trigger: str) -> str:
        return re.search(r'<a [^>]*?aria-label="([^"]*)"', trigger).group(1)
    for trigger in (low.rail, low.phone):
        assert name(trigger).startswith(name(calm.rail)) and "bakiye azaldı" in name(trigger), name(trigger)
    assert all("bakiye" not in name(t) for t in (low.foot, *calm[:3])), "control: no dot, no words"
    assert "hesap menüsü" in name(calm.rail), "floor: the name read is the trigger's own"


def test_a_session_without_accounts_keeps_the_install_row_and_draws_no_account_rows():
    """A PERSON GITHUB LISTS NO ACCOUNT FOR IS THE ONE WHO NEEDS THE INSTALL LINK: with a link, the
    zero-account page's and the 503 page's menu keep "Başka hesaba kur ↗" and draw no account row and no Hesaplar
    heading over nothing; without a link the group is gone altogether."""
    def bare(install_url):
        return account_menu.build(base="/p", login="mina", accounts=[], current_id=None, install_url=install_url,
                                  operator=True, surface="console", prefs_href="/p/console/preferences").panel
    heading = '<div class="menu-gh" aria-hidden="true">Hesaplar</div>'
    with language.speaking("tr"):
        linked, unlinked, listed = bare("https://x"), bare(None), _menu().panel
    assert linked.count('<a href="https://x" data-menu-item="install"') == 1 and "Başka hesaba kur" in linked
    assert 'data-menu-item="account"' not in linked and heading not in linked
    assert 'data-menu-item="install"' not in unlinked and 'data-menu-group="accounts"' not in unlinked  # control
    for menu in (linked, unlinked):
        assert 'data-menu-group="permission"' in menu and 'action="/p/logout"' in menu    # floor: the rest drew
    assert 'data-menu-item="account"' in listed and heading in listed, "with accounts, the heading stays"


def _doors() -> dict[str, account_menu.Menu]:
    """Both menus: a GitHub session's and the password door's."""
    return {"github": _menu(operator=True), "password": account_menu.password_door(base="/p", next_path="/admin", site_pages=account_menu.SITE_PAGES)}


def test_tema_is_a_row_of_both_menus_before_yardim_with_one_button_for_each_theme():
    """THE THEME IS IN THE ACCOUNT MENU (the design of 2026-11-14), whichever door the reader came through: one row,
    "Tema", holding a button for each theme, after the language and before Yardım. The buttons are marked for the two
    scripts that work them — `data-theme-set` for the frame's theme script, `data-radio` inside a `data-menu-radios` row
    for this menu's keyboard — and CLAIM NOTHING THEMSELVES: no role and no state is written here, because without a
    script a button that said "checked" would be describing a control that cannot be worked."""
    with language.speaking("tr"):
        doors = _doors()
    for name, menu in doors.items():
        rows = re.findall(r'<div class="mi-row" data-menu-item="theme" data-menu-radios>(.*?)</div>', menu.panel, re.S)
        assert len(rows) == 1, (name, len(rows))
        assert '<span class="mi-text">Tema</span>' in rows[0], name
        assert re.findall(r'<button type="button" data-theme-set="(\w+)" data-radio>([^<]*)</button>', rows[0]) == [
            ("light", "Açık"), ("dark", "Koyu")], name
        assert "role=" not in rows[0] and "aria-checked" not in rows[0] and "aria-pressed" not in rows[0], name
        before = 'data-menu-item="language"' if name == "github" else 'data-menu-item="lang"'
        assert menu.panel.rindex(before) < menu.panel.index('data-menu-item="theme"') < menu.panel.index('data-menu-item="help"'), name
        assert "data-theme-set" not in menu.foot + menu.rail + menu.phone, "the control is in the menu, not on a trigger"


def test_the_script_gives_the_theme_buttons_a_place_in_the_arrows_order_and_keeps_the_menu_open():
    """THE TWO BUTTONS ARE MENU ITEMS TO A KEYBOARD AND A SCREEN READER, ONCE THE SCRIPT RUNS: the row becomes a group
    named by its own label, each button a `menuitemradio`, and both are in the list the arrow keys walk — which is
    built from `.mi`, and a theme button is not one. WHICH IS CHECKED IS NOT THIS SCRIPT'S TO SAY: the frame's theme
    script owns that attribute, and this one never writes it on them. AND A CLICK ON ONE LEAVES THE MENU OPEN: only a
    link that leads away (`a.mi`) closes it."""
    script = account_menu.SCRIPT
    walked = re.search(r"function items\(root\)\{return\[\]\.slice\.call\(root\.querySelectorAll\('([^']*)'\)\)", script)
    assert walked and walked.group(1).split(",") == [".mi", "[data-menu-radios] [data-radio]", "[data-menu-close]"]
    radios = re.search(r"querySelectorAll\('\[data-menu-radios\]'\),function\(g\)\{(.*?)\}\);\}\);", script)
    assert radios, "the script reads a row of radios"
    claimed = radios.group(1)
    assert "g.setAttribute('role','group')" in claimed and "g.setAttribute('aria-label',h.textContent)" in claimed
    assert "b.setAttribute('role','menuitemradio')" in claimed and "aria-checked" not in claimed
    assert "aria-checked" in script, "positive control: the script does write that attribute, on the account rows"
    assert "if(e.target.closest&&e.target.closest('a.mi'))close(false);" in script
    with language.speaking("tr"):
        row = re.search(r'<div class="mi-row"[^>]*>.*?</div>', _doors()["github"].panel, re.S).group(0)
    assert "<a " not in row and 'class="mi"' not in row, "nothing in the row is a link that closes the menu"


def service_imports(module: str) -> set[str]:
    """Every diffox.service module `module` imports, at any depth of its source (ast, local imports included)."""
    tree = ast.parse((resources.files("diffox.service") / f"{module}.py").read_text(encoding="utf-8"))
    found = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "diffox.service":
            found |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and (n.module or "").startswith("diffox.service."):
            found.add(n.module.rsplit(".", 1)[-1])
        elif isinstance(n, ast.Import):
            found |= {a.name.rsplit(".", 1)[-1] for a in n.names if a.name.startswith("diffox.service.")}
    return found


def test_the_menu_module_does_not_import_the_shell():
    assert {"ui", "console", "panel"} & service_imports("account_menu") == set()
    assert "ui" in service_imports("panel"), "positive control: the reader sees an import"


# --- inside an account: the account's settings (the design of 2026-11-14, slice 7; no money since cleanup 8c) ----------------

PLACES = account_menu.Places(settings_href="/p/console/i/42?tab=settings")


def _items(panel: str) -> list[str]:
    """Every row of the menu by its `data-menu-item`, in order."""
    return re.findall(r'data-menu-item="([^"]+)"', panel)


def _row(panel: str, item: str) -> str:
    found = re.search(rf'<a href="[^"]*" data-menu-item="{item}"[^>]*>.*?</a>', panel, re.S)
    assert found, item
    return found.group(0)


def test_inside_an_account_the_utility_row_is_its_settings_and_no_amount():
    """INSIDE AN ACCOUNT (`places`) THE FIRST UTILITY ROW IS "Ayarlar" with what it holds; then Tema, Yardım, Yasal,
    diffox.ai, and Çıkış yap in a group of its own. NO ROW OF MONEY AND NO AMOUNT: "Bakiye ve kullanım" and the balance at
    its right left with the billing page (cleanup 8c of the own-key program), on the console and on the operator's surface.
    Kişisel tercihler and Dil are no rows there: they are Ayarlar's Kişisel card. THE CONTROL is the same menu with no
    places, which keeps them."""
    with language.speaking("tr"):
        inside, outside = _menu(places=PLACES).panel, _menu().panel
    utility = inside.split('data-menu-group="utility"', 1)[1].split('data-menu-group="session"', 1)[0]
    assert _items(utility) == ["settings", "theme", "help", "legal", "home"], _items(utility)
    assert re.search(r'<span class="mi-text">Ayarlar</span><span class="mi-aside">depolar, inceleme, dil</span></a>',
                     _row(inside, "settings"))
    assert _row(inside, "settings").startswith('<a href="/p/console/i/42?tab=settings"')
    admin = _menu(operator=True, surface="admin").panel
    for panel in (inside, outside, admin):
        assert 'data-menu-item="billing"' not in panel and "tab=billing" not in panel
        assert not re.findall(r"\$\s?[0-9]|[0-9]\s?\$", panel), re.findall(r".{40}\$.{40}", panel)
    assert 'data-menu-item="prefs"' not in inside and 'data-menu-item="language"' not in inside
    assert _items(inside)[-1] == "sign-out" and 'data-menu-group="session"' in inside
    assert 'data-menu-item="prefs"' in outside and 'data-menu-item="language"' in outside, "control: outside, they stay"
    assert 'data-menu-item="settings"' not in outside
    assert 'data-menu-item="prefs"' in admin and 'data-menu-item="language"' in admin, "the operator keeps them"


def test_the_password_door_has_no_account_s_rows():
    door = account_menu.password_door(base="/p", next_path="/admin", site_pages=account_menu.SITE_PAGES).panel
    for absent in ("billing", "settings", "all-accounts", "prefs", "language"):
        assert f'data-menu-item="{absent}"' not in door, absent
    assert 'data-menu-item="theme"' in door and 'data-menu-item="help"' in door, "control: the door's own rows"


def test_yetki_is_the_permission_section_unchanged_for_an_operator_and_absent_for_everyone_else():
    """THE MENU'S NEW ROWS LEAVE "Yetki" AS IT WAS (`account-menu-spec.md`): an operator's menu holds `_permission`'s own markup
    exactly once, between the accounts and the utility rows, on the console inside an account and on the operator's surface;
    nobody else's holds the section or a link to `/admin`."""
    for surface, places in (("console", PLACES), ("console", None), ("admin", None)):
        op = _menu(operator=True, surface=surface, places=places).panel
        section = account_menu._permission("/p", on=surface == "admin")
        assert op.count(section) == 1 and op.index('data-menu-group="accounts"') < op.index(section) < \
            op.index('data-menu-group="utility"'), surface
        plain = _menu(operator=False, surface=surface, places=places).panel
        assert 'data-menu-group="permission"' not in plain and "/p/admin" not in plain, surface


def test_all_accounts_is_drawn_for_two_or_more_and_asks_for_the_list():
    """"TÜM HESAPLAR" UNDER THE ACCOUNT ROWS, FOR TWO ACCOUNTS OR MORE: the console's list, asked for by the account the menu
    stands in (`?i=`) or, outside one, by `list=1` — a bare `/console` opens on the account used last — with how many there
    are, the digits shown and the words heard. One account draws none: its own row is the way to it."""
    with language.speaking("tr"):
        two = _menu(places=PLACES).panel
        outside = _menu(current_id=None).panel
        one = _menu(accounts=[ROW_ACME], places=PLACES).panel
    row = _row(two, "all-accounts")
    assert row.startswith('<a href="/p/console?i=42" data-menu-item="all-accounts" class="mi">')
    assert '<span class="mi-text">Tüm hesaplar</span><span class="mi-aside" aria-hidden="true">2</span>' in row
    assert '<span class="sr">, 2 hesap</span>' in row
    assert _row(outside, "all-accounts").startswith('<a href="/p/console?list=1"')
    assert 'data-menu-item="all-accounts"' not in one and 'data-menu-item="account"' in one
    accounts = two.split('data-menu-group="accounts"', 1)[1].split('<div class="sepl"', 1)[0]
    assert _items(accounts) == ["account", "account", "all-accounts", "install"], "under the account rows, before the install"


def test_the_keyboard_walks_the_new_rows():
    """THE MENU'S KEYBOARD CONTRACT COVERS THE NEW ROWS: the arrows walk every `.mi` (`SCRIPT`'s `items`), and each new row is a
    link of that class, so it is a `menuitem` to a screen reader and a stop to the arrows, and a click on it closes the menu
    as every link that leads away does."""
    panel = _menu(places=PLACES).panel
    for item in ("settings", "all-accounts"):
        assert re.match(rf'<a href="[^"]+" data-menu-item="{item}" class="mi">', _row(panel, item)), item
    assert "querySelectorAll('.mi,[data-menu-radios] [data-radio],[data-menu-close]')" in account_menu.SCRIPT
    assert "e.target.closest('a.mi')" in account_menu.SCRIPT
