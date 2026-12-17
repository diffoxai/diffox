"""The fixed check asks what was measured (spec 2026-11-02, R4; `service/fixed`).

THE PROMPT IS THE MEASURED ONE, BYTE FOR BYTE. The measurement's script of 2026-11-02 holds the text that closed
none of the 35 hardest findings; that script is not in git, so the text is held here by its hash — a
change to it is a new prompt, which is a new measurement, not an edit. The user message is the measured layout with one
instruction after it (`reason`), and the schema is the measured two fields with `reason` after the verdict, where it
cannot move it.
"""
import hashlib

from diffox.fanout import DONE, RAISED, Ran
from diffox.service import fixed

#: sha256 of `m2_check_v2.SYSTEM`, read off the measured script on 2026-11-02.
MEASURED_SYSTEM = "0c8860946add09bfdb0b89eafc5072ba00bf4921a092c8d2cc928ba83910eb8d"


def test_the_system_prompt_is_the_measured_text():
    assert hashlib.sha256(fixed.SYSTEM.encode()).hexdigest() == MEASURED_SYSTEM


def test_the_schema_writes_the_evidence_then_the_verdict_then_the_reason():
    assert list(fixed.SCHEMA["properties"]) == ["evidence", "verdict", "reason"]
    assert fixed.SCHEMA["required"] == ["evidence", "verdict", "reason"]
    assert fixed.SCHEMA["properties"]["verdict"]["enum"] == ["fixed", "still_present", "unsure"]


def _q(**kw):
    args = dict(comment_id=7, path="app/pay.py", line=12, start=None,
                body="🟠 **Uyarı** · doğruluk\n**Negative amounts**\nThe claim.\n<!-- diffox:f=abc -->\n"
                     "<details><summary>fix</summary>prompt</details>\n<sub>👍 / 👎</sub>\n✅ old line",
                then=[f"line {i}" for i in range(1, 60)], now=[f"line {i}" for i in range(1, 60)], replies=["I kept it."])
    args.update(kw)
    return fixed.question(**args)


def test_the_finding_is_read_as_its_reader_first_saw_it():
    q = _q()
    assert q.finding == "🟠 **Uyarı** · doğruluk\n**Negative amounts**\nThe claim."


def test_the_old_code_is_numbered_around_the_line_and_a_small_file_is_shown_whole():
    q = _q()
    assert q.then.split("\n")[0] == "    1  line 1" and q.then.split("\n")[-1] == "   42  line 42"
    assert q.now_note == "the whole file" and q.now.count("\n") == 58
    assert q.diff == "(no change to this file)"


def test_a_large_file_is_a_window_and_a_gone_file_is_said():
    big = [f"x = {'y' * 600}  # {i}" for i in range(1, 200)]
    assert _q(now=big).now_note == "lines around 12"
    gone = _q(now=None)
    assert gone.now_note == "it is gone" and gone.diff.startswith("--- a/app/pay.py")


def test_the_user_message_is_the_measured_layout_and_then_the_reason():
    text = fixed.user_text(_q(now=["line 1", "changed"]), "tr")
    measured = text.split("\n\nAfter the verdict")[0]
    assert measured.startswith("File: app/pay.py\n\nThe finding, as posted against line 12:\n<finding>\n")
    assert "\n</finding>\n\nThe code then (around the finding):\n<then>\n" in measured
    assert measured.endswith("Replies under the finding:\n<replies>\nI kept it.\n</replies>")
    assert text.endswith("one short sentence in Turkish saying what the current code does that makes the finding no "
                         "longer true, with no markdown; otherwise an empty string.")


def _fan(results):
    def fan_out(items, work, *, deadline_s=None):
        return results
    return fan_out


def test_every_question_gets_an_answer_and_only_a_well_formed_fixed_closes():
    qs = [_q(comment_id=n) for n in (1, 2, 3, 4)]
    results = [Ran(state=DONE, value={"evidence": "e", "verdict": "fixed", "reason": " Now guarded. "}),
               Ran(state=RAISED, error="APIError: 529"),
               Ran(state=DONE, value={"evidence": "e", "verdict": "maybe", "reason": ""}),
               Ran(state=DONE, value={"evidence": "e", "verdict": "still_present", "reason": ""})]
    got = fixed.ask(qs, client=object(), lang="en", fan_out=_fan(results))
    assert [(a.comment_id, a.verdict, a.reason) for a in got] == [
        (1, "fixed", "Now guarded."), (2, "unsure", None), (3, "unsure", None), (4, "still_present", None)]
    # A CALL THAT NEVER ANSWERED IS TOLD APART FROM AN ANSWER OF "UNSURE": only an answer is recorded as asked
    # (`handler._check_fixed`), so a dead call is asked again next round.
    assert [a.answered for a in got] == [True, False, False, True]
    sure = fixed.ask([_q(comment_id=5)], client=object(), lang="en",
                     fan_out=_fan([Ran(state=DONE, value={"evidence": "e", "verdict": "unsure", "reason": "Can't tell."})]))
    assert (sure[0].verdict, sure[0].answered) == ("unsure", True), "the model's own unsure is an answer"



# --- the fixed line takes the place of an older notice (`addressed.note(replace=True)`) -------------------------------

def _comment_api(body):
    state = {"body": body, "patched": 0}

    def request(method, path, *, token=None, body=None):
        if method == "PATCH":
            state["patched"] += 1
            state["body"] = body["body"]
        return 200, {"body": state["body"]}
    return state, request


def test_the_fixed_line_replaces_a_lines_changed_notice_and_writes_once():
    from diffox.service import addressed

    told = addressed.noted_body("🟠 **Uyarı**\n**Negative amounts**\nA claim.\n<!-- diffox:f=abcdef -->",
                                line="These lines changed in `1111111`.")
    state, request = _comment_api(told)
    assert addressed.note("acme/api", 7, line="Fixed in `2222222` — guarded.", token="t", request=request,
                          replace=True) is True
    assert state["body"].count("✅ ") == 1 and "Fixed in `2222222` — guarded." in state["body"]
    assert "These lines changed" not in state["body"] and addressed.is_noted(state["body"])
    assert state["body"].startswith("🟠 **Uyarı**\n**Negative amounts**\nA claim.\n<!-- diffox:f=abcdef -->")
    assert addressed.note("acme/api", 7, line="Fixed in `2222222` — guarded.", token="t", request=request,
                          replace=True) is True and state["patched"] == 1, "the same line again writes nothing"


def test_without_replace_a_told_comment_is_left_as_it_was():
    from diffox.service import addressed

    told = addressed.noted_body("body\n<!-- diffox:f=abcdef -->", line="These lines changed in `1111111`.")
    state, request = _comment_api(told)
    assert addressed.note("acme/api", 7, line="other", token="t", request=request) is False and state["patched"] == 0
