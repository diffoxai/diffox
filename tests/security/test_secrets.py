"""The whole-tree credential scan: `security.credentials`' rules on every text line, and only masked text out."""
from __future__ import annotations

import os
import pathlib
import secrets as stdlib_secrets
import string

from diffox.security.credentials import RULES
from diffox.security import secrets

_ALNUM = string.ascii_letters + string.digits


def _stripe() -> str:
    # BUILT AT RUN TIME, never a literal in this file: a key shape in the source is what push protection refuses.
    return "sk_" + "live_" + "".join(stdlib_secrets.choice(_ALNUM) for _ in range(32))


def _aws() -> str:
    return "AK" + "IA" + "".join(stdlib_secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567") for _ in range(16))


def _write(root: pathlib.Path, rel: str, data) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    (p.write_bytes if isinstance(data, bytes) else p.write_text)(data)


def test_every_rule_has_its_literals_so_the_speed_up_skips_no_rule():
    assert sorted(secrets.LITERALS) == sorted(rule.key for rule in RULES)
    assert all(secrets.LITERALS[k] for k in secrets.LITERALS)


def test_keys_in_source_and_tests_are_found_and_only_masked_text_comes_out(tmp_path):
    stripe, aws = _stripe(), _aws()
    _write(tmp_path, "src/config.py", f'x = 1\nSTRIPE = "{stripe}"\ny = 2\n')
    _write(tmp_path, "tests/test_aws.py", f'KEY = "{aws}"\n')
    found = secrets.scan(str(tmp_path))
    by_path = {h.path: h for h in found.hits}
    assert set(by_path) == {"src/config.py", os.path.join("tests", "test_aws.py")}
    assert by_path["src/config.py"].line == 2 and by_path["src/config.py"].usable_alone
    assert by_path["src/config.py"].rules == ("stripe-live-key",)
    assert not by_path[os.path.join("tests", "test_aws.py")].usable_alone  # an AWS key ID is half of a credential
    for hit in found.hits:
        assert stripe not in hit.masked and aws not in hit.masked and "…" in hit.masked
    assert found.files == 2 and found.lines == 4


def test_a_committed_env_file_is_listed_and_says_whether_a_key_sat_in_it(tmp_path):
    _write(tmp_path, ".env", "DEBUG=1\n")
    _write(tmp_path, "deploy/prod.env", f"STRIPE={_stripe()}\n")
    found = secrets.scan(str(tmp_path))
    assert sorted(found.env_files) == [(".env", False), (os.path.join("deploy", "prod.env"), True)]


def test_git_symlinks_binary_and_large_files_are_not_read(tmp_path):
    key = _stripe()
    _write(tmp_path, ".git/config", f"token = {key}\n")
    _write(tmp_path, "blob.bin", b"\0\0" + key.encode())
    _write(tmp_path, "huge.txt", ("a" * 100 + "\n") * (secrets.MAX_FILE // 100) + key + "\n")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text(key + "\n")
    os.symlink(outside, tmp_path / "link.txt")
    assert secrets.scan(str(tmp_path)).hits == ()
    # CONTROL: the same key in a plain small text file is found.
    _write(tmp_path, "plain.txt", key + "\n")
    assert [h.path for h in secrets.scan(str(tmp_path)).hits] == ["plain.txt"]


def test_the_speed_up_finds_exactly_what_a_line_by_line_scan_finds(tmp_path, monkeypatch):
    _write(tmp_path, "a.py", f'K = "{_stripe()}"\n')
    _write(tmp_path, "b.txt", "nothing here but npm_ and hf_ and SG. as words\n")
    _write(tmp_path, "c.md", f"`{_aws()}` in a code span\n")
    fast = secrets.scan(str(tmp_path))
    monkeypatch.setattr(secrets, "_ALL_LITERALS", ("",))  # every file passes the literal step
    monkeypatch.setattr(secrets, "_ANY_RULE", __import__("re").compile(""))  # and the pattern step
    slow = secrets.scan(str(tmp_path))
    assert fast == slow and len(fast.hits) == 2
