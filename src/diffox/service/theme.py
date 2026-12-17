"""The theme control's one table: which themes a reader may choose, and how a button says which it sets.

THREE PLACES DRAW THE CONTROL — the account menu's "Tema" row (`account_menu._theme`) and Ayarlar' Kişisel card
(`console_settings.theme_buttons`), both through `buttons`, and, on a page that draws no menu, the sidebar's foot rows
(`ui._theme_rows`) — AND ONE SCRIPT BINDS THEM ALL (`ui._THEME_SCRIPT`). Every one reads this module, so the themes, the
attribute the script binds by and the buttons' markup are written once: hand-written copies were things to keep equal.
It lives outside the drawers because they may not import each other — `account_menu` is a
leaf, and `ui` places a menu without knowing what is in one.

THE CONTROL HAS EXACTLY TWO THEMES, light and dark. `ui._THEME_SCRIPT` stores `dark` and reads light as the key's
absence, and `ui.css` paints the root's `data-theme="dark"` and nothing else, so a third entry here would be drawn as a
button and would not be set. A third theme needs the script and the sheet changed with it.

A LEAF MODULE: it imports nothing of the service.
"""
from __future__ import annotations

#: The attribute a theme button carries; its value is the theme the button sets. `ui._THEME_SCRIPT` binds by it, and
#: `ui.css` marks the button of the theme in force by it (a stylesheet cannot read this constant: it spells the name).
SET = "data-theme-set"

#: `(value, icon, label key)` per theme, in the order the control draws them: the value is what the root's
#: `data-theme` says after dark (light is that attribute's absence), the icon is the sprite's name, the key is
#: `language.t`'s. Exactly these two: the script and the sheet know no third (the module's docstring says why).
THEMES = (("light", "sun", "theme.light"), ("dark", "moon", "theme.dark"))


def sets(value: str) -> str:
    """The attribute, written: what a button of either drawer carries to say which theme it sets."""
    return f'{SET}="{value}"'


def buttons(word, *, more: str = "") -> str:
    """The control's buttons, one a theme in `THEMES`' order: `<button type="button" data-theme-set="…">word</button>`, the
    one markup the account menu's Tema row (`more="data-radio"`) and Ayarlar' Kişisel card draw. `word` is
    the drawer's own — a label key to the escaped words its language table gives — so this module stays a leaf. The
    sidebar's foot draws rows of its own, an icon each (`ui._theme_rows`), from the same table."""
    tail = f" {more}" if more else ""
    return "".join(f'<button type="button" {sets(value)}{tail}>{word(key)}</button>' for value, _icon, key in THEMES)

