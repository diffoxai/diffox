"""The console's icons: one `<svg>` out of the flow, and `use()` to draw one of its symbols.

DRAWN FOR THIS PROJECT: line icons on a 24-unit grid, their points inside 3–21 (a circle's edge may reach 2.5–21.5) on
0.5 steps, at most four elements each, every path in absolute commands. A symbol carries geometry only: `ui.css`
(`svg.i`) strokes it in the text's ink at 18, 16 or 14 pixels.

EXACTLY THE ICONS THE PANELS' SOURCE NAMES — `use("…")` or a nav row's `"icon": "…"`: the sprite grows in the change
that starts naming an icon and shrinks in the one that stops. A Python constant and not a file, so the wheel needs no
package-data entry for it.

A LEAF MODULE: it imports nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

#: Icon name → the symbol's inner markup, on a 24-unit viewBox.
SYMBOLS: dict[str, str] = {
    "activity": '<path d="M3 12H5.5L8 8L11.5 18.5L15.5 4.5L18.5 12H21"/>',
    "arrow-left": '<path d="M18.5 12H5.5M10.5 7L5.5 12L10.5 17"/>',
    "arrow-right": '<path d="M5.5 12H18.5M13.5 7L18.5 12L13.5 17"/>',
    "arrow-up": '<path d="M12 18.5V5.5M7 10.5L12 5.5L17 10.5"/>',
    "arrow-up-right": '<path d="M7.5 16.5L16.5 7.5M9.5 7.5H16.5V14.5"/>',
    "calendar": '<rect x="3.5" y="4.5" width="17" height="16" rx="2.5"/><path d="M8 3V6.5M16 3V6.5M3.5 9.5H20.5"/>',
    "chart-column": '<path d="M4 3.5V20H20.5"/><path d="M8.5 16.5V13M13 16.5V7.5M17.5 16.5V10.5"/>',
    "check": '<path d="M5 12L9.5 16.5L19 7"/>',
    "chevron-down": '<path d="M5.5 9L12 15L18.5 9"/>',
    "chevron-left": '<path d="M15 5.5L9 12L15 18.5"/>',
    "chevron-right": '<path d="M9 5.5L15 12L9 18.5"/>',
    "chevrons-up-down": '<path d="M7 9.5L12 5L17 9.5M7 14.5L12 19L17 14.5"/>',
    "circle-help": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5A2.5 2.5 0 0 1 14.5 9.5C14.5 11 12 11.5 12 13M12 16.5V17"/>',
    "circle-x": '<circle cx="12" cy="12" r="9"/><path d="M8.5 8.5L15.5 15.5M15.5 8.5L8.5 15.5"/>',
    "copy": '<rect x="9" y="9" width="11.5" height="11.5" rx="2.5"/><path d="M15 9V6A2.5 2.5 0 0 0 12.5 3.5H6A2.5 2.5 0 0 0 3.5 6V12.5A2.5 2.5 0 0 0 6 15H9"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2.5"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M10 3V6M14 3V6M10 18V21M14 18V21M3 10H6M3 14H6M18 10H21M18 14H21"/>',
    "download": '<path d="M12 3.5V14M7 9L12 14L17 9M4 14V18A2.5 2.5 0 0 0 6.5 20.5H17.5A2.5 2.5 0 0 0 20 18V14"/>',
    "flag": '<path d="M5 20.5V4H18.5L15 8.5L18.5 13H5"/>',
    "git-pull-request": '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M6 8.5V15.5M18 15.5V9A3 3 0 0 0 15 6H12M14.5 3.5L12 6L14.5 8.5"/>',
    "house": '<path d="M3.5 11.5L12 4L20.5 11.5M5.5 10V19.5H18.5V10M10 19.5V15H14V19.5"/>',
    "inbox": '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M3.5 12.5H8L9.5 15.5H14.5L16 12.5H20.5"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11.5V16.5M12 7.5V8"/>',
    "languages": '<circle cx="12" cy="12" r="9"/><path d="M3 12H21M12 3A4 9 0 0 1 12 21A4 9 0 0 1 12 3"/>',
    "layers": '<path d="M12 3.5L20.5 7.5L12 11.5L3.5 7.5Z"/><path d="M3.5 12L12 16L20.5 12"/><path d="M3.5 16.5L12 20.5L20.5 16.5"/>',
    "lock": '<rect x="4.5" y="10.5" width="15" height="10" rx="2.5"/><path d="M8 10.5V7.5A4 4 0 0 1 16 7.5V10.5M12 14.5V16.5"/>',
    "log-out": '<path d="M10.5 4H6A2.5 2.5 0 0 0 3.5 6.5V17.5A2.5 2.5 0 0 0 6 20H10.5"/><path d="M8.5 12H20.5M15.5 7L20.5 12L15.5 17"/>',
    "menu": '<path d="M4.5 7H19.5M4.5 12H19.5M4.5 17H19.5"/>',
    "moon": '<path d="M14 3.5A8.5 8.5 0 1 0 20.5 10A6 6 0 1 1 14 3.5Z"/>',
    "panel-left": '<rect x="3.5" y="4" width="17" height="16" rx="2.5"/><path d="M9.5 4V20"/>',
    "plus": '<path d="M12 5.5V18.5M5.5 12H18.5"/>',
    "refresh-cw": '<path d="M4.5 12A7.5 7.5 0 0 1 18 7.5M18 3.5V7.5H14M19.5 12A7.5 7.5 0 0 1 6 16.5M6 20.5V16.5H10"/>',
    "scale": '<path d="M12 4V20M8.5 20H15.5M5.5 7H18.5"/><path d="M3 13.5L5.5 7L8 13.5A2.5 2.5 0 0 1 3 13.5"/><path d="M16 13.5L18.5 7L21 13.5A2.5 2.5 0 0 1 16 13.5"/>',
    "scroll-text": '<circle cx="5.5" cy="5.5" r="2"/><circle cx="18.5" cy="18.5" r="2"/><path d="M5.5 3.5H14A2.5 2.5 0 0 1 16.5 6V18.5M7.5 5.5V18A2.5 2.5 0 0 0 10 20.5H18.5"/><path d="M10 10H14M10 14H14"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L20 20"/>',
    "settings": '<path d="M10 6L10.5 3H13.5L14 6A6.5 6.5 0 0 1 16 7.5L19 6L20.5 9L18 10.5A6.5 6.5 0 0 1 18 13.5L20.5 15L19 18L16 16.5A6.5 6.5 0 0 1 14 18L13.5 21H10.5L10 18A6.5 6.5 0 0 1 8 16.5L5 18L3.5 15L6 13.5A6.5 6.5 0 0 1 6 10.5L3.5 9L5 6L8 7.5A6.5 6.5 0 0 1 10 6Z"/><circle cx="12" cy="12" r="2.5"/>',
    "shield-check": '<path d="M12 3.5L19 6V11.5C19 16 16 19 12 20.5C8 19 5 16 5 11.5V6Z"/><path d="M8.5 11.5L11 14L15.5 9.5"/>',
    "sun": '<circle cx="12" cy="12" r="3.5"/><path d="M12 3V5.5M12 18.5V21M3 12H5.5M18.5 12H21M5.5 5.5L7.5 7.5M16.5 16.5L18.5 18.5M18.5 5.5L16.5 7.5M7.5 16.5L5.5 18.5"/>',
    "thumbs-down": '<path d="M7.5 13.5H5A1.5 1.5 0 0 1 3.5 12V5A1.5 1.5 0 0 1 5 3.5H7.5"/><path d="M7.5 13.5L10 19.5A1.5 1.5 0 0 0 13 19.5V14.5H18A2 2 0 0 0 20 12.5L18.5 5.5A2.5 2.5 0 0 0 16 3.5H7.5Z"/>',
    "thumbs-up": '<path d="M7.5 10.5H5A1.5 1.5 0 0 0 3.5 12V19A1.5 1.5 0 0 0 5 20.5H7.5"/><path d="M7.5 10.5L10 4.5A1.5 1.5 0 0 1 13 4.5V9.5H18A2 2 0 0 1 20 11.5L18.5 18.5A2.5 2.5 0 0 1 16 20.5H7.5Z"/>',
    "trending-up": '<path d="M3.5 17L8.5 12L12 15.5L20 7.5"/><path d="M15 7.5H20V12.5"/>',
    "triangle-alert": '<path d="M11 5.5Q12 3.5 13 5.5L20 17.5Q21 19.5 18.5 19.5H5.5Q3 19.5 4 17.5Z"/><path d="M12 8.5V12M12 15.5V16"/>',
    "user": '<circle cx="12" cy="7.5" r="3.5"/><path d="M4.5 20.5A7.5 6 0 0 1 19.5 20.5"/>',
    "users": '<circle cx="8.5" cy="7.5" r="3.5"/><path d="M3 20.5A5.5 6 0 0 1 14 20.5"/><path d="M15 3.5A3.5 3.5 0 0 1 15 10.5M16.5 14A4.5 6.5 0 0 1 21 20.5"/>',
    "x": '<path d="M6.5 6.5L17.5 17.5M17.5 6.5L6.5 17.5"/>',
}

#: The one `<svg>` a page draws once, taken out of the flow; every `use()` points into it.
#:
#: 🔴 NOT THE `hidden` ATTRIBUTE: it is HTML's, and an element in the SVG namespace ignores it, so the sprite drew
#: an empty 300×150 box at the foot of every panel page (Task 15's review, read in Chrome). The prototype's own
#: technique instead (`proto/index.html`, the sprite's line): zero width and height, and out of the flow through
#: `ui.css`'s `.sprite`, since no inline `style=` is allowed here. Not `display: none`, which a browser may
#: also apply to what a `<use>` clones from it.
SPRITE = ('<svg xmlns="http://www.w3.org/2000/svg" class="sprite" width="0" height="0" aria-hidden="true" '
          'focusable="false">'
          + "".join(f'<symbol id="i-{name}" viewBox="0 0 24 24">{inner}</symbol>' for name, inner in SYMBOLS.items())
          + "</svg>")

#: Drawn size → the class that sets it (`ui.css`); 18 is the default and needs no modifier.
_SIZES = {18: "i", 16: "i i-16", 14: "i i-14"}


def use(name: str, *, size: int = 18) -> str:
    """One icon, drawn from the sprite: `<svg class="i" aria-hidden="true"><use href="#i-house"/></svg>`.

    `KeyError` FOR A NAME THE SPRITE DOES NOT CARRY, because a `<use>` pointing at nothing draws an empty square
    and fails nowhere else; a size the sheet has no class for is refused the same way."""
    if name not in SYMBOLS:
        raise KeyError(name)
    if size not in _SIZES:
        raise KeyError(size)
    return f'<svg class="{_SIZES[size]}" aria-hidden="true"><use href="#i-{name}"/></svg>'
