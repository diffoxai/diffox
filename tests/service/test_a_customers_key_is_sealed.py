"""A customer's own provider key is sealed by the front door and opened only by a worker (`service/vault.py`).

Until this there was nothing in the database a customer would mind being read, and nothing in it was
encrypted. A key somebody else pays for is different, so these hold the three things the module
claims: only the private half opens a seal, a seal opens for the installation it was made for and
no other, and no error on the way carries the key.

Every key and every pair here is made for the test. No test reads a real one.
"""
from __future__ import annotations

import dataclasses
import pathlib

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from diffox.service import settings as settings_module
from diffox.service import vault

#: The shape of a provider key and not one: sixty characters nobody was issued.
KEY = "sk-test-" + "Ab3x" * 13
ACME, OTHER = 4120001, 4120002


def _pem(private: rsa.RSAPrivateKey, password: bytes | None = None) -> bytes:
    how = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    return private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, how)


def _public_pem(private) -> bytes:
    return private.public_key().public_bytes(serialization.Encoding.PEM,
                                             serialization.PublicFormat.SubjectPublicKeyInfo)


@pytest.fixture(scope="module")
def pair() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=vault.MIN_BITS)


@pytest.fixture(scope="module")
def another_pair() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=vault.MIN_BITS)


@pytest.fixture(scope="module")
def small_pair() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _seal(pair, key=KEY, installation_id=ACME, provider="anthropic") -> str:
    return vault.seal(pair.public_key(), key, provider=provider, installation_id=installation_id)


def _open(pair, sealed, installation_id=ACME, provider="anthropic") -> str:
    return vault.open_sealed(pair, sealed, provider=provider, installation_id=installation_id)


def _says_nothing_of_the_key(exc: BaseException, *secrets: str) -> None:
    said = f"{exc} {exc!r} {exc.args}"
    for secret in (KEY, *secrets):
        assert secret not in said
    # Where the library raised first, its exception is not handed on: `from None`.
    assert exc.__cause__ is None and (exc.__context__ is None or exc.__suppress_context__)


def test_what_the_public_half_seals_the_private_half_opens(pair):
    sealed = _seal(pair)
    assert _open(pair, sealed) == KEY
    scheme, fingerprint, body = sealed.split(".")
    assert (scheme, fingerprint) == (vault.SCHEME, vault.fingerprint(pair.public_key()))
    assert KEY not in sealed and len(body) > 400                # the control: it is a ciphertext, not the key
    assert _seal(pair) != sealed, "sealing is randomised: two rows holding one key do not show it"


def test_a_seal_opens_for_its_own_installation_and_provider_and_no_other(pair, monkeypatch):
    """Writing to the table must not be a way to run one customer's reviews on another's key."""
    sealed = _seal(pair, installation_id=ACME)
    with pytest.raises(vault.CannotOpen) as refused:
        _open(pair, sealed, installation_id=OTHER)
    _says_nothing_of_the_key(refused.value, sealed)
    monkeypatch.setattr(vault, "PROVIDERS", ("anthropic", "another"))
    with pytest.raises(vault.CannotOpen):
        _open(pair, sealed, provider="another")
    assert _open(pair, sealed) == KEY                           # the control: untouched, it still opens


def test_another_pair_does_not_open_it_and_says_which_fault_it_is(pair, another_pair):
    sealed = _seal(pair)
    with pytest.raises(vault.CannotOpen, match="another key pair") as refused:
        _open(another_pair, sealed)
    _says_nothing_of_the_key(refused.value)
    # The fingerprint is a label, not the lock: with the other pair's label written on it, it still does not open.
    relabelled = ".".join([vault.SCHEME, vault.fingerprint(another_pair.public_key()), sealed.split(".")[2]])
    with pytest.raises(vault.CannotOpen) as forced:
        _open(another_pair, relabelled)
    _says_nothing_of_the_key(forced.value, sealed)


@pytest.mark.parametrize("damage", [
    lambda s: s[:-6] + ("AAAAAA" if not s.endswith("AAAAAA") else "BBBBBB"),   # the end rewritten
    lambda s: s[:-40],                                                        # cut short
    lambda s: "v2." + s.split(".", 1)[1],                                     # another scheme's name
    lambda s: s.replace(".", ":"),                                            # not three parts
    lambda s: s + ".extra",
    lambda s: "",
    lambda s: None,
])
def test_a_damaged_value_does_not_open_and_carries_nothing(pair, damage):
    sealed = _seal(pair)
    with pytest.raises(vault.CannotOpen) as refused:
        _open(pair, damage(sealed))
    _says_nothing_of_the_key(refused.value)


@pytest.mark.parametrize("value", [
    "", "x" * (vault.MIN_KEY_CHARS - 1), "x" * (vault.MAX_KEY_CHARS + 1),
    KEY + "\n", " " + KEY, KEY[:30] + " " + KEY[30:], KEY[:-1] + "\t", KEY[:-1] + "ş", KEY[:-1] + "\x00",
    None, KEY.encode(), 12345678901234567890,
])
def test_what_is_not_the_shape_of_a_key_is_refused_before_it_is_sealed(pair, value):
    """A key pasted with its newline would be stored and then fail at the provider on every review."""
    with pytest.raises(vault.Refused) as refused:
        _seal(pair, key=value)
    # A REFUSAL NEVER REPEATS WHAT IT REFUSED: no eight characters in a row of the value are in what it says.
    said = f"{refused.value} {refused.value!r}"
    if isinstance(value, str):
        assert not any(value[i:i + 8] in said for i in range(len(value) - 7)), "the refusal repeated the value"


def test_the_bounds_themselves_are_keys(pair):
    for key in ("x" * vault.MIN_KEY_CHARS, "x" * vault.MAX_KEY_CHARS):
        assert _open(pair, _seal(pair, key=key)) == key
    assert vault.tail(KEY) == KEY[-4:] and len(vault.tail(KEY)) == vault.TAIL_CHARS
    with pytest.raises(vault.Refused):
        vault.tail("abcd")                                      # a "key" that is all tail shows all of itself


def test_a_seal_that_holds_something_other_than_a_key_does_not_open_to_it(pair, monkeypatch):
    """Nothing this module seals is not a key, so what opens is checked again: a value sealed by
    some other writer under the same pair is not handed to a client as one."""
    with monkeypatch.context() as patch:
        patch.setattr(vault, "checked", lambda key: key)
        sealed = _seal(pair, key="not a key")
    with pytest.raises(vault.CannotOpen, match="not a key") as refused:
        _open(pair, sealed)
    assert refused.value.__cause__ is None and refused.value.__suppress_context__


@pytest.mark.parametrize("installation_id", [0, -1, True, "4120001", 4120001.0, None])
def test_a_seal_names_one_installation_by_its_id(pair, installation_id):
    with pytest.raises(vault.Refused):
        _seal(pair, installation_id=installation_id)
    with pytest.raises(vault.Refused):
        _open(pair, _seal(pair), installation_id=installation_id)


def test_an_unknown_provider_is_refused(pair):
    with pytest.raises(vault.Refused, match="openrouter"):
        _seal(pair, provider="openrouter")


def test_a_pair_too_small_neither_seals_nor_opens(pair, small_pair):
    with pytest.raises(vault.NotConfigured, match="2048 bits"):
        _seal(small_pair)
    with pytest.raises(vault.NotConfigured, match="2048 bits"):
        _open(small_pair, _seal(pair))


# --- the two halves as a deployment hands them over ----------------------------------------------

def _settings(tmp_path: pathlib.Path, *, public: bytes | None = None, private: bytes | None = None):
    """The two paths, each to a file of its own: a folder per call, so two calls share nothing."""
    folder = tmp_path / f"given-{len(list(tmp_path.iterdir()))}"
    folder.mkdir()
    paths = {}
    for name, body in (("public", public), ("private", private)):
        if body is not None:
            (folder / f"{name}.pem").write_bytes(body)
            paths[name] = str(folder / f"{name}.pem")
    return _Paths(paths.get("public"), paths.get("private"))


@dataclasses.dataclass(frozen=True)
class _Paths:
    key_vault_public_key_path: str | None
    key_vault_private_key_path: str | None


def test_each_half_is_read_from_the_file_its_setting_names(tmp_path, pair):
    given = _settings(tmp_path, public=_public_pem(pair), private=_pem(pair))
    sealed = vault.seal(vault.public_key(given), KEY, provider="anthropic", installation_id=ACME)
    assert vault.open_sealed(vault.private_key(given), sealed, provider="anthropic", installation_id=ACME) == KEY


def test_a_half_that_was_not_given_is_named_by_its_variable(tmp_path):
    nothing = _settings(tmp_path)
    with pytest.raises(vault.NotConfigured, match="DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH is not set"):
        vault.public_key(nothing)
    with pytest.raises(vault.NotConfigured, match="DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH is not set"):
        vault.private_key(nothing)


def test_a_file_that_cannot_be_read_or_is_not_a_key_says_so_without_its_contents(tmp_path, pair, small_pair):
    body = _pem(pair)
    secret_line = body.splitlines()[2].decode()
    cases = {
        "missing": (_Paths(None, str(tmp_path / "absent.pem")), "could not be read \\(FileNotFoundError\\)"),
        "not a key": (_settings(tmp_path, private=body.replace(b"PRIVATE KEY", b"PRIVATE THING")), "does not hold"),
        "locked": (_settings(tmp_path, private=_pem(pair, password=b"passphrase")), "does not hold an unencrypted"),
        "not rsa": (_settings(tmp_path, private=ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())), "not an RSA key"),
        "too small": (_settings(tmp_path, private=_pem(small_pair)), "2048 bits"),
    }
    for name, (given, said) in cases.items():
        with pytest.raises(vault.NotConfigured, match=said) as refused:
            vault.private_key(given)
        _says_nothing_of_the_key(refused.value, secret_line), name
    with pytest.raises(vault.NotConfigured, match="does not hold a PEM public key"):
        vault.public_key(_settings(tmp_path, public=body))       # the private half where the public one goes
    with pytest.raises(vault.NotConfigured, match="2048 bits"):
        vault.public_key(_settings(tmp_path, public=_public_pem(small_pair)))


def test_the_check_says_what_this_process_can_do_and_refuses_two_halves_that_are_no_pair(tmp_path, pair, another_pair):
    both = vault.check(_settings(tmp_path, public=_public_pem(pair), private=_pem(pair)))
    assert both.endswith("opens what it seals") and vault.fingerprint(pair.public_key()) in both
    front_door = vault.check(_settings(tmp_path, public=_public_pem(pair)))
    assert "cannot open" in front_door
    with pytest.raises(vault.NotConfigured, match="not a pair"):
        vault.check(_settings(tmp_path, public=_public_pem(pair), private=_pem(another_pair)))
    with pytest.raises(vault.NotConfigured, match="PUBLIC_KEY_PATH is not set"):
        vault.check(_settings(tmp_path, private=_pem(pair)))


def test_the_check_opens_what_it_sealed_before_it_says_so(tmp_path, pair, monkeypatch):
    """"Opens what it seals" is said after doing it, so a pair that matches on paper and does not
    work is not reported as working."""
    given = _settings(tmp_path, public=_public_pem(pair), private=_pem(pair))
    monkeypatch.setattr(vault, "open_sealed", lambda *a, **kw: "something else")
    with pytest.raises(vault.CannotOpen, match="did not open to itself"):
        vault.check(given)


def test_the_command_reads_the_two_variables_and_prints_no_key_material(tmp_path, pair, monkeypatch, capsys):
    given = _settings(tmp_path, public=_public_pem(pair), private=_pem(pair))
    for name in ("DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH", "DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH",
                 "PROOFREAD_KEY_VAULT_PUBLIC_KEY_PATH", "PROOFREAD_KEY_VAULT_PRIVATE_KEY_PATH"):
        monkeypatch.delenv(name, raising=False)
    assert vault.main([]) == 2
    assert "DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH is not set" in capsys.readouterr().err
    monkeypatch.setenv("DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH", given.key_vault_public_key_path)
    monkeypatch.setenv("DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH", given.key_vault_private_key_path)
    assert vault.main([]) == 0
    out = capsys.readouterr()
    assert out.out.strip().endswith("opens what it seals") and "BEGIN" not in out.out + out.err
    assert _pem(pair).splitlines()[2].decode() not in out.out + out.err


def test_the_settings_carry_both_paths_and_show_only_the_public_one(_min_env, monkeypatch):
    """The private path names where a secret lives; a repr is what a log line prints."""
    monkeypatch.setenv("DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH", "/run/keys/vault.pub.pem")
    monkeypatch.setenv("DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH", "/run/keys/vault-private-place.pem")
    loaded = settings_module.load()
    assert loaded.key_vault_public_key_path == "/run/keys/vault.pub.pem"
    assert loaded.key_vault_private_key_path == "/run/keys/vault-private-place.pem"
    assert "vault.pub.pem" in repr(loaded) and "vault-private-place" not in repr(loaded)
    monkeypatch.setenv("DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH", "   ")       # blank is absent, as for every secret here
    monkeypatch.delenv("DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH")
    blank = settings_module.load()
    assert (blank.key_vault_public_key_path, blank.key_vault_private_key_path) == (None, None)
