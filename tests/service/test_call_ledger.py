"""Deneme defterinin tabloya inişi.

`admin` fixture'ı `DATABASE_URL_TEST` yoksa skip eder — skip bir geçiş değildir.
"""
from __future__ import annotations

import decimal

import pytest

from diffox.service import records

#: A DISTINCT installation id and never `1`. `admin` commits — it is not the
#: rolled-back `db` fixture — so a `reviews` row this file writes outlives this
#: file's own tests and is visible to every other test in the same pytest session
#: that scans by installation. `1` is the id half a dozen OTHER `db`-based test
#: files already use for their own throwaway installation, and this file's rows
#: would otherwise leak into their counts the moment the whole suite runs
#: together — measured: `test_webhook.py::test_the_ALLOWLIST_also_refuses_an_id_of_TRUE`
#: and sixteen others failed only in a full-suite run, never alone, until this file
#: stopped writing installation 1. `test_a_reaction_belongs_to_the_finding.py` and
#: `test_reaction_columns.py` already follow this same convention for the same
#: reason (`90_078`, `90_077`); `90_079` is the next unused one.
_INSTALLATION = 90_079


def _a_review(admin, review_id: str = "r1") -> None:
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, 'o/r', 1, %s, '{}')",
        (review_id, _INSTALLATION, f"sha-{review_id}"),
    )


@pytest.fixture(autouse=True)
def _clear_this_files_reviews(admin):
    """`admin` COMMITS, so a `reviews` row this file writes outlives its own test —
    session-scoped, autocommit, and `reviews` is not one of `conftest.py`'s
    `_COMMITTED_TABLES`. Without this, `review_id`s this file reuses across its own
    tests (`"r1"`, `"r2"`, ...) collide with `reviews_pkey` on the SECOND run of the
    whole suite in one process, and — measured — the mere PRESENCE of leftover rows
    under `_INSTALLATION` breaks unrelated files that insert the same short
    `review_id`s through their own committing helpers once this file has already run.
    `llm_calls` needs no separate cleanup: its `review_id` FK is `ON DELETE CASCADE`.
    """
    yield
    admin.execute("DELETE FROM reviews WHERE installation_id = %s", (_INSTALLATION,))


def test_a_measured_zero_and_an_absent_price_do_not_land_in_the_same_column(admin):
    """`cost: 0` ile `cost` yokluğu İKİ FARKLI OLGU.

    Retry'lanan bir deneme ÖLÇÜLMÜŞ sıfırdır — hiçbir şey faturalanmadı. Fiyatsız
    cevap veren bir gateway ise ölçülmemiştir. `or None` birincisini ikincisine
    çevirir, `or 0` ikincisini birincisine; ikisi de bu deponun en pahalı defekt
    sınıfı. Bu test iki satırı yan yana koyup kolonun ikisini de tuttuğunu görüyor.
    """
    _a_review(admin)
    records.record_calls(
        admin,
        "r1",
        [
            {"stage": "lens", "model": "m", "attempt": 1, "outcome": "retried",
             "reason": "429", "cost": 0, "provider": "unknown", "slept": 2.0,
             "input": 0, "output": 0, "seconds": 0.4, "started_at": 1757700000.0},
            {"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok",
             "input": 10, "output": 20, "seconds": 1.5},
        ],
        delivery_id="d1",
    )

    rows = admin.execute(
        "SELECT outcome, reason, cost, provider, cost_source, input_tokens, "
        "delivery_id, slept FROM llm_calls WHERE review_id = 'r1' ORDER BY seq"
    ).fetchall()

    assert rows[0] == ("retried", "429", decimal.Decimal("0"), "unknown", None, 0,
                       "d1", 2.0)
    # POZİTİF KONTROL'ün diğer yarısı: ikinci satır VAR ve fiyatı YOK.
    assert rows[1] == ("ok", None, None, None, None, 10, "d1", None)


def test_the_epoch_on_the_row_becomes_a_real_timestamp(admin):
    """`started_at` satırda epoch saniye, kolonda `timestamptz`.

    Dönüşüm `call_row`'da, INSERT'te değil: aynı türetmenin iki yerde yazılması bu
    deponun defekt dediği şey, ve psycopg bir float'ı timestamp kolonuna zaten
    koymaz. Saat DİLİMİ ile birlikte doğrulanıyor — naive bir datetime kutunun
    yerel saatine göre okunur ve kayıt sessizce kayar.
    """
    _a_review(admin, "r2")
    records.record_calls(admin, "r2", [
        {"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok",
         "started_at": 1757700000.0},
    ])

    stamp = admin.execute(
        "SELECT extract(epoch FROM started_at) FROM llm_calls WHERE review_id = 'r2'"
    ).fetchone()[0]
    assert float(stamp) == 1757700000.0


def test_no_rows_writes_nothing_and_says_so(admin):
    """Sıfır satır sıfır döner ve INSERT koşmaz.

    NEGATİF KONTROL'ü var: yukarıdaki testler aynı fonksiyonun satır YAZDIĞINI
    gösteriyor, yani bu sıfır boş bir fonksiyondan gelmiyor.
    """
    _a_review(admin, "r3")
    assert records.record_calls(admin, "r3", []) == 0
    assert admin.execute(
        "SELECT count(*) FROM llm_calls WHERE review_id = 'r3'").fetchone()[0] == 0


def test_every_key_a_real_client_writes_has_a_column(admin):
    """🔴 FIXTURE GERÇEK BİR ARTIFACT'E KARŞI DOĞRULANIR.

    `llm_call_rows.json` diskteki gerçek kollardan çıkarıldı, elle yazılmadı. Bir
    istemcinin yazdığı ama tablonun taşımadığı bir anahtar SESSİZCE düşer — ve
    düştüğünü söyleyecek hiçbir şey yoktur, çünkü `call_row` eksik anahtarı NULL
    sayar. Bu test o sessizliğin yerine bir isim koyuyor.
    """
    import json
    import pathlib

    rows = json.loads(
        (pathlib.Path(__file__).parent / "llm_call_rows.json").read_text(
            encoding="utf-8"))
    assert rows, "fixture boş: üretim komutu artifact bulamamış"

    known = set(records._CALL_COLUMNS) | set(records._CALL_FIELD.values())
    seen = {key for row in rows for key in row}
    assert seen <= known, f"kolonu olmayan anahtar(lar): {sorted(seen - known)}"

    # POZİTİF KONTROL: fixture ayırt edici mi — kaybedilmiş bir satır taşıyor mu?
    assert any(r.get("outcome") in ("retried", "failed") for r in rows)

    # Ve gerçekten INSERT edilebiliyorlar: şema iddiası bir küme karşılaştırması
    # değil, bir yazma.
    _a_review(admin, "r7")
    assert records.record_calls(admin, "r7", rows, delivery_id="d7") == len(rows)


@pytest.mark.parametrize("missing", ["stage", "model", "attempt", "outcome"])
def test_a_row_missing_a_required_column_is_refused_by_THAT_column(admin, missing):
    """DÖRT KOLON, DÖRT AYRI İDDİA — ve her biri patlayan kolonun ADIYLA çakılı.

    Hepsi birden eksik olan tek bir satır yalnızca kolon sırasında ilk geleni
    kanıtlar; diğer üçü "DDL'de öyle yazıyor" diye güvenilen doğrulanmamış
    iddialar olarak kalır. Bir test bir değişkeni izole eder: burada eksik olan
    TEK anahtar `missing`, diğer üç NOT NULL kolon dolu — ve istisna psycopg'nin
    `diag.column_name`'i ile hangi kolonun patladığına çakılı, yalnız tipine
    değil (`NotNullViolation` dört kolonun hepsi için de aynı tip).
    """
    import psycopg

    row = {"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok"}
    del row[missing]

    review_id = f"r-missing-{missing}"
    _a_review(admin, review_id)
    # `record_calls`'ın `executemany`'si kendi transaction'ını açar ve
    # reddedilince onu bozuk bırakır; `with admin.transaction():` bunu bu
    # bloğun kendi savepoint'ine alır ki dışarıdaki `admin` sonraki
    # parametrize denemeleri için temiz kalsın (aynı çözüm, aşağıdaki testte).
    with pytest.raises(psycopg.errors.NotNullViolation) as exc:
        with admin.transaction():
            records.record_calls(admin, review_id, [row], delivery_id="d-missing")
    assert exc.value.diag.column_name == missing


def test_a_row_from_before_the_columns_existed_is_REFUSED_and_not_invented(admin):
    """🔴 SÜZME SESSİZ DEĞİL: elenen şeklin ne olduğu ve neden elendiği burada.

    Diskteki satırların yaklaşık beşte biri `stage`/`attempt`/`outcome` taşımıyor —
    kolonlar eklenmeden önce yazılmışlar (`gemini.py:539`, `latency_profile.py:30`).
    Bugünkü istemciler üçünü de her satıra yazıyor, yani bu şekil üretilmiyor ve
    `.runs` zaten veritabanına akmıyor. Ama `record_calls`'ın onu UYDURMAK yerine
    REDDETTİĞİ bir sözleşme ve sözleşmeler çakılır: `stage = "unknown"` yazan bir
    gelecek sürüm, kimsenin yapmadığı bir ölçümü kaydeder.

    🔴 BU TEST YALNIZ `stage`'İ KANITLIYOR, ÜÇÜNÜ BİRDEN DEĞİL. Gerçek satırda
    `stage`, `attempt` VE `outcome` birlikte eksik, ve Postgres kolon SIRASINDA
    ilk NOT NULL'u patlatıyor — tabloda `stage` `attempt`/`outcome`'dan önce
    geldiği için ampirik olarak ölçüldü (`exc.diag.column_name == "stage"`).
    `attempt` ve `outcome`'un NOT NULL'luğu — bu satırın da onları taşımadığı —
    `test_a_row_missing_a_required_column_is_refused_by_THAT_column`'ın kendi
    parametreleri tarafından, İZOLE, kanıtlanıyor; burada değil.
    """
    import json
    import pathlib

    import psycopg

    legacy = json.loads(
        (pathlib.Path(__file__).parent / "llm_call_rows_legacy.json").read_text(
            encoding="utf-8"))
    assert legacy, "eski-şekil fixture boş"
    # POZİTİF KONTROL: gerçekten o şekil — üç anahtarın da YOKLUĞU.
    assert not ({"stage", "attempt", "outcome"} & set(legacy[0]))

    _a_review(admin, "r8")
    # `admin` autocommit'tir ama `record_calls`'ın `executemany` çağrısı KENDİ
    # transaction'ını açar; bu satır onu reddedilmiş durumda bırakır ve
    # `with admin.transaction():` o transaction'ı bu bloğun kendi savepoint'ine
    # alır — böylece dışarıdaki (autocommit) bağlantı sonraki testler için temiz
    # kalır. Task 5'in savepoint'i tam bunun için var.
    with pytest.raises(psycopg.errors.NotNullViolation) as exc:
        with admin.transaction():
            records.record_calls(admin, "r8", legacy, delivery_id="d8")
    # Tip yeterli değil — dört kolonun hepsi aynı istisna tipini fırlatır.
    # Hangi kolonun patladığını ADIYLA çakılı: yalnız `stage`, docstring'in
    # dediği gibi.
    assert exc.value.diag.column_name == "stage"


def test_an_unreadable_ledger_costs_the_ledger_and_not_the_review(admin, tmp_path,
                                                                  capsys):
    """`_keep_findings`'in docstring'inin sözü, bu dosya için de: bu satır
    koştuğunda review ÖDENMİŞTİR ve yorumu atılmak üzeredir; raise etmek teslimatı
    `pending`'e geri gönderip BİZİM varlığımız için her şeyi ikinci kez satın alır.
    """
    from diffox.service import handler

    _a_review(admin, "r4")
    bad = tmp_path / "calls.jsonl"
    bad.write_text('{"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok"}\n'
                   "{ this is not json\n", encoding="utf-8")

    handler._keep_calls(admin, "r4", "d4", bad)

    assert admin.execute(
        "SELECT count(*) FROM llm_calls WHERE review_id = 'r4'").fetchone()[0] == 1
    assert "unreadable call ledger line" in capsys.readouterr().err


def test_a_failing_insert_leaves_the_rest_of_the_transaction_alive(db, monkeypatch,
                                                                   tmp_path, capsys):
    """🔴 BİR SAVEPOINT, YALNIZ BİR `try` DEĞİL.

    `_keep_findings` bunu bir kez ödeyerek öğrendi (2026-09-06): bir işlem
    içinde başarısız olan bir ifade bağlantıyı kendisinden sonraki HER ifadeyi
    reddeder hâlde bırakır ("current transaction is aborted") — ve settlement ile
    teslimatın kendi satırı bu bağlantıda sıradadır.

    `admin` DEĞİL, `db`: `admin` autocommit'tir (bkz. `conftest.py`), ve autocommit
    altında `executemany`'nin başarısız bir ifadesi bağlantıyı zaten bozmaz — her
    ifade kendi işlemidir. Bu yüzden `admin` üzerinde YAZILAN HALİYLE bu test
    savepoint kaldırıldığında da YEŞİL kalıyordu (elle doğrulandı). `db` ise gerçek,
    açık kalan bir işlem tutan bağlantı — savepoint'in gerçekten sınadığı şey bu.
    `test_a_nul_byte_does_not_cost_the_review.py`'deki `_keep_findings` eşleniği de
    aynı sebeple `db` kullanıyor ve hatayı `monkeypatch` ile SEÇEREK üretiyor —
    burada da öyle: `stage` eksikliğine güvenmek yerine (`NotNullViolation`'ın
    autocommit'te farklı davrandığı zaten Task 1'in kendi testlerinde görüldü),
    `record_calls` bir `1/0`'a monkeypatch'leniyor.
    """
    from diffox.service import handler

    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES ('r5', %s, 'o/r', 1, 'sha-r5', '{}')",
        (_INSTALLATION,),
    )
    bad = tmp_path / "calls.jsonl"
    bad.write_text('{"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok"}\n',
                   encoding="utf-8")
    monkeypatch.setattr(records, "record_calls",
                        lambda conn, rid, rows, **kw: conn.execute("SELECT 1/0").fetchone())

    handler._keep_calls(db, "r5", "d5", bad)

    err = capsys.readouterr().err
    assert "not kept" in err, err
    # 🔴 VE SATIRIN KENDİSİ HANGİ YOLDAN BAHSETTİĞİNİ SÖYLEMELİ — aşağıdaki ikizinin
    # (`_keep_stage_calls`) taşıdığı çiftin bu taraftaki eşleniği, ve round 4'e kadar
    # yoktu: yalnız `"not kept"` aranıyordu, yani `_keep_rows`'un iki çağrısının `what`
    # ve `survives` dizeleri TAKAS EDİLSE bu test yeşil kalır ve yalnız ikizi düşerdi.
    # Paylaşılan çekirdeğin iki parametresi, iki çağrı yerinde ayrı ayrı çakılı.
    assert "call(s)" in err, err
    assert "handler stage call" not in err, (
        "the engine's own ledger was named as a handler stage; an operator reading this "
        f"would look in the wrong half of the code: {err}")
    # HAYATTA KALAN SAYAÇ: motorun kendi üst düzey `usage->'calls'`'ı (`harness/cli.py`
    # yazıyor). Aşama başına sayaç bu yolun düşüşü hakkında hiçbir şey söylemez.
    assert "usage->'calls'" in err, err
    assert "usage->'stages'" not in err, (
        "the per-stage counter was named for an insert that writes no stage row: "
        f"{err}")
    # POZİTİF KONTROL: işlem hâlâ canlı.
    assert db.execute("SELECT 1").fetchone()[0] == 1


def test_the_handler_stage_savepoint_leaves_the_rest_of_the_transaction_alive(
        db, monkeypatch, capsys):
    """`_keep_stage_calls`'ın eşleniği — yukarıdaki testin ikizi, aynı sebep için:
    `settle_price` bu bağlantıda SIRADA, ve savepoint olmadan zehirlenmiş bir işlem onu
    düşürür, teslimat `pending`'e döner ve review ikinci kez satın alınır. `_keep_calls`
    ile bu yol artık `_keep_rows`'u paylaşıyor, ama paylaşılan çekirdek gerçekten
    ÇALIŞTIĞI ölçülmeden 'aynı desen' bir varsayımdan ibaret kalırdı.

    `db`, `admin` DEĞİL: `admin` autocommit'tir ve `executemany`'nin (ya da tekil bir
    ifadenin) başarısız olması orada bağlantıyı zaten bozmaz — Task 1/5'in kendi
    testlerinde ölçüldü. `db` gerçek, açık kalan bir işlem tutan bağlantı; savepoint'in
    gerçekten sınadığı şey bu.
    """
    from diffox.service import handler
    from diffox.service.bill import CallLog

    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES ('r9', %s, 'o/r', 1, 'sha-r9', '{}')",
        (_INSTALLATION,),
    )
    calls = CallLog()
    calls.extend([{"stage": "titles", "model": "m", "attempt": 0, "outcome": "ok"}])
    monkeypatch.setattr(records, "record_calls",
                        lambda conn, rid, rows, **kw: conn.execute("SELECT 1/0").fetchone())

    handler._keep_stage_calls(db, "r9", calls, "d9")

    err = capsys.readouterr().err
    assert "not kept" in err, err
    # AYIRT EDİLEBİLİR KALMALI: operatör `_keep_calls`'ın kendi satırıyla bunu
    # karıştırmamalı — ikisi farklı yerleri işaret ediyor.
    assert "handler stage call" in err, err
    # 🔴 VE DOĞRU ALANI ADLANDIRMALI. `usage->'calls'` motorun kendi üst düzey sayacı
    # (`harness/cli.py` yazıyor) — bu insert onu hiç yazmaz. Handler aşamalarının hayatta
    # kalan sayacı PER-STAGE'dir: `Bill.as_usage()` → `settle_price`,
    # `usage->'stages'->'<stage>'->'calls'`. Satır yanlış alana işaret ederse operatör bir
    # düşüşü teşhis ederken yanlış sorguyu yazar — bu ikisini AYRI AYRI çakıyor, çünkü
    # `"usage->'calls'"` `"usage->'stages'"`'in bir alt dizesi değil ve biri diğerini
    # sessizce paylaşmış olsaydı bu iki iddiadan yalnız biri düşerdi.
    assert "usage->'stages'" in err, err
    assert "usage->'calls'" not in err, (
        "the engine's own top-level counter was named for a row this insert never "
        f"touches: {err}")
    # POZİTİF KONTROL: işlem hâlâ canlı.
    assert db.execute("SELECT 1").fetchone()[0] == 1


def test_a_missing_file_is_said_and_not_raised(admin, tmp_path, capsys):
    """Motor `--calls` yazmadan öldüyse dosya yoktur; bu bir teşhis, bir hata değil."""
    from diffox.service import handler

    _a_review(admin, "r6")
    handler._keep_calls(admin, "r6", "d6", tmp_path / "nope.jsonl")
    assert "no call ledger" in capsys.readouterr().err


def test_the_collector_takes_a_copy_and_not_the_clients_own_list():
    """İstemcinin defteri `dollars()`'ın girdisi. Toplayıcının onu paylaşması, aynı
    listeyi fiyatlayan `Bill`'in girdisini bir okuyucunun eline vermek olurdu.

    🔴 İKİ VEKTÖR, ÇÜNKÜ BİRİ TEK BAŞINA HİÇBİR ŞEY ÖLÇMÜYOR. `own.append(...)`
    `list.extend` kaynağı çağrı anında okuduğu için SIFIR kopyalamayla da geçer —
    yani listenin kopyalandığını değil, `extend`'in nasıl çalıştığını ölçer. Satır
    düzeyindeki kopyayı ancak mevcut bir satırı YERİNDE değiştirmek çakar.
    """
    from diffox.service.bill import CallLog

    own = [{"model": "m", "stage": "titles", "attempt": 0, "outcome": "ok"}]
    log = CallLog()
    log.extend(own)

    own.append({"model": "m", "stage": "titles", "attempt": 1, "outcome": "ok"})
    own[0]["attempt"] = 99

    assert len(log.rows()) == 1
    assert log.rows()[0]["attempt"] == 0


def test_two_stages_landing_at_once_both_survive():
    """AŞAMALAR KENDİ İPLİKLERİNDE KOŞUYOR. `fanout.detach` çevirmeni ve başlıkçıyı
    başlatıyor ve ikisi herhangi bir sırada cevaplıyor; `Bill` tam bu yüzden bir
    kilit taşıyor ve bu onun ikizi. İddia kaybın OLMADIĞIDIR, uygulamanın şeklinin
    değil."""
    import threading

    from diffox.service.bill import CallLog

    log = CallLog()

    def spam() -> None:
        for _ in range(200):
            log.extend([{"model": "m", "attempt": 0, "outcome": "ok"}])

    threads = [threading.Thread(target=spam) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(log.rows()) == 400


def test_two_runs_of_ONE_delivery_are_separable_and_an_unnamed_attempt_is_NULL(admin):
    """🔴 `delivery_id` TEK BAŞINA BİR YENİDEN KOŞUŞU AYIRMIYOR — spec'in kendi tasarım
    hatası, final incelemede bulundu.

    İzin verilen yeniden koşuş AYNI teslimatın retry'ıdır: `handler._review_in`'in
    `delivery.attempts > 2 and already_paid_for` kapısı attempt 1 ve 2'yi koşturuyor,
    `queue._CLAIM` yalnız `attempts`'i artırıyor, ve `delivery_id`
    (`webhook_deliveries`'in birincil anahtarı) ile head-scoped `review_id` yerinde
    kalıyor. Yani iki tam satır kümesi tek bir `(review_id, delivery_id)` altına iniyor
    ve onları ayıracak hiçbir kolon yok — bir paneli bekleyen çift sayım.

    İKİ KOŞUŞ FARKLI SATIR SAYISI TAŞIYOR (2 ve 3), bilerek: eşit olsalardı kolonu hiç
    yazmayan bir uygulama ile doğru yazan bir uygulama aynı toplamı verirdi ve ayrımı
    yalnız gruplandırmanın ŞEKLİ kanıtlardı, içeriği değil.

    ÜÇÜNCÜ KOŞUŞ RULE 3'ÜN YARISI: denemesini adlandırmayan bir çağıran `NULL` yazar,
    `0` DEĞİL. `0` "birinci denemeden önce" gibi okunurdu — kimsenin yapmadığı bir ölçüm.
    """
    def _rows(n: int) -> list:
        return [{"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok",
                 "input": 10, "output": 20} for _ in range(n)]

    _a_review(admin, "r10")
    records.record_calls(admin, "r10", _rows(2), delivery_id="d10", delivery_attempt=1)
    records.record_calls(admin, "r10", _rows(3), delivery_id="d10", delivery_attempt=2)
    # Denemesini adlandırmayan bir çağıran — eski bir satırın şekli.
    records.record_calls(admin, "r10", _rows(1), delivery_id="d10")

    # 🔴 POZİTİF KONTROL, VE AYRIMIN NEREDEN GELMEDİĞİ: teslimat ve review gerçekten
    # TEK, yani aşağıdaki ayrım yalnızca yeni kolondan geliyor olabilir.
    assert admin.execute(
        "SELECT count(*), count(DISTINCT delivery_id), count(DISTINCT review_id) "
        "FROM llm_calls WHERE review_id = 'r10'").fetchone() == (6, 1, 1)

    by_attempt = admin.execute(
        "SELECT delivery_attempt, count(*) FROM llm_calls WHERE review_id = 'r10' "
        "GROUP BY delivery_attempt ORDER BY delivery_attempt NULLS LAST").fetchall()

    assert by_attempt == [(1, 2), (2, 3), (None, 1)]


def test_the_engines_own_count_and_the_stored_rows_are_readable_SIDE_BY_SIDE(admin):
    """Spec'in altıncı testi: sayım anlaşmazlığı okunabilir.

    `reviews.usage->'calls'` motorun kendi bağımsız sayacı (`harness/cli.py` yazıyor,
    `len(rows)`); `count(*) FROM llm_calls` kaçının saklandığı. İkisi AYRI yazılıyor, ve
    anlaşmazlıkları `_keep_findings`'in `funnel`/`findings` çiftinde kurduğu ayrımın
    aynısı: sıfır satır + sıfır olmayan `calls` = yükleme başarısız; sıfır + sıfır =
    hiç çağrı yapmamış bir review. İkisi birbirine karıştırılamaz — `CLAUDE.md`'nin bir
    kayıttan istediği özellik.

    🔴 BU ÖZELLİK YALNIZ BİR DOCSTRING'DE İDDİA EDİLİYORDU. Denetimi ayakta tutan şey
    `records.completion`'ın ARTIFACT'İN TAMAMINI `usage` kolonuna koyması; o satırı
    budayan bir değişiklik (`out["usage"] = usage`) denetimi sessizce öldürür ve hiçbir
    test kırmızıya dönmezdi. Bu yüzden fixture kolona elle yazılmıyor — gerçek yazma
    yolundan, `records.completion` + `records.complete` üzerinden geçiyor.

    FIXTURE GERÇEK BİR ARTIFACT'İN ŞEKLİ: 2026-08-22 tarihli bir çağrı defteri A/B
    denemesinin `usage.json` dosyası üst düzeyde `calls`, `dollars`, `seconds`, `funnel`,
    `lens_failures` taşıyor (2026-09-13'te okundu); `calls` orada 84 olan tam sayı.
    """
    def _usage(calls: int) -> dict:
        return {"calls": calls, "dollars": 0.418, "seconds": 170.2,
                "funnel": {"raw_candidates": 3, "after_corridor": 2},
                "lens_failures": []}

    def _row() -> dict:
        return {"stage": "lens", "model": "m", "attempt": 0, "outcome": "ok"}

    # SAĞLIKLI: motor 3 çağrı saydı, 3 satır indi.
    _a_review(admin, "r11")
    records.complete(admin, "r11", records.completion(_usage(3)))
    records.record_calls(admin, "r11", [_row() for _ in range(3)], delivery_id="d11")

    # YÜKLEME BAŞARISIZ: motor 3 çağrı saydı, hiçbiri inmedi.
    _a_review(admin, "r12")
    records.complete(admin, "r12", records.completion(_usage(3)))

    # 🔴 POZİTİF KONTROL: hiç çağrı yapmamış bir review. Bu olmadan "satır yoksa
    # yükleme başarısız" diyen bir kural da, "her zaman sıfır" diyen bir uygulama da
    # yeşil geçer — ayrımın olduğunu değil, sıfırın bulunduğunu ölçmüş olurduk.
    _a_review(admin, "r13")
    records.complete(admin, "r13", records.completion(_usage(0)))

    side_by_side = admin.execute(
        "SELECT r.review_id, (r.usage->>'calls')::int AS engine_said, "
        "       count(c.seq) AS kept "
        "  FROM reviews r LEFT JOIN llm_calls c ON c.review_id = r.review_id "
        " WHERE r.installation_id = %s "
        " GROUP BY r.review_id, r.usage->>'calls' "
        " ORDER BY r.review_id",
        (_INSTALLATION,),
    ).fetchall()

    assert side_by_side == [("r11", 3, 3), ("r12", 3, 0), ("r13", 0, 0)]

    # VE AYRIM OKUNABİLİR: kural TAM olarak yükleme başarısız olan review'ı seçiyor.
    failed = [rid for rid, said, kept in side_by_side if said > 0 and kept == 0]
    assert failed == ["r12"], failed


# --- `_review_in`'in iki `_keep_*` çağrı yerinin SIRASI (B1b) --------------------------

def _calls_by_name(func: "object") -> dict:
    """`func` (bir `ast.FunctionDef`) gövdesindeki her `Call` düğümünün adı -> satır
    numaraları listesi.

    Bir `ast.Name` çağrısı (`_keep_calls(...)`) ADIYLA okunuyor, bir `ast.Attribute`
    çağrısı (`records.settle_price(...)`) son bileşeniyle — ikisi de bu dosyada gerçekten
    kullanılan iki şekil, ve biri eksik kalsaydı `settle_price` hiç bulunamazdı.
    """
    import ast

    out: dict = {}
    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            name = node.func.attr
        else:
            continue
        out.setdefault(name, []).append(node.lineno)
    return out


def test_review_in_keeps_the_engines_calls_after_the_findings_and_the_stage_calls_before_settling():
    """🔴 `_review_in`'İN İKİ `_keep_*` ÇAĞRI YERİNE TESTTEN ULAŞMAK ORANTISIZ — 18
    parametreli bir motor altsüreci ve GitHub callback'leri kurmak gerekir, ölçüldü. Bunun
    yerine bir YAPI İDDİASI: kaynağı `ast` ile okuyup çağrıların SIRASINI çakıyor, bir
    dosya araması değil (`CLAUDE.md`: bir arama bir iddia değildir).

    İKİ SIRA, İKİSİ DE LOAD-BEARING:
      (i) `_keep_calls` her zaman `_keep_findings`'TEN SONRA çağrılıyor — motorun kendi
          `--calls calls.jsonl`'ı `capture.jsonl` ile aynı klasörde yaşıyor ve o klasör
          `review`'ın `finally`'sinde `rmtree` ediliyor, yani ikisi de klasör silinmeden
          önce, ve findings'ten sonra okunmalı (`_keep_findings`'in kendi docstring'i
          22 review ve $3.556 için bunun tersinin olduğunu kaydediyor).
      (ii) `_keep_stage_calls` her zaman `settle_price`'TAN ÖNCE çağrılıyor — handler'ın
          kendi aşama satırları (titles/suggestions/translation) faturalanmadan ÖNCE
          tabloya inmeli, yoksa `settle_price` o satırları hiç görmeden fiyatı kapatır.

    POZİTİF KONTROL VE TABAN: dört adın da (`_keep_findings`, `_keep_calls`,
    `_keep_stage_calls`, `settle_price`) en az bir kez bulunduğu çakılıyor — yoksa boş bir
    gövdede "sıra doğru" diye geçerdi.

    TEK ÇAĞRI YERİ VARSAYIMI, ADLANDIRILARAK: `grep -n "_keep_findings(\\|_keep_calls("
    src/diffox/service/handler.py` bugün `_keep_findings` ve `_keep_calls`'ın `_review_in`
    içinde TAM BİR kez çağrıldığını gösteriyor — ikisi aynı `try` bloğunda art arda iki
    satır. `settle_price` DÖRT kez çağrılıyor (erken çıkışlar da fiyatı kapatıyor), bu
    yüzden (ii) için "TÜM `settle_price` çağrıları sonra" değil, "`_keep_stage_calls`'tan
    sonraki EN YAKIN `settle_price`" aranıyor — ikisi aynı bloktaki komşu iki satır.
    """
    import ast
    import inspect

    from diffox.service import handler

    tree = ast.parse(inspect.getsource(handler))
    func = next(node for node in ast.walk(tree)
               if isinstance(node, ast.FunctionDef) and node.name == "_review_in")
    calls = _calls_by_name(func)

    # TABAN: her biri en az bir kez var, yoksa aşağıdaki sıra iddiaları boş kümede geçerdi.
    for name in ("_keep_findings", "_keep_calls", "_keep_stage_calls", "settle_price"):
        assert calls.get(name), (
            f"`{name}` hiç çağrılmıyor gibi görünüyor — pozitif kontrol düşüyor")

    # (i) `_keep_calls`, `_keep_findings`'ten sonra. Bugün ikisi de tek çağrı yeri.
    assert len(calls["_keep_findings"]) == 1 and len(calls["_keep_calls"]) == 1, (
        "bu testin tek-çağrı-yeri varsayımı artık geçerli değil; sırayı yeniden yaz")
    assert calls["_keep_calls"][0] > calls["_keep_findings"][0], (
        "the engine's own ledger must be kept after the findings it rode alongside, "
        "or a killed worker can lose one and keep the other")

    # (ii) `_keep_stage_calls`'tan sonraki EN YAKIN `settle_price`, ondan sonra ve
    # komşu — aradaki mesafe küçük tutularak yanlış bir `settle_price`'a (örn. `moved`
    # ya da `already` erken çıkışlarınınkine) eşleşmesi engelleniyor.
    assert len(calls["_keep_stage_calls"]) == 1, (
        "bu testin tek-çağrı-yeri varsayımı artık geçerli değil; sırayı yeniden yaz")
    stage_line = calls["_keep_stage_calls"][0]
    after = [line for line in calls["settle_price"] if line > stage_line]
    assert after, "`_keep_stage_calls`'tan sonra hiç `settle_price` çağrısı yok"
    nearest = min(after)
    assert nearest - stage_line < 10, (
        f"en yakın `settle_price` ({nearest}) `_keep_stage_calls`'tan ({stage_line}) "
        "çok uzak — muhtemelen yanlış (erken çıkış) çağrıyla eşleşti")
