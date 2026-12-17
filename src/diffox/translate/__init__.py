"""Turning a finding's prose into the reader's language, without touching its symbols.

The decision this package implements: translate the FIELDS, never the assembled message,
and outside the engine so that every cached judgement, every fingerprint and every
published number keeps its key. What arrives back from a translator is at most three of
four fields; the fences, the labels and the join marker are `comment/assemble`'s to place.
"""
