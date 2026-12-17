# Sample traffic for the Trafik page (one coherent world beside sample-data.md)

The operator's **Trafik** page (route `operasyon-trafik`, `proto/pages/operasyon-trafik.*`) draws every figure from one
generated set of rows, so its sections agree by construction. The rows are generated in the page's own JS (the section
between `/* -- data -- */` and `/* -- end data -- */`, seed `2049686423`); the figures below were computed by running that
section and the page's `figures()` function, not re-derived by hand. "Bugün" is 24 Ekim 2026, Cumartesi, as in
sample-data.md. Turkish number formatting as everywhere: 1.284 · %15 · 1,9.

## What a row is (the product's own model)

- As `src/diffox/service/traffic.py` and `schema.sql` (`site_traffic`) store it: one row per **(UTC day, kind, path,
  source)** with a count, kind one of `view | arrival | press | share_x | share_linkedin`, plus the record of the days the
  counter ran (`site_traffic_days`). Nothing in a row names a visitor; nothing is finer than the day. A visit is drawn
  whole by the generator (channel, language, landing page, the pages after it, a press) and then forgotten: only counts
  are kept.
- **Gelen ziyaret** = an arrival (a page opened from another site, a tagged link or a typed address); **görüntüleme** =
  any page shown; **basış** = "GitHub ile devam" pressed, credited to the page and the visit's channel; **paylaş** = a
  post's X or LinkedIn button pressed (never a view). The one other input is the product's own count of **new
  installations per day** (listed at the end).
- **A missing day is no row, never a zero.** The counter did not run on **20 Ekim (Salı)** and **21 Ağustos (Cuma)**:
  the chart draws them hatched, the day table says "sayılmadı", every total is over the counted days and the notice at the
  top says which days are missing. Comparisons and averages use whole counted days (today is still being counted: its UTC
  day is 60% in).
- **A post** is all six of its addresses together (`/blog/<slug>`, `/tr/blog/<slug>`, … `/it/blog/<slug>`), read from the
  same rows: **görüntüleme** = its `view` rows; **getirdiği ziyaret** = its `arrival` rows (visits that LANDED on the
  post); **GitHub ile devam** = its `press` rows, i.e. presses made on the post's own page (the generator credits a press
  to pricing or home when the visit saw them, so a reader who goes on to pricing and presses there counts on Fiyatlar;
  the rows never join the pages of one visit, and the section's (i) says so); **en çok getiren** = the `source` with most
  of its arrivals (the product's tie-break: most, then the name); **dil** = its views by address prefix; **X / LinkedIn**
  = its `share_x` / `share_linkedin` rows; **yayından beri** = its views on each counted day from the day it went out to
  today, whatever the window (a missed day is a gap, today's segment is faint). Every other post figure follows the period
  control. The table sorts by getirdiği ziyaret (most first, then views, then the newer post) and by any header button.
  No post in any window falls under 10 arrivals, so its "100'de" is always printed; under 10 the cell would read "—"
  with an (i).
- **100'de** (presses per 100 arrivals) is printed only over **10** arrivals (`growth.PERCENT_FROM`), else "—".
- The prototype lists **12 channels** before "Diğer · N site" (the product's `SOURCES_SHOWN` is 15), **8 pages** and
  **7 days** before "Daha fazla göster" (the COMPONENTS pagination rule; each press shows as many again).

## How the rows were drawn

- **180 days** (the 90-day window and the 90 days before it, for the 90-day comparison).
- **Visits a day:** a level that grows from 95 to 205 over the 180 days, times a weekday factor (Pzt 1,10 · Sal 1,19 ·
  Çar 1,16 · Per 1,10 · Cum 0,99 · Cmt 0,66 · Paz 0,72) and ±9% noise; today × 0,6.
- **Channels** (as `traffic.normalise` names them: a table row, or the bare host): shares drift over the 180 days, e.g.
  direct %31 → %25, google %20 → %27, chatgpt %1,2 → %4,5, perplexity %0,4 → %2,1, claude %0,1 → %0,9; the long tail is
  hosts with no row of their own (webrazzi.com, yandex.com.tr, dev.to, medium.com, stackoverflow.com, t.me,
  eksisozluk.com, producthunt.com, lobste.rs, app.slack.com) and gmail.
- **Each visit:** a language by channel (webrazzi and eksisozluk Turkish, Hacker News 97% English, LinkedIn 60% Turkish…),
  a landing page by channel (search finds a post more the older it gets; social links favour new posts), pages per visit
  by channel (direct 3,1 · GitHub 3,0 · AI search 2,6–2,8 · Google 1,9 · X 1,5 · Hacker News 1,35 · Reddit 1,3), and a press
  at a channel rate (GitHub 4,5% · AI search 3,5–4% · direct 3% · Google 1,1% · X 0,8% · Hacker News 0,5% · Reddit 0,4%,
  ×0,85, higher on pricing and home), credited to pricing or home when the visit saw them; one press in ten is pressed
  twice (a press is not a person).
- **The launch:** "Yapay zekâ ile kod incelemesinin maliyeti" went round Hacker News, X and LinkedIn on **Pazartesi
  5 Ekim** (+300 Hacker News, +80 X, +58 LinkedIn, +42 direct, +34 Reddit on the day, decaying over four days;
  webrazzi.com picked it up on 6 Ekim, the tldr.tech newsletter on 8 Ekim). Every other post gets its author's own shares
  on its day and the next (LinkedIn, X, direct).
- **Shares:** per post view, X 0,68% (English) / 0,45%; LinkedIn 1,1% (Turkish) / 0,45% (English) / 0,6%; ×1,5 on the
  launch's first three days.
- **New installations** are the product's own record (below): **19 in October** and none on 25–30 Eylül, so the 30-day
  window's 19 is Büyüme's "Yeni hesap 19"; **14 in September** (2–24 Eylül) as sample-data.md says; 9 in August; one on
  29 Temmuz. None fell on a day the counter missed, so the press-to-install card (which counts both sides on the counted
  days only) shows the calendar count.

## The posts

| published | path (every post also at /tr, /de, /fr, /es, /it) | title (shown in Turkish) |
|---|---|---|
| 30 Temmuz | `/blog/code-review-checklist` | Kod inceleme kontrol listesi: pull request'te neye bakılır |
| 27 Ağustos | `/blog/pull-request-description` | Pull request açıklaması: iyi bir açıklamada ne olur |
| 5 Ekim | `/blog/ai-code-review-cost` | Yapay zekâ ile kod incelemesinin maliyeti: bir ayın hesabı (the launch) |
| 13 Ekim | `/blog/large-pull-requests` | Büyük pull request'ler: parça parça inceleme |
| 15 Ekim | `/blog/critical-warning-suggestion` | Kod incelemesinde önem sırası: kritik, uyarı, öneri (its first week holds 20 Ekim) |
| 22 Ekim | `/blog/code-review-in-your-language` | Kendi dilinizde kod incelemesi: altı dilde yorum (3 days old) |

Pages are the site's real public paths (`seo.indexable`): English keeps its address, every other language puts its code
in front (`/`, `/tr/`, `/pricing`, `/tr/pricing`, `/help`, `/blog`, `/privacy`, `/terms`, the posts). Page names are
shown in Turkish, the operator's language; the path says which language a page is in.

## The figures, by window

Each window ends today. "Checks" sums the sections and compares them with the metric cards.

### Son 7 gün

| figure | value | sub-line / note |
|---|---|---|
| Gelen ziyaret | 1.189 | önceki 7 güne göre +%10 (previous window 1.407 over 7 days) |
| Sayfa görüntüleme | 2.647 | ziyaret başına 2,2 sayfa |
| GitHub ile devam | 25 | önceki 7 güne göre −%9 (previous window 37) |
| 100 ziyarette devam | 2,1 | önceki 7 günde 2,6 |
| counted days | 6 of 7 | not counted: 20 Ekim; previous window 7 of 7 |
| readout (no day picked) | günde ortalama 222 | en yüksek 22 Ekim, 299 (averages leave out today, which is still being counted) |
| Basıştan kuruluma | 25 → 5 | 100 basışta 20 |

Kanallar (gelen / görüntüleme / devam / 100'de):

Doğrudan 325 / 943 / 14 / 4,3 · Google 324 / 594 / 1 / 0,3 · LinkedIn 127 / 222 / 2 / 1,6 · GitHub 91 / 265 / 4 / 4,4 · X 88 / 129 / 0 / 0,0 · ChatGPT 59 / 169 / 2 / 3,4 · Bing 32 / 55 / 0 / 0,0 · DuckDuckGo 24 / 45 / 2 / 8,3 · Reddit 23 / 26 / 0 / 0,0 · Perplexity 20 / 41 / 0 / 0,0 · Hacker News 13 / 16 / 0 / 0,0 · webrazzi.com 10 / 14 / 0 / 0,0 · Diğer · 13 site 53 / 128 / 0 / 0,0

Groups: arama motorları %33 · yapay zekâ araçları %8 · sosyal ağlar ve topluluklar %23

Sayfalar (top 8 of 61; gelen / görüntüleme / devam / 100'de / en çok getiren):

`/` 256 / 415 / 2 / 0,8 / Doğrudan · `/tr/` 176 / 298 / 4 / 2,3 / Doğrudan · `/pricing` 74 / 317 / 9 / 12,2 / Doğrudan · `/blog/code-review-checklist` 74 / 117 / 1 / 1,4 / Google · `/blog/code-review-in-your-language` 71 / 80 / 0 / 0,0 / LinkedIn · `/blog/pull-request-description` 46 / 73 / 0 / 0,0 / Google · `/tr/blog/code-review-in-your-language` 45 / 59 / 0 / 0,0 / LinkedIn · `/tr/blog/code-review-checklist` 43 / 71 / 0 / 0,0 / Google

Haftanın günleri (average arrivals over whole counted days, number of days): Pazartesi 243 (1) · Salı — (0) · Çarşamba 214 (1) · Perşembe 299 (1) · Cuma 209 (1) · Cumartesi — (0) · Pazar 143 (1)

Dil (views): en 1.420 (%53,6) · tr 984 (%37,2) · de 126 (%4,8) · fr 51 (%1,9) · es 46 (%1,7) · it 20 (%0,8)

Blog yazıları (sorted by getirdiği ziyaret; published · getirdiği ziyaret · görüntüleme · GitHub ile devam on the post's own page · 100'de · en çok getiren · languages read (views) · X · LinkedIn · views since publishing, whatever the window):

- 30 Temmuz Kod inceleme kontrol listesi: pull request'te neye bakılır: 139 · 219 · 1 · 0,7 · Google · en %53 tr %32 de %8 fr %4 es %2 it %1 · 0 · 0 · 6.599
- 22 Ekim Kendi dilinizde kod incelemesi: altı dilde yorum: 123 · 150 · 0 · 0,0 · LinkedIn · en %53 tr %39 de %5 fr %1 es %1 it %1 · 1 · 0 · 150
- 27 Ağustos Pull request açıklaması: iyi bir açıklamada ne olur: 81 · 143 · 0 · 0,0 · Google · en %51 tr %39 fr %4 de %4 es %1 it %1 · 2 · 2 · 2.010
- 5 Ekim Yapay zekâ ile kod incelemesinin maliyeti: bir ayın hesabı: 74 · 125 · 0 · 0,0 · Google · en %51 tr %39 es %4 de %3 fr %3 · 1 · 0 · 1.456
- 15 Ekim Kod incelemesinde önem sırası: kritik, uyarı, öneri: 52 · 77 · 1 · 1,9 · X · en %52 tr %44 de %2 fr %1 es %1 · 2 · 0 · 211
- 13 Ekim Büyük pull request'ler: parça parça inceleme: 42 · 62 · 0 · 0,0 · Google · en %58 tr %31 de %5 fr %3 es %3 · 0 · 0 · 221

The line over the table: en çok GitHub ile devam basışı “Kod inceleme kontrol listesi” ve “Kod incelemesinde önem sırası” — 1 on each.

Checks: channels 1.189/2.647/25 · pages 1.189 · days 1.189/25 · languages 2.647 — metrics 1.189/2.647/25 → all equal · blog posts 511/776/2 (arrivals/views/presses) = the pages table's post addresses summed

### Son 30 gün

| figure | value | sub-line / note |
|---|---|---|
| Gelen ziyaret | 6.724 | önceki 30 güne göre +%38 (previous window 5.157 over 30 days) |
| Sayfa görüntüleme | 14.623 | ziyaret başına 2,2 sayfa |
| GitHub ile devam | 125 | önceki 30 güne göre +%34 (previous window 99) |
| 100 ziyarette devam | 1,9 | önceki 30 günde 1,9 |
| counted days | 29 of 30 | not counted: 20 Ekim; previous window 30 of 30 |
| readout (no day picked) | günde ortalama 237 | en yüksek 5 Ekim, 734 (averages leave out today, which is still being counted) |
| Basıştan kuruluma | 125 → 19 | 100 basışta 15 |

Kanallar (gelen / görüntüleme / devam / 100'de):

Doğrudan 1.722 / 5.151 / 54 / 3,1 · Google 1.549 / 2.947 / 15 / 1,0 · LinkedIn 641 / 1.063 / 9 / 1,4 · Hacker News 543 / 740 / 3 / 0,6 · X 512 / 756 / 0 / 0,0 · GitHub 462 / 1.313 / 19 / 4,1 · ChatGPT 244 / 655 / 9 / 3,7 · Bing 189 / 369 / 2 / 1,1 · Reddit 160 / 209 / 1 / 0,6 · Perplexity 114 / 304 / 7 / 6,1 · tldr.tech 113 / 165 / 0 / 0,0 · DuckDuckGo 96 / 179 / 4 / 4,2 · Diğer · 14 site 379 / 772 / 2 / 0,5

Groups: arama motorları %28 · yapay zekâ araçları %6 · sosyal ağlar ve topluluklar %30

Sayfalar (top 8 of 70; gelen / görüntüleme / devam / 100'de / en çok getiren):

`/` 1.382 / 2.311 / 22 / 1,6 / Doğrudan · `/tr/` 912 / 1.510 / 23 / 2,5 / Doğrudan · `/blog/ai-code-review-cost` 896 / 1.002 / 1 / 0,1 / Hacker News · `/blog/code-review-checklist` 528 / 924 / 2 / 0,4 / Google · `/blog/pull-request-description` 352 / 597 / 2 / 0,6 / Google · `/tr/blog/code-review-checklist` 313 / 596 / 3 / 1,0 / Google · `/tr/blog/ai-code-review-cost` 298 / 380 / 2 / 0,7 / LinkedIn · `/pricing` 296 / 1.587 / 28 / 9,5 / Doğrudan

Haftanın günleri (average arrivals over whole counted days, number of days): Pazartesi 353 (4) · Salı 353 (3) · Çarşamba 235 (4) · Perşembe 269 (4) · Cuma 217 (5) · Cumartesi 129 (4) · Pazar 140 (4)

Dil (views): en 8.245 (%56,4) · tr 5.042 (%34,5) · de 621 (%4,2) · fr 285 (%1,9) · es 252 (%1,7) · it 178 (%1,2)

Blog yazıları (sorted by getirdiği ziyaret; published · getirdiği ziyaret · görüntüleme · GitHub ile devam on the post's own page · 100'de · en çok getiren · languages read (views) · X · LinkedIn · views since publishing, whatever the window):

- 5 Ekim Yapay zekâ ile kod incelemesinin maliyeti: bir ayın hesabı: 1.241 · 1.456 · 3 · 0,2 · Hacker News · en %69 tr %26 de %2 es %1 fr %1 it %1 · 14 · 12 · 1.456
- 30 Temmuz Kod inceleme kontrol listesi: pull request'te neye bakılır: 962 · 1.721 · 6 · 0,6 · Google · en %54 tr %35 de %6 fr %2 es %2 it %1 · 4 · 15 · 6.599
- 27 Ağustos Pull request açıklaması: iyi bir açıklamada ne olur: 585 · 1.031 · 2 · 0,3 · Google · en %58 tr %31 de %4 fr %3 es %2 it %2 · 6 · 9 · 2.010
- 15 Ekim Kod incelemesinde önem sırası: kritik, uyarı, öneri: 157 · 211 · 2 · 1,3 · LinkedIn · en %51 tr %43 de %2 fr %2 es %1 it %1 · 3 · 3 · 211
- 13 Ekim Büyük pull request'ler: parça parça inceleme: 156 · 221 · 0 · 0,0 · LinkedIn · tr %47 en %46 de %3 fr %2 es %1 it %1 · 1 · 5 · 221
- 22 Ekim Kendi dilinizde kod incelemesi: altı dilde yorum: 123 · 150 · 0 · 0,0 · LinkedIn · en %53 tr %39 de %5 fr %1 es %1 it %1 · 1 · 0 · 150

The line over the table: en çok GitHub ile devam basışı “Kod inceleme kontrol listesi” — 6 on it.

Checks: channels 6.724/14.623/125 · pages 6.724 · days 6.724/125 · languages 14.623 — metrics 6.724/14.623/125 → all equal · blog posts 3.224/4.790/13 (arrivals/views/presses) = the pages table's post addresses summed

### Son 90 gün

| figure | value | sub-line / note |
|---|---|---|
| Gelen ziyaret | 16.385 | önceki 90 güne göre +%64 (previous window 10.288 over 90 days) |
| Sayfa görüntüleme | 37.095 | ziyaret başına 2,3 sayfa |
| GitHub ile devam | 316 | önceki 90 güne göre +%28 (previous window 255) |
| 100 ziyarette devam | 1,9 | önceki 90 günde 2,5 |
| counted days | 88 of 90 | not counted: 20 Ekim, 21 Ağustos; previous window 90 of 90 |
| readout (no day picked) | günde ortalama 187 | en yüksek 5 Ekim, 734 (averages leave out today, which is still being counted) |
| Basıştan kuruluma | 316 → 43 | 100 basışta 14 |

Kanallar (gelen / görüntüleme / devam / 100'de):

Doğrudan 4.531 / 13.715 / 125 / 2,8 · Google 4.181 / 7.948 / 39 / 0,9 · LinkedIn 1.457 / 2.422 / 16 / 1,1 · GitHub 1.328 / 3.789 / 62 / 4,7 · X 1.147 / 1.701 / 1 / 0,1 · Hacker News 629 / 869 / 4 / 0,6 · ChatGPT 603 / 1.771 / 21 / 3,5 · Bing 500 / 983 / 4 / 0,8 · Reddit 353 / 469 / 3 / 0,8 · Perplexity 282 / 739 / 16 / 5,7 · DuckDuckGo 269 / 554 / 6 / 2,2 · tldr.tech 150 / 224 / 0 / 0,0 · Diğer · 14 site 955 / 1.911 / 19 / 2,0

Groups: arama motorları %31 · yapay zekâ araçları %7 · sosyal ağlar ve topluluklar %24

Sayfalar (top 8 of 72; gelen / görüntüleme / devam / 100'de / en çok getiren):

`/` 3.822 / 6.231 / 69 / 1,8 / Doğrudan · `/tr/` 2.534 / 4.134 / 43 / 1,7 / Doğrudan · `/blog/code-review-checklist` 2.054 / 3.521 / 9 / 0,4 / Google · `/tr/blog/code-review-checklist` 1.286 / 2.330 / 7 / 0,5 / Google · `/blog/ai-code-review-cost` 896 / 1.002 / 1 / 0,1 / Hacker News · `/pricing` 798 / 4.039 / 75 / 9,4 / Doğrudan · `/blog/pull-request-description` 677 / 1.121 / 5 / 0,7 / Google · `/help` 544 / 2.062 / 14 / 2,6 / GitHub

Haftanın günleri (average arrivals over whole counted days, number of days): Pazartesi 232 (13) · Salı 230 (12) · Çarşamba 199 (13) · Perşembe 213 (13) · Cuma 188 (12) · Cumartesi 115 (12) · Pazar 128 (12)

Dil (views): en 20.281 (%54,7) · tr 13.035 (%35,1) · de 1.612 (%4,3) · fr 832 (%2,2) · es 744 (%2,0) · it 591 (%1,6)

Blog yazıları (sorted by getirdiği ziyaret; published · getirdiği ziyaret · görüntüleme · GitHub ile devam on the post's own page · 100'de · en çok getiren · languages read (views) · X · LinkedIn · views since publishing, whatever the window):

- 30 Temmuz Kod inceleme kontrol listesi: pull request'te neye bakılır: 3.775 · 6.599 · 17 · 0,5 · Google · en %53 tr %35 de %5 fr %3 es %2 it %2 · 36 · 49 · 6.599
- 5 Ekim Yapay zekâ ile kod incelemesinin maliyeti: bir ayın hesabı: 1.241 · 1.456 · 3 · 0,2 · Hacker News · en %69 tr %26 de %2 es %1 fr %1 it %1 · 14 · 12 · 1.456
- 27 Ağustos Pull request açıklaması: iyi bir açıklamada ne olur: 1.194 · 2.010 · 7 · 0,6 · Google · en %56 tr %34 de %4 fr %3 es %2 it %1 · 7 · 15 · 2.010
- 15 Ekim Kod incelemesinde önem sırası: kritik, uyarı, öneri: 157 · 211 · 2 · 1,3 · LinkedIn · en %51 tr %43 de %2 fr %2 es %1 it %1 · 3 · 3 · 211
- 13 Ekim Büyük pull request'ler: parça parça inceleme: 156 · 221 · 0 · 0,0 · LinkedIn · tr %47 en %46 de %3 fr %2 es %1 it %1 · 1 · 5 · 221
- 22 Ekim Kendi dilinizde kod incelemesi: altı dilde yorum: 123 · 150 · 0 · 0,0 · LinkedIn · en %53 tr %39 de %5 fr %1 es %1 it %1 · 1 · 0 · 150

The line over the table: en çok GitHub ile devam basışı “Kod inceleme kontrol listesi” — 17 on it.

Checks: channels 16.385/37.095/316 · pages 16.385 · days 16.385/316 · languages 37.095 — metrics 16.385/37.095/316 → all equal · blog posts 6.646/10.647/29 (arrivals/views/presses) = the pages table's post addresses summed

### The last 30 days, day by day

| gün | gelen ziyaret | görüntüleme | GitHub ile devam | 100'de | en çok getiren | yeni kurulum |
|---|---|---|---|---|---|---|
| bugün, 24 Ekim Cumartesi (sayım sürüyor) | 81 | 153 | 1 | 1,2 | Google | 0 |
| 23 Ekim Cuma | 209 | 443 | 5 | 2,4 | Doğrudan | 1 |
| 22 Ekim Perşembe | 299 | 704 | 7 | 2,3 | Doğrudan | 1 |
| 21 Ekim Çarşamba | 214 | 466 | 1 | 0,5 | Doğrudan | 2 |
| 20 Ekim Salı | sayılmadı | — | — | — | — | 0 |
| 19 Ekim Pazartesi | 243 | 565 | 6 | 2,5 | Google | 1 |
| 18 Ekim Pazar | 143 | 316 | 5 | 3,5 | Doğrudan | 0 |
| 17 Ekim Cumartesi | 128 | 297 | 2 | 1,6 | Google | 0 |
| 16 Ekim Cuma | 196 | 444 | 7 | 3,6 | Google | 0 |
| 15 Ekim Perşembe | 259 | 553 | 4 | 1,5 | Doğrudan | 1 |
| 14 Ekim Çarşamba | 231 | 524 | 8 | 3,5 | Doğrudan | 0 |
| 13 Ekim Salı | 268 | 593 | 10 | 3,7 | Doğrudan | 1 |
| 12 Ekim Pazartesi | 209 | 477 | 2 | 1,0 | Google | 1 |
| 11 Ekim Pazar | 116 | 259 | 4 | 3,4 | Google | 0 |
| 10 Ekim Cumartesi | 130 | 302 | 4 | 3,1 | Google | 0 |
| 9 Ekim Cuma | 257 | 631 | 4 | 1,6 | Doğrudan | 1 |
| 8 Ekim Perşembe | 310 | 614 | 1 | 0,3 | tldr.tech | 1 |
| 7 Ekim Çarşamba | 312 | 672 | 3 | 1,0 | Doğrudan | 2 |
| 6 Ekim Salı | 518 | 968 | 2 | 0,4 | Hacker News | 3 |
| 5 Ekim Pazartesi | 734 | 1.261 | 5 | 0,7 | Hacker News | 2 |
| 4 Ekim Pazar | 162 | 410 | 2 | 1,2 | Doğrudan | 0 |
| 3 Ekim Cumartesi | 130 | 258 | 3 | 2,3 | Doğrudan | 0 |
| 2 Ekim Cuma | 212 | 469 | 4 | 1,9 | Google | 1 |
| 1 Ekim Perşembe | 206 | 463 | 7 | 3,4 | Google | 1 |
| 30 Eylül Çarşamba | 183 | 440 | 7 | 3,8 | Doğrudan | 0 |
| 29 Eylül Salı | 272 | 627 | 4 | 1,5 | Doğrudan | 0 |
| 28 Eylül Pazartesi | 225 | 550 | 3 | 1,3 | Doğrudan | 0 |
| 27 Eylül Pazar | 138 | 335 | 3 | 2,2 | Doğrudan | 0 |
| 26 Eylül Cumartesi | 128 | 305 | 3 | 2,3 | Doğrudan | 0 |
| 25 Eylül Cuma | 211 | 524 | 8 | 3,8 | Doğrudan | 0 |

Installs (90 days, product record): 29 Temmuz, 3 Ağustos, 6 Ağustos, 11 Ağustos, 13 Ağustos, 18 Ağustos, 20 Ağustos, 25 Ağustos, 27 Ağustos, 31 Ağustos, 2 Eylül, 4 Eylül, 7 Eylül, 8 Eylül, 9 Eylül, 11 Eylül, 14 Eylül, 15 Eylül, 16 Eylül, 17 Eylül, 21 Eylül, 22 Eylül, 23 Eylül, 24 Eylül, 1 Ekim, 2 Ekim, 5 Ekim ×2, 6 Ekim ×3, 7 Ekim ×2, 8 Ekim, 9 Ekim, 12 Ekim, 13 Ekim, 15 Ekim, 19 Ekim, 21 Ekim ×2, 22 Ekim, 23 Ekim
