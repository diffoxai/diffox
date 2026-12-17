# tests/security/test_leaked_credentials.py
"""The credential rules fire on their issuers' formats, and on nothing that only looks
like one — and the text a reader sees carries nothing of the value but its prefix.

EVERY CREDENTIAL HERE IS BUILT AT RUN TIME, from a seeded generator, and none is written
out. A literal key in this file would be a `leaked-credential` fire on this repository's
own pull request, and a match for the secret scanners that read every push. The same
rule is why no fixture below is a string a reader could paste.

THE CHECKSUM ORACLE IS NOT THIS FILE. `_github_token` re-implements GitHub's checksum
from its published description, so it agrees with `credentials._github_checksum` by
construction; what makes that description right is the one-time check against a real
token recorded on `_github_checksum` itself. What this file pins is that the rule keeps
agreeing with it.
"""
from __future__ import annotations

import hashlib
import random
import re
import string
import zlib

import pytest

from diffox.context.diff import added_lines_by_file
from diffox.security import credentials
from diffox.security.credentials import RULES, credentials_added

_AN = string.ascii_letters + string.digits
_AN_DASH = _AN + "-_"
_HEX = "0123456789abcdef"
_B32 = string.ascii_uppercase + "234567"


def _draw(rng: random.Random, alphabet: str, n: int) -> str:
    return "".join(rng.choice(alphabet) for _ in range(n))


def _base62(n: int) -> str:
    digits = string.digits + string.ascii_uppercase + string.ascii_lowercase
    out = ""
    while n:
        n, r = divmod(n, 62)
        out = digits[r] + out
    return out.rjust(6, "0")


def _github_token(rng: random.Random, kind: str = "p") -> str:
    body = _draw(rng, _AN, 30)
    return "gh" + kind + "_" + body + _base62(zlib.crc32(body.encode()) & 0xFFFFFFFF)


def _tokens() -> dict[str, str]:
    """One credential in each issuer's format, keyed by the rule meant to catch it."""
    rng = random.Random(20260922)
    return {
        "github-token": _github_token(rng),
        "github-fine-grained-pat": ("github" + "_pat_" + _draw(rng, _AN, 22) + "_"
                                    + _draw(rng, _AN, 59)),
        "aws-access-key-id": "AK" + "IA" + _draw(rng, _B32, 16),
        "slack-token": ("xo" + "xb-" + _draw(rng, string.digits, 12) + "-"
                        + _draw(rng, string.digits, 13) + "-" + _draw(rng, _AN, 24)),
        "slack-webhook": ("https://hooks.slack.com" + "/services/T" + _draw(rng, _B32, 10)
                          + "/B" + _draw(rng, _B32, 10) + "/" + _draw(rng, _AN, 24)),
        "stripe-live-key": "sk" + "_live_" + _draw(rng, _AN, 40),
        "openai-api-key": ("sk-" + "proj-" + _draw(rng, _AN, 74) + "T3Blbk" + "FJ"
                           + _draw(rng, _AN, 74)),
        "anthropic-api-key": "sk-" + "ant-api03-" + _draw(rng, _AN_DASH, 93) + "AA",
        "npm-token": "np" + "m_" + _draw(rng, _AN, 36),
        "pypi-token": "py" + "pi-AgEIcHlwaS5vcmc" + _draw(rng, _AN_DASH, 70),
        "gitlab-pat": "gl" + "pat-" + _draw(rng, _AN_DASH, 20),
        "huggingface-token": "h" + "f_" + _draw(rng, string.ascii_letters, 34),
        "sendgrid-api-key": ("S" + "G." + _draw(rng, _AN_DASH, 22) + "."
                             + _draw(rng, _AN_DASH, 43)),
        "shopify-token": "shp" + "at_" + _draw(rng, _HEX, 32),
        "digitalocean-token": "do" + "p_v1_" + _draw(rng, _HEX, 64),
    }


TOKENS = _tokens()

#: What each issuer DOCUMENTS as its prefix — the one part of a key a finding may show.
#: Written out by hand rather than read off the rule's own `prefix` group: a test that
#: derived it from the pattern under test would agree with a wrong pattern.
_SHOWN = {
    "github-token": "ghp_",
    "github-fine-grained-pat": "github_pat_",
    "aws-access-key-id": "AKIA",
    "slack-token": "xoxb-",
    "slack-webhook": "https://hooks.slack.com/services/",
    "stripe-live-key": "sk_live_",
    "openai-api-key": "sk-proj-",
    "anthropic-api-key": "sk-ant-api03-",
    "npm-token": "npm_",
    "pypi-token": "pypi-",
    "gitlab-pat": "glpat-",
    "huggingface-token": "hf_",
    "sendgrid-api-key": "SG.",
    "shopify-token": "shpat_",
    "digitalocean-token": "dop_v1_",
}


def _mask_of(value: str, shown: str) -> str:
    """What the masked line carries in place of `value`: its prefix, then 8 hex of SHA-256."""
    return f"{shown}…#{hashlib.sha256(value.encode()).hexdigest()[:8]}"


def _keys(hits) -> list[str]:
    return [k.rule.key for h in hits for k in h.kinds]


def _leaks(value: str, shown: str, *texts: str) -> list[str]:
    """Every six-character window of `value` past its shown prefix that some text repeats."""
    rest = value[len(shown):]
    return [rest[i:i + 6] for i in range(len(rest) - 5)
            if any(rest[i:i + 6] in text for text in texts)]


def _diff(path: str, *lines: str, start: int = 1) -> str:
    """A one-hunk diff of `path` whose body is `lines`, each already carrying its tag."""
    new = sum(1 for x in lines if x[:1] in "+ ")
    old = sum(1 for x in lines if x[:1] in "- ")
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -{start},{old} +{start},{new} @@\n" + "\n".join(lines) + "\n")


def _added(path: str, text: str) -> str:
    return _diff(path, "+" + text)


# --- every issuer's format fires, once ---------------------------------------------


def test_the_control_covers_every_rule() -> None:
    """A rule without a token of its own format here is a rule nothing proves fires."""
    assert set(TOKENS) == {r.key for r in RULES} == set(_SHOWN)


@pytest.mark.parametrize("key", sorted(TOKENS))
def test_each_rule_fires_on_its_own_format(key: str) -> None:
    hits = credentials_added(_added("app/settings.py", f'KEY = "{TOKENS[key]}"'),
                             "app/settings.py")
    assert _keys(hits) == [key]
    assert hits[0].line == 1


def test_two_keys_of_one_issuer_on_a_line_are_one_finding_that_counts_them() -> None:
    """One line is one edit, but two keys are two revocations: the finding says so, and
    the text it carries masks both."""
    rng = random.Random(7)
    a, b = ("np" + "m_" + _draw(rng, _AN, 36) for _ in range(2))
    (hit,) = credentials_added(_added("a.env", f"A={a} B={b}"), "a.env")
    (kind,) = hit.kinds
    assert kind.rule.key == "npm-token" and kind.count == 2
    assert "1 more of the same kind" in hit.claim
    assert "each of them" in hit.failure_scenario
    assert hit.masked == f"A={_mask_of(a, 'npm_')} B={_mask_of(b, 'npm_')}"


def test_one_key_says_it_not_them() -> None:
    (hit,) = credentials_added(_added("a.env", f"A={TOKENS['npm-token']}"), "a.env")
    assert [k.count for k in hit.kinds] == [1]
    assert "more of the same kind" not in hit.claim
    assert "each of them" not in hit.failure_scenario


def test_two_issuers_on_one_line_are_one_finding_that_names_both() -> None:
    """Two findings on one line are one span, and dedup would merge them into whichever
    it elected — the other issuer's key unnamed, and unrevoked. So the rule says both."""
    npm, gitlab = TOKENS["npm-token"], TOKENS["gitlab-pat"]
    (hit,) = credentials_added(_added("a.env", f"A={npm} B={gitlab}"), "a.env")
    assert [k.rule.key for k in hit.kinds] == ["npm-token", "gitlab-pat"]
    assert "2 kinds of credential" in hit.claim
    assert "an npm access token" in hit.claim and "a GitLab personal access token" in hit.claim
    assert "npm, GitLab" in hit.failure_scenario and "each of them" in hit.failure_scenario
    assert hit.masked == f"A={_mask_of(npm, 'npm_')} B={_mask_of(gitlab, 'glpat-')}"


def test_two_kinds_from_one_issuer_are_two_kinds_and_one_issuer() -> None:
    """Two of GitHub's formats on one line: the claim counts KINDS, the remedy names the
    issuer ONCE, and the checksum proof stays with the classic token it was computed over.

    Both halves are read as a count and a binding rather than a presence, because a
    presence is what a review round once showed passing over the defect it names: a remedy
    that wrote "GitHub, GitHub" still contains "with GitHub", and a proof pinned to the
    wrong kind still contains "valid checksum".
    """
    classic, fine = TOKENS["github-token"], TOKENS["github-fine-grained-pat"]
    (hit,) = credentials_added(_added("a.env", f"A={classic} B={fine}"), "a.env")
    assert "2 kinds of credential" in hit.claim and "issuers" not in hit.claim
    # EACH KIND'S OWN ENTRY: "<kind> (<shape>[; <proof>])", as the claim lists them.
    entries = dict(re.findall(r"(a GitHub [^(;]*?) \(([^)]*)\)", hit.claim))
    assert set(entries) == {"a GitHub token", "a GitHub fine-grained personal access token"}
    assert "valid checksum" in entries["a GitHub token"]
    assert "valid checksum" not in entries["a GitHub fine-grained personal access token"], (
        "the fine-grained format carries no checksum, so it cannot carry the proof")
    assert "Revoke each of them with GitHub now" in hit.failure_scenario
    assert hit.failure_scenario.count("GitHub") == 1


def test_half_a_credential_beside_a_whole_one_keeps_both_remedies() -> None:
    """An AWS key ID and an npm token on one line: the npm token is revoked, and the key
    ID still says what it is half of — the multi-issuer text used to call both usable."""
    line = f"A={TOKENS['aws-access-key-id']} B={TOKENS['npm-token']}"
    (hit,) = credentials_added(_added("a.env", line), "a.env")
    assert "Revoke it with npm now" in hit.failure_scenario
    assert "half of an AWS credential" in hit.failure_scenario
    assert "Deactivate the key in AWS IAM" in hit.failure_scenario


def test_two_aws_key_ids_are_named_as_two() -> None:
    rng = random.Random(13)
    a, b = ("AK" + "IA" + _draw(rng, _B32, 16) for _ in range(2))
    (hit,) = credentials_added(_added("a.env", f"A={a} B={b}"), "a.env")
    assert "Deactivate each of these keys in AWS IAM" in hit.failure_scenario


def test_keys_of_one_kind_with_different_lengths_say_both() -> None:
    """A variable-length body: the second key is not described by the first one's size."""
    rng = random.Random(17)
    short, long_ = ("sk" + "_live_" + _draw(rng, _AN, n) for n in (24, 40))
    (hit,) = credentials_added(_added("a.env", f"A={short} B={long_}"), "a.env")
    assert "`sk_live_…`, 32–48 characters" in hit.claim


def test_the_mask_tells_two_keys_apart_and_keeps_one_key_one() -> None:
    """The masked line is the anchor's text, and a verdict is filed against the
    fingerprint built from it. Two keys on same-shaped lines are two identities; the
    same key on the next push is the same one."""
    from diffox.learn.outcome import finding_fingerprint
    from diffox.models import Category
    rng = random.Random(11)
    a, b = ("np" + "m_" + _draw(rng, _AN, 36) for _ in range(2))
    ma, mb, ma2 = (credentials_added(_added("a.env", f"K={x}"), "a.env")[0].masked
                   for x in (a, b, a))
    assert ma != mb and ma == ma2
    fp = [finding_fingerprint("a.env", m, Category.SECURITY) for m in (ma, mb, ma2)]
    assert fp[0] != fp[1] and fp[0] == fp[2]


def test_an_overlapping_second_match_extends_the_mask() -> None:
    """A match that starts inside the one before it and ends past it would otherwise
    leave its tail in the clear."""
    # ... and keeps BOTH identities: a mask is also what the finding is known by.
    assert credentials._masked("0123456789", [(0, 5, "A"), (3, 8, "B")]) == "A+B89"
    assert credentials._masked("0123456789", [(3, 8, "B"), (0, 5, "A")]) == "A+B89"
    assert credentials._masked("0123456789", [(0, 5, "A"), (6, 8, "B")]) == "A5B89"


def test_no_rule_fires_on_another_rules_token() -> None:
    """One token of each format, each on its own line: one hit per line, and no rule
    claims a format that is not its own."""
    diff = _diff("a.env", *(f"+K{i}={t}" for i, t in enumerate(TOKENS.values())))
    hits = credentials_added(diff, "a.env")
    assert sorted(_keys(hits)) == sorted(TOKENS)
    assert [h.line for h in hits] == list(range(1, len(TOKENS) + 1))
    assert all(len(h.kinds) == 1 for h in hits)


# --- what only looks like a credential -----------------------------------------------


def test_a_github_token_with_a_wrong_checksum_is_refused() -> None:
    real = TOKENS["github-token"]
    wrong = real[:-1] + ("A" if real[-1] != "A" else "B")
    assert credentials_added(_added("a.py", f'T = "{real}"'), "a.py")
    assert not credentials_added(_added("a.py", f'T = "{wrong}"'), "a.py")


@pytest.mark.parametrize("placeholder", [
    "gh" + "p_" + "x" * 36,
    "AK" + "IA" + "IOSFODNN7" + "EXAMPLE",
    "https://hooks.slack.com" + "/services/T00000000/B00000000/" + "X" * 24,
    "sk" + "_live_" + "x" * 24,
    "gl" + "pat-" + "0" * 20,
], ids=["github-x", "aws-example", "slack-docs-webhook", "stripe-x", "gitlab-zeros"])
def test_a_documented_placeholder_is_refused(placeholder: str) -> None:
    assert not credentials_added(_added("README.md", f"token: {placeholder}"), "README.md")


def test_a_webhook_glued_to_a_longer_word_is_not_one() -> None:
    """The webhook is delimited like every other rule, on the left as well."""
    hook = TOKENS["slack-webhook"]
    assert credentials_added(_added("a.md", f"see {hook} now"), "a.md")
    assert not credentials_added(_added("a.md", f"see Z{hook} now"), "a.md")
    assert not credentials_added(_added("a.md", f"see {hook}_x now"), "a.md")


def test_a_longer_run_of_the_alphabet_is_not_a_token() -> None:
    """Delimited by the alphabet: a GitLab token glued to more token characters is part
    of something else — a hash, a longer identifier — and not the fixed-length token."""
    tok = TOKENS["gitlab-pat"]
    assert not credentials_added(_added("a.py", f'x = "{tok}Z"'), "a.py")
    assert not credentials_added(_added("a.py", f'x = "Z{tok}"'), "a.py")


def test_a_token_that_ends_in_a_dash_is_still_found() -> None:
    """The positive control's catch: `\\b` after a class holding `-` has no boundary
    between a closing `-` and a quote, so every such token was missed."""
    tok = "gl" + "pat-" + "q7Rz0Kd2mWv9LxT4bN6-"
    hits = credentials_added(_added("a.py", f'x = "{tok}"'), "a.py")
    assert _keys(hits) == ["gitlab-pat"]


# --- only what the change ADDS -------------------------------------------------------


def test_a_removed_or_unchanged_line_never_fires() -> None:
    tok = TOKENS["stripe-live-key"]
    diff = _diff("a.py", f'-OLD = "{tok}"', f' SAME = "{tok}"', "+NEW = 1")
    assert not credentials_added(diff, "a.py")


def test_the_line_is_in_new_file_coordinates() -> None:
    """Context advances the new side, a removal does not."""
    tok = TOKENS["npm-token"]
    diff = _diff("a.py", " one", "-gone", " two", f'+tok = "{tok}"', start=10)
    hits = credentials_added(diff, "a.py")
    assert [h.line for h in hits] == [12]


def test_a_hunk_line_that_looks_like_a_file_header_stays_content() -> None:
    """`+++ ` inside a hunk is an ADDED line reading `++ …`, not a new file."""
    tok = TOKENS["npm-token"]
    diff = _diff("a.c", "+++ counter;", f'+char *t = "{tok}";')
    assert [h.line for h in credentials_added(diff, "a.c")] == [2]


def test_only_the_asked_path_is_read() -> None:
    diff = (_added("a.py", f'A = "{TOKENS["npm-token"]}"')
            + _added("b.py", f'B = "{TOKENS["gitlab-pat"]}"'))
    assert _keys(credentials_added(diff, "a.py")) == ["npm-token"]
    assert _keys(credentials_added(diff, "b.py")) == ["gitlab-pat"]


# --- what the module keeps, and what its hit carries --------------------------------


def test_the_module_keeps_no_state_between_diffs() -> None:
    """`added_lines_by_file` is cached per diff string; a second diff must not see the
    first one's lines."""
    first = _added("a.env", f"K={TOKENS['npm-token']}")
    second = _added("a.env", "K=nothing")
    assert credentials_added(first, "a.env")
    assert not credentials_added(second, "a.env")
    assert credentials_added(first, "a.env")


def test_the_shared_cached_answer_cannot_be_written_into() -> None:
    """The cache hands every caller THE SAME mapping, so a write would poison the next
    reader of that diff — it has to raise instead."""
    diff = _added("a.env", "x=1")
    shared = added_lines_by_file(diff)
    assert added_lines_by_file(diff) is shared, "precondition: the answer is shared"
    writes = {
        "item": lambda m: m.__setitem__("evil.py", ((1, "x"),)),
        "delete": lambda m: m.__delitem__("a.env"),
        "update": lambda m: m.update({"evil.py": ((1, "x"),)}),
        "setdefault": lambda m: m.setdefault("evil.py", ((1, "x"),)),
        "pop": lambda m: m.pop("a.env"),
        "popitem": lambda m: m.popitem(),
        "clear": lambda m: m.clear(),
    }
    for name, write in writes.items():
        with pytest.raises((TypeError, AttributeError)):
            write(shared)
    assert dict(added_lines_by_file(diff)) == {"a.env": ((1, "x=1"),)}


def test_every_pattern_names_its_prefix_and_its_body() -> None:
    for rule in RULES:
        assert {"prefix", "body"} <= set(rule.pattern.groupindex), rule.key
        assert isinstance(rule.pattern, re.Pattern)


def test_no_field_of_the_hit_keeps_the_value() -> None:
    """Not the line either: the hit is what every consumer downstream is built from."""
    tok = TOKENS["npm-token"]
    (hit,) = credentials_added(_added("a.env", f"K={tok}"), "a.env")
    assert credentials.CredentialHit.__dataclass_fields__.keys() == {"line", "masked", "kinds"}
    assert credentials.CredentialKind.__dataclass_fields__.keys() == {
        "rule", "prefix", "lengths"}
    texts = [v for obj in (hit, *hit.kinds) for v in vars(obj).values() if isinstance(v, str)]
    assert not _leaks(tok, _SHOWN["npm-token"], *texts)
