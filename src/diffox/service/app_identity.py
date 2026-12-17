"""What the server calls the product, and where GitHub installs its App.

BOTH ARE THE SERVER'S. The console's install row and the operator's account menu link the App's
install page, and every page that names the product reads one spelling of it; a server without the
public site still needs both. The site's pages (`landing` and the pages that wear its chrome)
import them from here, so the link a page draws and the link the console draws are one derivation.
"""
from __future__ import annotations

import re
from typing import Optional

from diffox import naming

#: What GitHub will actually resolve: lowercase alphanumerics with interior hyphens.
#: Deliberately NOT a "does it contain junk" check — a denylist is a list of the junk
#: somebody thought of, and the slug's real shape is short enough to state.
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def install_url_for(mention: Optional[str]) -> Optional[str]:
    """GitHub's install page for this App, or `None` when the slug is not known.

    DERIVED FROM THE HANDLE THE APP ALREADY ASKED FOR, not written here. `create_app`
    resolves the handle off a single `GET /app` — asked again while it is unknown, see
    `app._identity_that_can_be_learned_late` — and the slug is that handle without its
    `@`. A literal `github.com/apps/diffox-ai` would keep rendering
    a dead button the day the App is renamed — which this project has already lived
    through once, when the panel went on saying the old name for a day.

    `None` rather than a guessed URL: a button that 404s is worse than no button,
    because the visitor blames the product rather than the link.

    🔴 AND THE PROMISE ABOVE WAS ONE THE CODE DID NOT KEEP. It read
    `mention.lstrip("@").strip()`, which turns EVERY non-empty handle into a URL — the
    strip ran second, so `" @"` survived as the slug `@` and rendered
    `github.com/apps/@/installations/new` as the front door's only button.

    The order was the symptom. The fix is the SHAPE: a GitHub App slug is
    lowercase-alphanumeric with interior hyphens, so anything else is not a handle we can
    build a link out of, and `None` is the honest answer the docstring already promised.
    """
    if not mention:
        return None
    slug = mention.strip().lstrip("@").strip()
    return (f"https://github.com/apps/{slug}/installations/new"
            if _SLUG.fullmatch(slug.lower()) else None)


def product_name() -> str:
    """What this deployment calls itself, everywhere a page says it.

    ONE DERIVATION. The legal pages state the product's name in a sentence that names a
    contracting party, so a second spelling of it here would be a page promising
    something under a name no other page uses.
    """
    return naming.PREFIX.rstrip("_").lower()
