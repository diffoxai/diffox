"""An account's own Anthropic key, stored and refused the ways the key card's tests did it, kept for the API's tests when the card this server drew left (2026-12-11)."""
from __future__ import annotations
import pathlib
import secrets
import pytest
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from diffox.service import own_key, vault  # noqa: E402


def _a_key() -> str:
    """A fresh key-shaped value per test, so a search for it can only find what this test wrote."""
    return "sk-ant-test-" + secrets.token_hex(20)

@pytest.fixture(scope="module")
def pair(tmp_path_factory) -> tuple[rsa.RSAPrivateKey, pathlib.Path, pathlib.Path]:
    """The vault's two halves for this module, as files: `(private, public path, private path)`."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=vault.MIN_BITS)
    folder = tmp_path_factory.mktemp("vault")
    public_path, private_path = folder / "public.pem", folder / "private.pem"
    public_path.write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM,
                                                              serialization.PublicFormat.SubjectPublicKeyInfo))
    private_path.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
    return private, public_path, private_path

class _Anthropic:
    """The fake behind `confirm_key`: answers `outcome` (or raises `raises`) and records every key it was handed."""

    def __init__(self, outcome: str = own_key.LIVE, raises: "BaseException | None" = None) -> None:
        self.outcome, self.raises, self.asked = outcome, raises, []

    def __call__(self, key: str) -> own_key.Answer:
        self.asked.append(key)
        if self.raises is not None:
            raise self.raises
        return own_key.Answer(self.outcome, {own_key.LIVE: "200", own_key.REFUSED: "AuthenticationError 401",
                                             own_key.UNREACHABLE: "APIConnectionError"}[self.outcome])


def _tables_holding(db, text: str) -> list[str]:
    """Every table of the schema with a row whose text holds `text`. A per-test key makes the whole schema the scope of the
    test's own writes: nothing else can hold it."""
    names = [row[0] for row in db.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' ORDER BY 1").fetchall()]
    assert len(names) > 20, names
    return [name for name in names
            if db.execute(f'SELECT EXISTS (SELECT 1 FROM "{name}" x WHERE strpos(x::text, %s) > 0)',  # noqa: S608
                          (text,)).fetchone()[0]]
