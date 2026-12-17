"""Deterministic JSON, the one serialisation every hash in a review's record is taken over (`govern/manifest`, `review`'s
review id) and the one the hosted service hashes a finding's fields with.

A MODULE OF ITS OWN so that the service reads it without importing `govern/manifest`, which stands on the lens engine's
verification corridor: the API process used to load that corridor for this one function. `govern/manifest` imports it from
here, so its readers keep the name.
"""
from __future__ import annotations

import json


def canonical_json(obj: dict) -> str:
    """Deterministic JSON: sorted keys, no whitespace, unicode kept verbatim."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
