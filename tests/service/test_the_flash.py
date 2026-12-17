"""One flash for both panels (premium panels S1, Task 19; spec §4.3, D20 narrowed to the account switch).

A FLASH IS A KEY OF ONE FIXED TABLE, NEVER FREE TEXT. The address carries `done=<key>`, and only a key of
`flash.TABLE` draws anything: the page never echoes what the address says, so a link cannot make a panel print a
sentence of its own. The one key S1 writes is `switched`, carried by the account menu's rows that are not the current
account, and it names the account the page stands in — the toast is markup drawn on the server, and its script only
takes `done` back out of the address bar.

THE YETKI LINK STAYS BARE (requirement 6): no "Operasyon açıldı" toast, which would need a query string on Yetki or a
render that reads the hat cookie, and §4.3 forbids both.
"""
from __future__ import annotations

import ast
import io
import pathlib
import re
import tokenize

import pytest
from starlette.requests import Request

from diffox.service import account_menu, flash, language

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_only_a_key_of_the_table_is_read():
    """THE READER IS THE FIRST GUARD, NOT ONLY `message`: a value outside `TABLE` never leaves `read`, so no later
    writer of a message can be handed what the address said."""
    def asking(query: str) -> Request:
        return Request({"type": "http", "query_string": query.encode(), "headers": []})
    assert flash.read(asking("done=switched")) == "switched"                                 # positive control
    for query in ("done=%3Cscript%3Ex%3C%2Fscript%3E", "done=bad", "done=", "", "x=switched"):
        assert flash.read(asking(query)) is None, query


def test_the_toast_is_markup_and_the_script_only_tidies_the_address():
    assert "replaceState" in flash.SCRIPT and "'done'" in flash.SCRIPT and "innerHTML" not in flash.SCRIPT
    with language.speaking("tr"):
        out = flash.render(flash.message("switched", account="acme"))
    assert out == f'<div class="toast" role="status">acme hesabına geçildi</div><script>{flash.SCRIPT}</script>'


def test_the_toast_escapes_the_account_it_names():               # Review Focus 3
    with language.speaking("en"):
        out = flash.render(flash.message("switched", account='"><img src=x>'))
    assert "<img" not in out and "&lt;img" in out


def test_a_menu_row_and_the_table_name_one_key():
    """THE MENU'S ROWS CARRY A KEY THE TABLE HAS: a key renamed on one side would draw nothing on the other."""
    menu = account_menu.build(base="/p", login="mina", accounts=[account_menu.Row(42, "acme", "x", None),
                                                                 account_menu.Row(43, "beta", "x", None)],
                              current_id=42, install_url=None, operator=False, surface="console", prefs_href="/p/x")
    keys = set(re.findall(r'href="/p/console/i/\d+\?done=([a-z]+)"', menu.panel))
    assert keys == {"switched"} and keys <= set(flash.TABLE)


# ---- S2: what saving says (premium panels S2, Task 4) -----------------------------------------------


def test_saved_names_only_what_the_page_hands_it():
    """THE SAVED VALUE IS THE PAGE'S, NEVER THE ADDRESS'S (§3.1): without a value handed in, a key of `SAVED_VALUE` draws
    nothing."""
    for key in flash.SAVED_VALUE:
        assert flash.message(key, account="acme", operator=True) is None, key
        assert flash.message(key, account="acme", value="diffox", operator=True) is not None, key     # control



def test_every_saved_key_a_writer_can_send_is_one_the_operator_s_page_words():
    """`saved-notes` stood in `SAVED_WHAT`, `FIELD_WHAT` and the flash table with no writer behind it once the console this
    server drew left: the operator's writer stores no change notes (`panel._SETTINGS_KEYS`), so the key could never be sent,
    and the page had no words for it either. Every field the map names is one the writer stores,
    and every key it can send is one the operator's page words for a value the row holds."""
    from diffox.service import admin_account, console_settings, panel

    written = {field for field, _word in console_settings.FIELD_WHAT}
    assert written <= set(panel._SETTINGS_KEYS), written - set(panel._SETTINGS_KEYS)
    assert {word for _field, word in console_settings.FIELD_WHAT} == set(console_settings.SAVED_WHAT)
    sent = set(console_settings.SAVED_WHAT.values())
    assert sent and sent <= set(flash.TABLE), sent - set(flash.TABLE)
    for key in sent:
        assert admin_account.saved_said(key, product="", lang="", counted=None) is not None, key

# ---- Task 19b: an operator's sentence is the operator's pages' alone -----------------------------------------------


def test_the_operator_keys_are_a_derived_set_of_the_table():
    """THE SET EVERY OPERATOR-KEY TEST WALKS COMES FROM THE TABLE (`flash.OPERATOR_TABLE`), never from a list a test wrote."""
    assert len(flash.OPERATOR_KEYS) >= 6, "floor: Onayla, the queue and Ayarlar bring more than this"
    assert flash.OPERATOR_KEYS < set(flash.TABLE), "a proper subset: the customer's keys are not in it"
    assert {"approved", "requeued", "stopped", "stop-unnamed"} <= flash.OPERATOR_KEYS, "positive control"
    customer = {"not-saved", "saved-product", "switched", "limits-invalid"}
    assert customer <= set(flash.CUSTOMER_TABLE), "floor: the negative control names keys the table holds"
    assert not customer & flash.OPERATOR_KEYS, "negative control"
    assert flash.OPERATOR_KEYS.isdisjoint(flash.CUSTOMER_TABLE) and set(flash.TABLE) == set(flash.CUSTOMER_TABLE) | flash.OPERATOR_KEYS


def _flash_message_calls(tree: ast.AST) -> list[bool]:
    """EVERY CALL OF `flash.message` IN `tree`, each as whether it passes `operator=`, WHATEVER NAME THE MODULE BOUND IT TO: the
    module under any alias (`from diffox.service import flash [as f]`, `import diffox.service.flash as f`) called as an
    attribute, and the function itself (`from diffox.service.flash import message [as m]`) called bare."""
    modules: set[str] = set()
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "flash" and (node.module or "").endswith("service"):
                    modules.add(alias.asname or alias.name)
                if alias.name == "message" and (node.module or "").endswith("flash"):
                    functions.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            modules.update(alias.asname for alias in node.names if alias.name.endswith(".flash") and alias.asname)
    asked = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if ((isinstance(fn, ast.Attribute) and fn.attr == "message" and isinstance(fn.value, ast.Name)
             and fn.value.id in modules) or (isinstance(fn, ast.Name) and fn.id in functions)):
            asked.append(any(k.arg == "operator" for k in node.keywords))
    return asked


def _spelled_flash_message_calls(path: pathlib.Path) -> int:
    """How many times `path` spells a call `flash.message(` in code, read off the token stream: comments and strings (a
    docstring that names it) are single tokens of their own and never match."""
    tokens = [t for t in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline)
              if t.type in (tokenize.NAME, tokenize.OP)]
    return sum(1 for a, b, c, d in zip(tokens, tokens[1:], tokens[2:], tokens[3:])
               if (a.string, b.string, c.string, d.string) == ("flash", ".", "message", "("))


def test_the_token_count_of_spelled_calls_ignores_comments_and_strings(tmp_path):
    """The floor's instrument, shown on a file it can be checked by hand against: one call in code, and the same words in a
    comment and in a docstring, which are not calls."""
    sample = tmp_path / "console_sample.py"
    sample.write_text('"""A page says flash.message(key) here."""\n# flash.message(key) in a comment\n'
                      'said = flash.message(key)\n', encoding="utf-8")
    assert _spelled_flash_message_calls(sample) == 1


def test_the_scan_for_flash_calls_follows_the_name_a_module_bound_them_to():
    """THE SCAN BELOW IS ONLY AS WIDE AS THE IMPORT STYLES IT RECOGNISES, so each is shown to be seen — and a call of some other
    object's `message` is shown not to be."""
    seen = {
        "from diffox.service import flash\nflash.message('k', operator=True)\nflash.message('k')": [True, False],
        "from diffox.service import flash as f\nf.message('k')": [False],
        "import diffox.service.flash as f\nf.message('k', operator=True)": [True],
        "from diffox.service.flash import message\nmessage('k', operator=True)": [True],
        "from diffox.service.flash import message as m\nm('k')": [False],
        "from diffox.service import flash, kit\nkit.message('k')\nmessage('k')": [],
    }
    for source, expected in seen.items():
        assert _flash_message_calls(ast.parse(source)) == expected, source
