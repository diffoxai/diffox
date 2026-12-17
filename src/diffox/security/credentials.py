# src/diffox/security/credentials.py
"""Live-format credentials on the lines a change ADDS, found by their shape and no model.

Security is the weakest category this pipeline has measured, and a key pasted into a
diff is the one security defect a parser can reach: vendors issue credentials in fixed,
documented shapes — a prefix, an alphabet, a length, and for GitHub a checksum. So this
module needs no sampling and no A/B. It fires or it does not, and the question that
decides whether it ships is how often it fires on pull requests that leak nothing.

MEASURED BEFORE IT WAS WRITTEN, on a rule set registered before any population was
read: over held-out pull requests — the 50 Martian PRs, 200 AACR PRs and 996 recent PRs
of the five Martian repositories — the provider rules below fire ZERO times.

WHAT IS DELIBERATELY NOT HERE, each for a reason a reader would otherwise re-add it:

* `-----BEGIN ... PRIVATE KEY-----`. The same measurement fired it 8 times, all 8
  false: one test file's mocks, bodies like `TEST_KEY`. The header is a real key's
  only fixed part and fixtures carry it on purpose, so a header rule cannot tell them
  apart. The 50-PR corpus alone would have ADMITTED it — it fired 0 times there.
* Google's `AIza…` keys. Firebase web configs publish that exact shape by design,
  alongside keys that are real secrets; nothing on the line tells the two apart.
* Generic high-entropy strings, `password = "…"` keywords, JWTs, connection strings.
  An off-the-shelf scanner with all of those (`detect-secrets` defaults) spoke on about
  one pull request in twenty of the same population, and none of a random sample of
  its fires was a real credential. Published bare, that is noise a reader learns to
  scroll past.

THE VALUE NEVER LEAVES THIS MODULE, not even inside the line it sits on. A hit
carries the issuer's documented prefix, a length, and the added line with EVERY
credential on it masked to that prefix and a short digest (`_mask` says why the
digest). The rule knows the exact new-file line from the diff, so the ensemble
anchors on the line number (`DeterministicFinding.exact_line`) instead of matching a
verbatim quote — which is what would otherwise have put the whole key into
`snippet`, `anchor.existing_code`, and everything that prints them. The value is
read here, in the diff, and nowhere downstream.

Each rule is delimited by its own alphabet rather than by `\\b`. A trailing `\\b` after
a class that contains `-` cannot match when the credential ENDS in `-` and a quote
follows — both are non-word characters, so there is no boundary — which lost every
such GitLab, Google and SendGrid token in the positive control before this was changed.
"""
from __future__ import annotations

import hashlib
import re
import zlib
from dataclasses import dataclass
from typing import Callable, Optional

from diffox.context.diff import added_lines_by_file

_B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _b62(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n, 62)
        out = _B62[r] + out
    return out.rjust(6, "0")


def _github_checksum(m: re.Match) -> bool:
    """A classic GitHub token's last six characters: base62 CRC32 of the other thirty.

    Verified once, on 2026-09-21, against a real `gho_` token: of the four readings
    (two alphabet orders, with and without the prefix) only 0-9A-Za-z over the thirty
    random characters holds. The token was checked in process and never printed. A
    placeholder — `ghp_` and thirty-six `x` — fails it, and a random string passes by
    chance once in 62**6.
    """
    body = m.group("body")
    return _b62(zlib.crc32(body[:30].encode()) & 0xFFFFFFFF) == body[30:]


def _not_the_aws_example(m: re.Match) -> bool:
    """AWS documents its access key IDs with bodies ending in EXAMPLE."""
    return not m.group(0).endswith("EXAMPLE")


def _random_enough(body: str) -> bool:
    """False for a placeholder body: `XXXX…`, `0000…`, a word typed twice.

    Real bodies are drawn uniformly from their alphabet, so their DISTINCT character
    count sits far above this floor: by simulation over 200,000 draws per shape, the
    worst case (32 hex characters) refuses 0.012% of real-format bodies. Slack's own
    documentation placeholder, `…/T00000000/B00000000/XXXXXXXXXXXXXXXXXXXXXXXX`, matches
    the webhook pattern exactly and is refused here.
    """
    return len(set(body)) >= min(10, len(body) // 2)


_L = r"(?<![A-Za-z0-9_-])"
_R = r"(?![A-Za-z0-9_-])"


@dataclass(frozen=True)
class CredentialRule:
    key: str
    #: How the finding names the credential: "a GitHub token".
    kind: str
    #: Where the reader revokes it.
    issuer: str
    #: Two named groups: `prefix`, the part the issuer DOCUMENTS and the only part a
    #: finding repeats, and `body`, the random part. They are not always adjacent — a
    #: Slack token carries its workspace and user IDs between them, and those are not
    #: shown either.
    pattern: re.Pattern
    #: Set where the matched string is HALF of a credential (an AWS key ID travels with
    #: its secret): the sentence that says so, `{which}` naming the key or keys. Decides
    #: the severity and the remedy text, never whether the rule fires.
    half: Optional[str] = None
    check: Optional[Callable[[re.Match], bool]] = None
    #: The sentence saying what `check` proved, when there is one.
    proof: Optional[str] = None

    @property
    def usable_alone(self) -> bool:
        return self.half is None


RULES: tuple[CredentialRule, ...] = (
    CredentialRule(
        "github-token", "a GitHub token", "GitHub",
        re.compile(_L + r"(?P<prefix>gh[pousr]_)(?P<body>[A-Za-z0-9]{36})" + _R),
        check=_github_checksum,
        proof=("its last six characters are a valid checksum of the rest, which a "
               "placeholder does not have")),
    CredentialRule(
        "github-fine-grained-pat", "a GitHub fine-grained personal access token", "GitHub",
        re.compile(_L + r"(?P<prefix>github_pat_)(?P<body>[A-Za-z0-9]{22}_[A-Za-z0-9]{59})" + _R)),
    CredentialRule(
        "aws-access-key-id", "an AWS access key ID", "AWS IAM",
        re.compile(_L + r"(?P<prefix>AKIA|ASIA|ABIA|ACCA)(?P<body>[A-Z2-7]{16})" + _R),
        half=("An access key ID is half of an AWS credential, and its secret access key "
              "usually travels in the same change or the same file; together they act as "
              "that IAM user for anyone who can read this repository, and removing the "
              "lines later does not take them out of the git history. Deactivate {which} "
              "in AWS IAM now and load the replacement from the environment or a secret "
              "store."),
        check=_not_the_aws_example),
    CredentialRule(
        "slack-token", "a Slack token", "Slack",
        re.compile(_L + r"(?P<prefix>xox[baprse]-)[0-9]{10,13}-[0-9]{10,13}(?:-[0-9]{10,13})?-"
                   r"(?P<body>[A-Za-z0-9]{24,34})" + _R)),
    CredentialRule(
        "slack-webhook", "a Slack incoming-webhook URL", "Slack",
        re.compile(_L + r"(?P<prefix>https://hooks\.slack\.com/services/)T[A-Z0-9]{8,12}/"
                   r"B[A-Z0-9]{8,12}/(?P<body>[A-Za-z0-9]{24})" + _R)),
    CredentialRule(
        "stripe-live-key", "a Stripe live-mode key", "Stripe",
        re.compile(_L + r"(?P<prefix>(?:sk|rk)_live_)(?P<body>[0-9A-Za-z]{24,99})" + _R)),
    CredentialRule(
        "openai-api-key", "an OpenAI API key", "OpenAI",
        re.compile(_L + r"(?P<prefix>sk-(?:(?:proj|svcacct|admin)-)?)"
                   r"(?P<body>[A-Za-z0-9_-]{20,74}T3BlbkFJ[A-Za-z0-9_-]{20,74})" + _R)),
    CredentialRule(
        "anthropic-api-key", "an Anthropic API key", "Anthropic",
        re.compile(_L + r"(?P<prefix>sk-ant-(?:api03|admin01)-)(?P<body>[A-Za-z0-9_-]{93})AA" + _R)),
    CredentialRule(
        "npm-token", "an npm access token", "npm",
        re.compile(_L + r"(?P<prefix>npm_)(?P<body>[A-Za-z0-9]{36})" + _R)),
    CredentialRule(
        "pypi-token", "a PyPI API token", "PyPI",
        re.compile(_L + r"(?P<prefix>pypi-)AgEIcHlwaS5vcmc(?P<body>[A-Za-z0-9_-]{50,})" + _R)),
    CredentialRule(
        "gitlab-pat", "a GitLab personal access token", "GitLab",
        re.compile(_L + r"(?P<prefix>glpat-)(?P<body>[A-Za-z0-9_-]{20})" + _R)),
    CredentialRule(
        "huggingface-token", "a Hugging Face token", "Hugging Face",
        re.compile(_L + r"(?P<prefix>hf_)(?P<body>[A-Za-z]{34})" + _R)),
    CredentialRule(
        "sendgrid-api-key", "a SendGrid API key", "SendGrid",
        re.compile(_L + r"(?P<prefix>SG\.)(?P<body>[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43})" + _R)),
    CredentialRule(
        "shopify-token", "a Shopify access token", "Shopify",
        re.compile(_L + r"(?P<prefix>shp(?:at|ca|pa|ss)_)(?P<body>[a-fA-F0-9]{32})" + _R)),
    CredentialRule(
        "digitalocean-token", "a DigitalOcean token", "DigitalOcean",
        re.compile(_L + r"(?P<prefix>do[por]_v1_)(?P<body>[a-f0-9]{64})" + _R)),
)


@dataclass(frozen=True)
class CredentialKind:
    """One issuer's credentials on a line: what a finding may say about them."""

    rule: CredentialRule
    #: The issuer's documented prefix, e.g. `ghp_`: the only part of the value shown.
    prefix: str
    #: The length of each credential of this kind on the line — shape, not content. Every
    #: one of them and not the first's: a rule with a variable-length body would
    #: otherwise describe a second key by the first one's length.
    lengths: tuple[int, ...]

    @property
    def count(self) -> int:
        return len(self.lengths)

    @property
    def shape(self) -> str:
        lo, hi = min(self.lengths), max(self.lengths)
        size = f"{lo} characters" if lo == hi else f"{lo}–{hi} characters"
        return f"`{self.prefix}…`, {size}"


@dataclass(frozen=True)
class CredentialHit:
    """Every credential one ADDED line carries — ONE hit per line, never one per key.

    Per line because that is what the lens engine's pipeline made of it anyway: two
    findings on one line were one span, and dedup merged one span into one finding
    (`verify/k0_mechanical._same_code`, until that engine went on 2026-11-24). The merged
    finding then spoke for whichever member it elected, and a second issuer's key would
    have gone unnamed — and unrevoked. So the one hit names every issuer, and every count.
    """

    #: 1-indexed, in the NEW file — exact, read off the diff, so it anchors the finding.
    line: int
    #: The added line with every credential on it replaced by `_mask`.
    masked: str
    kinds: tuple[CredentialKind, ...]

    @property
    def usable_alone(self) -> bool:
        return any(k.rule.usable_alone for k in self.kinds)

    @property
    def claim(self) -> str:
        if len(self.kinds) == 1:
            (k,) = self.kinds
            why = k.rule.proof or (f"it has the exact shape {k.rule.issuer} issues, with "
                                   f"a random body rather than a placeholder")
            more = (f" The line carries {k.count - 1} more of the same kind."
                    if k.count > 1 else "")
            return f"This line adds {k.rule.kind} in plain text ({k.shape}): {why}.{more}"
        # KINDS, not issuers: two of GitHub's formats on one line are two kinds from ONE
        # issuer, and a count of issuers would send a reader after one that is not there.
        # Each kind keeps its own proof — the checksum is the strongest thing said here.
        listed = "; ".join(
            f"{k.rule.kind} ({k.shape}" + (f", {k.count} of them" if k.count > 1 else "")
            + (f"; {k.rule.proof}" if k.rule.proof else "") + ")" for k in self.kinds)
        return (f"This line adds {len(self.kinds)} kinds of credential in plain text: "
                f"{listed}. Each has the exact shape its issuer issues, with a random body "
                f"rather than a placeholder.")

    @property
    def failure_scenario(self) -> str:
        """The remedy, per kind of credential: a key that works alone is revoked with its
        issuer, and half of one says what it is half of — together, when a line has both."""
        whole = [k for k in self.kinds if k.rule.usable_alone]
        parts: list[str] = []
        if whole:
            it = "each of them" if sum(k.count for k in whole) > 1 else "it"
            issuers = ", ".join(dict.fromkeys(k.rule.issuer for k in whole))
            parts.append(
                "Anyone who can read this repository — every collaborator, fork, CI log "
                f"and existing clone — can use {it} until revoked, and removing the line "
                f"later does not take it out of the git history. Revoke {it} with "
                f"{issuers} now and load the replacement from the environment or a "
                "secret store.")
        for k in self.kinds:
            if not k.rule.usable_alone:
                parts.append(k.rule.half.format(
                    which="each of these keys" if k.count > 1 else "the key"))
        return " ".join(parts)


def scan_line(text: str) -> list[tuple[CredentialRule, list[re.Match]]]:
    """Every rule that holds on one line, with ALL its valid matches, in rule order."""
    found: list[tuple[CredentialRule, list[re.Match]]] = []
    for rule in RULES:
        valid = [m for m in rule.pattern.finditer(text)
                 if _random_enough(m.group("body"))
                 and (rule.check is None or rule.check(m))]
        if valid:
            found.append((rule, valid))
    return found


def _mask(m: re.Match) -> str:
    """The documented prefix, and the first 8 hex of the credential's SHA-256.

    THE DIGEST IS IDENTITY, NOT CONTENT. The masked line becomes the anchor's text, and
    the anchor's text is what a finding is KNOWN by across reviews: `learn/outcome.
    finding_fingerprint` hashes it, and a 👍/👎 is filed against that fingerprint. With
    the prefix alone, two different keys on two same-shaped lines — the key rotated but
    still pasted in — were one finding to the record, and a verdict on the first would
    have been read as a verdict on the second. Eight hex digits of a digest cannot be
    turned back into a random body; they only tell two keys apart.
    """
    return f"{m.group('prefix')}…#{hashlib.sha256(m.group(0).encode()).hexdigest()[:8]}"


def _masked(text: str, spans: list[tuple[int, int, str]]) -> str:
    """`text` with each `(start, end, mask)` span replaced by its mask.

    An OVERLAPPING span extends the mask before it rather than being skipped: a second
    match that starts inside the first and ends past it would otherwise leave its tail
    — `text[end_of_first:end_of_second]` — in plain sight. And its mask is JOINED to the
    one it overlaps, `+` between them, because a mask is also an identity (`_mask`): two
    lines differing only in the second credential must not read as one.
    """
    out: list[str] = []
    at = 0
    for start, end, mask in sorted(spans):
        if start < at:
            at = max(at, end)
            out[-1] += "+" + mask
            continue
        out += [text[at:start], mask]
        at = end
    return "".join(out) + text[at:]


def masked_line(text: str) -> str:
    """`text` with every credential `scan_line` finds replaced by its mask (`_mask`, `_masked`'s joining of overlaps): a
    line of a customer's file as a page shows it to a person (`ask_job`'s code excerpt), so a key pasted into the
    repository is not printed in full again. A line with no credential comes back as it was."""
    spans = [(m.start(), m.end(), _mask(m)) for _rule, matches in scan_line(text) for m in matches]
    return _masked(text, spans) if spans else text


#: A PASSWORD IN A URL'S USER PART (`postgres://user:pw@host`, `https://me:token@github.com`). `scan_line` leaves
#: connection strings out by design and a password has no shape, so this is a second mask beside the rules, never one
#: of them. THE USER MAY BE EMPTY and the password may hold a `/` or an unescaped `@` (`redis://:pw@cache`,
#: `https://me:a/b@host`, `https://me:p@ss@host`): the password runs to the LAST `@` before a space or a quote, so a tail
#: is never shown. A port and path masked with it, when a URL holds an `@` past its host, costs a masked line nothing.
URL_PASSWORD = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s:/@'\"]*:)([^\s'\"]+)(@)")

#: What a masked password reads as (`masked_text`).
PASSWORD_MASK = "••••"


def masked_text(text: str) -> str:
    """`text` with every credential `masked_line` masks and a URL's password (`URL_PASSWORD`) masked: ONE DERIVATION for
    a code scan's excerpt (`look.scan`) and an engine's last words in the hosted service's journal."""
    return URL_PASSWORD.sub(lambda m: f"{m.group(1)}{PASSWORD_MASK}{m.group(3)}", masked_line(text))


def credentials_added(diff: str, path: str) -> list[CredentialHit]:
    """Credentials on the lines `diff` adds to `path`: one hit per line, in line order.

    Removed and context lines are never read: a key the change deletes is being
    cleaned up, and one it only shows was reported, or not, when it was added.
    """
    hits: list[CredentialHit] = []
    for line, text in added_lines_by_file(diff or "").get(path, ()):
        found = scan_line(text)
        if not found:
            continue
        # EVERY credential on the line is masked — a second key, or another issuer's
        # key beside it, is as much a secret as the first.
        masked = _masked(text, [(m.start(), m.end(), _mask(m))
                                for _, matches in found for m in matches])
        hits.append(CredentialHit(
            line=line, masked=masked,
            kinds=tuple(CredentialKind(rule=rule, prefix=matches[0].group("prefix"),
                                       lengths=tuple(len(m.group(0)) for m in matches))
                        for rule, matches in found),
        ))
    return hits
