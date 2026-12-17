"""THE RULES COMMIT REACHES GIT UNCHECKED, SO ONLY A FULL OBJECT ID IS LET IN.

`agents_md_commit` goes from the payload to `git show <commit>:<path>` (`prepare._reader_at`), through the repository
check's `RulesAt.of`. A value that is not an object id — a branch name, or text that opens with `-` and that git would
read as an option, `--output=<file>` among them — is read at the ingress as the same unknown an old payload is, and an
unknown rules commit is one the repository check answers by refusing the rules files.
"""

import pytest

from diffox.harness.contract import review_input_from_json

_SHA1 = "0123456789abcdef0123456789abcdef01234567"
_SHA256 = "0123456789abcdef" * 4


def _payload(commit: object) -> dict:
    return {"diff": "diff --git a/x b/x\n", "agents_md_commit": commit}


@pytest.mark.parametrize("commit", [_SHA1, _SHA256], ids=["sha-1", "sha-256"])
def test_a_full_object_id_comes_in_as_it_is(commit):
    assert review_input_from_json(_payload(commit)).agents_md_commit == commit


@pytest.mark.parametrize("commit", [
    "--output=/tmp/written-by-git",          # an option git show would obey
    "-p",                                    # any leading dash
    "main",                                  # a name: it can move, and it is not what was read
    _SHA1[:-1],                              # one digit short
    _SHA1 + "0",                             # one digit long
    _SHA1.upper(),                           # rev-parse prints lower case; anything else was not printed by it
    f"{_SHA1}:CLAUDE.md",                    # a path smuggled after the id
    f" {_SHA1}",                             # padding
    123,                                     # not text at all
], ids=["option", "dash", "name", "short", "long", "upper", "path", "padded", "number"])
def test_anything_else_is_the_unknown_an_old_payload_is(commit):
    assert review_input_from_json(_payload(commit)).agents_md_commit is None
    # Control: the same payload with an id keeps it, so the refusal above is the value's and not the payload's.
    assert review_input_from_json(_payload(_SHA1)).agents_md_commit == _SHA1


def test_a_payload_that_does_not_say_is_unknown_too():
    assert review_input_from_json({"diff": "diff --git a/x b/x\n"}).agents_md_commit is None
