# tests/llm/test_openrouter_lenient_parse.py
"""A verbatim code quote contains newlines, and unescaped they are invalid JSON.

THE DEFECT. The finder contract requires `existing_code` to be a VERBATIM substring of
the diff. A multi-line quote therefore carries literal newlines, and `json.loads`
rejects those inside a string value by default — `Invalid control character`. So a model
that does not escape them returns a body that is right in content and unparseable as
JSON, and the engine records a dead lens.

Measured on `stealth/ox-alpha` (2026-08-21): 34 of 142 lens calls, 24%, every one a
200 whose text began `{"findings": [...`. Forced multi-line quoting over four draws
put raw control characters in three of them; `strict=False` recovered 3 of 3 and
left 0 unrecoverable.

WHY LENIENCY CANNOT MOVE A PUBLISHED NUMBER, which is the claim that makes this
shippable rather than a rewrite of the measurement baseline: the default parser is a
strict SUBSET of the lenient one. Every body that parsed before parses identically now;
only bodies that previously RAISED can change. Both halves are asserted below, because
"it is a superset" is exactly the kind of reasoning that is true until someone widens it
by one more rule.
"""
from __future__ import annotations

import json

import pytest

from diffox.config import Config
from diffox.llm.openrouter import _loads

#: A finding whose `existing_code` spans two lines, escaped correctly. This is what a
#: well-behaved model sends and what the strict parser has always accepted.
ESCAPED = '{"findings": [{"existing_code": "def f():\\n    return 1"}]}'

#: The SAME finding with the newline left raw — byte-for-byte what ox-alpha returns.
#: Written with an explicit "\n" inside the JSON string so the defect is visible in the
#: source rather than hidden behind an escape that the test file itself performs.
RAW = '{"findings": [{"existing_code": "def f():\n    return 1"}]}'


def test_the_raw_newline_body_is_the_defect_and_not_a_typo_in_this_file():
    """Guards every assertion below it: if `RAW` were accidentally well-formed, the
    recovery test would pass against any parser at all, including the old one."""
    with pytest.raises(ValueError, match="Invalid control character"):
        json.loads(RAW)


def test_a_raw_newline_inside_a_quote_is_recovered():
    assert _loads(RAW) == {"findings": [{"existing_code": "def f():\n    return 1"}]}


def test_the_recovered_quote_is_the_code_itself_not_a_repaired_string():
    """Nothing is rewritten — the bytes the model sent are parsed with one rule relaxed.
    A "repair" that stripped or escaped the newline would silently change the quote the
    `quote_gate` then matches against the diff, turning a recovery into a fabricated
    claim about a real line of code."""
    assert _loads(RAW)["findings"][0]["existing_code"] == "def f():\n    return 1"
    assert _loads(RAW) == json.loads(ESCAPED)


@pytest.mark.parametrize("body", [
    "{}",
    '{"findings": []}',
    ESCAPED,
    '{"findings": [{"claim": "a \\"quoted\\" word", "self_confidence": 0.95}]}',
    '{"a": null, "b": [1, 2, 3], "c": {"d": true}}',
    '{"unicode": "satır \\u00e7 é 中"}',
])
def test_every_body_that_parsed_before_parses_identically(body):
    """The half that protects every arm on disk. `strict=False` relaxes ONE rule in ONE
    direction; if a future edit widens this helper further, this is what goes red."""
    assert _loads(body) == json.loads(body)


@pytest.mark.parametrize("body", [
    "not json at all",
    "**Finding 1 — the model answered in prose**",
    '{"findings": [',
])
def test_genuinely_broken_bodies_still_raise(body):
    """Leniency is not tolerance. A prose answer and a truncated object must still reach
    the caller as failures — the `lens_failures` record is what made the ox-alpha defect
    visible in the first place, and a parser that swallowed them would have hidden it."""
    with pytest.raises(ValueError):
        _loads(body)


def test_the_failure_names_the_envelope_that_was_actually_sent():
    """The message used to say "was sent a strict json_schema" unconditionally, on both
    parse paths — so every model in `_NO_STRICT_JSON_SCHEMA` failed with a sentence
    naming a request nobody made. It cost this repository's own operator a wrong-path
    detour on 2026-08-21, re-checking an edit that had in fact applied."""
    from diffox.llm.openrouter import OpenRouterClient

    c = OpenRouterClient.__new__(OpenRouterClient)
    c.config = Config()
    c.model = "stealth/ox-alpha"          # a member of _NO_STRICT_JSON_SCHEMA
    c.alias = None
    c.retries = 0
    c.backoff = 0.0
    c.usage = []
    c._api_key = "unit-test-key"
    c.reasoning = None
    c.provider = None
    c._warned_models = set()
    c._post = lambda body: {
        "choices": [{"message": {"content": "**Finding 1 — prose**"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                  "completion_tokens_details": {"reasoning_tokens": 0},
                  "prompt_tokens_details": {"cached_tokens": 0}},
    }

    with pytest.raises(RuntimeError) as exc:
        c.complete_structured(system="s", user="u",
                              schema={"type": "object", "properties": {}})
    assert "was sent json_object" in str(exc.value)
    assert "strict json_schema" not in str(exc.value)


def test_the_failure_carries_the_decoders_own_reason():
    """Without it the only evidence is the first 300 characters of the body, and those
    belong to the model, not to the defect. Measured 2026-08-21: the raw-newline class
    was diagnosable because the break fell inside the quote; a SECOND class on the
    `oxalpha5b` arm was not, because every failing body spent the whole quote on a long
    Java path. The decoder names the broken rule and its position for free."""
    from diffox.llm.openrouter import OpenRouterClient

    c = OpenRouterClient.__new__(OpenRouterClient)
    c.config = Config()
    c.model = "stealth/ox-alpha"
    c.alias = None
    c.retries = 0
    c.backoff = 0.0
    c.usage = []
    c._api_key = "unit-test-key"
    c.reasoning = None
    c.provider = None
    c._warned_models = set()
    # A body whose ONLY defect is late in the string — exactly the shape the 300-char
    # quote cannot show. `\\p` is not a legal JSON escape.
    bad = '{"findings": [{"file": "' + "a" * 300 + '", "existing_code": "x\\p"}]}'
    c._post = lambda body: {
        "choices": [{"message": {"content": bad}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                  "completion_tokens_details": {"reasoning_tokens": 0},
                  "prompt_tokens_details": {"cached_tokens": 0}},
    }

    with pytest.raises(RuntimeError) as exc:
        c.complete_structured(system="s", user="u",
                              schema={"type": "object", "properties": {}})
    msg = str(exc.value)
    assert "Invalid \\escape" in msg, "the decoder's own reason must survive"
    assert "char 3" in msg or "column" in msg, "and its position"


def test_the_failure_does_NOT_quote_what_the_model_SAID():
    """🔴 THE QUOTE WAS THE CUSTOMER'S CODE, AND IT WAS PERSISTED. This message carried
    `text[:300]!r}`, the finder is instructed to quote `existing_code` VERBATIM, and the
    string travels `hunt/ensemble.py`'s `lens_failures` → `usage.json` → `records`'
    `reviews.usage` → the operator console, bounded nowhere in between. Measured: 618
    recorded reasons across 156 `findings.json`, median 433 characters, 614 of them
    carrying code or path markers and 510 containing `existing_code` verbatim.
    `legal/data.html` says of the customer's code that there is "no column to put it in";
    `reviews.usage` was that column.

    WHAT STAYS IS THE DIAGNOSIS AND NOT THE EVIDENCE: which model, which envelope, how
    much came back, and the decoder's own sentence — asserted here so a future edit cannot
    buy the quote back by widening any of them. `GeminiClient._reason` has refused to
    record provider text for exactly this reason since it was written."""
    from diffox.llm.openrouter import OpenRouterClient

    c = OpenRouterClient.__new__(OpenRouterClient)
    c.config = Config()
    c.model = "stealth/ox-alpha"
    c.alias = None
    c.retries = 0
    c.backoff = 0.0
    c.usage = []
    c._api_key = "unit-test-key"
    c.reasoning = None
    c.provider = None
    c._warned_models = set()
    # A PROSE ANSWER SHAPED LIKE THE ONES THAT WERE RECORDED: a sentence, then a fenced
    # quote of the file under review. `SECRET_TOKEN` stands in for the customer's line.
    said = ('Here is what I found in `app/pay.py`:\n\n```python\n'
            'api_key = "SECRET_TOKEN"\ncharge(SECRET_TOKEN)\n```\n')
    assert said.count("SECRET_TOKEN") == 2, "positive control: the body really carries it"
    c._post = lambda body: {
        "choices": [{"message": {"content": said}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                  "completion_tokens_details": {"reasoning_tokens": 0},
                  "prompt_tokens_details": {"cached_tokens": 0}},
    }

    with pytest.raises(RuntimeError) as exc:
        c.complete_structured(system="s", user="u",
                              schema={"type": "object", "properties": {}})
    msg = str(exc.value)
    assert "SECRET_TOKEN" not in msg, "the model's own words may not enter the record"
    assert "are not JSON" in msg, "and the failure still says what happened"
    assert "stealth/ox-alpha" in msg and "was sent json_object" in msg
    # `said.strip()`: the answer is read stripped (`_call_and_read`), and the length in
    # the message is of what was PARSED — asserting `len(said)` would pass on any
    # off-by-one and fail on the newline this fixture happens to end with.
    assert f"{len(said.strip())} chars" in msg, "the length is the evidence that is left"
    assert "Expecting value" in msg, "the decoder's own sentence is the other half"
