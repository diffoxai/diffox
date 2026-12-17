"""The look's tools as the look declares them: four read-only tools over the repository at the head commit, and the final
tool its answer arrives through (`FINAL_TOOL`).

A MODULE OF ITS OWN, so that the code scan (`look/scan.py`) and the console's question (`look/ask.py`), which offer the same
four reading tools, read them without importing what `look/pipeline` stands on: `review`, and through it the lens engine,
which a scan or a question never runs. `look/pipeline` re-exports both names, so every reader of `look.pipeline.TOOLS`
reads this table.
"""
from __future__ import annotations

import hashlib
import json

#: THE MEASURED ANSWER SCHEMA: the comments a finder returns — a file, a span of lines in the new version of it, a category,
#: a severity and a message — from the benchmark adapter byte for byte. Every number the look was chosen on was measured
#: with this schema, so a changed field is a different, unmeasured look: the schema is hashed at import and the import
#: stops when it is not the measured one.
SCHEMA = {
    "type": "object",
    "properties": {"comments": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "file": {"type": "string"},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"},
            "category": {"type": "string", "enum": ["correctness", "reliability", "security", "performance", "api",
                                                     "tests", "documentation", "maintainability", "dependencies",
                                                     "accessibility"]},
            "severity": {"type": "string", "enum": ["high", "medium", "low"]},
            "message": {"type": "string"},
        },
        "required": ["file", "start_line", "end_line", "category", "severity", "message"],
        "additionalProperties": False,
    }}},
    "required": ["comments"],
    "additionalProperties": False,
}

#: WHAT THE SCHEMA HASHES TO (`sha256` of `json.dumps(SCHEMA, sort_keys=True)`). Written as a literal and not derived,
#: because the check is that the schema still hashes to the measurement, not to itself. Taken on 2026-11-23 from the schema
#: `lite/prompt`'s two measured hashes covered (`MEASURED_PROMPT_SHA` and `MEASURED_LITE_SHA` at `ac868482e`), both of
#: which held, when the lite package was deleted.
MEASURED_SCHEMA_SHA = "10ef2c7bd9bda6cec59d3237e9861f36563424319626da17e05ff151e0f36e06"
SCHEMA_SHA = hashlib.sha256(json.dumps(SCHEMA, sort_keys=True).encode()).hexdigest()
if SCHEMA_SHA != MEASURED_SCHEMA_SHA:
    raise RuntimeError(f"diffox look: the answer schema is not the measured one ({SCHEMA_SHA})")

FINAL_TOOL = "submit_review"

TOOLS: list[dict] = [
    {"name": "list_dir", "description": "List a directory of the repository (at most 300 entries).",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["path"],
                      "properties": {"path": {"type": "string"}}}},
    {"name": "read_file", "description": ("Read a repository file with line numbers: the whole file up to 2000 "
                                          "lines, or from `offset` (1-based) for `limit` lines."),
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["path"],
                      "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}}},
    {"name": "grep", "description": ("Search the repository recursively with an extended regular expression. Optional: `path` "
                                     "(a directory or file), `glob` (file name pattern such as *.ts), `context` (0-5 lines "
                                     "around each match). Returns path:line:text, at most 200 lines."),
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["pattern"],
                      "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}, "glob": {"type": "string"},
                                     "context": {"type": "integer"}}}},
    {"name": "glob", "description": "Find repository files whose path matches a pattern such as **/*.yaml (at most 200).",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["pattern"],
                      "properties": {"pattern": {"type": "string"}}}},
    # STRICT (`look/pipeline`'s docstring, its third change): the API holds the input to `SCHEMA`, so `comments` arrives as an array of
    # comment objects or not at all. The four reading tools are sent as they were measured, without the flag.
    {"name": FINAL_TOOL, "description": "Give your review comments. Call exactly once, last.", "strict": True,
     "input_schema": SCHEMA},
]
