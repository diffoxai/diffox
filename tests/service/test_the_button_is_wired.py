# tests/service/test_the_button_is_wired.py
"""The suggestion reaching the comment GitHub draws a button on.

WHAT THIS DEFENDS is a join between two objects that do not know about each other: the
DIAGNOSTIC decides where a comment goes, and the CAPTURE ROW carries the anchor a patch
is built from. They meet on the short fingerprint, and nothing else in the process holds
both — so a rename on either side is a review that silently stops offering buttons.
"""
from __future__ import annotations

import json

from diffox.service import handler
from diffox.service.bill import Bill
from diffox.service.comment import Standing

_DIFF = ("diff --git a/src/a.py b/src/a.py\n"
         "--- a/src/a.py\n+++ b/src/a.py\n"
         "@@ -8,2 +8,4 @@\n context\n context\n+    for i in range(3):\n+        call()\n")


def _diag(short="abc123", start=10, end=11):
    return {
        "message": f"a claim\n\n<!-- diffox:f={short}def456 -->",
        "severity": "ERROR",
        "location": {"path": "src/a.py",
                     "range": {"start": {"line": start}, "end": {"line": end}}},
        "code": {"value": "Logic & Correctness"},
    }


def test_a_placed_finding_carries_the_suggestion_it_was_given(monkeypatch):
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = {}

    def _suggest(ids):
        asked["ids"] = set(ids)
        return {"abc123": "    for i in range(3):\n        retry(call)"}

    comments, placed = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t", suggest=_suggest)

    assert len(comments) == 1
    assert "```suggestion\n    for i in range(3):\n        retry(call)\n```" \
        in comments[0]["body"]
    # 🔴 THE BOUND. Only a finding that got its own hunk can carry a suggestion — a
    # summary has no lines to apply one to — so the ids handed to the synthesiser are
    # the PLACED ones and never every finding in the capture.
    assert asked["ids"] == {"abc123"}
    # THE SECOND RETURN VALUE IS WHAT THE SUMMARY SUBTRACTS, and it names POSITIONS: the
    # short id is not unique within a review (see `_SAME` below), so it cannot.
    assert placed == {0}


def test_a_finding_with_no_suggestion_is_still_posted(monkeypatch):
    # A refused patch is a DOWNGRADE, never a discard: the finding ships without a
    # button, which is what every finding did before this existed.
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {})
    assert len(comments) == 1 and "```suggestion" not in comments[0]["body"]


def test_no_synthesiser_means_no_call_and_no_button(monkeypatch):
    # Positive control for the two above, and the shape of the kill switch being off.
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t")
    assert len(comments) == 1 and "```suggestion" not in comments[0]["body"]


def test_a_synthesiser_that_raises_costs_the_buttons_and_not_the_review(monkeypatch):
    # This sits in front of `post`, where an exception returns the delivery to `pending`
    # and buys the whole review a second time. `suggestions_for` raises nothing, but the
    # client it builds is not ours and the guard is what makes that a promise.
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    def _boom(ids):
        raise RuntimeError("the patch model is down")

    comments, placed = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t", suggest=_boom)
    assert len(comments) == 1 and "```suggestion" not in comments[0]["body"]
    assert placed == {0}

def test_a_collapsed_anchor_keeps_its_comment_and_loses_its_button(monkeypatch):
    # 🔴 A suggestion replaces THE LINES ITS COMMENT IS ANCHORED TO. `placement` collapses
    # a range whose ends are in two different hunks down to the end line — so a
    # replacement for lines 10-11 attached there would delete line 60 and write two, and
    # leave line 10 in the file. The comment still goes up; only the button is refused.
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    two_hunks = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
                 "@@ -8,2 +8,4 @@\n c\n c\n+    for i in range(3):\n+        call()\n"
                 "@@ -55,2 +58,4 @@\n c\n c\n+    x = 1\n+    y = 2\n")
    comments, _ = handler._inline_comments(
        [_diag(start=10, end=60)], json.dumps({"diff": two_hunks}), object(), token="t",
        suggest=lambda ids: {"abc123": "    a()\n    b()"})
    assert len(comments) == 1, comments
    assert "start_line" not in comments[0]
    assert "```suggestion" not in comments[0]["body"]


def test_a_suggestion_for_an_id_nobody_asked_about_is_not_rendered(monkeypatch):
    # TWO GUARDS, ONE FACT, AND BOTH LOAD-BEARING. The `wanted` filter bounds the SPEND;
    # this one bounds the RENDER. They are not the duplication CLAUDE.md calls a defect,
    # because `suggest` is a callable the caller supplies and what it returns is not ours
    # to assume: a synthesiser answering for an id it was never handed would otherwise
    # put a multi-line replacement on a collapsed anchor. Written after the mutation
    # "offer the button on a collapsed anchor" SURVIVED — the first test could not see
    # it, because with `wanted` empty the dict was empty either way.
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    two_hunks = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
                 "@@ -8,2 +8,4 @@\n c\n c\n+    for i in range(3):\n+        call()\n"
                 "@@ -55,2 +58,4 @@\n c\n c\n+    x = 1\n+    y = 2\n")
    #
    # TWO FINDINGS ON PURPOSE. With only the collapsed one, `suggest` is never called at
    # all and the dict is empty either way — the mutation survives a test that looks like
    # it covers it. One finding that FITS is what makes the call happen, and the second
    # id in the answer is what the render guard has to refuse.
    asked = {}

    def _overreaching(ids):
        asked["ids"] = set(ids)
        return {"aaa111": "    ok()", "bbb222": "    a()\n    b()"}

    comments, _ = handler._inline_comments(
        [_diag("aaa111", start=10, end=11), _diag("bbb222", start=10, end=60)],
        json.dumps({"diff": two_hunks}), object(), token="t", suggest=_overreaching)

    assert asked["ids"] == {"aaa111"}, "the collapsed one must not be paid for"
    bodies = {c["body"].count("```suggestion") for c in comments}
    fitting = next(c for c in comments if "start_line" in c)
    collapsed = next(c for c in comments if "start_line" not in c)
    assert "```suggestion" in fitting["body"]
    assert "```suggestion" not in collapsed["body"], bodies


# --- the synthesiser the review actually hands over --------------------------------

def _capture(tmp_path, fingerprint="abc123def456"):
    path = tmp_path / "capture.jsonl"
    path.write_text(json.dumps({
        "fingerprint": fingerprint, "published": True,
        "finding": {"file": "src/a.py", "claim": "c", "fix": "retry",
                    "anchor": {"existing_code": "    for i in range(3):\n        call()",
                               "start_line": 10, "end_line": 11, "method": "exact"}}}),
        encoding="utf-8")
    return path


def test_the_kill_switch_off_means_no_synthesiser_at_all(tmp_path):
    # NOT "a synthesiser that returns nothing": a review with the switch off must not
    # read the capture, build a client or ask a model, and `None` is the only shape that
    # says so at the call site.
    from dataclasses import replace as _replace

    from diffox.service.settings import Settings
    off = _replace(Settings(database_url="x", webhook_secret="y", app_id="1"),
                   suggest_fixes=False)
    assert handler._suggester(_capture(tmp_path), bill=Bill(), settings=off) is None


def test_a_missing_capture_costs_the_buttons_and_says_so(tmp_path, capsys):
    from diffox.service.settings import Settings
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    suggest = handler._suggester(tmp_path / "nothing.jsonl", bill=Bill(), settings=on)
    assert suggest({"abc123"}) == {}
    assert "capture" in capsys.readouterr().err


def test_the_funnel_reaches_the_journal_even_when_nothing_was_offered(tmp_path,
                                                                     monkeypatch,
                                                                     capsys):
    # 🔴 CLAUDE.md's MOST EXPENSIVE DEFECT CLASS. An empty `{}` is byte-identical for a
    # review whose findings were all unanchored, a client that could not be built, and a
    # gate that refused everything. The journal line is what separates them, and this
    # process writes no manifest.
    from diffox.fix import publish as fix_publish
    from diffox.service.settings import Settings

    # THE FAKE CARRIES THE REAL SIGNATURE. It broke when the gateway key was
    # threaded through, which is what a fake is FOR — `lambda *a, **k` would have
    # swallowed the change and hidden a contract this repository has already paid
    # for once.
    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model=None: (object(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={}, eligible=3, attempted=3, refused=2, errored=1,
                            seconds=4.5))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    bill = Bill()
    out = handler._suggester(_capture(tmp_path), bill=bill, settings=on)({"abc123"})
    err = capsys.readouterr().err
    assert out == {}
    for number in ("3", "2", "1", "4.5"):
        assert number in err, err
    # 🔴 AND THE FUNNEL REACHES THE BILL, NOT ONLY THE JOURNAL. This stage's money was
    # printed on the line above and recorded nowhere, so `reviews.dollars` under-reported
    # every review that offered a button. `attempted` is the call count the funnel already
    # publishes; `dollars` is `None` here because this fixture's `Suggestions` names none,
    # and `None` is what an unpriceable stage must stay.
    assert bill.as_usage()["stages"]["suggestions"] == {"dollars": None, "calls": 3}


def test_the_suggestion_clients_OWN_LEDGER_reaches_the_reviews_CallLog(tmp_path,
                                                                       monkeypatch):
    """🔴 YAZMA YOLUNUN ÜÇTE BİRİ KAPSAMSIZDI — `test_the_titles_are_wired.py`'nin ikizi,
    bu aşama için. `_take_stage_calls(calls, client, stage="suggestions", bill=Bill())` satırı `pass`
    ile değiştirildiğinde tüm süit birebir aynı kalıyordu: bu dosyanın kendi testleri
    `Suggestions` funnel'ını ve bilanço fiyatını doğruluyor, ama istemcinin `.usage`
    satırlarının `CallLog`'a GİRDİĞİNİ hiçbiri test etmiyordu.

    POZİTİF KONTROLÜ SAHTE İSTEMCİNİN KENDİSİ: defteri gerçekten DOLU, yoksa boş bir
    `usage` taşıyan bir fixture üzerinde bu test hiçbir şey ölçmeden yeşil kalırdı.
    """
    from diffox.fix import publish as fix_publish
    from diffox.service.bill import CallLog
    from diffox.service.settings import Settings

    row = {"stage": "suggestions", "model": "m", "attempt": 0, "outcome": "ok",
           "input": 30, "output": 8, "cost": 0.001, "cost_source": "invoice"}

    class _LedgerClient:
        def __init__(self):
            self.usage = [dict(row)]

    client = _LedgerClient()
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={"abc123": "x"}, eligible=1, attempted=1))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    log = CallLog()

    out = handler._suggester(_capture(tmp_path), bill=Bill(), calls=log, settings=on)({"abc123"})

    assert client.usage, "positive control: the fake really did keep a ledger"
    assert out == {"abc123": "x"}
    assert log.rows() == [row]


def test_a_suggestion_client_WITHOUT_a_ledger_is_said_and_does_not_cost_the_review(
        tmp_path, monkeypatch, capsys):
    """`getattr(client, "usage", [])` SESSİZCE BOŞ LİSTE YAZIYORDU. `_titles`'ın ikizi:
    bugün her iki istemci de defteri taşıyor, yani bu dal erişilemez — erişilebilir hâle
    geldiği gün kimsenin bakmadığı yerde olacak. RAISE EDİLMİYOR, `_suggester`'ın kendi
    "RAISES NOTHING" sözü için — bir istisna teslimatı `pending`'e döndürür ve review
    ikinci kez satın alınır."""
    from diffox.fix import publish as fix_publish
    from diffox.service.bill import CallLog
    from diffox.service.settings import Settings

    class _NoLedgerClient:
        pass

    monkeypatch.setattr(handler, "_mechanical_client",
                        lambda *a, **k: (_NoLedgerClient(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={"abc123": "x"}, eligible=1, attempted=1))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    log = CallLog()

    out = handler._suggester(_capture(tmp_path), bill=Bill(), calls=log, settings=on)({"abc123"})

    assert out == {"abc123": "x"}, "the review survives it"
    assert log.rows() == []
    err = capsys.readouterr().err
    assert "keeps no `usage` ledger" in err, err
    assert "suggestions" in err, err


# --- how long a reader may be made to wait ----------------------------------------

def test_the_mechanical_client_is_bounded_far_below_a_lens(monkeypatch):
    """🔴 THE PRODUCTION REGRESSION OF 2026-08-29, AS AN ASSERTION.

    Both stages this client serves sit between a review FINISHING and its comment being
    posted, and each bounds its BATCH with a deadline that only stops STARTING calls. So
    the real bound is `deadline + one call's ceiling` — and the ceiling was the LENS one,
    600 s. A call started at 89.9 s could run to 689.9 s.

    Measured: the previous six hosted reviews took 29-54 s; the first one after patch
    synthesis shipped had not posted after 27 minutes.

    Asserted as a RELATION and not as a number, because the number will move and the
    relation is the rule: whatever a lens is allowed, a reader waiting behind a comment
    gets far less.
    """
    from diffox.config import Config
    from diffox.llm.client import LLMClient

    seen: list = []

    class _Fake:
        def __init__(self, *a, **kw):
            seen.append(kw)

    # 🔴 THE SEAT'S OWN SDK PATCHED, BECAUSE THE CLAIM IS ABOUT THE BOUND AND NOT THE VENDOR.
    # This patched `GeminiClient` alone once, then the gateway's client beside it, while
    # `_mechanical_client` dispatched on the seat; the reader seat is Anthropic's alone since
    # 2026-10-23, so the bound is the one Anthropic's SDK is handed. The lens it must stay
    # far below is built on the same SDK (`LLMClient` with no client of its own), so both
    # sides of the relation are read here and neither is typed.
    monkeypatch.setattr("anthropic.Anthropic", _Fake)
    handler._mechanical_client(anthropic_api_key="a", model="claude-sonnet-5-5")
    LLMClient(Config())
    reader, lens = seen
    # 🔴 A DEFAULT OF 0 MADE THIS PASS WHEN NO BOUND WAS SET AT ALL. `seen.get(..., 0)`
    # answers zero for a client that was handed no timeout, and zero is under every
    # ceiling — so the assertion held precisely in the case it exists to catch. The
    # presence is asserted first, and only then the relation.
    assert "timeout" in reader and "timeout" in lens, seen
    assert reader["timeout"] < lens["timeout"] / 4, seen


def test_the_mechanical_client_asks_for_no_retries(monkeypatch):
    # Positive control for the pair, and the other half of the same rule: a retry here is
    # a reader waiting twice.
    seen = {}

    class _Fake:
        def __init__(self, *a, **kw):
            seen.update(kw)

    monkeypatch.setattr("anthropic.Anthropic", _Fake)
    handler._mechanical_client(anthropic_api_key="a", model="claude-sonnet-5-5")
    assert seen["max_retries"] == 0


# --- the reader's language, on the surface the reader reads ------------------------

def test_an_inline_comment_carries_the_TRANSLATED_finding(monkeypatch):
    """🔴 THE TRANSLATION WAS PAID FOR AND THE READER NEVER SAW IT.

    Reported from a live pull request on 2026-08-29: the badge said `bloklayan` and the
    label said `Önerilen değişiklik`, and the finding's own text beside them was English.
    The chrome comes from `i18n` and the finding comes from the diagnostics — and this
    function built its rows with `_finding_rows(diagnostics)`, passing no translations,
    while the summary passed them.

    IT IS NOT A COSMETIC SPLIT. Findings MOVED from the summary to their own diff hunks
    this week, so the translation this service pays about $0.0055 a finding for was being
    applied to the surface that now lists almost nothing, while the surface a reader
    actually reads stayed English.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    translated = {"lang": "tr", "translation_attempted": ["abc123"],
                  "translations": {"abc123": {"claim": "Türkçe iddia"}}}

    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        translated=translated)

    assert "Türkçe iddia" in comments[0]["body"], comments[0]["body"][:200]


def test_a_finding_we_TRIED_and_failed_to_translate_says_so(monkeypatch):
    """🔴 THE THIRD STATE, and a mutation dropping it stayed green.

    `attempted` is what separates "we did not translate this" from silence. A finding in
    the attempted set with no translation gets `x.untranslated` beside it — the reader is
    owed the difference between an English installation and a translation that was tried
    and refused. Without the set travelling, a refused finding reads exactly like one
    nobody ever asked about.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        translated={"lang": "tr", "translation_attempted": ["abc123"],
                    "translations": {}})
    # A SUBSTRING WITHOUT THE APOSTROPHE. `md_block` escapes `'` to `&#x27;`, so
    # comparing against the raw table entry fails on the escaping rather than on the
    # behaviour — a test that would have gone green by loosening the wrong end.
    assert "çevrilemedi" in comments[0]["body"], comments[0]["body"][:300]


def test_without_a_translation_the_english_still_ships(monkeypatch):
    # Positive control, and the English installation's whole path: `None` means nobody
    # put the question, which is not the same as a translation that failed.
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t", translated=None)
    assert "a claim" in comments[0]["body"]


# --- naming the comment each finding got ------------------------------------------
#
# A reaction belongs to a COMMENT, so a finding whose comment we cannot name is a finding
# nobody can ask about. `post_inline_review` returns the REVIEW's id and not the
# comments' — GitHub does not put them in that response — so the ids are read back the
# way the dedupe already reads them, from `/pulls/{pr}/comments`.

class _Conn:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        class _C:
            rowcount = 1
        return _C()


def test_the_ids_are_read_back_and_recorded(monkeypatch):
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"aaa111aaa111": Standing(5001, False),
                                         "bbb222bbb222": Standing(5002, True)})
    conn = _Conn()
    written = handler._record_inline_ids(conn, "rev-1", object(), token="t", bot_id=7)
    assert written == 2
    ids = {params[0] for sql, params in conn.calls if "findings" in sql}
    assert ids == {5001, 5002}


def test_a_listing_that_fails_costs_the_ids_and_not_the_review(monkeypatch, capsys):
    # This runs AFTER the summary is posted, where an exception returns the delivery to
    # `pending` and buys the whole review a second time. The ids are worth a journal
    # line, never that.
    def _boom(*a, **k):
        raise RuntimeError("GitHub said no")

    monkeypatch.setattr(handler, "existing_inline", _boom)
    assert handler._record_inline_ids(_Conn(), "rev-1", object(), token="t", bot_id=7) == 0
    assert "GitHub said no" in capsys.readouterr().err


def test_nothing_listed_writes_nothing(monkeypatch):
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    conn = _Conn()
    assert handler._record_inline_ids(conn, "rev-1", object(), token="t", bot_id=7) == 0
    assert [sql for sql, _ in conn.calls if "findings" in sql] == []


def test_an_unattributable_listing_is_REFUSED_rather_than_read_author_blind():
    """`bot_id: int` is an annotation Python does not check, so the next caller can pass
    `None` and the listing is read author-blind again — a stranger's comment wearing our
    public marker becomes the finding's record. The write refuses instead; both callers
    turn that into a journal line rather than a lost review."""
    import pytest  # noqa: PLC0415

    conn = _Conn()
    with pytest.raises(ValueError, match="cannot attribute"):
        handler._record_inline_ids(conn, "rev-1", object(), token="t", bot_id=None)
    assert conn.calls == []


def test_the_journal_line_carries_the_PRICE_and_None_stays_None(tmp_path, monkeypatch,
                                                                capsys):
    """🔴 `0.0` WOULD SAY THE STAGE WAS FREE. It is the one field an operator would use to
    price this feature, and `GeminiClient.dollars()` answers `None` when the bill cannot
    be read — so the line must carry that `None` through rather than formatting it away.
    """
    from diffox.fix import publish as fix_publish
    from diffox.service.settings import Settings

    # THE FAKE CARRIES THE REAL SIGNATURE. It broke when the gateway key was
    # threaded through, which is what a fake is FOR — `lambda *a, **k` would have
    # swallowed the change and hidden a contract this repository has already paid
    # for once.
    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model=None: (object(), "m"))
    for price, want in ((0.0042, "dollars=0.0042"), (None, "dollars=None")):
        monkeypatch.setattr(fix_publish, "suggestions_for",
                            lambda *a, _p=price, **k: fix_publish.Suggestions(
                                by_id={}, eligible=1, attempted=1, seconds=1.0,
                                dollars=_p))
        path = tmp_path / "capture.jsonl"
        path.write_text(json.dumps({
            "fingerprint": "abc123def456", "published": True,
            "finding": {"file": "src/a.py", "claim": "c", "fix": "f",
                        "anchor": {"existing_code": "    a()", "start_line": 10,
                                   "end_line": 10, "method": "exact"}}}),
            encoding="utf-8")
        on = Settings(database_url="x", webhook_secret="y", app_id="1")
        handler._suggester(path, bill=Bill(), settings=on)({"abc123"})
        assert want in capsys.readouterr().err


def test_the_review_block_is_headed_by_its_commit_and_the_comments_it_carries(
        monkeypatch):
    """🔴 TWO BLOCKS, ONE OF THEM HEADLESS. The summary is a timeline comment and the
    findings are a review; GitHub orders the timeline by time, so anything posted in the
    ~100 seconds between them slides in between. The second block arrived as a bare
    "diffox reviewed" above a list of diff comments.

    A FACT, NOT THE VERDICT. From 2026-10-08 the heading was the
    summary's verdict on one line; a verdict goes stale on the next push and a later round
    rewrote it, and a reader could not follow the rewritten blocks. It is now the commit
    and the number of comments the block carries — counted here off what
    `_inline_comments` built, which is the list the handler hands the poster.

    ⚠️ THIS TEST PINS THE DERIVATION, NOT THE HANDOFF, and its first docstring claimed
    otherwise: it said "asserted on what the poster receives" while the body only called
    `_review_body` directly. A warning about caller-versus-callee blindness, written into
    a test that had exactly that blindness, and caught one turn after the same class took
    production down.

    What the poster actually receives is pinned by
    `tests/service/test_handler.py::test_A_PLACEABLE_FINDING_IS_POSTED_ON_ITS_OWN_LINE`,
    whose fake carries the real signature and broke the moment `body` was added.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    diagnostics = [_diag()]
    comments, _ = handler._inline_comments(diagnostics, json.dumps({"diff": _DIFF}),
                                           object(), token="t")

    assert len(comments) == 1, "the fixture places its one finding, so this test asserts something"
    # EXACT, not `startswith`. The whole point of this test is that NOTHING ELSE is written
    # here — an equality is what keeps a banner, a pointer line or a verdict out, which is
    # what a looser assertion would let in unnoticed.
    assert handler._review_body(len(comments), "abc1234def", lang="en") == "`abc1234` · 1 finding posted"


def test_the_journal_line_names_the_error_CAUSES(tmp_path, monkeypatch, capsys):
    """🔴 `errored=1` THREE TIMES RUNNING AND NOBODY COULD SAY WHY. The field exists on
    the record; this pins that it reaches the one surface an operator reads. A taxonomy
    that stops at the dataclass is a measurement nobody can act on at 3am."""
    from diffox.fix import publish as fix_publish
    from diffox.service.settings import Settings

    # THE FAKE CARRIES THE REAL SIGNATURE. It broke when the gateway key was
    # threaded through, which is what a fake is FOR — `lambda *a, **k` would have
    # swallowed the change and hidden a contract this repository has already paid
    # for once.
    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model=None: (object(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={}, eligible=2, attempted=2, errored=2,
                            errors={"TimeoutError": 2}, seconds=50.0, dollars=0.002))
    path = tmp_path / "capture.jsonl"
    path.write_text(json.dumps({
        "fingerprint": "abc123def456", "published": True,
        "finding": {"file": "src/a.py", "claim": "c", "fix": "f",
                    "anchor": {"existing_code": "    a()", "start_line": 10,
                               "end_line": 10, "method": "exact"}}}), encoding="utf-8")
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    handler._suggester(path, bill=Bill(), settings=on)({"abc123"})
    err = capsys.readouterr().err
    assert "TimeoutError" in err, err
    assert "errors=" in err


def test_AN_ENGLISH_INSTALLATION_GETS_ENGLISH_CHROME_ON_ITS_INLINE_COMMENTS(monkeypatch):
    """🔴 THE OTHER HALF OF THE DEFECT REPORTED ON 2026-08-30, AND IT SURVIVED THE FIX.

    That morning an inline comment shipped a Turkish badge and a Turkish label around an
    ENGLISH claim, and the fix wired `translated` into `_finding_rows` — which translates
    the finding's TEXT. The CHROME was left behind: `inline.finding_comment` calls
    `t(...)` with no language and `badges(row)` without the `lang` that function already
    takes, so every one of them falls through `i18n.lang()` to the WORKER's environment
    and then to `DEFAULT`, which is `tr`.

    So an English installation would read `bloklayan`, `Önerilen değişiklik` and
    `neden, ve düzeltmesi` around an English sentence. Our own installation is `tr`, so
    both halves agree FOR US AND ONLY FOR US — the same coincidence `handler.py` already
    records for the previous instance of this defect.

    🔴 AND `PROOFREAD_LANG` IS NOT THE FIX. One process-wide variable serving many
    tenants is what `i18n.for_tenant` exists to forbid. The language is bound around the
    RENDER, the way `summary.render` has bound it since that defect was first paid for.

    THE ENVIRONMENT IS STRIPPED HERE, because with `PROOFREAD_LANG=tr` exported — which
    is what a worker might carry — this test would pass against the broken code.
    """
    monkeypatch.delenv("PROOFREAD_LANG", raising=False)
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t", lang="en")

    body = comments[0]["body"]
    assert "Kritik" not in body, body
    assert "Önerilen" not in body
    assert "neden, ve düzeltmesi" not in body
    assert "Critical" in body, "the English chrome never arrived either"


def test_the_review_block_head_speaks_the_installations_language(monkeypatch):
    """Same defect, same fix, one function over: `_review_body`'s line is `t`-bound like
    everything else."""
    monkeypatch.delenv("PROOFREAD_LANG", raising=False)
    assert "bulgu yazıldı" not in handler._review_body(1, "abc1234", lang="en")
    assert "bulgu yazıldı" in handler._review_body(1, "abc1234", lang="tr")


# ── One button per anchor ────────────────────────────────────────────────────────
# MEASURED over the 73 findings this reviewer published on its own pull requests: four
# anchors carried MORE THAN ONE finding, and two of those carried TWO BUTTONS on the same
# lines. A suggestion REPLACES the lines it is anchored to, so a reader who presses both
# gets the second patch applied to a file the first one already rewrote — one of the two
# is always wrong, and neither comment says the other exists.


def test_only_the_FIRST_finding_on_an_anchor_is_offered_a_button(monkeypatch):
    """FIRST, because `diagnostics` arrives ranked and the ranker is what decides which
    finding a reader should act on. The second keeps its comment — it is not a duplicate
    and may well be right — it just loses a button that could not be pressed safely."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = {}

    def _suggest(ids):
        asked["ids"] = set(ids)
        return {i: "    fixed()" for i in ids}

    comments, _ = handler._inline_comments(
        [_diag(short="aaa111"), _diag(short="bbb222")],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=_suggest)

    assert asked["ids"] == {"aaa111"}
    assert len(comments) == 2
    assert "```suggestion" in comments[0]["body"]
    assert "```suggestion" not in comments[1]["body"]


def test_an_OVERLAPPING_range_is_refused_a_button_too(monkeypatch):
    """Identity of the anchor is not the test — a suggestion replaces a RANGE, so two
    that overlap by one line conflict exactly as two identical ones do."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = {}

    def _suggest(ids):
        asked["ids"] = set(ids)
        return {i: "    fixed()" for i in ids}

    handler._inline_comments(
        [_diag(short="aaa111", start=10, end=11), _diag(short="bbb222", start=11, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=_suggest)

    assert asked["ids"] == {"aaa111"}


def test_a_SEPARATE_anchor_still_gets_its_own_button(monkeypatch):
    """The positive control, and the thing this must not break: the rule is about
    conflict, so two findings on lines that do not touch each other both keep a button."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = {}

    def _suggest(ids):
        asked["ids"] = set(ids)
        return {i: "    fixed()" for i in ids}

    handler._inline_comments(
        [_diag(short="aaa111", start=10, end=10), _diag(short="bbb222", start=11, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=_suggest)

    assert asked["ids"] == {"aaa111", "bbb222"}


def test_the_START_of_a_multi_line_anchor_counts_as_part_of_it(monkeypatch):
    """A range is two numbers and both of them are the anchor.

    Written because a mutation that replaced `start` with `end` — reducing every range to
    its last line — survived the three tests above. A finding on lines 10..11 and one on
    line 10 conflict, and under that mutation they read as 11 and 10 and both kept a
    button.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = {}

    def _suggest(ids):
        asked["ids"] = set(ids)
        return {i: "    fixed()" for i in ids}

    handler._inline_comments(
        [_diag(short="aaa111", start=10, end=11), _diag(short="bbb222", start=10, end=10)],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=_suggest)

    assert asked["ids"] == {"aaa111"}


def test_an_OVERREACHING_synthesiser_cannot_put_the_conflict_back(monkeypatch):
    """🔴 THE GATE AND THE VALUE IT SELECTS MUST SEARCH THE SAME SET.

    `wanted` decides who is PAID for and the render decided who is SHOWN, and those were
    two different tests: `fits` is true for the loser of a conflict, so a synthesiser that
    answered for an id nobody asked about put both buttons back. When the conflict rule was
    added, the spend guard was the only one that moved.

    `test_a_collapsed_anchor_keeps_its_comment_and_loses_its_button` above covers the
    other half with the same shape, which is why one set has to answer both. (That name
    was invented when this docstring was written — a reference to a test that does not
    exist is worse than none, because it reads as verified.)
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    def _overreaching(ids):
        return {"aaa111": "    ok()", "bbb222": "    also()"}

    comments, _ = handler._inline_comments(
        [_diag(short="aaa111", start=10, end=11), _diag(short="bbb222", start=10, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=_overreaching)

    assert len(comments) == 2
    assert "```suggestion" in comments[0]["body"]
    assert "```suggestion" not in comments[1]["body"]


def test_the_journal_names_WHICH_failure_and_not_only_its_type(tmp_path, monkeypatch,
                                                               capsys):
    """🔴 THE PRODUCTION BLINDNESS OF 2026-08-31, AS AN ASSERTION.

    The night the shipped seat moved to `z-ai/glm-5.3-flash`, every hosted review logged

        vipuna: suggestions eligible=4 attempted=4 offered=0 refused=0 errored=4 ... \
errors={'RuntimeError': 1}

    and published with no buttons at all. That line is the WHOLE record — this process
    writes no manifest — and it could not be acted on, because a type is not a cause:
    `RuntimeError` is raised at three separate places in the gateway client, and the text
    that would have separated them was held in `Patch.error` and dropped one frame short
    of the journal.

    So this goes through the REAL `suggestions_for` rather than a stubbed one: the defect
    was in the seam between the two, and a fake `Suggestions` is exactly the fixture that
    would agree with the code and nothing else.
    """
    from diffox.service.settings import Settings

    class _Refusing:
        """THE REAL SIGNATURE, and a message no other part of the run could have written.

        `dollars()` returns 0.0 the way production did — the price is genuinely zero when
        the call never reached a billable response, and that zero is the reason the
        funnel's own numbers gave an operator nothing to pull on.
        """

        def complete_structured(self, *, system, user, schema, model=None, effort=None):
            raise RuntimeError("the endpoint rejected a strict json_schema")

        def dollars(self):
            return 0.0

    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model=None: (_Refusing(), "m"))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    out = handler._suggester(_capture(tmp_path), bill=Bill(), settings=on)({"abc123"})  # `only` holds SHORT ids
    err = capsys.readouterr().err

    assert out == {}
    # THE FLOOR: everything production already had must still be there, or this test
    # would pass on a line that says nothing at all.
    assert "eligible=1" in err and "errored=1" in err and "RuntimeError" in err, err
    # AND THE THING THE TEST IS NAMED AFTER. Every assertion above passes on the code as
    # it stood; only this one fails, which is the whole point of the change.
    assert "rejected a strict json_schema" in err, err


def test_a_review_with_NOTHING_ELIGIBLE_puts_no_suggestions_stage_on_the_bill(
        tmp_path, monkeypatch, capsys):
    """🔴 THE SIBLING OF THE TITLES CASE, AND THE COMMONER ONE. `suggestions_for` answers
    `attempted=0, dollars=None` for a review whose findings were all unanchored — an
    ordinary outcome, not a failure — and billing that wrote "ran, unpriceable" about a
    stage that made no call at all. A stage nobody asked has no key."""
    from diffox.fix import publish as fix_publish
    from diffox.service.settings import Settings

    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model=None: (object(), "m"))
    monkeypatch.setattr(fix_publish, "suggestions_for",
                        lambda *a, **k: fix_publish.Suggestions(
                            by_id={}, eligible=0, attempted=0, refused=0, errored=0))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")
    bill = Bill()

    out = handler._suggester(_capture(tmp_path), bill=bill, settings=on)({"abc123"})

    assert out == {}
    assert "eligible=0 attempted=0" in capsys.readouterr().err, (
        "positive control: the stage really did run and journal its empty funnel")
    assert "suggestions" not in bill.as_usage()["stages"], (
        "no call reached a client, so there is no stage to bill")


def test_the_call_is_made_inside_the_suggestions_stage_context(tmp_path, monkeypatch):
    """🔴 THE SAME LOAD-BEARING CLAIM AS `_titles`'s, FOR THIS HELPER. `_titles`'s own
    stage-context test cannot see a regression here: `_suggester`'s `_suggest` reaches
    the model through `fix.publish.suggestions_for` → `fix.synth.patches_for` →
    `fanout.fan_out`, its own worker thread — a different call site than `titles_for`'s,
    even though both share the same `fanout.fan_out` and the same context-propagation fix
    (round 1). Without a test at THIS call site, removing `_suggester`'s own
    `with _stage("suggestions"):` reads green everywhere else, which is exactly the
    asymmetry round 2 was opened to close.

    THE REAL `suggestions_for`/`patches_for` RUN, not a stubbed funnel: the defect this
    guards against is in the seam between `_suggester` and the client call `patches_for`
    makes on a fan-out thread.
    """
    from diffox.llm import call_stage
    from diffox.service.settings import Settings

    seen = {}

    class _StageCapturingClient:
        def complete_structured(self, **_kw):
            seen["stage"] = call_stage.current_stage()
            return {"replacement": "    fixed()"}

        def dollars(self):
            return 0.001

    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model=None:
            (_StageCapturingClient(), "m"))
    on = Settings(database_url="x", webhook_secret="y", app_id="1")

    handler._suggester(_capture(tmp_path), bill=Bill(), settings=on)({"abc123"})

    assert seen["stage"] == "suggestions"


# --- two findings, one fingerprint -------------------------------------------------

# 🔴 THE JOIN KEY IS NOT UNIQUE WITHIN A REVIEW. `learn/outcome.finding_fingerprint`
# hashes `file \0 FIRST content line of the anchor \0 category`, so two findings on two
# `@Test` methods (or two `@Override`s, or two `/**` blocks) in ONE file under ONE
# category get the SAME twelve hex characters. Counted over the 138 stored captures of
# past runs: 89 of 2200 reviews — 4.05% — published at least two rows under one
# fingerprint, across keycloak, grafana, sentry, discourse and cal.com, in five languages.
#
# WHAT THAT COSTS IS A ONE-CLICK COMMIT OF THE WRONG CODE. `suggestions_for(only=…)`
# filters capture rows by `fingerprint[:6]`, so BOTH rows are synthesised — paid for
# twice — and `by_id[fid] = replacement` keeps the LAST. The renderer then puts that one
# replacement into BOTH comments, so pressing "Commit suggestion" on A writes B's patch
# over A's lines. The fingerprint itself is not touched here: it is the cross-run join key
# the outcome store is addressed by, and narrowing it would orphan every stored row.
#: HEX, or it is not a marker at all. `fingerprint.PATTERN` matches `[0-9a-f]{12}`, so a
#: readable-looking id spelt with an `l` or an `o` makes `short_id` answer `None` for both
#: findings — and a test whose two ids are both `None` proves nothing about a COLLISION.
#: The first draft of these tests did exactly that.
_SAME = "c01de5"

_TWO_HUNKS = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
              "@@ -8,2 +8,4 @@\n c\n c\n+    for i in range(3):\n+        call()\n"
              "@@ -55,2 +58,4 @@\n c\n c\n+    x = 1\n+    y = 2\n")


def test_two_findings_sharing_a_fingerprint_are_offered_NO_button(monkeypatch):
    """Neither of them, and the synthesiser is never asked.

    A button whose patch may belong to the other finding cannot be offered to either:
    nothing downstream can tell the two apart, because the id is all the join has. A
    finding without a button is what every finding was yesterday; a finding carrying
    someone else's patch is a defect the reader commits themselves.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    calls = []

    def _suggest(ids):
        calls.append(set(ids))
        return {_SAME: "    PATCHED_BY_B()"}

    comments, _ = handler._inline_comments(
        [_diag(short=_SAME, start=10, end=11), _diag(short=_SAME, start=60, end=61)],
        json.dumps({"diff": _TWO_HUNKS}), object(), token="t", suggest=_suggest)

    # BOTH COMMENTS STILL GO UP. The finding is not the defect; the button is.
    assert len(comments) == 2, comments
    assert not any("```suggestion" in c["body"] for c in comments), comments
    # AND NOTHING WAS PAID FOR. An empty `wanted` means the synthesiser is never called at
    # all — the colliding pair used to cost two model calls to produce one patch that was
    # then shown twice.
    assert calls in ([], [set()]), calls


def test_two_findings_sharing_a_fingerprint_on_OVERLAPPING_lines_get_no_button_either(
        monkeypatch):
    """The overlap rule is defeated by the same collision, which is why this is its own
    test. `granted` `continue`s on the loser BEFORE `wanted.add`, so the loser never
    reaches the set — but the WINNER already put the shared id there, and the winner's
    button then carries whichever patch `by_id` kept. One button, still the wrong one.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    calls = []

    def _suggest(ids):
        calls.append(set(ids))
        return {_SAME: "    PATCHED_BY_B()"}

    comments, _ = handler._inline_comments(
        [_diag(short=_SAME, start=10, end=11), _diag(short=_SAME, start=11, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=_suggest)

    assert len(comments) == 2, comments
    assert not any("```suggestion" in c["body"] for c in comments), comments
    assert calls in ([], [set()]), calls


def test_TWO_DISTINCT_fingerprints_still_get_their_two_buttons(monkeypatch):
    """The positive control. Refusing on collision must not refuse on separation: two
    findings whose ids differ, on lines that do not touch, are the ordinary case and both
    keep the button they had yesterday."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = {}

    def _suggest(ids):
        asked["ids"] = set(ids)
        return {i: "    fixed()" for i in ids}

    comments, _ = handler._inline_comments(
        [_diag(short="aaa111", start=10, end=11), _diag(short="bbb222", start=60, end=61)],
        json.dumps({"diff": _TWO_HUNKS}), object(), token="t", suggest=_suggest)

    assert asked["ids"] == {"aaa111", "bbb222"}
    assert len(comments) == 2
    assert all("```suggestion" in c["body"] for c in comments), comments


def test_the_journal_names_the_collision(monkeypatch, capsys):
    """A button that is silently absent is the record-of-the-wrong-thing defect: this
    process writes no manifest, so the journal line is the whole record of why a review
    with two eligible anchors offered nothing."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    handler._inline_comments(
        [_diag(short=_SAME, start=10, end=11), _diag(short=_SAME, start=11, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t", suggest=lambda ids: {})

    err = capsys.readouterr().err
    assert _SAME in err and "fingerprint" in err, err


# --- what the summary is told went inline ------------------------------------------

def test_what_went_inline_is_named_by_POSITION_and_not_by_a_shared_id(monkeypatch):
    """🔴 `placed` IS WHAT THE SUMMARY SUBTRACTS, so a shared id subtracts a finding that
    was never posted. A and B collide; A is inside a hunk and B is not, so only A gets a
    comment — and `summary._render` drops every row whose id is in the set, which is both
    of them. The finding vanishes from the diff AND from the findings section while the
    verdict line still counts it. (B is in a file the diff does not touch: a line no hunk
    prints, in a file it does, now takes a comment on its file and is placed too.)

    Positions are unique where ids are not: `_finding_rows` emits one row per diagnostic,
    in order, and never skips, so the index IS the row.
    """
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    untouched = _diag(short=_SAME, start=900, end=901)
    untouched["location"]["path"] = "src/untouched.py"

    comments, placed = handler._inline_comments(
        # index 0 is inside the hunk; index 1 is in a file the diff does not carry at all.
        [_diag(short=_SAME, start=10, end=11), untouched],
        json.dumps({"diff": _DIFF}), object(), token="t")

    assert len(comments) == 1, comments
    assert placed == {0}, ("only the finding that got a comment may be subtracted from "
                           "the summary")


def test_a_finding_ALREADY_COMMENTED_is_still_subtracted_from_the_summary(monkeypatch):
    """The other half of the same set, and the half that must NOT change. A finding whose
    comment is already standing from an earlier review is not reposted — and it still
    counts as placed, or the reader meets it twice: once on its line and once in the
    list. Pinned here because the fix moves where `placed` is filled.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"abc123def456": Standing(99, False)})

    comments, placed = handler._inline_comments(
        [_diag(start=10, end=11)], json.dumps({"diff": _DIFF}), object(), token="t")

    assert comments == [], "nothing is reposted"
    assert placed == {0}, "its comment is on screen, so the summary must not list it"


def test_a_COLLIDING_twin_of_an_already_commented_finding_is_listed_instead(monkeypatch):
    """And this is why the two halves above cannot be one rule. `already` holds MARKERS,
    so a fresh finding that merely SHARES a marker with a commented one reads as "already
    commented" and is skipped — while the comment on screen is about the twin. Subtracting
    it too would leave it on no surface at all, so an ambiguous marker is listed.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {f"{_SAME}def456": Standing(99, False)})

    comments, placed = handler._inline_comments(
        [_diag(short=_SAME, start=10, end=11), _diag(short=_SAME, start=11, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t")

    assert comments == [], "neither is reposted"
    assert placed == set(), "neither comment can be shown to be about either finding"


def test_a_STALE_standing_comment_gets_its_BUTTON_moved(monkeypatch):
    """🔴 THE DEFECT THIS CLOSES. A push that rewrites the anchored line takes the anchor
    and the button with it; GitHub goes on rendering the block as a "Suggested change"
    diff, so the dedupe read a comment on screen as an action on screen and refused to
    repost for ever. Measured on one of this repository's pull requests: the button lived
    fifty-five minutes.

    WHAT GOES OUT IS A FRESH ANCHOR, not a second copy of the text. The stale thread stays
    exactly where it is — nothing is deleted and its reactions are still harvestable.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"abc123def456": Standing(99, True)})

    comments, placed = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {"abc123": "    for i in range(3):\n        retry(call)"})

    assert len(comments) == 1, "the stale anchor was never given a live one"
    # THE BUTTON IS THE WHOLE POINT, so the assertion is the block and not the comment.
    assert "```suggestion\n    for i in range(3):\n        retry(call)\n```" \
        in comments[0]["body"]
    assert comments[0]["path"] == "src/a.py"
    # UNCHANGED, AND IT MUST BE: a comment for this finding is on screen either way, so
    # the summary may not list it a second time.
    assert placed == {0}


def test_a_restore_WITH_NO_PATCH_is_not_posted(monkeypatch):
    """The anti-flood half, and the half a green test would miss. The finding's text is
    already on screen in the stale thread, so a second copy of it with no button buys the
    reader nothing and spends the one budget this bot cannot earn back — `CLAUDE.md`: a
    tool that floods a pull request gets muted, and a muted tool's recall is worth
    nothing. Reached three ways, all real: the range lost an overlap, the id collided, or
    the synthesiser came back empty. This is the third.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"abc123def456": Standing(99, True)})

    comments, placed = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {})

    assert comments == [], "a restore with no button is a duplicate of what is on screen"
    assert placed == {0}
    # 🔴 THE FLOOR, AND THE REVIEWER FOUND THIS PULL REQUEST WITHOUT IT. `comments == []`
    # is ALSO what the old code returned — the dedupe skipped the finding outright — so
    # the two asserts above passed with the restore branch reverted and proved nothing
    # about it. The same fixture WITH a patch is what tells the two empties apart.
    with_patch, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {"abc123": "    retry(call)"})
    assert len(with_patch) == 1, "the empty above is the dedupe skipping, not the gate"


def test_a_COLLIDING_twin_is_never_restored_either(monkeypatch):
    """The collision rule outranks the restore, and it has to. `already` holds MARKERS, so
    a shared one cannot say which of the twins the stale comment was about, and `by_id`
    keeps ONE patch for both — a button that writes the other finding's code over these
    lines, committed by the reader. An id this review cannot resolve gets no button,
    restored or fresh.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {f"{_SAME}def456": Standing(99, True)})

    comments, placed = handler._inline_comments(
        [_diag(short=_SAME, start=10, end=11), _diag(short=_SAME, start=11, end=11)],
        json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {_SAME: "    retry(call)"})

    assert comments == [], "a marker this review cannot resolve was given a button"
    assert placed == set()


def test_a_standing_comment_the_listing_CANNOT_ANSWER_FOR_is_left_alone(monkeypatch,
                                                                       capsys):
    """`Standing.stale`'s third state, where it matters: unknown is not dead. Restoring on
    it would repost on any listing that stopped carrying coordinates, which is the flood
    that gets this bot muted. It is NOT silent, though: the third state has its own number
    on the journal line, because a listing that could not answer is a different thing from
    a review that found nothing stale.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"abc123def456": Standing(99, None)})

    comments, placed = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {"abc123": "    retry(call)"})

    assert comments == [], "an anchor nobody could ask about was reposted"
    assert placed == {0}
    # 🔴 AND IT IS COUNTED. The third state used to leave by the same `continue` as a live
    # anchor, so a listing that could not answer produced a journal byte-identical to a
    # review that found nothing stale.
    assert ("0 finding(s) on a stale standing comment, 1 the listing could not answer "
            "for, 0 button(s) moved") in capsys.readouterr().err

    # THE FLOOR, on the same fixture with a state the listing COULD answer for: without
    # it, deleting the journal line — or reading `None` as live again — leaves every
    # assertion above green, which is what the reviewer found here.
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"abc123def456": Standing(99, True)})
    moved, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: {"abc123": "    retry(call)"})

    assert len(moved) == 1, "the floor: a KNOWN dead anchor is moved"
    assert ("1 finding(s) on a stale standing comment, 0 the listing could not answer "
            "for, 1 button(s) moved") in capsys.readouterr().err


def test_a_DEAD_BUTTON_WITH_NO_LINE_TO_MOVE_TO_still_reaches_the_journal(monkeypatch,
                                                                        capsys):
    """The journal line promises every dead button, and `covers` is downstream of the
    count for exactly that reason. A stale comment whose range this review no longer
    covers keeps its dead button AND leaves a record — otherwise the log of a review that
    could not move one is byte-identical to the log of a review that found nothing stale,
    which is the ambiguity the line exists to remove.

    THE SECOND NUMBER IS THE CONTROL: 1 seen, 0 moved. A count that conflated them would
    print 0 and 0, or 1 and 1.
    """
    monkeypatch.setattr(handler, "existing_inline",
                        lambda *a, **k: {"abc123def456": Standing(99, True)})

    # THE COLLAPSED ANCHOR, the same fixture the button-refusal test above uses: a range
    # whose ends land in two hunks is placed at its end line, and a replacement cannot be
    # attached to that. The comment is standing and dead; the review can do nothing.
    two_hunks = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
                 "@@ -8,2 +8,4 @@\n c\n c\n+    for i in range(3):\n+        call()\n"
                 "@@ -55,2 +58,4 @@\n c\n c\n+    x = 1\n+    y = 2\n")
    comments, _ = handler._inline_comments(
        [_diag(start=10, end=60)], json.dumps({"diff": two_hunks}), object(), token="t",
        suggest=lambda ids: {"abc123": "    retry(call)"})

    assert comments == [], "a range this review does not cover cannot carry a button"
    err = capsys.readouterr().err
    assert ("1 finding(s) on a stale standing comment, 0 the listing could not answer "
            "for, 0 button(s) moved") in err, err
