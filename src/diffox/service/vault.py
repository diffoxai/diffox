"""A customer's own provider key, sealed so the front door can lock it and only a worker can open it.

WHY THIS EXISTS. A review used to run on the operator's key and be paid for out of a balance.
A customer who brings their own key pays their provider and nobody else, which means this
service holds a secret that is not its own, and a secret somebody else pays for is worth
stealing. Until this module nothing in the database was encrypted at all.

TWO HALVES, IN TWO PROCESSES. The key is sealed with the PUBLIC half of an RSA key pair and
opened with the PRIVATE half:

* the front door (the process the internet reaches, where a customer types the key) is given
  the public half alone. It can seal and cannot open, so a hole in a page handler reads no
  stored key;
* a worker (the process that runs reviews) is given the private half, as a file only it can
  read, beside the provider keys it already holds. It is the one place a sealed key is opened.
  "Only it can read" is the deployment's to make true and was not true of the box this was
  written for, where both processes ran as one user: the deploy runbook says what has
  to change there before the first key is stored;
* the database holds the sealed text and the last four characters, for the page that shows
  which key is stored. A dump of it, a backup of it, a query against it, open nothing.

BOUND TO ITS INSTALLATION. The installation's id and the provider's name go into the seal as
its label (RSA-OAEP's own: authenticated, not secret). A sealed key copied to another
installation's row does not open there, so writing to the table cannot point one customer's
reviews at another customer's key. It is also why a stored key is not carried across a
reinstall the way the settings are: the new installation has a new id, and the person
installing it types the key again.

WHAT NEVER CARRIES THE KEY. Every error here is raised with words of its own and `from None`:
a failed decryption, a malformed value and an unreadable file can each have part of a secret
in the library's message. Nothing here logs. A caller that opens a key holds it in a local
and hands it to the client that spends it.

ONE PRIMITIVE, NO CONSTRUCTION OF OURS. RSA-OAEP with SHA-256 seals up to 318 bytes under a
3072-bit key, and a provider key is a third of that, so the key is sealed directly: no
session key, no second cipher, nothing assembled here that a library ships whole.

`python -m diffox.service.vault` says whether the two halves a deployment was given are a
pair, and prints no key material.
"""
from __future__ import annotations

import base64
import hashlib
import pathlib
import secrets
import sys
from typing import TYPE_CHECKING, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .. import naming
from ..llm.envfile import ANTHROPIC_KEYS

if TYPE_CHECKING:
    from .settings import Settings

#: The seal's version. It leads every sealed value, and is in the label, so a later scheme can
#: sit beside this one in the same column and neither opens as the other.
SCHEME = "v1"
#: The smallest key pair this module will seal under or open with. 2048 bits would hold a
#: provider key too; the pair is made once and guards every customer's key for years.
MIN_BITS = 3072
#: THE ONE TABLE of what an own key is: each provider a key can be stored for, and the variable
#: a review spends that key under, which is the engine's own name for it (`llm/envfile`). Both
#: of the handler's lists are read off this one (`handler._OWN_KEY_PROVIDER`, `_OWN_KEY_SPENDS`),
#: where they used to be written out again and held to it by a test. The column's CHECK in
#: `schema.sql` is the one copy SQL cannot derive, and the table's own tests hold that.
#: One row, because a review on an own key may spend one provider's key and no other:
#: `handler._review_in` refuses an arm that spends more.
SPENT_AS = {"anthropic": ANTHROPIC_KEYS[0]}
#: The providers a key can be stored for.
PROVIDERS = tuple(SPENT_AS)
#: A value shorter than this is not a provider key, and showing the last four characters of
#: one would show a fifth of it or more.
MIN_KEY_CHARS = 20
#: OAEP with SHA-256 under a 3072-bit key seals 318 bytes. A key is ASCII (checked), so
#: characters are bytes, and the bound is far above any provider's key and under the limit.
MAX_KEY_CHARS = 256
#: How much of a stored key a page shows, so its owner can tell which one it is.
TAIL_CHARS = 4

PUBLIC_KEY_PATH = "KEY_VAULT_PUBLIC_KEY_PATH"
PRIVATE_KEY_PATH = "KEY_VAULT_PRIVATE_KEY_PATH"


class VaultError(RuntimeError):
    """Something about sealing or opening failed. Never carries a key, sealed or not."""


class NotConfigured(VaultError):
    """This process was not given the half of the key pair it needs, or cannot read it."""


class Refused(VaultError):
    """The value is not something this vault seals: no provider key has that shape."""


class CannotOpen(VaultError):
    """The sealed value does not open here: another key pair, another installation, or damage."""


def _label(provider: str, installation_id: int) -> bytes:
    if provider not in PROVIDERS:
        raise Refused(f"no key is stored for the provider {provider!r}")
    # `bool` is an `int` to Python, and `True` would seal a key for installation 1.
    if isinstance(installation_id, bool) or not isinstance(installation_id, int) or installation_id <= 0:
        raise Refused("a key is sealed for one installation, named by its id")
    return f"diffox/{SCHEME}/{provider}/{installation_id}".encode("ascii")


def _oaep(provider: str, installation_id: int) -> padding.OAEP:
    return padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(),
                        label=_label(provider, installation_id))


def _checked_size(key: "rsa.RSAPublicKey | rsa.RSAPrivateKey", what: str) -> None:
    if key.key_size < MIN_BITS:
        raise NotConfigured(f"the key vault's {what} key is {key.key_size} bits; it must be at least {MIN_BITS}")


def fingerprint(public: rsa.RSAPublicKey) -> str:
    """Sixteen hex characters that name a key pair. Not secret: it is a digest of the public half."""
    der = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()[:16]


def checked(key: str) -> str:
    """`key` if it has the shape of a provider key, or `Refused`. The shape and no more: whether
    the provider accepts it is asked of the provider, where the key is typed."""
    if not isinstance(key, str):
        raise Refused("a key is text")
    if not MIN_KEY_CHARS <= len(key) <= MAX_KEY_CHARS:
        raise Refused(f"a key is between {MIN_KEY_CHARS} and {MAX_KEY_CHARS} characters")
    # Printable ASCII with no blank in it. A key pasted with its trailing newline, or with a
    # space from the page it was copied off, is refused here and not stored to fail at the
    # provider on every review afterwards.
    if not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise Refused("a key is printable ASCII with no blank in it")
    return key


def tail(key: str) -> str:
    """The last characters of `key`, for the page that shows which key is stored."""
    return checked(key)[-TAIL_CHARS:]


def seal(public: rsa.RSAPublicKey, key: str, *, provider: str, installation_id: int) -> str:
    """`key` sealed for one installation: `v1.<fingerprint>.<base64url>`. Sealing the same key
    twice gives two different values (OAEP is randomised), so two rows holding one key do not
    show that they do."""
    _checked_size(public, "public")
    sealed = public.encrypt(checked(key).encode("ascii"), _oaep(provider, installation_id))
    return ".".join((SCHEME, fingerprint(public), base64.urlsafe_b64encode(sealed).decode("ascii").rstrip("=")))


def open_sealed(private: rsa.RSAPrivateKey, sealed: str, *, provider: str, installation_id: int) -> str:
    """The key a sealed value holds, or `CannotOpen`. Opens only what was sealed under this
    pair, for this provider and this installation."""
    _checked_size(private, "private")
    parts = sealed.split(".") if isinstance(sealed, str) else []
    if len(parts) != 3 or parts[0] != SCHEME:
        raise CannotOpen("the stored value is not a sealed key of this scheme")
    if parts[1] != fingerprint(private.public_key()):
        raise CannotOpen("the stored key was sealed under another key pair")
    oaep = _oaep(provider, installation_id)
    try:
        raw = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
        key = private.decrypt(raw, oaep).decode("ascii")
    except (ValueError, UnicodeDecodeError):
        # `from None`, and no detail: the library's message is about the padding it found,
        # and a wrong installation, a wrong provider and a damaged value are all this answer.
        raise CannotOpen("the stored key does not open for this installation") from None
    try:
        return checked(key)
    except Refused:
        raise CannotOpen("the stored value opened to something that is not a key") from None


def _read(path: Optional[str], setting: str) -> bytes:
    name = naming.name(setting)
    if not path:
        raise NotConfigured(f"{name} is not set, so this process has no half of the key vault's pair")
    try:
        return pathlib.Path(path).read_bytes()
    except OSError as exc:
        # The class and the path we were told to read. Not `str(exc)`: this is a key file.
        raise NotConfigured(f"{name} points at {path!r}, which could not be read ({type(exc).__name__})") from None


def public_key(settings: "Settings") -> rsa.RSAPublicKey:
    """The half that seals, from `DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH`."""
    pem = _read(settings.key_vault_public_key_path, PUBLIC_KEY_PATH)
    try:
        key = serialization.load_pem_public_key(pem)
    except (ValueError, TypeError):
        raise NotConfigured(f"{naming.name(PUBLIC_KEY_PATH)} does not hold a PEM public key") from None
    if not isinstance(key, rsa.RSAPublicKey):
        raise NotConfigured("the key vault's public key is not an RSA key")
    _checked_size(key, "public")
    return key


def private_key(settings: "Settings") -> rsa.RSAPrivateKey:
    """The half that opens, from `DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH`. A worker's alone."""
    pem = _read(settings.key_vault_private_key_path, PRIVATE_KEY_PATH)
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError):
        # Unreadable, or protected by a passphrase this process was not given. Either way the
        # library's own words stay out of it.
        raise NotConfigured(f"{naming.name(PRIVATE_KEY_PATH)} does not hold an unencrypted PEM private key") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise NotConfigured("the key vault's private key is not an RSA key")
    _checked_size(key, "private")
    return key


def check(settings: "Settings") -> str:
    """One line saying what this process can do with the vault, after doing it: seal a value
    made for the purpose and, where the private half is here, open it again. Raises
    `VaultError` when a half that is configured does not work or the two are not a pair."""
    public = public_key(settings)
    said = f"key vault: seals under RSA-{public.key_size}, pair {fingerprint(public)}"
    if not settings.key_vault_private_key_path:
        return said + "; this process cannot open (no private half), as a front door should not"
    private = private_key(settings)
    if fingerprint(private.public_key()) != fingerprint(public):
        raise NotConfigured("the key vault's public and private keys are not a pair")
    probe = "probe-" + secrets.token_hex(16)
    if open_sealed(private, seal(public, probe, provider=PROVIDERS[0], installation_id=1),
                   provider=PROVIDERS[0], installation_id=1) != probe:
        raise CannotOpen("a value sealed a moment ago did not open to itself")
    return said + "; opens what it seals"


def main(argv: Optional[list[str]] = None) -> int:
    """`python -m diffox.service.vault`: the line `check` returns, or why not. Reads the two
    path variables alone, so it runs wherever they are set and needs no database."""
    from types import SimpleNamespace
    paths = SimpleNamespace(key_vault_public_key_path=naming.usable(PUBLIC_KEY_PATH),
                            key_vault_private_key_path=naming.usable(PRIVATE_KEY_PATH))
    try:
        print(check(paths))  # type: ignore[arg-type]
    except VaultError as exc:
        print(f"key vault: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
