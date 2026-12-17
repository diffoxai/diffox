"""A stylesheet's colours, read the way a browser resolves them.

TWO SHEETS ASK THE SAME QUESTIONS NOW, so the arithmetic lives here rather than in
either test file: `ui.css` dresses the panels, `open_home.html` dresses the front door,
and both are the same design — one paper, one dark stage, one accent. A copy of this
maths in each file would be the duplication `CLAUDE.md` calls the defect.

WHY ARITHMETIC AND NOT A SEARCH. The colours these helpers read were tuned by eye, and
three of them were wrong in ways an eye cannot see: captions printed at 2.74:1, the
token that fills a button also drew a chart's last bar at 2.51:1, and `ok`/`warn`/`bad`
were tuned to the SAME luminance — 1.03:1 apart in greyscale. A test asking "is
`--fox-mark` in the file" stays green while the value behind it drifts to anything.

AND THE TOKENS ARE RESOLVED PER THEME, not read off the file. `--green` is assigned in
more than one block, and the LAST assignment in the file is the dark one — so reading it
as a scalar tests the dark theme and calls it light. `theme()` applies the cascade.
"""
from __future__ import annotations

import re
from importlib import resources

#: WCAG 2.1: body text 4.5:1, large text and non-text (marks, UI indicators) 3.0:1.
BODY, MARK = 4.5, 3.0


class Unparseable(AssertionError):
    """A value that is not one colour — a gradient, `currentColor`, an image.

    ITS OWN TYPE BECAUSE ONE `except AssertionError` WAS CATCHING TWO THINGS. A rule
    painted with a gradient is not this reader's job and is skipped; a rule naming a
    token the theme never declares is a DEFECT, and it was being skipped too — the
    contrast check quietly not running on it."""


def raw(name: str) -> str:
    """The CSS one FILE contains, before anything is concatenated or substituted.

    Used only to ask who typed a value. Everything about what a browser resolves uses
    `sheet()`, because since the palette was collapsed the two are no longer the same.
    """
    package = "diffox_site" if name == "open_home.html" else "diffox.service"
    text = (resources.files(package) / name).read_text(encoding="utf-8")
    if name.endswith(".css"):
        return text
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", text, re.S))


def sheet(name: str) -> str:
    """The CSS a browser is SERVED for one surface.

    NOT the file. `ui.css` reaches a browser with the fonts, the avatar and the shared
    palette concatenated in front of it, and the landing reaches one with that same
    palette substituted into its template — so reading either file alone measures a
    stylesheet nobody is sent, and would have said the front door declares no `--card`.
    """
    if name == "ui.css":
        from diffox.service import ui  # noqa: PLC0415 — import here, not at module load
        return ui.STYLESHEET
    if name == "open_home.html":
        import importlib  # noqa: PLC0415 - the site is a plugin, read only when its page is asked for
        open_home = importlib.import_module("diffox_site.open_home")
        rendered = open_home.render("diffox", door="/login")
        return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", rendered, re.S))
    return raw(name)


def rgb(value: str) -> tuple[float, float, float, float]:
    """One CSS colour as (r, g, b, alpha).

    Hex, `rgba()`, `color-mix(in srgb, <colour> N%, transparent)`, or a mix of two such
    colours. The third is not a curiosity but how every wash in both sheets is written since the hand-computed
    rgba literals came out, and a reader who trusts a shorter list edits the branch away
    as dead code. It reached here as dead code once already: `resolve()` replaced only a
    var that WAS the whole value, so the inner `var()` arrived unresolved and this raised.
    """
    value = value.strip()
    if m := re.fullmatch(r"#([0-9a-fA-F]{6})", value):
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    if m := re.fullmatch(r"#([0-9a-fA-F]{3})", value):
        h = m.group(1)
        return tuple(int(c * 2, 16) for c in h) + (1.0,)  # type: ignore[return-value]
    if m := re.fullmatch(r"rgba?\(([^)]*)\)", value):
        parts = [p.strip() for p in m.group(1).split(",")]
        r, g, b = (float(p) for p in parts[:3])
        return (r, g, b, float(parts[3]) if len(parts) > 3 else 1.0)
    if m := re.fullmatch(r"color-mix\(\s*in srgb\s*,\s*(.+?)\s+([\d.]+)%\s*,\s*transparent\s*\)", value):
        r, g, b, a = rgb(m.group(1))
        return (r, g, b, a * float(m.group(2)) / 100.0)
    # TWO COLOURS, NEITHER TRANSPARENT — the landing's ground after dark is its green mixed toward
    # black (2026-09-10), and until this branch the only ways past the walk were a typed hex nobody
    # could trace or a one-colour gradient the walk skips: both hide the value from every contrast
    # check. The spec mixes PREMULTIPLIED, so an alpha on either side weights that side's channels;
    # with two opaque colours that is the plain weighted average a browser paints.
    if m := re.fullmatch(r"color-mix\(\s*in srgb\s*,\s*(.+?)\s+([\d.]+)%\s*,\s*"
                         r"(#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|rgba?\([^)]*\))\s*\)", value):
        p = float(m.group(2)) / 100.0
        (r1, g1, b1, a1), (r2, g2, b2, a2) = rgb(m.group(1)), rgb(m.group(3))
        alpha = p * a1 + (1 - p) * a2
        if alpha == 0:
            return (0.0, 0.0, 0.0, 0.0)
        r, g, b = ((p * a1 * c1 + (1 - p) * a2 * c2) / alpha for c1, c2 in ((r1, r2), (g1, g2), (b1, b2)))
        return (r, g, b, alpha)
    raise Unparseable(f"a colour this reader cannot parse: {value!r}")


def luminance(colour: tuple[float, float, float]) -> float:
    """WCAG 2.1 relative luminance."""
    def channel(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in colour)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def over(fg: str, bg: str) -> tuple[float, float, float]:
    """`fg` composited onto opaque `bg` — what the eye receives, alpha included.

    ROUNDED TO 8 BITS, because that is what the compositor hands the display and what
    every external contrast checker reports. Carrying the exact float instead moves a
    ratio in the third decimal, invisible everywhere except on a floor: a pair a browser
    renders at 1.2497 read as 1.2503 here and sat on the wrong side of a threshold.
    """
    fr, fg_, fb, a = rgb(fg)
    br, bg_, bb, _ = rgb(bg)
    return tuple(float(round(a * f + (1 - a) * b)) for f, b in ((fr, br), (fg_, bg_), (fb, bb)))


def contrast(fg: str, bg: str) -> float:
    """The WCAG 2.1 ratio of `fg` over opaque `bg`."""
    hi, lo = sorted((luminance(over(fg, bg)), luminance(rgb(bg)[:3])), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def blocks(css: str) -> list[tuple[str, str]]:
    """(selector, body) for every rule, `@media` and `@container` wrappers walked into, braces counted.

    A regex over `{...}` cannot do this: the `@media` block that carries a dark theme
    contains a rule, so a non-counting scan closes the media query on the inner brace
    and hands back a selector that never existed.

    COMMENTS COME OUT FIRST. A block's selector is the text since the previous `}`, and
    these sheets write a paragraph above every rule — so the selector handed back for a
    dark block was "/* ... */ @media (...)", which does not START with `@media`, so the
    scan never stepped inside it and every dark token read as light. That bug made one
    test pass for the wrong reason before another one failed and exposed it.
    """
    css = re.sub(r"/\*.*?\*/", " ", css, flags=re.S)
    out, i, n = [], 0, len(css)
    while i < n:
        brace = css.find("{", i)
        if brace < 0:
            break
        selector = css[i:brace].strip().rsplit("}", 1)[-1].strip()
        depth, j = 1, brace + 1
        while j < n and depth:
            depth += (css[j] == "{") - (css[j] == "}")
            j += 1
        body = css[brace + 1:j - 1]
        # A CONTAINER QUERY IS A WRAPPER TOO (the review funnel's, 2026-10-09): left unwalked it is handed back
        # as ONE rule whose selector is the query and whose body is other rules, so nothing inside it is ever
        # read — not by a contrast table, not by the walk for colours written out by hand.
        if selector.startswith(("@media", "@container")):
            out.extend((f"{selector} {s}", b) for s, b in blocks(body))
        else:
            out.append((selector, body))
        i = j
    return out


def _is_dark(selector: str) -> bool:
    return "prefers-color-scheme: dark" in selector or '[data-theme="dark"]' in selector


def theme(css: str, *, dark: bool) -> dict[str, str]:
    """The custom properties a browser computes on `:root` for one theme.

    Light is the bare `:root` block. Dark is that table with the dark blocks applied
    over it — resolved rather than read, because a token declared in only one of them
    is exactly the defect that renders one theme's text on the other theme's ground.
    """
    table: dict[str, str] = {}
    for selector, body in blocks(css):
        if _is_dark(selector) and not dark:
            continue
        if ":root" not in selector:
            continue
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body):
            if not value.strip().startswith("url("):
                table[name] = value.strip()
    return table


def scoped_theme(css: str, selector: str, *, dark: bool) -> dict[str, str]:
    """Root tokens with one named surface's custom properties inherited over them.

    This is an explicit context, not a selector engine: callers establish the real
    element's ancestry. Comma-separated surface rules and their automatic/explicit
    theme variants are the forms the landing uses for its panel and product cards.
    """
    table = theme(css, dark=dark)
    found = False
    for selectors, body in blocks(css):
        if _is_dark(selectors) and not dark:
            continue
        if '[data-theme="light"]' in selectors and ':not(' not in selectors and dark:
            continue
        selectors = re.sub(r"^@media\s*\([^)]*\)\s*", "", selectors)
        for candidate in selectors.split(","):
            candidate = re.sub(
                r'^html(?:\[data-theme="(?:dark|light)"\]|:not\(\[data-theme="light"\]\))?\s+',
                "", candidate.strip())
            if candidate != selector:
                continue
            values = re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body)
            table.update((name, value.strip()) for name, value in values)
            found = found or bool(values)
    assert found, f"no custom properties declared for scope {selector}"
    return table


def dark_declarations(css: str) -> set[str]:
    """Every token name the dark blocks actually SAY something about.

    Not "every token whose value differs": some are deliberately the same in both
    themes — a stage that is dark on either ground keeps its cream. The contract is that
    the dark theme has an OPINION about each one, written down, so a token added to the
    light block cannot quietly inherit a light value in the dark.
    """
    names: set[str] = set()
    for selector, body in blocks(css):
        if _is_dark(selector):
            names.update(re.findall(r"(--[\w-]+)\s*:", body))
    return names


def declared(css: str, selector: str, prop: str) -> str:
    """The value one rule gives one property — the LAST time it says so, as a browser
    resolves it. Used to ask what a mark is actually painted with, rather than trusting
    that a token named `--fox-mark` is the token the chart reaches for."""
    found = [re.findall(rf"(?:^|;)\s*{re.escape(prop)}\s*:\s*([^;]+)", body)
             for sel, body in blocks(css) if sel.strip() == selector]
    flat = [v for group in found for v in group]
    assert flat, f"no rule `{selector}` sets `{prop}`"
    return flat[-1].strip()


def selector_parts(selector: str, *, under: str = "") -> list[str]:
    """The comma-separated selectors of one rule as `blocks` hands it back, whitespace collapsed — for a rule standing
    under the at-rule `under` (`"@media (max-width: 759.98px)"`), or under none when `under` is empty. A rule under
    another condition gives `[]`. A comma inside parentheses (`:is(:hover, :focus-visible)`) separates nothing.

    A LONGER CONDITION THAT ONLY BEGINS LIKE `under` (`… and (max-width: …)`) is not taken for it by accident: what is
    left of it then starts with `and (`, which no selector does, so no part of it equals one that is asked for."""
    flat = " ".join(selector.split())
    if under:
        if not flat.startswith(under + " "):
            return []
        flat = flat[len(under) + 1:]
    elif flat.startswith("@"):
        return []
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(flat):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(flat[start:i].strip())
            start = i + 1
    return parts + [flat[start:].strip()]


def declared_in(css: str, part: str, prop: str, *, under: str = "") -> str:
    """The value `prop` takes for the ONE selector `part`, in whichever rule lists it — under the at-rule `under`, or
    under none — the last time a rule says so, as a browser resolves equal selectors.

    `declared` WANTS A RULE'S WHOLE SELECTOR LIST AS IT IS TYPED. The frame's rail writes one set of rules for two
    conditions, several selectors to a rule over several lines, so asking about one of them meant retyping the list
    with its line breaks, and a selector added to that list broke the test of every other. This asks about one."""
    found = [value for sel, body in blocks(css) if part in selector_parts(sel, under=under)
             for value in re.findall(rf"(?:^|;)\s*{re.escape(prop)}\s*:\s*([^;]+)", body)]
    assert found, f"no rule for `{part}`" + (f" under `{under}`" if under else "") + f" sets `{prop}`"
    return found[-1].strip()


def resolve(value: str, tokens: dict[str, str]) -> str:
    """Every `var(--x)` in a value -> the token's value, to a fixpoint.

    EVERY var, not just a value that IS one. `color-mix(in srgb, var(--fg) 22%, ...)` is
    how both sheets write a wash, so a resolver handling only a whole-value token left
    the inner one in place and handed `var(--fg)` to the colour parser.

    AND TO A FIXPOINT, because a token may now name another: `--cline` is written as a
    mix of `--cream` so the card's cream has ONE source across both sheets, and a single
    pass stopped with `var(--cream)` still in the string. Bounded, so a cycle in the
    sheet fails loudly here instead of hanging the suite.
    """
    def token(m: re.Match) -> str:
        name = m.group(1)
        assert name in tokens, f"{value} names a token the theme never declares"
        return tokens[name]
    out = value.strip()
    for _ in range(8):
        nxt = re.sub(r"var\((--[\w-]+)\)", token, out)
        if nxt == out:
            return out
        out = nxt
    raise AssertionError(f"{value!r} still names a token after 8 hops — a cycle?")


def painted(css: str, tokens: dict[str, str], rule: str, prop: str) -> str:
    """What `rule` actually paints `prop` with, through the rule's own `opacity`.

    The opacity belongs here: a bar drawn at .55 is not the token's contrast, and that
    is how a mark measured at 3.51:1 on paper turned out to be 1.23:1 in the dark while
    the token itself still looked fine.
    """
    colour = resolve(declared(css, rule, prop), tokens)
    try:
        alpha = float(declared(css, rule, "opacity"))
    except AssertionError:
        alpha = 1.0
    r, g, b, a = rgb(colour)
    return f"rgba({r},{g},{b},{a * alpha})"


def wash_over(css: str, tokens: dict[str, str], selector: str, ground: str) -> str:
    """The TRANSLUCENT `background` `selector` paints, composited over the token named
    `ground` — what a reader's eye actually receives, the same way `over()` already
    composites an `rgba()` ink onto an opaque one.

    WHY THIS EXISTS. A pill's wash (`color-mix(in srgb, var(--green) 14%, transparent)`)
    is not a colour by itself — it sits on whatever surface is behind it — and `ON`
    (this module's caller) only ever compares two ALREADY-OPAQUE tokens, because every
    row in it is a text ink on a page/sheet/card. A pill prints text on its own tint,
    the one case `ON` was never asked about, which is exactly why the AA floor missed it.

    `ground` NAMES A TOKEN, not a literal, so a caller reads the same `THEMES[...]` table
    everything else here does — a hand-typed `#EFEFF1` would silently stop tracking the
    day that token moves.
    """
    wash = resolve(declared(css, selector, "background"), tokens)
    r, g, b = over(wash, resolve(tokens[ground], tokens))
    return f"rgb({r},{g},{b})"


def opaque_fills(css: str, tokens: dict[str, str], *,
                 contexts: dict[str, dict[str, str]] | None = None) -> list[tuple[str, str, str]]:
    """(selector, background, colour) for every rule that paints text on an OPAQUE fill.

    `contexts` binds rules to inherited surface tokens where the DOM supplies a
    scope different from :root. Other rules keep the original root context.

    Opaque only, because that is when the ground is knowable from the rule alone: a
    wash composites over whatever surface its parent happens to be, and guessing that
    would make the assertion a fiction. A solid fill has no such excuse — `#fff` on a
    `--red` that turns light in the dark theme is 2.70:1 and nothing else is involved.
    """
    out = []
    for selector, body in blocks(css):
        decls = dict(re.findall(r"(?:^|;)\s*(background|background-color|color)\s*:\s*([^;]+)", body))
        bg, fg = decls.get("background") or decls.get("background-color"), decls.get("color")
        if not bg or not fg:
            continue
        try:
            context = (contexts or {}).get(selector, tokens)
            resolved_bg, resolved_fg = resolve(bg, context), resolve(fg, context)
            if rgb(resolved_bg)[3] != 1.0:
                continue
            rgb(resolved_fg)
        except Unparseable:
            continue  # a gradient, an image, `inherit`, `currentColor` — not one colour
        out.append((selector, resolved_bg, resolved_fg))
    return out


def hand_written_token_colours(css: str) -> list[tuple[str, str]]:
    """(selector, literal) wherever a rule writes out a colour a token already names.

    THE DRIFT THIS CATCHES has happened in both sheets: a wash written as
    `rgba(247,127,23,.25)` is `--fox` spelled by hand, and it keeps painting the OLD fox
    the day the token moves — which is precisely what a dark theme does to it. Alpha is
    ignored on purpose: the defect is the base colour being a copy, not its opacity.

    Literals that match no token are left alone; `#1a0b00` is the ink that sits ON the
    fox and belongs to nothing else, and a mask's `#000` is not a colour at all.

    BOTH THEMES, AND THREE DIGITS. Two holes review found: a literal copying a
    DARK-only token value is just as much a copy, and a six-digit-only pattern walks
    past `#fff` — which is `--sheet` spelled by hand, and the very mutation these tests
    cite. So the reader takes the css alone and builds the base set from both palettes.
    """
    bases: set[tuple[float, float, float]] = set()
    for dark in (False, True):
        for value in theme(css, dark=dark).values():
            if re.fullmatch(r"#[0-9a-fA-F]{3,6}|rgba?\([^)]*\)", value.strip()):
                bases.add(rgb(value)[:3])
    out = []
    for selector, body in blocks(css):
        if ":root" in selector:
            continue
        for literal in re.findall(r"#[0-9a-fA-F]{3,6}\b|rgba?\([0-9][^)]*\)", body):
            try:
                if rgb(literal)[:3] in bases:
                    out.append((selector, literal))
            except Unparseable:
                continue
    return out
