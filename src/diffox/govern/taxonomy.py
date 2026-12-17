# src/diffox/govern/taxonomy.py
"""Governance G1 — per-finding regulator/security taxonomy tags.

Framework nexus (why every category gets these two tags):
* AISVS **AC.4.1** — the independent-review control: AI-generated code must be reviewed by an
  agent other than the one that authored it. Every finding, regardless of category, is an
  artifact of that independent-review chain, so AC.4.1 applies universally.
* EU AI Act **Art.12** (record-keeping / automatic event logging) — every finding becomes an
  immutable entry in the per-review AuditManifest (G2); that manifest *is* the Art.12
  logging artifact, so the audit-log nexus exists for every category.
* EU AI Act **Art.15** (accuracy, robustness, cybersecurity) is added only where the nexus is
  substantive: SECURITY and DATA_INTEGRITY findings speak directly to those properties.
* AISVS **AC.4.2** (execution testing on AI PRs) is added only to TEST_COVERAGE, the category
  whose findings assert missing executable evidence.

CWE choices are the closest weakness classes, not exhaustive scans; they are defaults that a
finder may extend (tag_finding merges finder-supplied tags in front of these). These tags are
advisory mappings for triage and audit, not a legal compliance determination.
"""
from __future__ import annotations

from ..models import Category, Finding, TaxonomyTags

_AISVS_INDEPENDENT_REVIEW = "AC.4.1"
_AISVS_EXECUTION_TESTING = "AC.4.2"
_EU_LOGGING = "Art.12"
_EU_ACCURACY = "Art.15"

TAXONOMY_MAP: dict[str, TaxonomyTags] = {
    # CWE-670 Always-Incorrect Control Flow Implementation;
    # CWE-691 Insufficient Control Flow Management
    Category.CORRECTNESS.value: TaxonomyTags(
        cwe=["CWE-670", "CWE-691"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING],
    ),
    # CWE-362 Improper Synchronization ('Race Condition'); CWE-366 Race Condition within a Thread
    Category.CONCURRENCY.value: TaxonomyTags(
        cwe=["CWE-362", "CWE-366"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING],
    ),
    # CWE-390 Detection of Error Condition Without Action;
    # CWE-703 Improper Check or Handling of Exceptional Conditions
    Category.SILENT_FAILURE.value: TaxonomyTags(
        cwe=["CWE-390", "CWE-703"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING],
    ),
    # CWE-20 Improper Input Validation; CWE-345 Insufficient Verification of Data Authenticity
    Category.DATA_INTEGRITY.value: TaxonomyTags(
        cwe=["CWE-20", "CWE-345"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING, _EU_ACCURACY],
    ),
    # CWE-89 SQL Injection, CWE-79 Cross-site Scripting -> OWASP A03:2021 Injection;
    # OWASP LLM05 Improper Output Handling (LLM-emitted code reaching an interpreter)
    Category.SECURITY.value: TaxonomyTags(
        cwe=["CWE-89", "CWE-79"],
        owasp=["A03:2021"],
        owasp_llm=["LLM05"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING, _EU_ACCURACY],
    ),
    # CWE-573 Improper Following of Specification by Caller (the caller/callee contract break
    # that a cross-file finding asserts); CWE-1059 Insufficient Technical Documentation
    Category.CROSS_FILE.value: TaxonomyTags(
        cwe=["CWE-573", "CWE-1059"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING],
    ),
    # CWE-440 Expected Behavior Violation (behavioral regression)
    Category.REGRESSION.value: TaxonomyTags(
        cwe=["CWE-440"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING],
    ),
    # no weakness class: the defect is missing executable evidence -> AISVS AC.4.2
    Category.TEST_COVERAGE.value: TaxonomyTags(
        aisvs=[_AISVS_INDEPENDENT_REVIEW, _AISVS_EXECUTION_TESTING],
        eu_ai_act=[_EU_LOGGING],
    ),
    # CWE-400 Uncontrolled Resource Consumption
    Category.PERFORMANCE.value: TaxonomyTags(
        cwe=["CWE-400"],
        aisvs=[_AISVS_INDEPENDENT_REVIEW],
        eu_ai_act=[_EU_LOGGING],
    ),
}

# Unknown/unmapped category: still an independently reviewed, logged event.
_FALLBACK_TAGS = TaxonomyTags(
    aisvs=[_AISVS_INDEPENDENT_REVIEW],
    eu_ai_act=[_EU_LOGGING],
)


def _merge(existing: list[str], defaults: list[str]) -> list[str]:
    """Order-preserving dedup: finder-supplied entries first, defaults appended."""
    out: list[str] = []
    for item in list(existing) + list(defaults):
        if item not in out:
            out.append(item)
    return out


def tag_finding(f: Finding) -> Finding:
    """Populate ``f.tags`` deterministically. Never mutates TAXONOMY_MAP entries.

    ``_merge`` always allocates a fresh list, so neither the map entries nor
    ``_FALLBACK_TAGS`` are ever aliased into a Finding.
    """
    key = f.category.value if isinstance(f.category, Category) else str(f.category)
    defaults = TAXONOMY_MAP.get(key, _FALLBACK_TAGS)
    current = f.tags if f.tags is not None else TaxonomyTags()
    f.tags = TaxonomyTags(
        cwe=_merge(current.cwe, defaults.cwe),
        owasp=_merge(current.owasp, defaults.owasp),
        owasp_llm=_merge(current.owasp_llm, defaults.owasp_llm),
        aisvs=_merge(current.aisvs, defaults.aisvs),
        eu_ai_act=_merge(current.eu_ai_act, defaults.eu_ai_act),
    )
    return f
