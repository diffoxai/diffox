"""Which client answers a READER-seat model id: Anthropic's own API, for a priced `claude-` id, and nothing else.

ONE PREDICATE FOR TWO READERS. The hosted service refuses a reader model this does not name and builds the client for
one it does; written twice they would search two sets, which is `CLAUDE.md`'s first rule about gates.

ANTHROPIC'S, DIRECT, WITH NO OTHER COMPANY BEHIND IT. The reader seat carries a finding's text — the customer's code,
quoted — to whoever answers it, and the privacy page names Anthropic alone. Until 2026-10-23 a `claude-` seat was the
vendor's API first and ONE call to the same model through the gateway when that raised (`DirectThenGateway`, pinned to
Anthropic and still carried by the gateway), and a gateway or a Gemini id was a seat of its own. Each reached a
company the page had to name, and all three are gone.
"""
from __future__ import annotations

from typing import Optional

#: The one client family a reader seat may be: Anthropic's own API (`llm/client.LLMClient`).
ANTHROPIC = "anthropic"


def route(model: Optional[str]) -> Optional[str]:
    """`ANTHROPIC` when `model` is a reader seat diffox serves, or `None` when it is not.

    A `claude-` id needs a price row: a call to an unpriced model is recorded with no cost and its stage is billed as
    unpriced (`client.call_cost`, `LLMClient.dollars`). It no longer needs a gateway id beside it — that was the
    fallback's, and the fallback is gone. Every other id, a gateway's or Google's, names a company the privacy page
    does not, and has no route."""
    from diffox.llm.client import PRICE_BY_MODEL  # noqa: PLC0415

    name = (model or "").strip()
    return ANTHROPIC if name.startswith("claude-") and name in PRICE_BY_MODEL else None
