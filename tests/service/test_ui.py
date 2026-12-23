"""The panels' shared shell and stylesheet."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import account_menu, ui


def _client():
    app = FastAPI()
    ui.mount_ui(app)
    return TestClient(app)


def _elements(html, tag):
    """Read attributes as a browser does, including escaped query strings."""
    class Elements(HTMLParser):
        def __init__(self):
            super().__init__()
            self.found = []

        def handle_starttag(self, name, attrs):
            if name == tag:
                self.found.append(dict(attrs))

    reader = Elements()
    reader.feed(html)
    return reader.found


def test_the_stylesheet_is_served_with_the_fonts_and_the_tokens_and_a_cache():
    r = _client().get("/ui.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
    # THE SERVER'S FACES, EVERY ONE (`faces.css`): the two faces, latin and latin-ext, and the stand-ins the shared stacks
    # name after them. Four are files, and the stand-ins load none.
    # `test_the_server_owns_its_faces` holds the file to the front door's own faces.
    faces = re.findall(r"@font-face\s*\{[^}]*\}", (Path(ui.__file__).with_name("faces.css")).read_text(encoding="utf-8"))
    assert r.text.count("@font-face") == len(faces) >= 5 and r.text.count("url(data:font/woff2") == 4, \
        "the two faces, latin and latin-ext, and their stand-ins"
    assert all(face in r.text for face in faces)
    # THE FILE ITSELF, NOT TWO OF ITS VALUES. This line used to look for `--fox: #F77F17`
    # typed out, so moving the orange (2026-09-10) failed a test about whether the palette is
    # INCLUDED — a copy of a value standing in for a claim about a file. Read the file.
    assert ui._TOKENS.strip() and ui._TOKENS.strip() in r.text, "the shared palette (tokens.css) rides in the sheet"
    assert "--avatar: url(" in r.text, "the fox, the avatar the front door draws too"
    assert "max-age=86400" in r.headers["cache-control"] and r.headers["etag"]


def test_the_stylesheet_fetches_nothing_from_anywhere():
    """The landing's rule, kept for the panels: no font host, no CDN."""
    css = _client().get("/ui.css").text
    assert not re.search(r"https?://", css), "an external URL in the panels' stylesheet"
    assert "url(data:" in css or "url(\"data:" in css, "the fonts must ride inline"


def test_the_served_stylesheet_contains_both_panel_layouts_after_the_shared_rules():
    css = _client().get("/ui.css").text
    shared = Path(ui.__file__).with_name("ui.css").read_text(encoding="utf-8").strip()
    assert shared in css
    for filename in ("console-layout.css", "admin-layout.css"):
        layout = Path(ui.__file__).with_name(filename).read_text(encoding="utf-8").strip()
        assert layout and layout in css, f"the served stylesheet omitted {filename}"
        assert css.index(layout) > css.index(shared), "layout refinements must follow the shared defaults"


def test_a_matching_etag_is_a_304():
    c = _client()
    tag = c.get("/ui.css").headers["etag"]
    assert c.get("/ui.css", headers={"If-None-Match": tag}).status_code == 304


def test_the_shell_links_the_sheet_under_the_prefix_and_escapes_what_it_shows():
    # THE PERSON REACHES THE FRAME THROUGH THE MENU THE CALLER BUILT (premium panels S1): the frame places it.
    menu = account_menu.build(base="/vipuna", login="<mert>", accounts=[], current_id=None, install_url=None,
                              operator=False, surface="console", prefs_href="/vipuna/console/preferences")
    r = ui.page("diffox · <b>acme</b>", "<p>body</p>", base="/vipuna", section="console", menu=menu,
                nav=[{"label": "Console", "href": "/vipuna/console", "icon": "house"}])
    text = r.body.decode()
    assert f'href="/vipuna/ui.css?v={ui.STYLE_VERSION}"' in text
    assert "<title>diffox · &lt;b&gt;acme&lt;/b&gt;</title>" in text
    assert "&lt;mert&gt;" in text and "<mert>" not in text
    assert 'action="/vipuna/logout"' in text and "Sign out" in text
    assert re.search(r'<a class="row" href="/vipuna/console"[^>]*>.*?<span class="lbl">Console</span></a>', text)
    assert '<meta name="robots" content="noindex,nofollow">' in text
    # 🔴 THE MARK, AND UNDER THE PREFIX. This pinned `data:image/svg+xml` — the orange
    # rounded square that stood in for the logo — and it is what caught the icon links
    # being written absolute while the stylesheet beside them follows `base`. Owner,
    # 2026-09-10: the tab should carry our logo.
    # 🔴 THE MARK, UNDER THE PREFIX. This pinned `data:image/svg+xml` — the orange square
    # that stood in for the logo — and then, for one commit, a typed-out tag whose
    # attribute ORDER broke when the fragment began to be derived.
    #
    # THE COMMENT HERE USED TO SAY "order is not the claim" while the line below matched
    # the helper's output EXACTLY, which does pin order — a comment arguing with its own
    # assertion. What the match actually asserts
    # is narrower and worth having: the shell renders THIS helper's output at THIS prefix.
    # Order is the helper's business, and `test_the_tab_wears_the_mark` is where the tag's
    # `rel`/`type`/`sizes` are checked against `_ICON_LINKS`.
    assert ui.head_icons("/vipuna") in text
    assert "/vipuna/favicon.ico" in text
    assert "data:image/svg+xml" not in text


def test_the_shell_without_an_identity_shows_no_sign_out():
    text = ui.page("diffox", "<p>x</p>").body.decode()
    assert "Sign out" not in text and f'href="/ui.css?v={ui.STYLE_VERSION}"' in text


def test_create_app_serves_the_stylesheet_the_panels_link():
    """The panels' pages link `/ui.css`; an app that did not mount it would render every
    panel unstyled and every test of the panels would still be green — found by the
    preview renderer, whose first pages came back in the browser's default font."""
    from contextlib import contextmanager
    from diffox.service.app import create_app
    from diffox.service.settings import Settings

    @contextmanager
    def _no_db():
        yield object()

    app = create_app(Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1"),
                     our_bot_id=1, our_mention="@diffoxai", connect=_no_db)
    r = TestClient(app).get("/ui.css")
    assert r.status_code == 200 and "@font-face" in r.text


def test_bars_draw_one_rect_per_point_label_the_peak_and_name_the_ends():
    svg = ui.bars([("09-01", 3.0), ("09-02", 0.0), ("09-03", 7.5)], label="reviews per day")
    assert svg.count("<rect") == 3 and 'role="img"' in svg
    assert "peak 7.5" in svg and ">09-01<" in svg and ">09-03<" in svg
    assert "reviews per day: 3 points" in svg
    assert "nothing in this window" in ui.bars([], label="reviews per day")


def test_tabs_mark_the_current_one():
    html = ui.tabs("/console/i/42", "billing", [("overview", "Overview"), ("billing", "Billing")])
    assert 'class="on" href="/console/i/42?tab=billing"' in html
    assert 'href="/console/i/42?tab=overview">Overview' in html


def test_the_sidebar_lists_every_section_with_the_current_item_and_counts():
    """The sidebar carries the whole surface in one run, the current item marked, so a page never has to stack six
    sections to be found. Counts carry what needs a hand, spelled as every other number. Top to foot: the head, the
    sections, and the foot with the menu's two sidebar triggers; the person is in the menu, never written into the
    rail."""
    menu = account_menu.build(base="/p", login="mina", accounts=[], current_id=None, install_url=None, operator=True,
                              surface="admin", prefs_href="/p/admin/preferences")
    text = ui.page("diffox", "<p>x</p>", base="/p", menu=menu, nav=[
        {"label": "Overview", "href": "/p/console", "icon": "house", "on": True},
        {"label": "Billing", "href": "/p/console/i/42?tab=billing", "icon": "layers", "count": 1234,
         "count_label": "1,234 invoices"},
        {"label": "Queue", "href": "/p/admin#queue", "icon": "inbox", "count": 2, "attention": True,
         "count_label": "2 waiting"},
    ]).body.decode()
    nav = text.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
    assert [a["href"] for a in _elements(nav, "a")] == ["/p/console", "/p/console/i/42?tab=billing", "/p/admin#queue"]
    current = [a for a in _elements(nav, "a") if a.get("aria-current") == "page"]
    assert len(current) == 1 and current[0]["href"] == "/p/console"
    assert '<span class="count" aria-hidden="true">1,234</span><span class="sr">, 1,234 invoices</span>' in nav
    assert '<span class="count attention" aria-hidden="true">2</span><span class="sr">, 2 waiting</span>' in nav
    assert nav.index("Overview") < nav.index("Billing") < nav.index("Queue")
    side = text.split('<aside class="side" id="side"', 1)[1].split("</aside>", 1)[0]
    assert side.index('<div class="side-head">') < side.index('<nav class="nav"') < side.index('<div class="foot">')
    foot = side.split('<div class="foot">', 1)[1]
    assert foot.index('data-trigger="rail"') < foot.index('data-trigger="foot"'), "both sidebar triggers, in the foot"
    assert "data-trigger=" not in side.split('<div class="foot">', 1)[0], "and no trigger above it"
    assert 'id="account-menu"' not in side, "the menu is its own layer, never inside the sidebar"
    assert "Queue" not in text.split('<nav class="nav"', 1)[0], "nothing above the sections carries a section"


def test_search_is_a_row_and_the_phone_s_box_and_never_a_section():
    """The search is no section: a row flagged `search` is skipped. The frame draws it twice, for two widths — the
    Search row over the sections, a link to the search page with nothing typed, and the phone drawer's box, a GET
    form — and both carry the caller's action and kept scope, prefixed and escaped; the box says what was typed."""
    text = ui.page("diffox", "<p>x</p>", base="/tenant", nav=[
        {"label": "Overview", "href": "/tenant/console", "icon": "house", "on": True},
        {"label": "Billing", "href": "/tenant/console?tab=billing", "icon": "layers"},
        {"label": "Search <reviews>", "href": "/tenant/console/search", "search": True},
    ], search={"action": "/tenant/console/search", "keep": {"i": '4"2'}, "q": 'one "two"'}).body.decode()
    nav = text.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
    assert [a["href"] for a in _elements(nav, "a")] == ["/tenant/console", "/tenant/console?tab=billing"]
    assert "Search &lt;reviews&gt;" not in text and "<reviews>" not in text, "the search row is not drawn"
    side = text.split('<aside class="side" id="side"', 1)[1].split("</aside>", 1)[0]
    forms = [f for f in _elements(text, "form") if f.get("action") == "/tenant/console/search"]
    assert len(forms) == 1 and forms[0]["method"] == "get" and forms == _elements(side, "form"), "one box, the drawer's"
    assert 'value="one &quot;two&quot;"' in side and '<input type="hidden" name="i" value="4&quot;2">' in side
    row = [a for a in _elements(side, "a") if "data-rail-search" in a]
    assert len(row) == 1 and row[0]["href"] == "/tenant/console/search?i=4%222&q=", row


def test_a_phone_reaches_every_section_through_the_drawer_and_there_is_no_tab_bar():
    """The tab bar is gone (premium panels S1): on a phone the one sidebar opens as a drawer, by address without
    script (`href="#side"`), and carries every section — the current one too — exactly once."""
    nav = [
        {"label": label, "href": f"/tenant/console?tab={key}&days=30", "icon": "house", "on": key == "settings"}
        for key, label in [("overview", "Overview"), ("findings", "Findings"), ("reviews", "Reviews"),
                           ("usage", "Usage"), ("billing", "Billing"), ("settings", "Settings")]
    ]
    text = ui.page("diffox", "<p>x</p>", base="/tenant", nav=nav).body.decode()
    assert "tabs-mobile" not in text
    assert len(_elements(text, "aside")) == 1
    opener = [a for a in _elements(text, "a") if "data-drawer-open" in a]
    assert len(opener) == 1 and opener[0]["href"] == "#side" and opener[0].get("aria-label")
    links = [a for a in _elements(text.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0], "a")]
    assert [a["href"] for a in links] == [item["href"] for item in nav], "no duplicated or missing sections"
    current = [a for a in links if a.get("aria-current") == "page"]
    assert len(current) == 1 and current[0]["href"] == nav[-1]["href"]


def test_the_drawer_copies_no_post_action_and_closes_by_a_named_control():
    # THE PAGE'S OWN POST FORM IS IN ITS BODY: the drawer is the sidebar itself (the script moves it into a
    # `<dialog>`), never a copy, so a token on the page is on it once.
    menu = account_menu.build(base="/tenant", login="reader", accounts=[], current_id=None, install_url=None,
                              operator=False, surface="console", prefs_href="/tenant/console/preferences")
    text = ui.page("diffox", '<form method="post" action="/tenant/save"><input name="csrf" value="token">'
                   '<button type="submit">Save</button></form>', base="/tenant", menu=menu,
                   nav=[{"label": "Overview", "href": "/tenant/console", "icon": "house", "on": True}]).body.decode()
    # THE ONE DIALOG IN THE PAGE IS THE ⌘K PALETTE (S1 Task 16), which holds a search field and no copy of anything.
    assert [d.get("id") for d in _elements(text, "dialog")] == ["palette"], "no second copy of the sidebar is written"
    assert text.count('id="side"') == 1 and text.count('class="nav"') == 1, "the sidebar and its sections, once"
    closers = [a for a in _elements(text, "a") if "data-drawer-close" in a]
    assert len(closers) == 1 and closers[0].get("aria-label"), "the close control has an accessible name"
    posts = [form for form in _elements(text, "form") if form.get("method") == "post"]
    assert sorted(form["action"] for form in posts) == ["/tenant/logout", "/tenant/save"]
    assert text.count('name="csrf" value="token"') == 1


def test_a_frame_without_navigation_has_no_drawer_opener():
    def openers(text: str) -> list:
        return [a for a in _elements(text, "a") if "data-drawer-open" in a]
    plain = ui.page("diffox", "<p>x</p>").body.decode()
    assert "<p>x</p>" in plain and openers(plain) == []
    navigable = ui.page("diffox", "<p>x</p>", nav=[{"label": "Home", "href": "/console", "icon": "house"}]).body.decode()
    assert len(openers(navigable)) == 1, "positive control: a frame with sections draws its opener"


def test_area_draws_a_line_an_area_gridlines_and_titles():
    svg = ui.area([("09-01", 1.0), ("09-02", 0.0), ("09-03", 4.0)], label="spend", prefix="$")
    assert "<polyline" in svg and "<polygon" in svg and 'role="img"' in svg
    assert svg.count("<title>") == 3 and "$4" in svg
    assert "nothing in this window" in ui.area([], label="spend")


def test_rel_time_reads_as_a_person_says_it():
    import datetime as dt
    now = dt.datetime(2026, 9, 3, 12, 0, tzinfo=dt.timezone.utc)
    assert ">3h ago<" in ui.rel_time(now - dt.timedelta(hours=3), now=now)
    assert ">2d ago<" in ui.rel_time(now - dt.timedelta(days=2), now=now)
    assert 'title="2026-09-03 11:30 UTC"' in ui.rel_time(now - dt.timedelta(minutes=30), now=now)
    assert ">2026-08-01<" in ui.rel_time(dt.datetime(2026, 8, 1, tzinfo=dt.timezone.utc), now=now)
    assert ui.rel_time(None) == ""


def test_the_stylesheet_link_carries_the_hash_so_a_release_is_never_drawn_with_the_old_css():
    """🔴 2026-09-05: the sidebar shell reached production and a browser drew the
    new markup with the stylesheet it had cached the day before — `max-age=86400` means it
    did not ask, and an ETag only helps a browser that asks. The link's `?v=` is the
    stylesheet's own hash, so a changed stylesheet is a new URL and an unchanged one keeps
    its day of cache. Pinned to the ETag the route serves, not to a literal."""
    c = _client()
    served = c.get("/ui.css").headers["etag"].strip('"')
    assert ui.STYLE_VERSION == served and len(served) == 16
    page = ui.page("diffox", "<p>x</p>").body.decode()
    assert f'href="/ui.css?v={served}"' in page
    assert c.get(f"/ui.css?v={served}").status_code == 200, "the versioned URL is the same route"


# --- the second row of navigation -------------------------------------------------------

def test_views_marks_exactly_one_item_as_current():
    """`ui.views` is the sub-nav that makes a tab show ONE subject. Exactly one item is
    current, because the page it names is the page being drawn."""
    html = ui.views([("Held", "/a?tab=findings&view=held", True),
                     ("Categories", "/a?tab=findings&view=categories", False),
                     ("Agents", "/a?tab=findings&view=agents", False)])
    assert html.count('class="on"') == 1
    assert "Held" in html and "Categories" in html and "Agents" in html


def test_views_takes_the_whole_href_rather_than_building_one():
    """UNLIKE `ui.tabs`, WHICH HARDCODES `?tab=`. A sub-view link has to carry the tab, the
    view, the window and whatever filters are live; a primitive that builds the query
    itself cannot, and the caller would have to append to a URL it did not own."""
    href = "/console/i/5?tab=findings&view=agents&days=90&severity=blocking"
    html = ui.views([("Agents", href, False)])
    assert f'href="{ui.e(href)}"' in html


def test_views_escapes_the_label_and_the_href():
    html = ui.views([("<b>x</b>", "/a?q=1&r=2", False)])
    assert "<b>x</b>" not in html and "&lt;b&gt;" in html
    assert "&amp;r=2" in html


def test_views_of_nothing_draws_nothing():
    """A tab with one subject has no sub-nav to draw, and an empty row of navigation is
    furniture that says a choice exists where none does."""
    assert ui.views([]) == ""


# --- the figure strip became a card grid (2026-09-08) ------------------------------------

def test_a_figure_carries_an_explanation_when_one_is_given():
    """The ⓘ other review dashboards put on every stat card. `margin`, `addressed` and `time to merge`
    are all derived numbers whose definition lived only in the small note under them —
    which the `small` tier shrinks and a narrow column truncates."""
    html = ui.kpi("margin", "53%", "1 − cost ÷ charged", info="What we charged minus what "
                  "the models cost, over what we charged, in this window.")
    assert 'class="info"' in html
    assert "What we charged minus" in html


def test_a_figure_without_an_explanation_draws_no_marker():
    """The floor: an ⓘ on every tile is furniture, and a marker that explains nothing
    teaches the reader to stop looking at it.

    THE POSITIVE CONTROL IS THE SAME CALL WITH `info` (team rule 15): `not in` passes on a
    dead renderer that returns "" and on one that dropped the label and the value.
    """
    plain = ui.kpi("reviews", "166", "5 repositories")
    assert "166" in plain and "reviews" in plain, "the figure drew nothing at all"
    assert 'class="info"' not in plain
    assert 'class="info"' in ui.kpi("reviews", "166", "5 repositories", info="why")


def test_the_explanation_is_escaped():
    """AND IS STILL THERE. Asserting only that the raw string vanished passes on a `kpi`
    that drops `info` altogether — the escaped form has to be present too."""
    html = ui.kpi("a", "1", info="<b>x</b>")
    assert "<b>x</b>" not in html
    assert "&lt;b&gt;x&lt;/b&gt;" in html, "the explanation was dropped, not escaped"


def test_every_figure_is_its_own_container():
    """ONE CONTAINER LANGUAGE, the figure strip's turn. Nine tiles in a ruled strip wrapped
    6+3 with the second row's columns unaligned to the first; each figure is now a drawn
    card, which is also what makes an uneven count read as a grid rather than a ragged
    tail."""
    html = ui.figures([ui.kpi("a", "1"), ui.kpi("b", "2")])
    assert html.count('<div class="fig"') == 2


# --- the pager says what you are looking at, and lets you resize it (2026-09-08) ---------

def test_the_pager_names_the_range_it_is_showing():
    """`1 / 7` says which page; it does not say which ROWS. A `1–50 / 346` says
    both, and the total no longer has to live on a separate line under the table."""
    html = ui.pager("/x", 2, 7, extra="&tab=billing", total=346, per=50)
    assert "51" in html and "100" in html and "346" in html


def test_the_last_page_stops_at_the_total_rather_than_the_page_size():
    """The arithmetic that is easy to get wrong: page 7 of 346 at 50 a page ends at 346,
    not at 350."""
    html = ui.pager("/x", 7, 7, total=346, per=50)
    assert "301" in html and "346" in html and "350" not in html


def test_the_pager_offers_the_page_sizes_and_marks_the_live_one():
    html = ui.pager("/x", 1, 7, total=346, per=50, sizes=(20, 50, 100))
    assert html.count("per=") >= 3, "the sizes are not offered"
    assert 'class="on"' in html, "the live size is not marked"


def test_a_single_page_still_says_how_many_rows_there_are():
    """🔴 THE OLD PAGER DREW NOTHING FOR ONE PAGE, and the count lived in a separate line
    the caller had to remember. A reader of a 12-row table still wants to know it is 12."""
    html = ui.pager("/x", 1, 1, total=12, per=50)
    assert "12" in html
    assert "<a" not in html, "one page offers no page links"


def test_a_pager_told_no_total_keeps_its_old_shape():
    """Callers that page something they have not counted are unchanged — and `0` is not
    invented for them, which is this repository's own rule about a missing measurement."""
    assert ui.pager("/x", 2, 3) == ui.pager("/x", 2, 3, total=None)
    assert "/ 3" in ui.pager("/x", 2, 3)


def test_the_pager_does_not_repeat_a_size_its_caller_already_carries():
    """The tab's own link builder appends `per`, and so did the pager — the step came out
    as `…&per=50&per=50`. Harmless to a browser and a lie to a reader, and the second one
    is the kind of duplicate that survives until the two disagree."""
    html = ui.pager("/x", 1, 3, extra="&tab=billing&per=50", total=120, per=50,
                    sizes=(20, 50, 100))
    step = re.search(r'href="([^"]*page=2[^"]*)"', html)
    assert step, "no step link"
    assert step.group(1).count("per=") == 1, step.group(1)


def test_the_pager_adds_the_size_when_its_caller_does_not():
    html = ui.pager("/x", 1, 3, extra="&tab=billing", total=120, per=50, sizes=(20, 50, 100))
    step = re.search(r'href="([^"]*page=2[^"]*)"', html)
    assert step and "per=50" in step.group(1)
