from __future__ import annotations

_SEVERITY_ENUM = ["critical", "high", "medium", "low"]
_CATEGORY_ENUM = [
    "correctness",
    "concurrency",
    "silent_failure",
    "data_integrity",
    "security",
    "cross_file",
    "regression",
    "test_coverage",
    "performance",
]

#: Free-text caps, sent to the provider as `maxLength` so the model is TOLD the bound
#: rather than having its answer cut afterwards. The render caps each FIELD at or above
#: these, so a model that respects the schema is never truncated and one that ignores it
#: degrades to an ellipsis instead of to an unbounded comment.
#:
#: 🔴 AND THAT LAST CLAUSE WAS FALSE FOR AS LONG AS THE FIELD CAPS WERE THE ONLY CAPS.
#: A per-FIELD bound is not a bound on the comment: `comment/untrusted.md_block` applies
#: it to each fenced REGION, so a `failure_scenario` of 50 closed fences of 1,200
#: characters (60,449 in) rendered a 60,706-character findings section — every cap in this
#: file respected, and past GitHub's 65,536-character comment body, where the POST fails
#: and the whole paid review is lost. Two TOTAL bounds now stand under these:
#: `summary.MESSAGE_LIMIT` over the assembled message and `untrusted._block_ceiling`
#: over one block, both derived from the numbers below rather than picked, so the sentence
#: above describes the render again. What is bounded is the text the model wrote, not the
#: escaped form of it — escaping expands, six characters per `"` — so the printed comment
#: is bounded at a MULTIPLE of these caps and not at these caps.
#:
#: 🔴 AND "THE SENTENCE ABOVE DESCRIBES THE RENDER AGAIN" WAS TRUE OF ONE FINDING AND
#: NOT OF THE COMMENT. Both of those bounds are PER FINDING — `MESSAGE_LIMIT` over one
#: message and `_block_ceiling` over one block of it — and the comment carries one block
#: per PUBLISHED finding, so the multiple is how many a review publishes: `Config.attention_budget`,
#: 8, then; `look.pipeline.MAX_COMMENTS` since that field went on 2026-11-25.
#: Measured on the shipped renderer: 1 hostile finding renders 10,083 characters, 4 render
#: 39,885 and 8 render 79,453, past the 65,536 named above with every cap in this file
#: respected. `summary.BODY_LIMIT` is the bound on the body itself and is the only one
#: of the four that is measured on the string that is POSTed.
#:
#: 🔴 "THE RENDER TRUNCATES AT THE SAME VALUES" IS WHAT THIS SAID, AND BOTH HALVES OF THE
#: SENTENCE AFTER IT WERE FALSE. `pr_summary.DETAIL_LIMIT` was applied to the rendered
#: BLOCK, and a block carries a label and two fences of its own — so a `fix` of exactly
#: `MAX_FIX_CHARS` came to 1223 characters and was ALWAYS truncated, a model doing exactly
#: what it was told losing its closing fence for it. And `md_text` escaped BEFORE it
#: truncated, so a conformant claim carrying angle brackets went over the cap on the
#: escaping alone and a cut landing inside `&amp;` printed `&a…`. Both are fixed on the
#: render side rather than by moving these numbers: the cap now applies to the field, and
#: to the text as the model wrote it. What is bounded is what the reviewed repository can
#: make us print, which is the quantity these exist for.
#:
#: THE RENDER CAPS ARE NOT EQUAL TO THESE, THEY ARE AT LEAST THESE, and one of them
#: covers two fields: a detail block holds the scenario, the evidence or the fix, so
#: `DETAIL_LIMIT` is the largest of the three and a conformant quote (800) is well under
#: it. Only the pairing direction that matters is pinned — the render never cuts a
#: conformant answer.
#:
#: The renderer's own constants (`comment/summary.py`) are pinned against these by a
#: test rather than imported — the rule that held while it lived outside the wheel.
MAX_CLAIM_CHARS = 400
MAX_SCENARIO_CHARS = 1200
MAX_FIX_CHARS = 1200
MAX_QUOTE_CHARS = 800
#: A file NAME, not file CONTENT. Named `MAX_FILE_CHARS` for one commit, 100 lines and one
#: package away from `harness/prepare._MAX_FILE_CHARS = 400_000`, which bounds the
#: contents — two importable constants, one name, three orders of magnitude apart. Renamed
#: before anything depended on it.
MAX_PATH_CHARS = 500

# {findings: [{file,line?,existing_code,claim,failure_scenario,severity,category,fix?}]}
# Positioning is snippet-derived: `existing_code` is REQUIRED and `line` is a
# nullable hint the engine ignores. Structured-output-safe: every property is in
# `required`; domain-optional fields are modeled as nullable.
FINDING_LIST_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings"],
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "file",
                    "line",
                    "existing_code",
                    "claim",
                    "failure_scenario",
                    "severity",
                    "category",
                    "fix",
                    "self_confidence",
                ],
                "properties": {
                    "file": {"type": "string", "maxLength": MAX_PATH_CHARS},
                    # ignored by the engine; kept so the model can babble a hint
                    "line": {"type": ["integer", "null"]},
                    # verbatim snippet of ADDED lines — the real position source
                    "existing_code": {"type": "string", "maxLength": MAX_QUOTE_CHARS},
                    "claim": {"type": "string", "maxLength": MAX_CLAIM_CHARS},
                    "failure_scenario": {"type": "string", "maxLength": MAX_SCENARIO_CHARS},
                    "severity": {"type": "string", "enum": _SEVERITY_ENUM},
                    "category": {"type": "string", "enum": _CATEGORY_ENUM},
                    # optional in the domain: modeled as nullable so structured
                    # output can still require every property.
                    "fix": {"type": ["string", "null"], "maxLength": MAX_FIX_CHARS},
                    # The FINDER's own probability that this is a real defect.
                    #
                    # Our calibrated confidence is a function of (verdict, severity)
                    # and nothing else, so the model's own uncertainty has never
                    # reached the ranker — whose only other Phase 0 signal is
                    # severity, which agrees with the human label 34% of the time.
                    # A model-emitted confidence in the structured finding is
                    # what carries it there.
                    #
                    # Declared LAST so the model commits to the claim, the scenario
                    # and the severity before it is asked how sure it is. A
                    # confidence written first becomes a target the rest of the
                    # object is written to justify.
                    "self_confidence": {"type": "number"},
                },
            },
        }
    },
}


#: THE LENS ENGINE'S OTHER SCHEMAS WENT WITH IT ON 2026-11-24 (step 6b-3 of the one-engine removal): the discrepancy
#: class's variant, the finder's per-review variant in the reader's language (`finding_list_schema`), and the corridor's
#: verdict, K3 walk and re-anchor shapes. `FINDING_LIST_SCHEMA` above stays while the gateway probes send it, until they
#: go with the gateway clients.

# {summary: str, change_type: str}
INTENT_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "change_type"],
    "properties": {
        "summary": {"type": "string"},
        "change_type": {"type": "string"},
    },
}


def open_objects(schema: dict) -> list[str]:
    """Every object in `schema` the gateway's strict mode would refuse, as `path: why`.
    Empty means closed everywhere.

    🔴 ONE READING OF THE RULE, because it was learned twice in one day (2026-09-06).
    The gateway's structured output answers a schema with an open object with
    `400 'additionalProperties' is required to be supplied and to be false`, and the
    client absorbs that into the stage's envelope: the translation stage ran as one call
    per review at $0.0000 for three hours after one change, and the title stage as
    `titled=0 error=RuntimeError seconds=0.4` for every review after another moved it to
    the same seat. Measured live against the seat: closing only the ROOT still answered
    400, closing only the nested `items` object passed — the provider enforces the rule
    on nested objects and tolerates an open root, which is how `fix/synth._SCHEMA` (flat)
    kept working while the two nested shapes died. This reads EVERY object, root
    included, so a shape does not pass on one provider's leniency.

    `required` must name every property: strict mode refuses an optional field, which is
    why `translate/fields._prompt` asks for a field the finding does not have as an
    empty string it never reads.
    """
    found: list[str] = []

    def walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                if node.get("additionalProperties") is not False:
                    found.append(f"{path}: additionalProperties is not false")
                props = set(node.get("properties", {}) or {})
                required = set(node.get("required", []) or [])
                if props != required:
                    found.append(f"{path}: required {sorted(required)} != "
                                 f"properties {sorted(props)}")
            for key, value in node.items():
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                walk(value, f"{path}[{i}]")

    walk(schema, "$")
    return found
