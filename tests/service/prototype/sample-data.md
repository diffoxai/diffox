# Sample data for the prototype (one coherent world; every page draws from here and the numbers add up)

Marked once in the proposal chrome as "örnek veri". Turkish number formatting: 1.284 · $1.486,20 · %60 · 3,00×.
Dates are relative to "bugün" = 24 Ekim 2026 (Cumartesi). Window default: son 30 gün (25 Eyl – 24 Eki).

## People and accounts (customer console)
- Signed-in person: **mina** (GitHub ile), avatar = initial "M" on a green-tinted circle.
- Installations mina can open ("Tüm hesaplar"):
  | name | kind | role | repos | state | balance | runway |
  |---|---|---|---|---|---|---|
  | acme | Organizasyon | Yönetici | 4 (acme/api, acme/web, acme/mobile, acme/infra) | Etkin | $61,70 | ~38 gün |
  | beta | Organizasyon | Üye (salt okunur) | 1 (beta/app) | Etkin, bakiyesi azalıyor | $2,40 | ~3 gün (attention) |
  | mina | Kişisel hesap | Hesap sahibi | 0 | Kurulum tamam, henüz inceleme yok | $5,00 (karşılama kredisi) | — |
- The current account in the console pages is **acme**.

## acme, son 30 gün
- Reviews: **42** (1 kısmi: "incelemenin bir kısmı tamamlanamadı"), on 4 repos: acme/api 18, acme/web 12, acme/mobile 8, acme/infra 4.
- Review setting: "Hangi bulgular yazılsın?" = **Kritik ve uyarılar** (options: Yalnız kritik ·
  Kritik ve uyarılar · Hepsi); "Seçim şekli" = **Manuel** (other option: Otomatik).
  Per repository: acme/infra is set to **Yalnız kritik** (its 3 held Uyarı findings are the account's 3); acme/api, web
  and mobile use the account setting.
- Findings proposed: **118** (Kritik 6 · Uyarı 38 · Öneri 74) → written on pull requests **41** (%35) → held **77** (%65).
  - written by class: Kritik 6 · Uyarı 35 (= 41). Kritik is always written.
  - held by class: Uyarı 3 · Öneri 74 (= 77). The held reason a reader sees is one sentence for every hold: "ayarınız gereği
    yazılmadı".
  - held and still open to publish (text kept 30 days): **12** ("Bekleyen bulgular"); the other 65 were held on PRs that
    are now merged or closed.
- Categories of the 118: Doğruluk 31, Güvenilirlik 22, Güvenlik 14, Performans 12, Testler 11, API 9, Bakım 8, Bağımlılıklar 5, Belgeler 4, Erişilebilirlik 2.
- Changed before merge ("Merge öncesi değişen"): **19** of the 41 written findings had their line changed before the PR merged.
- Reactions on written findings ("İşe yarayan"): 👍 **31** · 👎 **4**.
- Spend: **$48,30** (inceleme başına ortalama $1,15). Previous 30 days: $39,10.
- Balance: **$61,70**; at the pace of the last 14 days ($1,62/gün) about **38 gün**.
- Activity: reviews on 21 of the last 30 days; busiest day 14 Eki (5 inceleme); today 2 inceleme.
- Reviews per day, last 30 days (oldest→today, 25 Eyl → 24 Eki): 1 0 0 0 2 2 1 3 0 0 0 2 2 0 3 3 0 0 1 5 3 3 1 1 1 2 2 1 1 2
  (21 active days, 42 reviews, busiest 14 Eki = 5, today 2; this is what the overview heatmap draws).
- Daily spend, last 30 days (USD, same days): 1.10 0 0 0 2.40 2.70 1.20 4.10 0 0 0 2.60 2.30 0 4.40 4.82 0 0 0.80 4.60 2.75 2.90 0.95 1.37 0.61 1.70 1.65 0.70 2.95 1.70
  — sums to exactly **$48,30**; spend only on days with reviews; the last 14 days sum to $22,68 (= $1,62/gün);
  the days of the recent-reviews table carry their rows (bugün $1,70 = r1 + r2; dün $2,95 = r3; 21 Eki includes r4
  $1,08; 19 Eki = r5 $0,61; 18 Eki = r6 $1,37; 15 Eki includes r7 $0,74). Corrected 2026-10-24 (the earlier series
  summed to $46,30 and put spend on review-less days).

## acme — örnek incelemeler (seven of the 42, newest first; PR titles are the customer's own, in English)
The product writes a date as "bugün 14:32", "dün", then the day itself ("21 Ekim"), never "3 gün önce". These seven are
examples, not the seven newest: the shell's one list has other reviews between them (for example acme/api #1464 on 22 Ekim).
| # | repo | PR | title | when | result | written/held | cost |
|---|---|---|---|---|---|---|---|
| r1 | acme/api | #1471 | Refuse a negative quantity at the cart's edge | bugün 14:32 | Tamamlandı | 2 / 3 | $1,22 |
| r2 | acme/web | #88 | Basket badge stops flickering on a slow cart fetch | bugün 10:05 | Tamamlandı | 1 / 1 | $0,48 |
| r3 | acme/api | #1466 | Move payment capture behind the idempotency key | dün | Tamamlandı | 3 / 4 | $2,95 |
| r4 | acme/mobile | #12 | Keep the session alive across a cold start | 21 Ekim | Kısmi (incelemenin bir kısmı tamamlanamadı) | 1 / 2 | $1,08 |
| r5 | acme/infra | #7 | Pin the runner image and drop the nightly rebuild | 19 Ekim | Tamamlandı | 1 / 1 | $0,61 |
| r6 | acme/api | #1450 | Retry the shipping quote with a bounded backoff | 18 Ekim | Tamamlandı | 1 / 3 | $1,37 |
| r7 | acme/web | #76 | Debounce the address autocomplete field | 15 Ekim | Tamamlandı | 0 / 2 | $0,74 |

## acme — findings waiting (held, open PRs) — examples
All 12 waiting findings are **Öneri** (acme writes Kritik and Uyarı, so only Öneri waits on an open PR; the 3 held
Uyarı are acme/infra's, on PRs already merged). The product's Bekleyen bulgular draws them in blue.
| class | category | file:line | text | repo/PR | when |
|---|---|---|---|---|---|
| Öneri | Bakım | src/api/cart.py:12 | `MAX_QTY` is defined here and again in `orders.py`; one source would keep the two limits from drifting apart. | acme/api #1471 | bugün |
| Öneri | Doğruluk | src/api/cart.py:88 | `quantity` may be negative here when the request skips the form. | acme/api #1471 | bugün |
| Öneri | Güvenlik | src/api/pay.py:120 | The amount is read from the client and not checked against the order. | acme/api #1466 | dün |
| Öneri | Güvenilirlik | src/api/pay.py:131 | The retry loop has no upper bound. | acme/api #1466 | dün |
| Öneri | Performans | src/session/refresh.ts:51 | The token is refreshed on every focus event. | acme/mobile #12 | 21 Ekim |
(Finding text is English as the engine writes it for this repo; UI around it is Turkish.)
