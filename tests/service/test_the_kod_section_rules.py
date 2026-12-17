"""The rules the console's Kod section is drawn by (build plan part 3b), as functions: which finding is a rule's twin, what a
CWE tag says, which `lang` a model's text may carry, when the default branch counts as moved on, and which book prices a scan.

None of these needs a database or a page: they hold the edges a page's test would have to build a repository to reach.
"""
from __future__ import annotations

import ast
import datetime as dt
from importlib import resources
from types import SimpleNamespace

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox import pricing  # noqa: E402 - after the importorskip, on purpose
from diffox.arms import ARMS  # noqa: E402
from diffox.look.scan_finding import Finding  # noqa: E402
from diffox.service import code_scan_store, console_scan  # noqa: E402

AT = dt.datetime(2026, 11, 9, 12, 0, tzinfo=dt.timezone.utc)


def _finding(path="src/app.py", start=10, end=12, **over) -> Finding:
    base = dict(rank=1, severity="high", path=path, line_start=start, line_end=end, cwe="CWE-1", cls="a class",
                attacker_path="the way in", impact="what it costs", fix="what to change", excerpt=(), title="a title")
    base.update(over)
    return Finding(**base)


class TestTwins:
    """A FINDING IS A RULE'S TWIN ONLY AT THE RULE'S OWN PLACE: a file and a line inside the finding's range, ends included."""

    @pytest.mark.parametrize("line, twin", [(9, False), (10, True), (11, True), (12, True), (13, False)])
    def test_a_rule_line_is_a_twin_inside_the_findings_range_ends_included(self, line, twin):
        assert code_scan_store.is_twin("src/app.py", 10, 12, [("src/app.py", line)]) is twin

    def test_the_same_line_of_another_file_is_not_a_twin(self):
        assert code_scan_store.is_twin("src/app.py", 10, 12, [("src/other.py", 11)]) is False
        assert code_scan_store.is_twin("src/app.py", 10, 12, [("src/app.py", 11)]) is True, "positive control"

    def test_one_matching_place_among_others_is_enough(self):
        assert code_scan_store.is_twin("src/app.py", 10, 12, [("a", 1), ("b", 2), ("src/app.py", 12)]) is True

    def test_no_place_is_no_twin(self):
        assert code_scan_store.is_twin("src/app.py", 10, 12, []) is False

    def test_a_finding_of_one_line_is_a_twin_of_that_line_alone(self):
        assert code_scan_store.is_twin("f", 5, 5, [("f", 5)]) is True
        assert code_scan_store.is_twin("f", 5, 5, [("f", 4), ("f", 6)]) is False

    def test_without_twins_keeps_the_others_in_their_order(self):
        a, b, c = _finding(rank=1, path="x", start=1, end=1), _finding(rank=2, path="y", start=5, end=9), \
            _finding(rank=3, path="z", start=2, end=2)
        assert code_scan_store.without_twins([a, b, c], [("y", 7)]) == [a, c]
        assert code_scan_store.without_twins([a, b, c], []) == [a, b, c], "positive control: nothing flagged, nothing lost"


class TestTheCweTag:
    """THE MODEL WRITES THE FIELD; THE PAGE PRINTS THE NUMBER IT FINDS IN IT and nothing else of it."""

    @pytest.mark.parametrize("written, shown", [
        ("CWE-89", "CWE-89"), ("cwe-89", "CWE-89"), ("CWE 79", "CWE-79"), ("CWE: 22", "CWE-22"), ("CWE-089", "CWE-89"),
        ("CWE-798: hard-coded credentials", "CWE-798"),
    ])
    def test_the_number_is_read_out_and_worded_one_way(self, written, shown):
        assert console_scan._cwe(written) == shown

    @pytest.mark.parametrize("written", ["", "unknown", "https://cwe.mitre.org/data/definitions/89.html", "CWE", "<b>x</b>"])
    def test_a_field_without_a_cwe_number_prints_no_tag(self, written):
        assert console_scan._cwe(written) == ""


class TestTheLangMark:
    @pytest.mark.parametrize("code", ["en", "tr", "de", "es", "fr", "it"])
    def test_a_language_code_marks_the_text(self, code):
        assert console_scan._lang_attr(code) == f' lang="{code}"'

    @pytest.mark.parametrize("code", ["", 'tr" onmouseover="x', "TR", "english", "t", "tr-"])
    def test_anything_else_marks_nothing(self, code):
        assert console_scan._lang_attr(code) == ""


class TestTheBranchMovedOn:
    """AFTER THE SCAN, NOT MERELY DIFFERENT: a rule check from before the scan that names another commit says nothing, because
    the scan may have read the newer one."""

    def _pair(self, *, scan_sha="a" * 40, rules_sha="b" * 40, scan_at=AT, rules_at=AT + dt.timedelta(hours=1)):
        return (SimpleNamespace(head_sha=scan_sha, scanned_at=scan_at), SimpleNamespace(head_sha=rules_sha, scanned_at=rules_at))

    def test_a_later_check_at_another_commit_is_the_branch_moving_on(self):
        assert console_scan._branch_changed(*self._pair()) is True

    @pytest.mark.parametrize("over", [
        dict(rules_sha="a" * 40),                                   # the same commit
        dict(rules_at=AT - dt.timedelta(hours=1)),                  # a check from before the scan
        dict(rules_at=AT),                                          # the same instant is not after
        dict(scan_sha=None), dict(rules_sha=None),                  # a commit nobody recorded
        dict(scan_at=None), dict(rules_at=None),                    # a time nobody recorded
    ])
    def test_everything_else_says_nothing(self, over):
        assert console_scan._branch_changed(*self._pair(**over)) is False

    def test_the_default_pair_is_the_positive_control(self):
        assert console_scan._branch_changed(*self._pair(rules_sha="a" * 40)) is False
        assert console_scan._branch_changed(*self._pair(rules_sha="c" * 40)) is True


class TestEveryProductHasAScanBook:
    """THE CONSOLE QUEUES A SCAN ON THE BOOK OF THE ARM A REPOSITORY RUNS (`console._scan_code`), and `queue_code_scan` refuses
    a product it has no scan book for. So an arm whose review book has a mode the scan books lack would be a 500 on the first
    press of the button; it is held here instead of in a sentence that says every arm falls to one of two."""

    def test_every_arm_and_no_arm_price_a_scan(self):
        assert len(ARMS) >= 2, "floor: the registry is read"
        for arm in (None, *ARMS):
            assert pricing.book_for_arm(arm).mode in pricing.SCAN_BOOKS, arm


class TestNothingStartsACodeScanButTheCustomer:
    """THE RULE: a customer may switch scans on in Settings or press the button, but nothing automatic may draw credit
    the moment an account opens. A code scan draws the customer's credit, so what may queue one is the customer's own
    press of the button (`manual`), their own line in the question box (`ask`) and a schedule THEY switched on in
    Settings (`auto`, off until they do) — never an account's opening, a push or an errand on its own.
    `test_the_front_door_queues_security_checks.py` holds the two doors at runtime and `test_the_scheduled_code_scan.py`
    the schedule's; this holds the source: `queue_code_scan` has TWO callers. The console's `_start_code_scan` is called
    twice, by the button's route (`manual`) and by the question box (`ask`, ONLY when the whole question is the command,
    `scan_request`); and the hourly errand's `queue_due` calls it with `auto` (build plan part 3c: a switch per
    repository), a function that asks each repository's own settings whether the customer switched it on. A third caller
    is not a defect, but it is a DECISION, and the failure below says which."""

    @staticmethod
    def _triggers(source: str, function: str = "queue_code_scan") -> list:
        """The `trigger=` of every call to `function` in `source`: its literal, or None when it is not one."""
        found = []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
                if name == function:
                    trigger = next((k.value for k in node.keywords if k.arg == "trigger"), None)
                    found.append(trigger.value if isinstance(trigger, ast.Constant) else None)
        return found

    def test_the_detector_reads_a_literal_and_refuses_what_it_cannot_read(self):
        assert self._triggers('store.queue_code_scan(conn, trigger="auto")') == ["auto"]
        assert self._triggers("queue_code_scan(conn, trigger=which)") == [None], "a trigger it cannot read is not 'manual'"
        assert self._triggers("queue_code_scan(conn)") == [None]
        assert self._triggers('other_call(trigger="auto")') == [], "negative control: only that function is counted"
        assert self._triggers('_start_code_scan(conn, trigger="ask")', "_start_code_scan") == ["ask"], "and any function by name"

    def test_the_only_caller_in_the_service_is_one_helper_and_it_is_called_by_the_button_and_the_question_box(self):
        """Since the console this server drew left (2026-12-11), the API's two doors are the helper's only callers, and the
        old console's own helper (`_start_code_scan`) is called by nothing."""
        callers, helpers, starts = {}, {}, []
        for entry in resources.files("diffox.service").iterdir():
            if entry.name.endswith(".py"):
                source = entry.read_text(encoding="utf-8")
                found = self._triggers(source)
                if found:
                    callers[entry.name] = found
                asked = self._triggers(source, "request_code_scan")
                if asked:
                    helpers[entry.name] = asked
                starts += self._triggers(source, "_start_code_scan")
        assert callers == {"scan_writes.py": [None], "code_scan_store.py": ["auto"]}, (
            "a code scan draws on the customer's own key: the one call a person makes is the shared helper's "
            "(`scan_writes.request_code_scan`), whose trigger is its caller's word, and the one other is the schedule's; a "
            "further call must be the customer's own press or a schedule they switched on, and this test says which when it "
            "is built", callers)
        assert helpers == {"api_security.py": ["manual"], "api_ask.py": ["ask"]}, (
            "the shared helper is called by the API's door, a person's press (`manual`), and by the API's question box, a "
            "person asking for it in their own words (`ask`), and by nothing else", helpers)
        assert starts == [], ("the old console's helper is gone with its pages", starts)

    def test_the_schedules_call_is_in_a_function_that_reads_the_customers_own_switch(self):
        """THE `auto` CALL READS THE OPT-IN IN THE SAME PLACE (the failure above promised it): the function that makes it asks what
        `preferences.resolve_row` says of the repository's `code_scan` and acts on nothing else. A schedule that queued from the
        account alone, or from a list of its own, would draw credit nobody switched on."""
        source = (resources.files("diffox.service") / "code_scan_store.py").read_text(encoding="utf-8")
        holders = []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.FunctionDef):
                calls = [c for c in ast.walk(node) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "queue_code_scan"
                         and any(k.arg == "trigger" and isinstance(k.value, ast.Constant) and k.value.value == "auto"
                                 for k in c.keywords)]
                if calls:
                    reads = [a for a in ast.walk(node) if isinstance(a, ast.Attribute) and a.attr == "code_scan"]
                    holders.append((node.name, len(reads)))
        assert [name for name, _ in holders] == ["queue_due"], holders
        assert all(reads >= 1 for _, reads in holders), ("the function that queues an `auto` scan never reads `.code_scan`", holders)

    def test_nothing_imports_the_function_under_another_name(self):
        """An alias would hide a caller from the walk above."""
        for entry in resources.files("diffox.service").iterdir():
            if entry.name.endswith(".py"):
                for node in ast.walk(ast.parse(entry.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.ImportFrom):
                        for alias in node.names:
                            assert not (alias.name == "queue_code_scan" and alias.asname), (entry.name, alias.asname)
