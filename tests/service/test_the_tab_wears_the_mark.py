"""Sekmede işaretin kendisi, ve `/favicon.ico`'nun 404'ü.

🔴 ÜÇ YÜZEY, ÜÇ FARKLI EKSİK. `landing.html` ve `legal.py` hiç ikon BİLDİRMİYORDU, o
yüzden tarayıcı kendiliğinden `/favicon.ico` istiyor, sunucuda o dosya yok ve FastAPI'nin
`{"detail":"Not Found"}`'u dönüyordu — sekme boş. `ui.py` bir ikon bildiriyordu ama işareti
değil: turuncu bir yuvarlak kare, kendi yorumunun da söylediği gibi "the fox's colours in
the tab". Yani panelde bile logo yoktu. Sahibi, 2026-09-10: "browser'daki tablarda küçük
bizim logomuz çıkmıyor".

BOYUT BİR ÖLÇÜMDÜ VE YARISI DOĞRUYDU. `memory/the-mark-fails-at-the-size-it-is-used`
"favicon logoyu taşımıyor" diye kayıt düşmüş; 16 px'te gerçekten dağılıyor (turuncu leke,
göz yok) ama 32 px'te kulaklar, gözler ve yanak okunuyor — ve Retina sekmeler 32'yi
çekiyor. `favicon.ico` 16/32/48'i birlikte taşıyor, seçimi tarayıcıya bırakıyoruz.
Sahibinin kararı (2026-09-10): gerçek tilki.
"""
import hashlib
import pathlib

import pytest
from fastapi.testclient import TestClient

import diffox.service.app as app_module
from diffox.service import ui
from diffox.service.ui import head_icons
from diffox.service.settings import Settings

_ICONS = pathlib.Path(ui.__file__).resolve().parent / "icons"


@pytest.fixture(scope="module")
def _app():
    """One build for the module: no test here moves a setting, and `create_app` reads every shipped post."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(app_module, "derived_identity", lambda s: ("@a-test-slug", 1))
        yield app_module.create_app(
            settings=Settings(database_url="postgresql://x/y",
                              webhook_secret="s", app_id="1"),
            connect=lambda: None,
        )


@pytest.fixture
def client(_app):
    return TestClient(_app)


@pytest.mark.parametrize("path, magic", [
    # THE BYTES AND NOT THE STATUS. A route answering 200 with an empty body, or with the
    # JSON error it used to answer, satisfies a status-only assertion — so each file is
    # identified by its own magic number: `\x00\x00\x01\x00` is the ICO header and
    # `\x89PNG` the PNG one.
    ("/favicon.ico", b"\x00\x00\x01\x00"),
    ("/icon-32.png", b"\x89PNG"),
    ("/apple-touch-icon.png", b"\x89PNG"),
])
def test_the_icon_paths_a_browser_asks_for_UNPROMPTED_are_served(client, path, magic):
    """`/favicon.ico` and `/apple-touch-icon.png` are requested with no link telling a
    browser to: every browser asks for the first, iOS for the second. A service with
    nothing there answers its own 404 — which is what a reader sees as a blank tab."""
    r = client.get(path)

    assert r.status_code == 200, (path, r.status_code, r.text[:80])
    assert r.headers["content-type"].startswith("image/"), r.headers["content-type"]
    assert r.content.startswith(magic), (path, r.content[:8])
    # THE FILE THAT SHIPPED, byte for byte — a route rendering something else would pass
    # every assertion above.
    assert r.content == (_ICONS / path.lstrip("/")).read_bytes()


def test_the_VALIDATOR_is_the_SAME_ON_EVERY_PROCESS(client):
    """🔴 `hash(body)` WAS THE FIRST DRAFT AND PYTHON SEEDS IT PER INTERPRETER. The same
    bytes got a different `ETag` on every restart and a DIFFERENT one on each worker in
    the fleet — a validator that can never match is a cache that can never be revalidated,
    and two workers disagreeing about one file is worse than sending no `ETag` at all.

    ASSERTED AS THE DERIVATION rather than by starting a second interpreter: the value has
    to be a function of the BYTES, and `sha256` is what `_ETAG` beside it has always used.
    A per-process hash cannot satisfy this line.
    """
    tag = client.get("/favicon.ico").headers["ETag"]
    body = (_ICONS / "favicon.ico").read_bytes()

    assert tag == '"' + hashlib.sha256(body).hexdigest()[:16] + '"', tag


def test_the_VALIDATOR_IS_ANSWERED_and_not_only_sent(client):
    """An `ETag` the handler ignores is a header nothing can act on. The icon routes sent
    one and always answered 200, while `_stylesheet` beside them honours `If-None-Match`;
    the unused `request` parameter was the tell."""
    tag = client.get("/favicon.ico").headers["ETag"]

    again = client.get("/favicon.ico", headers={"If-None-Match": tag})

    assert again.status_code == 304, again.status_code
    assert again.headers["ETag"] == tag
    # AND A STALE VALIDATOR STILL GETS THE BYTES — otherwise a 304 for everything would
    # pass the line above and serve nobody.
    assert client.get("/favicon.ico", headers={"If-None-Match": '"nope"'}).status_code == 200


def test_a_PREFIX_CANNOT_BREAK_OUT_of_the_href():
    """🔴 THE HELPER PUT A RAW STRING INSIDE AN `href` and was safe only because its one
    caller happened to escape first. A prefix is configuration rather than user input
    today, which is why this was latent — and a helper whose safety lives in every caller
    is one caller away from not being safe.

    THE ESCAPE IS ASSERTED BOTH WAYS: the attribute must not break out, and the quote must
    still be THERE as an entity — a helper that silently dropped the character would pass
    a `not in` on its own.
    """
    out = head_icons('" onload="alert(1)')

    assert '" onload="alert(1)/favicon.ico"' not in out, out
    assert "&quot; onload=&quot;alert(1)/favicon.ico" in out, out
