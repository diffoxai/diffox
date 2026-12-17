# tests/govern/test_taxonomy.py
import pytest

from diffox.govern.taxonomy import TAXONOMY_MAP, tag_finding
from diffox.models import Category, Finding, Severity, TaxonomyTags


def make_finding(category: Category, tags: TaxonomyTags | None = None) -> Finding:
    f = Finding(
        file="pkg/mod.py",
        line=10,
        claim="c",
        failure_scenario="input=X -> wrong output Y",
        severity=Severity.HIGH,
        category=category,
    )
    if tags is not None:
        f.tags = tags
    return f


def test_every_category_is_mapped():
    assert set(TAXONOMY_MAP) == {c.value for c in Category}


@pytest.mark.parametrize("category", list(Category))
def test_every_category_carries_independent_review_and_logging_nexus(category):
    tags = TAXONOMY_MAP[category.value]
    assert "AC.4.1" in tags.aisvs
    assert "Art.12" in tags.eu_ai_act


@pytest.mark.parametrize(
    "category,expected_cwe",
    [
        (Category.CORRECTNESS, ["CWE-670", "CWE-691"]),
        (Category.CONCURRENCY, ["CWE-362", "CWE-366"]),
        (Category.SILENT_FAILURE, ["CWE-390", "CWE-703"]),
        (Category.DATA_INTEGRITY, ["CWE-20", "CWE-345"]),
        (Category.CROSS_FILE, ["CWE-573", "CWE-1059"]),
        (Category.REGRESSION, ["CWE-440"]),
        (Category.PERFORMANCE, ["CWE-400"]),
    ],
)
def test_cwe_mapping(category, expected_cwe):
    assert TAXONOMY_MAP[category.value].cwe == expected_cwe


def test_security_category_is_fully_tagged():
    tags = TAXONOMY_MAP[Category.SECURITY.value]
    assert tags.cwe == ["CWE-89", "CWE-79"]
    assert tags.owasp == ["A03:2021"]
    assert tags.owasp_llm == ["LLM05"]
    assert "Art.15" in tags.eu_ai_act


def test_test_coverage_maps_to_aisvs_execution_testing():
    tags = TAXONOMY_MAP[Category.TEST_COVERAGE.value]
    assert tags.cwe == []
    assert tags.aisvs == ["AC.4.1", "AC.4.2"]


def test_tag_finding_populates_and_returns_same_object():
    f = make_finding(Category.CONCURRENCY)
    out = tag_finding(f)
    assert out is f
    assert f.tags.cwe == ["CWE-362", "CWE-366"]
    assert f.tags.aisvs == ["AC.4.1"]
    assert f.tags.eu_ai_act == ["Art.12"]


def test_tag_finding_is_deterministic():
    first = tag_finding(make_finding(Category.SECURITY)).tags
    second = tag_finding(make_finding(Category.SECURITY)).tags
    assert first == second
    assert first is not second


def test_tag_finding_does_not_mutate_shared_map_entries():
    a = tag_finding(make_finding(Category.PERFORMANCE))
    b = tag_finding(make_finding(Category.PERFORMANCE))
    shared = TAXONOMY_MAP[Category.PERFORMANCE.value]

    assert a.tags is not shared
    assert a.tags.cwe is not shared.cwe
    assert a.tags.cwe is not b.tags.cwe

    a.tags.cwe.append("CWE-9999")
    a.tags.aisvs.append("AC.9.9")

    assert shared.cwe == ["CWE-400"]
    assert shared.aisvs == ["AC.4.1"]
    assert b.tags.cwe == ["CWE-400"]
    assert b.tags.aisvs == ["AC.4.1"]


def test_tag_finding_merges_finder_supplied_tags_without_duplicates():
    f = make_finding(
        Category.SECURITY,
        tags=TaxonomyTags(cwe=["CWE-89", "CWE-798"], aisvs=["AC.4.1"]),
    )
    tag_finding(f)
    # finder-supplied entries come first, defaults appended, no duplicates
    assert f.tags.cwe == ["CWE-89", "CWE-798", "CWE-79"]
    assert f.tags.aisvs == ["AC.4.1"]
    assert f.tags.owasp == ["A03:2021"]


def test_tag_finding_is_idempotent():
    f = tag_finding(make_finding(Category.DATA_INTEGRITY))
    snapshot = TaxonomyTags(
        cwe=list(f.tags.cwe),
        owasp=list(f.tags.owasp),
        owasp_llm=list(f.tags.owasp_llm),
        aisvs=list(f.tags.aisvs),
        eu_ai_act=list(f.tags.eu_ai_act),
    )
    tag_finding(f)
    assert f.tags == snapshot


def test_unmapped_category_falls_back_to_baseline_tags():
    # test_every_category_is_mapped proves no real Category reaches the fallback, so the
    # defensive branch needs its own coverage: an out-of-contract value must not raise,
    # and must still carry the universal independent-review + logging nexus.
    f = make_finding(Category.CORRECTNESS)
    f.category = "not_a_real_category"
    tag_finding(f)
    assert f.tags.cwe == []
    assert f.tags.aisvs == ["AC.4.1"]
    assert f.tags.eu_ai_act == ["Art.12"]
    # the module-level fallback constant must not be aliased into the finding
    f.tags.aisvs.append("AC.9.9")
    other = make_finding(Category.CORRECTNESS)
    other.category = "another_unknown"
    tag_finding(other)
    assert other.tags.aisvs == ["AC.4.1"]
