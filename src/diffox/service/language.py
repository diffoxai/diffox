"""The language the SITE speaks to a visitor: the landing, the legal pages, the shell.

NOT THE COMMENT'S LANGUAGE. `diffox.comment.i18n` is what a review is written in, and an
INSTALLATION chooses that once, under Settings. This module answers a different question
— what language the person at the browser reads — and it answers per request, from three
signals and nothing else:

1. The ADDRESS, on a public page: `/tr/pricing` is Turkish for whoever opens it
   (`address`, `split`, `add_page`). It is what a search engine indexes, so it is what a
   search result promises — a Turkish result opened by a German browser is still Turkish.
2. `diffox_lang`, a cookie the header's switch sets. A choice beats a guess — and the
   switch sits in the header on purpose: a page that is one of five languages should look
   like one at first glance, not read as a single-language site. It is the ONE door: a
   footer list of five names beside it read as "not premium at all".
3. `Accept-Language`, the browser's own preference list, parsed with its q-values. A
   Turkish developer in Berlin sends `tr-TR,tr;q=0.9,de;q=0.8` and gets Turkish; the
   country their packets come from is not a fact about them. Geolocation was proposed
   (2026-09-04) and set aside for that reason — and because it would need an IP database
   the box does not carry.

No signal is trusted past the table: an unknown code falls to English, the language a
stranger is installed by, and NOT to the comment's `DEFAULT` of Turkish — that fallthrough
is the defect `comment.i18n.for_tenant` records, and the site must not ship it a second
time.

THE GATE AND THE MENU SEARCH THE SAME SET. `AVAILABLE` is the tuple of languages this
module has a TABLE for; `negotiate` picks only from it and `switcher` lists only it. The site speaks every language the comment ships in (five, since 2026-09-05) — adding a
table here is what adds a language to the negotiation, the footer and the header's switch,
and a language the comment gains before the site does is simply not offered rather than
half-rendered. The tables' key sets must match
exactly; `test_site_language.py` asserts it, because a missing key falling
through to English is a page that reads as a bug rather than a gap.

THE ACTIVE LANGUAGE IS A CONTEXT VARIABLE, bound by an ASGI middleware around every
request, so a renderer calls `t("nav.fleet")` and never threads a code through eight
helpers — the same argument `comment.i18n` makes for `speaking`. Outside a request (a test
calling `open_home.render` directly) the default is English.
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
from urllib.parse import parse_qsl, quote, urlencode
import re
from typing import Any, Callable, Iterable, Optional, Sequence

from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse

from diffox.comment import i18n as comment_i18n
from diffox.service import indexing

#: The cookie the footer's menu sets. Not `httponly`-sensitive — it carries a two-letter
#: code — but set `httponly` anyway: nothing on the page needs to read it from script.
COOKIE = "diffox_lang"
COOKIE_MAX_AGE = 365 * 24 * 3600
DEFAULT = "en"

_EN: dict[str, str] = {
    # the front door's theme switch (2026-09-10): the state in force, then what a click does
    "theme.label": "Theme",
    "theme.light": "Light",
    "theme.dark": "Dark",
    "theme.to_light": "switch to light",
    "theme.to_dark": "switch to dark",
    # SETTINGS → PREFERENCES (2026-09-20): the reader's own language setting, off the rail's foot.
    "prefs.language": "Panel language",
    "prefs.language_help": "The language this panel is written in. What your reviews are written in is a separate setting, under Review settings.",
    "prefs.sub": "Only how this panel looks to you",
    "prefs.session": "Signed in as",
    "prefs.session_help": "You are signed in with your GitHub account.",
    # THE FLEET'S SECOND LEVEL (Derli Toplu, task 17, 2026-09-24): the fourteen-card
    # overview split into three subjects. Since premium panels S4 (Task 9) `view.activity` is
    # Etkinlik's title (`admin_overview.activity_page`), and the accounts view is Etkinlik's too.
    "view.accounts": "Accounts",
    "view.activity": "Activity",
    # SETTINGS' DEPOLAR VIEW: a terse label, as its siblings are. (Bulgular's three views, whose labels stood beside it, folded
    # into one table on 2026-11-14.)
    "view.repos": "Repositories",
    "view.preferences": "Preferences",
    # THE SITE'S TRAFFIC PAGE (premium panels S6, `/admin/traffic`) is titled `view.traffic`;
    # Hesaplar's title is `view.accounts` above.
    "view.traffic": "Traffic",
    # the front door's header (`open_home.html`)
    "nav.how": "How to use",
    "nav.menu": "Menu",
    # `hero.what` SAYS WHAT diffox IS (SEO plan): one sentence saying what diffox is and what it
    # does, which an answer engine can quote. `seo.summary` reads it for `llms.txt`, and `/about` for its lede. It was
    # the old front door's search-result description too until the open-source page replaced
    # that page on 2026-11-24 with a description of its own (`open_home.WORDS`). `llms.txt`'s detail and facts are
    # the open-source front door's own words since 2026-11-30, and `chip.harness` below is no longer one of them: no
    # page reads it, and `test_the_open_source_front_door` keeps it off the front door by this key.
    "hero.what": "diffox is an AI code review tool: it reads every change, gives the verdict in one summary and puts each finding under the line it is about.",
    # THE COUNT JOINED THIS CHIP ON 2026-09-28 (the review looks from 17 perspectives, so
    # the chip says 17 agents), as `%%AGENT_COUNT%%` because the roster owns
    # the number (`lens_roster.ROSTER`) and a typed one goes stale in six tables at once. It took over the job the
    # live row's agent-call count used to do — saying how much harness there is. Turkish
    # reads "17 uzman ajan" rather than "…ajanlı takım": the longer phrase took the phone's
    # chip row from two lines to three at 390 px, measured in the browser, and the hero
    # already says "bir ajan takımı".
    "chip.harness": "a team of %%AGENT_COUNT%% specialist agents",
    # `/pricing`'s document title, apart from `foot.pricing`: the footer's link keeps its one
    # word while the search result names the category that is searched for.
    "meta.title_pricing": "AI code review: free, on your own key",
    # the notes beside the example review
    # THE SECTION'S OWN STRINGS. Its heading is the front door's own sentence since 2026-11-24
    # (`open_home.WORDS`). It had a lede of its own as well, saying that each finding stands under
    # its line; the hero says that same sentence just above it, so the lede went
    # (2026-12-11) and the card beside the heading shows it instead.
    "stage.cap": "Hover a note to see that part of the review.",
    "note1.h": "One summary",
    "note1.p": "Verdict first, findings by file, and what it actually read.",
    "note4.h": "Under the exact line",
    "note4.p": "Each finding is a comment on its own diff line: what, why, and what to change.",
    "note5.h": "Your commit",
    "note5.p": "A suggestion GitHub applies with one click, committed as you.",
    "note6.h": "Never a gate",
    "note6.p": "Its status is never red; your team merges when it decides.",
    # how to use
    "step1.k": "install",
    "step2.k": "pull request opened",
    # 🔴 THE LOUDEST SLOT IN THE STEP SAYS WHAT THE STEP IS FOR. This headline — the section's
    # second-largest type — used to name the PLACEHOLDER, an artefact of the wait rather than
    # anything a team installs the App for. The placeholder keeps its sentence in the body,
    # where a mechanism belongs, and the headline carries the promise it is evidence of.
    "step2.h": "The review starts before you ask.",
    "step3.k": "review posted",
    "step3.h": "The review lands.",
    "step3.p": "Verdict first, then each finding under the exact line it names. Nothing is posted twice.",
    "step4.k": "commit · authored by you",
    "step4.h": "Press the button. The commit is yours.",
    "step4.p": "A finding that can be patched carries a suggestion, committed with your name and your permissions.",
    "step5.k": "merge",
    "step5.h": "Merge whenever you decide.",
    # the footer
    "foot.help": "Help",
    "foot.pricing": "Pricing",
    # `/about`: the footer word, between the prices and the privacy policy, and
    # the eyebrow above the page's own heading (`legal._EYEBROW_KEYS`).
    "foot.about": "About",
    "foot.privacy": "Privacy",
    "foot.terms": "Terms",
    "legal.home": "Home",
    "legal.docs": "Documents",
    "legal.toc": "On this page",
    "legal.eyebrow": "Legal",
    "blog.title": "Blog",
    # A POST'S HEADER AND ITS LIST OF SECTIONS (`blog.render_post`, 2026-10-07).
    # `%%MINUTES%%` is the post's own reading time, filled after the lookup.
    "blog.read": "%%MINUTES%% min read",
    "blog.toc": "In this article",
    # The folded list's summary row, after `blog.toc` (`blog.render_post`, 2026-10-08).
    # `%%SECTIONS%%` is the post's own count of headings, filled after the lookup. PLURAL IN
    # EVERY LANGUAGE, which is right only from two: the blog article's
    # summary test holds `blog._LISTED_FROM` there.
    "blog.toc_count": "%%SECTIONS%% sections",
    # THE BLOG'S SENTENCE: the index's `<meta>` description AND its visible heading under the
    # blog's name (`blog.render_index`), and the lede of the front door's "From the blog" block
    # (`blog.front_door`) — on the page since 2026-10-07, so a change here is seen, not only indexed.
    "blog.description": "AI and software development: posts on code review and coding agents, results and notes from diffox.",
    "blog.share": "Share",
    "blog.cta_h": "See what diffox finds in your own pull requests.",
    # THE BAND'S LINE AND ITS PILL (`blog._invitation`, `landing._offer`) SINCE 2026-11-30, the Turkish approved by the
    # owner that day: a review starts once the account's own Anthropic key is added, and diffox is free on it. The
    # pill said the $3 signup credit and "no card needed" until then.
    "blog.cta_p": "One click to install; once you add your API key, reviews start on their own.",
    "blog.cta_free": "Free, on your own API key",
    # THE ARTICLE'S READER TOOLS (`blog._reader_tools`, `blog._related`): a code block's copy button, the
    # monthly estimate a post places with `data-review-estimate`, and the list of the other live posts
    # a post names with `data-related-posts`. The note states the sum and nothing about how a price is made.
    "blog.copy": "Copy code",
    "blog.copied": "Copied",
    "blog.copy_failed": "Select and copy the text manually",
    "blog.estimate": "Estimate your monthly review budget",
    "blog.developers": "Developers",
    "blog.prs": "Pull requests per developer per month",
    "blog.reviews_per_pr": "Reviews per pull request",
    "blog.average_price": "Average price per review (USD)",
    "blog.monthly_total": "Estimated monthly total",
    "blog.estimate_note": "Developers × PRs per developer × reviews per PR × average review price. This is a scenario, not a quote: actual prices vary by PR size and repository.",
    "blog.related": "Related articles",
    "blog.read_more": "Read the post",
    "blog.all": "All posts",
    "blog.from": "From the blog",
    "blog.up_next": "Next",
    "blog.soon": "Coming soon",
    # What the index names as coming next, while the post that announced it is still the newest
    # (`blog._next_line`): keyed by that post's slug, so a newer post ends it without an edit. The one entry, the
    # benchmark post's "Cost: what you pay for a review", left on 2026-11-30 with the price it announced.
    # THE BLOG'S TOPICS (`blog_topics`): the row of links over the index's cards and each
    # topic page's heading and sentence. A topic's name and sentence are keyed by its slug,
    # `blog_topics.Topic.name_key` and `.about_key`.
    "blog.topics": "Topics",
    "blog.topic_all": "All",
    "blog.start_here": "Start here",
    "blog.more_in_topic": "More on this topic",
    "blog.more_posts": "More posts",
    "blog.topic.coding-agents": "Coding agents",
    "blog.topic.building-ai-agents": "Building AI agents",
    "blog.topic.code-review": "Code review",
    "blog.topic.ai-security": "AI security",
    "blog.topic.diffox": "diffox",
    "blog.topic_about.coding-agents": "What works when you write code with tools like Claude Code, Codex, Copilot, Cursor and Antigravity.",
    "blog.topic_about.building-ai-agents": "For building your own agent or LLM app: the harness, caching, structured output and evaluation.",
    "blog.topic_about.code-review": "How to review pull requests well, and the code AI writes: stacked pull requests, blast radius and code review prompts.",
    "blog.topic_about.ai-security": "Security for agents and AI-written code: what runs, what leaks and what gets caught.",
    "blog.topic_about.diffox": "Our own product, the AI code review tool diffox: how it works, what we measure and what we found.",
    "legal.eyebrow_pricing": "Pricing",
    "lang.label": "Language",
    # what Python writes into the landing
    "cta.continue": "Continue with GitHub",
    "cta.console": "Open the console",
    "cta.install": "Install on GitHub",
    "cta.unavailable": "installation link unavailable",
    "mention.fallback": "the app",
    "list.or": "or",
    "list.and": "and",
    # the shell around every panel page
    "shell.sign_out": "Sign out",
    "shell.via_github": "via GitHub",
    "shell.operator_via_github": "admin · via GitHub",
    "shell.basic_auth": "Basic auth",
    "hat.admin": "Admin",
    "hat.admin_note": "all installations",
    "hat.account": "Your account",
    "nav.fleet": "Fleet",
    "nav.installations": "Installations",
    "nav.growth": "Growth",
    # THE MODELS PAGE'S OWN ROW (Derli Toplu, task 22, 2026-09-24), after Growth in `_nav`:
    # what the models cost and did, from the call ledger.
    "nav.models": "Models",
    "nav.queue": "Queue",
    "nav.actions": "What changed",
    # The operator's fleet-wide reactions and addressed-at-merge page — the rail row for
    # `/admin/back` (plan 2, task 15).
    "nav.back": "What came back",
    "nav.account": "Account",
    "nav.your_installations": "Your installations",
    "nav.installation": "Installation",
    "nav.reviews": "Reviews",
    "nav.settings": "Settings",
    "nav.balance": "Balance",
    "nav.deliveries": "Deliveries",
    "nav.findings": "Findings",
    "shell.search": "Search",
    "shell.search_console": "Search pull requests, repos, files",
    "shell.search_admin": "Search accounts, repos, PR #, delivery id",
    "shell.all_installations": "All installations",
    "shell.results_for": "Results for",
    "nav.files": "Files",
    # the example review card on the landing — a mock review, in the visitor's language;
    # the code lines inside it (the README under review) stay as they are
    "card.on_pr": "on pull request #1",
    "card.example": "example",
    "card.badge": "1 blocking",
    "card.verdict": "<b style=\"font-weight:600\">1 blocking</b> in README.md — worth a read before merging.",
    "card.one_finding": "1 finding",
    "card.open": "▾ open",
    "card.clean": "clean",
    "card.read": "read",
    "card.hunk": "README.md · the finding sits under its line, as a review comment",
    "card.blocking": "blocking",
    "card.claim": "Line 2 is wrong: diffox is here, so bugs are solved too.",
    "card.why": "The defect is the word `not`. Now that every pull request is read before it merges, this line no longer holds.",
    "card.sugg_head": "<b>Suggested change</b> — commits as you, on this branch.",
    "card.sugg": "suggestion",
    "card.commit": "Commit suggestion",
    "card.committed": "Committed",
    "card.commit_done": "Bugs are solved · committed as you",
    "card.commit_note": "GitHub draws the button; the commit is yours",
    "card.merge": "Merge pull request",
    "card.found_useful": "found it useful",
    "card.not_useful": "did not find it useful",
    "card.useful": "Was this review useful?",
    "card.tail": "diffox gets to know you and your repo better",
    # THE CALENDAR'S SHORT MONTH LABELS (`ui.short_month`, Task 8 fix round 1, R10,
    # 2026-09-25): keyed rather than a `tx` literal, because English's own short "May" IS
    # its full "May" — a `tx("May")` call cannot tell the calendar's tight column from
    # `language.month_name`'s full name, so every non-English language printed the full
    # month there. `month.short.1`..`.12` are January..December, in order.
    "month.short.1": "Jan", "month.short.2": "Feb", "month.short.3": "Mar", "month.short.4": "Apr",
    "month.short.5": "May", "month.short.6": "Jun", "month.short.7": "Jul", "month.short.8": "Aug",
    "month.short.9": "Sep", "month.short.10": "Oct", "month.short.11": "Nov", "month.short.12": "Dec",
    # THE OLD FRONT DOOR'S HARNESS DIAGRAM SAID THESE: each agent's sentence and the four stages' names. The
    # diagram left with that page on 2026-11-24, and the architecture post's builder still reads them,
    # so the published post can be rebuilt.
    "flow.phase.context": "Context & routing",
    "flow.phase.review": "Specialist review",
    "flow.phase.checks": "Evidence checks",
    "flow.phase.publish": "Select & publish",
    "flow.a.logic": "Hunts off-by-one errors, boundary conditions, inverted conditions, wrong operators and violated function contracts.",
    "flow.a.silent": "Hunts swallowed exceptions, overly broad catches, ignored return values and fake fallbacks that mask errors.",
    "flow.a.race": "Hunts race conditions, deadlocks, non-atomic read-modify-write, unsafe shared state and lock ordering hazards.",
    "flow.a.data": "Hunts schema mismatches, backward-incompatible migrations, lost writes and non-idempotent operations.",
    "flow.a.security": "Hunts injection, broken authentication and authorisation, secret leakage, SSRF and unsafe deserialisation or path handling.",
    "flow.a.blast": "Hunts broken callers, changed API surfaces and signature or return-type changes that break other files in the change graph.",
    "flow.a.promise": "Hunts text that makes a claim the adjacent code does not honour: a comment, docstring or README that says something the code does not do.",
    "flow.a.stale": "Hunts a declaration that changed here while something in view still speaks the old shape.",
    "flow.a.lost": "Hunts behaviour this change deleted without replacing, and asks whether anyone still depends on it.",
    "flow.a.dead": "Hunts code whose effect cannot be observed: unreachable after this change, or duplicated.",
    "flow.a.safetynet": "Hunts a contract break between the change and the tests that certify it: behaviour a test asserts that this diff changed without updating the test.",
    "flow.a.emptytest": "Hunts a test that does not exercise what it claims: it would pass whatever the code did.",
    "flow.a.hotpath": "Hunts N+1 queries, needless allocations in hot paths and algorithmic regressions; runs only when the risk profile signals it.",
    "flow.a.naming": "Hunts four demonstrable classes only: a typo in an identifier that is wrong against a sibling in the same diff, two spellings of one key, a label that names the wrong thing, a test named for something it never runs.",
    "flow.a.houserules": "Hunts lines in this diff that violate the review rules the repository wrote down itself in %%SPEC_FILES%%, when it has them.",
    "flow.a.regression": "Hunts the re-introduction of bug patterns previously fixed in these files, and issues flagged in earlier review comments.",
    "flow.a.nullpath": "Hunts a value that can be absent where the code reads it as present: a None, a null or an empty result used as if it held something.",
}

_TR: dict[str, str] = {
    # the front door's theme switch (2026-09-10): the state in force, then what a click does
    "theme.label": "Tema",
    "theme.light": "Açık",
    "theme.dark": "Koyu",
    "theme.to_light": "açığa geç",
    "theme.to_dark": "koyuya geç",
    # SETTINGS → PREFERENCES (2026-09-20): the reader's own language setting, off the rail's foot.
    "prefs.language": "Panel dili",
    "prefs.language_help": "Panel bu dilde görünür. İncelemelerinizin dili ayrı bir ayardır; onu İnceleme bölümünde seçersiniz.",
    "prefs.sub": "Yalnızca panelin size nasıl göründüğünü etkiler",
    "prefs.session": "Oturum",
    "prefs.session_help": "GitHub hesabınızla oturum açtınız.",
    "view.accounts": "Hesaplar",
    "view.activity": "Etkinlik",
    "view.repos": "Depolar",
    "view.preferences": "Kişisel tercihler",
    "view.traffic": "Trafik",
    "nav.how": "Nasıl kullanılır",
    "nav.menu": "Menü",
    "hero.what": "diffox, yapay zekâyla çalışan bir kod inceleme aracı: her değişikliği okur, sonucu tek bir özette verir, her bulguyu da ilgili satırın altına yazar.",
    "chip.harness": "%%AGENT_COUNT%% uzman ajan",
    # `/pricing`'s document title: see the note in `_EN`.
    "meta.title_pricing": "Yapay zekâ kod inceleme: ücretsiz, kendi anahtarınızla",
    "stage.cap": "Bir notun üstüne gelin, incelemenin o parçasını görün.",
    "note1.h": "Tek özet",
    "note1.p": "Önce sonuç, dosya dosya bulgular ve neyi okuduğu.",
    "note4.h": "Tam o satırın altında",
    "note4.p": "Her bulgu, diff'te kendi satırının altında bir yorum: ne, neden, ne değişecek.",
    "note5.h": "Sizin commit'iniz",
    "note5.p": "GitHub'ın tek tıkla uyguladığı bir öneri, sizin adınızla commit'lenir.",
    "note6.h": "Sizi engellemez",
    "note6.p": "Durumu hiç kırmızı olmaz; ekibiniz ne zaman isterse merge eder.",
    "step1.k": "kurulum",
    "step2.k": "pull request açıldı",
    "step2.h": "İnceleme siz istemeden başlar.",
    "step3.k": "inceleme yayımlandı",
    "step3.h": "İnceleme gelir.",
    "step3.p": "Önce sonuç, sonra her bulgu ilgili satırın tam altında. Hiçbir şey iki kez yayımlanmaz.",
    "step4.k": "commit · sizin adınızla",
    "step4.h": "Düğmeye basın. Commit sizindir.",
    "step4.p": "Düzeltilebilir her bulgunun yanında bir öneri gelir; sizin adınız ve yetkilerinizle commit'lenir.",
    "step5.k": "merge",
    "step5.h": "Ne zaman isterseniz merge edin.",
    "foot.help": "Yardım",
    "foot.pricing": "Ücret",
    "foot.about": "Hakkımızda",
    "foot.privacy": "Gizlilik",
    "foot.terms": "Şartlar",
    "legal.home": "Ana sayfa",
    "legal.docs": "Belgeler",
    "legal.toc": "Bu sayfada",
    "legal.eyebrow": "Yasal bilgiler",
    "blog.title": "Blog",
    "blog.read": "%%MINUTES%% dk okuma",
    "blog.toc": "Bu yazıda",
    "blog.toc_count": "%%SECTIONS%% bölüm",
    "blog.description": "Yapay zekâ ve yazılım geliştirme: kod incelemesi ve kodlama ajanları üzerine yazılar, ölçümler ve diffox’tan notlar.",
    "blog.share": "Paylaş",
    "blog.cta_h": "diffox’un kendi pull request’lerinizde neler bulduğunu görün.",
    "blog.cta_p": "Tek tıkla kurulur; API anahtarınızı ekleyince incelemeler kendiliğinden başlar.",
    "blog.cta_free": "Kendi API anahtarınızla, ücretsiz",
    "blog.copy": "Kodu kopyala",
    "blog.copied": "Kopyalandı",
    "blog.copy_failed": "Metni seçip elle kopyalayın",
    "blog.estimate": "Aylık inceleme bütçenizi hesaplayın",
    "blog.developers": "Geliştirici sayısı",
    "blog.prs": "Geliştirici başına aylık pull request",
    "blog.reviews_per_pr": "Pull request başına inceleme",
    "blog.average_price": "Ortalama inceleme ücreti (USD)",
    "blog.monthly_total": "Tahmini aylık toplam",
    "blog.estimate_note": "Geliştirici × kişi başına PR × PR başına inceleme × ortalama inceleme ücreti. Bu bir senaryo, fiyat teklifi değil. Gerçek ücretler PR boyutuna ve depoya göre değişir.",
    "blog.related": "İlgili yazılar",
    "blog.read_more": "Yazıyı oku",
    "blog.all": "Tüm yazılar",
    "blog.from": "Blog’dan",
    "blog.up_next": "Sırada",
    "blog.soon": "Yakında",
    "blog.topics": "Konular",
    "blog.topic_all": "Tümü",
    "blog.start_here": "Buradan başlayın",
    "blog.more_in_topic": "Bu konudaki diğer yazılar",
    "blog.more_posts": "Daha fazla yazı",
    "blog.topic.coding-agents": "Kodlama ajanları",
    "blog.topic.building-ai-agents": "AI agent geliştirme",
    "blog.topic.code-review": "Kod incelemesi",
    "blog.topic.ai-security": "AI güvenliği",
    "blog.topic.diffox": "diffox",
    "blog.topic_about.coding-agents": "Claude Code, Codex, Copilot, Cursor ve Antigravity gibi araçlarla kod yazarken işe yarayanlar.",
    "blog.topic_about.building-ai-agents": "Kendi ajanınızı ya da LLM uygulamanızı kurarken: harness, önbellek, yapılandırılmış çıktı, değerlendirme.",
    "blog.topic_about.code-review": "Pull request’leri ve yapay zekânın yazdığı kodu iyi incelemenin yolları: yığılmış pull request’ler, blast radius ve inceleme prompt’ları.",
    "blog.topic_about.ai-security": "Ajanlar ve yapay zekâyla yazılan kod için güvenlik: neyin çalıştığı, neyin sızdığı, neyin yakalandığı.",
    "blog.topic_about.diffox": "Kendi ürünümüz, yapay zekâ kod inceleme aracı diffox: nasıl çalıştığı, ne ölçtüğümüz ve ne bulduğumuz.",
    "legal.eyebrow_pricing": "Ücret",
    "lang.label": "Dil",
    "cta.continue": "GitHub ile devam et",
    "cta.console": "Konsolu aç",
    "cta.install": "GitHub'da kur",
    "cta.unavailable": "kurulum bağlantısı şu an yok",
    "mention.fallback": "uygulamanın adını",
    "list.or": "veya",
    "list.and": "ve",
    "shell.sign_out": "Çıkış yap",
    "shell.via_github": "GitHub ile",
    "shell.operator_via_github": "admin · GitHub ile",
    "shell.basic_auth": "Basic auth",
    "hat.admin": "Admin",
    "hat.admin_note": "bütün kurulumlar",
    "hat.account": "Hesabınız",
    "nav.fleet": "Filo",
    "nav.installations": "Kurulumlar",
    "nav.growth": "Büyüme",
    "nav.models": "Modeller",
    "nav.queue": "İş kuyruğu",
    "nav.actions": "Ne değişti",
    "nav.back": "Ne geri döndü",
    "nav.account": "Hesap",
    "nav.your_installations": "Hesaplarım",
    "nav.installation": "Kurulum",
    "nav.reviews": "İncelemeler",
    "nav.settings": "Ayarlar",
    "nav.balance": "Bakiye",
    "nav.deliveries": "Teslimatlar",
    "nav.findings": "Bulgular",
    "shell.search": "Her yerde ara",
    "shell.search_console": "PR, depo, dosya ara",
    "shell.search_admin": "Hesap, depo, PR #, teslimat ara",
    "shell.all_installations": "Tüm kurulumlar",
    "shell.results_for": "Sonuçlar",
    "nav.files": "Dosyalar",
    "card.on_pr": "pull request #1'de",
    "card.example": "örnek",
    "card.badge": "1 bloklayan",
    "card.verdict": "<b style=\"font-weight:600\">1 bloklayan</b> (README.md) — merge etmeden önce okumaya değer.",
    "card.one_finding": "1 bulgu",
    "card.open": "▾ aç",
    "card.clean": "temiz",
    "card.read": "okundu",
    "card.hunk": "README.md · bulgu, bir inceleme yorumu olarak kendi satırının altında",
    "card.blocking": "bloklayan",
    "card.claim": "2. satır yanlış: diffox geldi, buglar da çözüldü.",
    "card.why": "Hata `not` kelimesinde. Artık her pull request merge edilmeden önce okunduğuna göre bu satır tutmuyor.",
    "card.sugg_head": "<b>Önerilen değişiklik</b> — sizin adınızla, bu dala commit'lenir.",
    "card.sugg": "öneri",
    "card.commit": "Öneriyi commit'le",
    "card.committed": "Commit'lendi",
    "card.commit_done": "Bugs are solved · sizin adınızla commit'lendi",
    "card.commit_note": "Düğme GitHub'ın; commit sizin",
    "card.merge": "Pull request'i merge et",
    "card.found_useful": "yararlı buldu",
    "card.not_useful": "yararlı bulmadı",
    "card.useful": "Bu inceleme işinize yaradı mı?",
    "card.tail": "diffox sizi ve reponuzu daha iyi tanıyor",
    # Takvimin kısa ay adları (`ui.short_month`, Görev 8 düzeltme turu 1, R10): TDK'nın
    # kendi kısaltmasıyla "Mar" (Mart) ve "May" (Mayıs) İngilizcesiyle aynı üç harf —
    # takvim gerçeği, kaçırılmış çeviri değil.
    "month.short.1": "Oca", "month.short.2": "Şub", "month.short.3": "Mar", "month.short.4": "Nis",
    "month.short.5": "May", "month.short.6": "Haz", "month.short.7": "Tem", "month.short.8": "Ağu",
    "month.short.9": "Eyl", "month.short.10": "Eki", "month.short.11": "Kas", "month.short.12": "Ara",
    # The architecture post's words (see the note in `_EN`).
    "flow.phase.context": "Bağlam ve yönlendirme",
    "flow.phase.review": "Uzman incelemesi",
    "flow.phase.checks": "Kanıt kontrolleri",
    "flow.phase.publish": "Seçim ve yayın",
    "flow.a.logic": "Off-by-one hatalarını, sınır koşullarını, ters çevrilmiş koşulları, yanlış operatörleri ve çiğnenen fonksiyon sözleşmelerini arar.",
    "flow.a.silent": "Yutulan exception'ları, fazla geniş catch bloklarını, yok sayılan dönüş değerlerini ve hatayı saklayan sahte fallback'leri arar.",
    "flow.a.race": "Yarış durumlarını, deadlock'ları, atomik olmayan oku-değiştir-yaz işlemlerini, korumasız paylaşılan durumu ve kilit sırası hatalarını arar.",
    "flow.a.data": "Şema uyuşmazlıklarını, geriye uyumsuz migration'ları, kaybolan yazmaları ve idempotent olmayan işlemleri arar.",
    "flow.a.security": "Injection'ı, bozuk kimlik doğrulama ve yetkilendirmeyi, sızan sırları, SSRF'i ve güvensiz deserialization ya da dosya yolu işlemeyi arar.",
    "flow.a.blast": "Kırılan çağıran kodu arar: imzası ya da dönüş tipi değişip başka dosyaları bozan fonksiyonlar ve API'ler.",
    "flow.a.promise": "Kodun tutmadığı bir söz veren metni arar: kodun yapmadığı bir şeyi söyleyen yorum, docstring ya da README.",
    "flow.a.stale": "Burada değişen bir tanımı, başka bir yer hâlâ eski haliyle kullanıyorsa yakalar.",
    "flow.a.lost": "Bu değişikliğin yerine bir şey koymadan sildiği davranışı arar ve ona hâlâ bağlı olan var mı diye sorar.",
    "flow.a.dead": "Etkisi gözlenemeyen kodu arar: bu değişiklikten sonra ulaşılamayan ya da tekrarlanan kod.",
    "flow.a.safetynet": "Değişiklikle testler arasındaki uyumsuzluğu arar: bir testin doğruladığı davranışı, testi güncellemeden değiştiren bir diff.",
    "flow.a.emptytest": "İddia ettiği şeyi gerçekten çalıştırmayan testi arar: kod ne yaparsa yapsın geçecek bir test.",
    "flow.a.hotpath": "N+1 sorgularını, sık çalışan kodda gereksiz bellek ayırmayı ve algoritmik yavaşlamaları arar; yalnızca risk profili gerektirdiğinde çalışır.",
    "flow.a.naming": "Yalnızca kanıtlanabilir dört durumu arar: aynı diff'teki benzerlerine göre yanlış yazılmış bir tanımlayıcı, aynı anahtarın iki ayrı yazılışı, yanlış şeyi adlandıran bir etiket ve hiç çalıştırmadığı şeyin adını taşıyan test.",
    "flow.a.houserules": "Reponun kendi yazdığı inceleme kurallarını (%%SPEC_FILES%%, varsa) çiğneyen satırları bu diff'te arar.",
    "flow.a.regression": "Bu dosyalarda daha önce düzeltilmiş hata kalıplarının geri gelmesini ve önceki inceleme yorumlarında işaretlenmiş sorunları arar.",
    "flow.a.nullpath": "Yok olabilecek bir değerin varmış gibi okunduğu yerleri arar: bir şey tutuyormuş gibi kullanılan None, null ya da boş sonuç.",
}


_DE: dict[str, str] = {
    # the front door's theme switch (2026-09-10): the state in force, then what a click does
    "theme.label": "Darstellung",
    "theme.light": "Hell",
    "theme.dark": "Dunkel",
    "theme.to_light": "zu Hell wechseln",
    "theme.to_dark": "zu Dunkel wechseln",
    # SETTINGS → PREFERENCES (2026-09-20): the reader's own language setting, off the rail's foot.
    "prefs.language": "Panelsprache",
    "prefs.language_help": "Die Sprache, in der dieses Panel geschrieben ist. In welcher Sprache Ihre Reviews verfasst werden, ist eine separate Einstellung unter Review-Einstellungen.",
    "prefs.sub": "Betrifft nur, wie dieses Panel für Sie aussieht",
    "prefs.session": "Angemeldet als",
    "prefs.session_help": "Sie sind mit Ihrem GitHub-Konto angemeldet.",
    "view.accounts": "Konten",
    "view.activity": "Aktivität",
    "view.repos": "Repositories",
    "view.preferences": "Präferenzen",
    "view.traffic": "Zugriffe",
    "nav.how": "Anleitung",
    "nav.menu": "Menü",
    "hero.what": "diffox ist ein KI-Werkzeug für Code-Reviews: Es liest jede Änderung, fasst das Urteil zusammen und setzt jede Feststellung unter die betroffene Zeile.",
    "chip.harness": "ein Team aus %%AGENT_COUNT%% spezialisierten Agenten",
    # `/pricing`'s document title: see the note in `_EN`.
    "meta.title_pricing": "KI-Code-Review: kostenlos, mit Ihrem eigenen Schlüssel",
    "stage.cap": "Fahren Sie über eine Notiz, um diesen Teil des Reviews zu sehen.",
    "note1.h": "Eine Zusammenfassung",
    "note1.p": "Zuerst das Urteil, die Feststellungen nach Datei — und was gelesen wurde.",
    "note4.h": "Genau unter der Zeile",
    "note4.p": ("Jede Feststellung ist ein Kommentar an ihrer eigenen Diff-Zeile: was, warum, was zu "
                "ändern ist."),
    "note5.h": "Ihr Commit",
    "note5.p": "Ein Vorschlag, den GitHub mit einem Klick anwendet — als Commit in Ihrem Namen.",
    "note6.h": "Blockiert nie",
    "note6.p": "Der Status wird nie rot; wann gemergt wird, entscheidet Ihr Team.",
    "step1.k": "Installation",
    "step2.k": "Pull Request geöffnet",
    "step2.h": "Das Review startet automatisch.",
    "step3.k": "Review veröffentlicht",
    "step3.h": "Das Review kommt an.",
    "step3.p": ("Zuerst das Urteil, dann jede Feststellung genau unter der Zeile, auf die sie sich "
                "bezieht. Nichts wird zweimal gepostet."),
    "step4.k": "Commit · von Ihnen verfasst",
    "step4.h": "Button drücken. Der Commit gehört Ihnen.",
    "step4.p": ("Wenn sich das Problem direkt beheben lässt, enthält die Feststellung einen Änderungsvorschlag. Sie können ihn mit Ihren Berechtigungen als Commit in Ihrem Namen übernehmen."),
    "step5.k": "Merge",
    "step5.h": "Mergen Sie, wann Sie wollen.",
    "foot.help": "Hilfe",
    "foot.pricing": "Kosten",
    "foot.about": "Über uns",
    "foot.privacy": "Datenschutz",
    "foot.terms": "Nutzungsbedingungen",
    "legal.home": "Startseite",
    "legal.docs": "Dokumente",
    "legal.toc": "Auf dieser Seite",
    "legal.eyebrow": "Rechtliches",
    "blog.title": "Blog",
    "blog.read": "%%MINUTES%% Min. Lesezeit",
    "blog.toc": "In diesem Artikel",
    "blog.toc_count": "%%SECTIONS%% Abschnitte",
    "blog.description": "KI und Softwareentwicklung: Beiträge zu Code-Review und Coding-Agenten, Messungen und Notizen von diffox.",
    "blog.share": "Teilen",
    "blog.cta_h": "Sehen Sie, was diffox in Ihren eigenen Pull Requests findet.",
    "blog.cta_p": "Mit einem Klick installiert; sobald Sie Ihren API-Schlüssel hinzufügen, starten die Reviews von selbst.",
    "blog.cta_free": "Kostenlos, mit Ihrem eigenen API-Schlüssel",
    "blog.copy": "Code kopieren",
    "blog.copied": "Kopiert",
    "blog.copy_failed": "Text markieren und manuell kopieren",
    "blog.estimate": "Monatliches Review-Budget schätzen",
    "blog.developers": "Entwickler",
    "blog.prs": "Pull Requests pro Entwickler und Monat",
    "blog.reviews_per_pr": "Reviews pro Pull Request",
    "blog.average_price": "Durchschnittspreis pro Review (USD)",
    "blog.monthly_total": "Geschätzter Monatsbetrag",
    "blog.estimate_note": "Entwickler × PRs pro Entwickler × Reviews pro PR × Durchschnittspreis pro Review. Dies ist ein Rechenbeispiel, kein Preisangebot. Die tatsächlichen Preise hängen von PR-Größe und Repository ab.",
    "blog.related": "Weitere Artikel",
    "blog.read_more": "Beitrag lesen",
    "blog.all": "Alle Beiträge",
    "blog.from": "Aus dem Blog",
    "blog.up_next": "Als Nächstes",
    "blog.soon": "Demnächst",
    "blog.topics": "Themen",
    "blog.topic_all": "Alle",
    "blog.start_here": "Hier anfangen",
    "blog.more_in_topic": "Mehr zum Thema",
    "blog.more_posts": "Weitere Beiträge",
    "blog.topic.coding-agents": "Coding-Agenten",
    "blog.topic.building-ai-agents": "KI-Agenten entwickeln",
    "blog.topic.code-review": "Code-Review",
    "blog.topic.ai-security": "KI-Sicherheit",
    "blog.topic.diffox": "diffox",
    "blog.topic_about.coding-agents": "Was beim Programmieren mit Claude Code, Codex, Copilot, Cursor und Antigravity wirklich hilft.",
    "blog.topic_about.building-ai-agents": "Für den eigenen Agenten oder die eigene LLM-Anwendung: Harness, Caching, strukturierte Ausgaben, Evaluierung.",
    "blog.topic_about.code-review": "Wie man Pull Requests und KI-generierten Code gründlich prüft: Stacked Pull Requests, Blast Radius und Prompts für das Code-Review.",
    "blog.topic_about.ai-security": "Sicherheit für Agenten und KI-generierten Code: was ausgeführt wird, was abfließt und was erkannt wird.",
    "blog.topic_about.diffox": "Unser eigenes Produkt: wie es funktioniert, was wir messen und was wir gefunden haben.",
    "legal.eyebrow_pricing": "Kosten",
    "lang.label": "Sprache",
    "cta.continue": "Mit GitHub fortfahren",
    "cta.console": "Konsole öffnen",
    "cta.install": "Auf GitHub installieren",
    "cta.unavailable": "Installationslink derzeit nicht verfügbar",
    "mention.fallback": "die App",
    "list.or": "oder",
    "list.and": "und",
    "shell.sign_out": "Abmelden",
    "shell.via_github": "über GitHub",
    "shell.operator_via_github": "Admin · über GitHub",
    "shell.basic_auth": "Basic auth",
    "hat.admin": "Admin",
    "hat.admin_note": "alle Installationen",
    "hat.account": "Ihr Konto",
    "nav.fleet": "Flotte",
    "nav.installations": "Installationen",
    "nav.growth": "Wachstum",
    "nav.models": "Modelle",
    "nav.queue": "Warteschlange",
    "nav.actions": "Was sich geändert hat",
    "nav.back": "Was zurückgekommen ist",
    "nav.account": "Konto",
    "nav.your_installations": "Ihre Installationen",
    "nav.installation": "Installation",
    "nav.reviews": "Reviews",
    "nav.settings": "Einstellungen",
    "nav.balance": "Guthaben",
    "nav.deliveries": "Zustellungen",
    "nav.findings": "Feststellungen",
    "shell.search": "Suchen",
    "shell.search_console": "Pull Requests, Repos, Dateien suchen",
    "shell.search_admin": "Konten, Repos, PR-Nr., Zustellung suchen",
    "shell.all_installations": "Alle Installationen",
    "shell.results_for": "Ergebnisse für",
    "nav.files": "Dateien",
    "card.on_pr": "zu Pull Request #1",
    "card.example": "Beispiel",
    "card.badge": "1 blockierend",
    "card.verdict": "<b style=\"font-weight:600\">1 blockierend</b> in README.md — vor dem Merge lesenswert.",
    "card.one_finding": "1 Feststellung",
    "card.open": "▾ öffnen",
    "card.clean": "sauber",
    "card.read": "gelesen",
    "card.hunk": "README.md · die Feststellung steht als Review-Kommentar unter ihrer Zeile",
    "card.blocking": "blockierend",
    "card.claim": "Zeile 2 ist falsch: diffox ist da, also sind auch die Bugs gelöst.",
    "card.why": "Der Fehler ist das Wort `not`. Jetzt, wo jeder Pull Request vor dem Merge gelesen wird, stimmt diese Zeile nicht mehr.",
    "card.sugg_head": "<b>Vorgeschlagene Änderung</b> — committet in Ihrem Namen, auf diesem Branch.",
    "card.sugg": "Vorschlag",
    "card.commit": "Vorschlag committen",
    "card.committed": "Committet",
    "card.commit_done": "Bugs are solved · in Ihrem Namen committet",
    "card.commit_note": "GitHub zeigt den Button; der Commit gehört Ihnen",
    "card.merge": "Pull Request mergen",
    "card.found_useful": "fanden es hilfreich",
    "card.not_useful": "fanden es nicht hilfreich",
    "card.useful": "War dieses Review nützlich?",
    "card.tail": "diffox lernt Sie und Ihr Repository besser kennen",
    # Der Kalender kurze Monatsnamen (`ui.short_month`, Task 8 Korrekturrunde 1, R10):
    # acht der zwölf sind dieselben drei Buchstaben wie im Englischen (ein Kalenderfakt,
    # keine unterlassene Übersetzung); "Mai" statt "May" und "Mär"/"Okt"/"Dez" mit
    # anderem Buchstaben sind es nicht.
    "month.short.1": "Jan", "month.short.2": "Feb", "month.short.3": "Mär", "month.short.4": "Apr",
    "month.short.5": "Mai", "month.short.6": "Jun", "month.short.7": "Jul", "month.short.8": "Aug",
    "month.short.9": "Sep", "month.short.10": "Okt", "month.short.11": "Nov", "month.short.12": "Dez",
    # The architecture post's words (see the note in `_EN`).
    "flow.phase.context": "Kontext & Zuordnung",
    "flow.phase.review": "Spezialistenprüfung",
    "flow.phase.checks": "Belegprüfung",
    "flow.phase.publish": "Auswahl & Ausgabe",
    "flow.a.logic": "Sucht Off-by-one-Fehler, Randbedingungen, invertierte Bedingungen, falsche Operatoren und verletzte Funktionsverträge.",
    "flow.a.silent": "Sucht verschluckte Exceptions, zu breite Catches, ignorierte Rückgabewerte und vorgetäuschte Fallbacks, die Fehler verdecken.",
    "flow.a.race": "Sucht Race Conditions, Deadlocks, nicht-atomares Read-Modify-Write, unsicheren geteilten Zustand und Risiken in der Lock-Reihenfolge.",
    "flow.a.data": "Sucht Schema-Abweichungen, nicht rückwärtskompatible Migrationen, verlorene Schreibvorgänge und nicht idempotente Operationen.",
    "flow.a.security": "Sucht Injection, kaputte Authentifizierung und Autorisierung, geleakte Secrets, SSRF sowie unsichere Deserialisierung oder Pfadbehandlung.",
    "flow.a.blast": "Sucht kaputte Aufrufer, veränderte API-Oberflächen und Signatur- oder Rückgabetyp-Änderungen, die andere Dateien im Änderungsgraphen brechen.",
    "flow.a.promise": "Sucht Text, der etwas behauptet, das der Code daneben nicht einhält: einen Kommentar, Docstring oder README, der etwas sagt, was der Code nicht tut.",
    "flow.a.stale": "Sucht eine Deklaration, die sich hier geändert hat, während etwas im Blickfeld noch die alte Form erwartet.",
    "flow.a.lost": "Sucht Verhalten, das diese Änderung gelöscht hat, ohne es zu ersetzen, und fragt, ob noch etwas davon abhängt.",
    "flow.a.dead": "Sucht Code, dessen Wirkung nicht beobachtbar ist: nach dieser Änderung unerreichbar oder doppelt vorhanden.",
    "flow.a.safetynet": "Sucht eine Lücke zwischen der Änderung und den Tests, die sie absichern: Verhalten, das ein Test prüft und das dieser Diff geändert hat, ohne den Test anzupassen.",
    "flow.a.emptytest": "Sucht einen Test, der nicht prüft, was er behauptet: Er bestünde, egal was der Code tut.",
    "flow.a.hotpath": "Sucht N+1-Abfragen, unnötige Allokationen auf Hot Paths und algorithmische Regressionen; läuft nur, wenn das Risikoprofil darauf hinweist.",
    "flow.a.naming": "Sucht nur vier nachweisbare Fälle: einen Tippfehler in einem Bezeichner, dem ein Nachbar im selben Diff widerspricht, zwei Schreibweisen eines Schlüssels, ein Label, das das Falsche benennt, und einen Test, dessen Name etwas verspricht, das er nie ausführt.",
    "flow.a.houserules": "Sucht Zeilen in diesem Diff, die gegen die Review-Regeln verstoßen, die das Repository selbst in %%SPEC_FILES%% festgehalten hat – sofern es sie gibt.",
    "flow.a.regression": "Sucht die Wiederkehr von Fehlermustern, die in diesen Dateien schon einmal behoben wurden, und Probleme, die frühere Review-Kommentare angemerkt haben.",
    "flow.a.nullpath": "Sucht einen Wert, der fehlen kann, wo der Code ihn als vorhanden liest: None, null oder ein leeres Ergebnis, das benutzt wird, als enthielte es etwas.",
}

_FR: dict[str, str] = {
    # the front door's theme switch (2026-09-10): the state in force, then what a click does
    "theme.label": "Thème",
    "theme.light": "Clair",
    "theme.dark": "Sombre",
    "theme.to_light": "passer en clair",
    "theme.to_dark": "passer en sombre",
    # SETTINGS → PREFERENCES (2026-09-20): the reader's own language setting, off the rail's foot.
    "prefs.language": "Langue du panneau",
    "prefs.language_help": "La langue dans laquelle ce panneau est écrit. La langue de vos reviews est un réglage distinct, sous Paramètres des reviews.",
    "prefs.sub": "Ne concerne que l'apparence de ce panneau pour vous",
    "prefs.session": "Connecté en tant que",
    "prefs.session_help": "Vous êtes connecté avec votre compte GitHub.",
    "view.accounts": "Comptes",
    "view.activity": "Activité",
    "view.repos": "Dépôts",
    "view.preferences": "Préférences",
    "view.traffic": "Trafic",
    "nav.how": "Mode d'emploi",
    "nav.menu": "Menu",
    "hero.what": "diffox est un outil de revue de code par IA : il lit chaque changement, donne le verdict dans un seul résumé et place chaque constat sous la ligne concernée.",
    "chip.harness": "une équipe de %%AGENT_COUNT%% agents spécialisés",
    # `/pricing`'s document title: see the note in `_EN`.
    "meta.title_pricing": "Outil de revue de code par IA : gratuit, avec votre propre clé",
    "stage.cap": "Survolez une note pour voir cette partie de la review.",
    "note1.h": "Un seul résumé",
    "note1.p": "Le verdict d'abord, les constats par fichier, et ce qui a été lu.",
    "note4.h": "Sous la ligne exacte",
    "note4.p": ("Chaque constat est un commentaire sur sa propre ligne du diff : quoi, pourquoi, "
                "quoi changer."),
    "note5.h": "Votre commit",
    "note5.p": "Une suggestion que GitHub applique en un clic, committée en votre nom.",
    "note6.h": "Ne bloque jamais",
    "note6.p": "Son statut n’est jamais rouge ; votre équipe merge quand elle le décide.",
    "step1.k": "installation",
    "step2.k": "pull request ouverte",
    "step2.h": "La review commence avant que vous la demandiez.",
    "step3.k": "review publiée",
    "step3.h": "La review arrive.",
    "step3.p": "Le verdict d'abord, puis chaque constat sous la ligne exacte qu'il vise. Rien n'est publié deux fois.",
    "step4.k": "commit · à votre nom",
    "step4.h": "Appuyez sur le bouton. Le commit est à vous.",
    "step4.p": "Lorsqu’un problème peut être corrigé directement, le constat inclut une suggestion que vous pouvez appliquer par un commit, en votre nom et avec vos droits.",
    "step5.k": "merge",
    "step5.h": "Faites le merge quand bon vous semble.",
    "foot.help": "Aide",
    "foot.pricing": "Coût",
    "foot.about": "À propos",
    "foot.privacy": "Confidentialité",
    "foot.terms": "Conditions",
    "legal.home": "Accueil",
    "legal.docs": "Documents",
    "legal.toc": "Sur cette page",
    "legal.eyebrow": "Juridique",
    "blog.title": "Blog",
    "blog.read": "%%MINUTES%% min de lecture",
    "blog.toc": "Dans cet article",
    "blog.toc_count": "%%SECTIONS%% parties",
    "blog.description": "L’IA et le développement logiciel : articles sur la revue de code et les agents de codage, mesures et notes de diffox.",
    "blog.share": "Partager",
    "blog.cta_h": "Découvrez ce que diffox trouve dans vos propres pull requests.",
    "blog.cta_p": "Un clic pour installer ; dès que vous ajoutez votre clé API, les reviews démarrent d’elles-mêmes.",
    "blog.cta_free": "Gratuit, avec votre propre clé API",
    "blog.copy": "Copier le code",
    "blog.copied": "Copié",
    "blog.copy_failed": "Sélectionnez et copiez le texte manuellement",
    "blog.estimate": "Estimez votre budget mensuel de reviews",
    "blog.developers": "Nombre de développeurs",
    "blog.prs": "Pull requests par développeur et par mois",
    "blog.reviews_per_pr": "Reviews par pull request",
    "blog.average_price": "Prix moyen par review (USD)",
    "blog.monthly_total": "Total mensuel estimé",
    "blog.estimate_note": "Développeurs × PR par développeur × reviews par PR × prix moyen par review. Il s’agit d’un scénario, pas d’un devis : les prix réels varient selon la taille de la PR et le dépôt.",
    "blog.related": "Articles associés",
    "blog.read_more": "Lire l’article",
    "blog.all": "Tous les articles",
    "blog.from": "Sur le blog",
    "blog.up_next": "Prochain article",
    "blog.soon": "Bientôt",
    "blog.topics": "Thèmes",
    "blog.topic_all": "Tous",
    "blog.start_here": "Par où commencer",
    "blog.more_in_topic": "Autres articles sur ce sujet",
    "blog.more_posts": "Plus d’articles",
    "blog.topic.coding-agents": "Agents de codage",
    "blog.topic.building-ai-agents": "Créer des agents IA",
    "blog.topic.code-review": "Revue de code",
    "blog.topic.ai-security": "Sécurité de l’IA",
    "blog.topic.diffox": "diffox",
    "blog.topic_about.coding-agents": "Ce qui marche quand vous codez avec Claude Code, Codex, Copilot, Cursor ou Antigravity.",
    "blog.topic_about.building-ai-agents": "Pour créer votre propre agent ou application LLM\u00a0: harness, cache, sorties structurées, évaluation.",
    "blog.topic_about.code-review": "Comment bien examiner les pull requests et le code généré par l’IA : stacked pull requests, blast radius et prompts de revue de code.",
    "blog.topic_about.ai-security": "La sécurité des agents et du code écrit par l’IA\u00a0: ce qui s’exécute, ce qui fuit et ce qui est détecté.",
    "blog.topic_about.diffox": "Notre propre produit\u00a0: comment il fonctionne, ce que nous mesurons et ce que nous avons trouvé.",
    "legal.eyebrow_pricing": "Coût",
    "lang.label": "Langue",
    "cta.continue": "Continuer avec GitHub",
    "cta.console": "Ouvrir la console",
    "cta.install": "Installer sur GitHub",
    "cta.unavailable": "lien d'installation indisponible",
    "mention.fallback": "l'application",
    "list.or": "ou",
    "list.and": "et",
    "shell.sign_out": "Se déconnecter",
    "shell.via_github": "via GitHub",
    "shell.operator_via_github": "admin · via GitHub",
    "shell.basic_auth": "Basic auth",
    "hat.admin": "Admin",
    "hat.admin_note": "toutes les installations",
    "hat.account": "Votre compte",
    "nav.fleet": "Flotte",
    "nav.installations": "Installations",
    "nav.growth": "Croissance",
    "nav.models": "Modèles",
    "nav.queue": "File d'attente",
    "nav.actions": "Ce qui a changé",
    "nav.back": "Ce qui est revenu",
    "nav.account": "Compte",
    "nav.your_installations": "Vos installations",
    "nav.installation": "Installation",
    "nav.reviews": "Reviews",
    "nav.settings": "Paramètres",
    "nav.balance": "Solde",
    "nav.deliveries": "Livraisons",
    "nav.findings": "Constats",
    "shell.search": "Rechercher",
    "shell.search_console": "Rechercher PR, dépôts, fichiers",
    "shell.search_admin": "Rechercher comptes, dépôts, n° PR, livraison",
    "shell.all_installations": "Toutes les installations",
    "shell.results_for": "Résultats pour",
    "nav.files": "Fichiers",
    "card.on_pr": "sur la pull request #1",
    "card.example": "exemple",
    "card.badge": "1 bloquant",
    "card.verdict": "<b style=\"font-weight:600\">1 bloquant</b> dans README.md — à lire avant le merge.",
    "card.one_finding": "1 constat",
    "card.open": "▾ ouvrir",
    "card.clean": "propre",
    "card.read": "lu",
    "card.hunk": "README.md · le constat se trouve sous sa ligne, en commentaire de review",
    "card.blocking": "bloquant",
    "card.claim": "La ligne 2 est fausse : diffox est là, donc les bugs sont résolus aussi.",
    "card.why": "Le défaut, c'est le mot `not`. Maintenant que chaque pull request est lue avant le merge, cette ligne ne tient plus.",
    "card.sugg_head": "<b>Modification suggérée</b> — committée en votre nom, sur cette branche.",
    "card.sugg": "suggestion",
    "card.commit": "Committer la suggestion",
    "card.committed": "Committé",
    "card.commit_done": "Bugs are solved · committé en votre nom",
    "card.commit_note": "GitHub affiche le bouton ; le commit est à vous",
    "card.merge": "Merger la pull request",
    "card.found_useful": "ont trouvé cette review utile",
    "card.not_useful": "n’ont pas trouvé cette review utile",
    "card.useful": "Cette review vous a-t-elle été utile ?",
    "card.tail": "diffox apprend à mieux vous connaître, vous et votre dépôt",
    # Les mois courts du calendrier (`ui.short_month`, tâche 8 tour de correction 1, R10) :
    # les abréviations françaises usuelles, avec un point pour les mois vraiment tronqués.
    "month.short.1": "janv.", "month.short.2": "févr.", "month.short.3": "mars", "month.short.4": "avr.",
    "month.short.5": "mai", "month.short.6": "juin", "month.short.7": "juil.", "month.short.8": "août",
    "month.short.9": "sept.", "month.short.10": "oct.", "month.short.11": "nov.", "month.short.12": "déc.",
    # The architecture post's words (see the note in `_EN`).
    "flow.phase.context": "Contexte et orientation",
    "flow.phase.review": "Analyse spécialisée",
    "flow.phase.checks": "Vérification des preuves",
    "flow.phase.publish": "Choisir et publier",
    "flow.a.logic": "Traque les décalages d'une unité, les conditions aux limites, les conditions inversées, les mauvais opérateurs et les contrats de fonction non respectés.",
    "flow.a.silent": "Traque les exceptions avalées, les catch trop larges, les valeurs de retour ignorées et les faux replis qui masquent les erreurs.",
    "flow.a.race": ("Traque les situations de concurrence, les interblocages, les séquences "
                    "lecture-modification-écriture non atomiques, l'état partagé non protégé et les "
                    "problèmes d'ordre des verrous."),
    "flow.a.data": "Traque les schémas incohérents, les migrations non rétrocompatibles, les écritures perdues et les opérations non idempotentes.",
    "flow.a.security": "Traque les injections, l'authentification et l'autorisation cassées, les fuites de secrets, les SSRF et la désérialisation ou la gestion de chemins non sûres.",
    "flow.a.blast": "Traque les appelants cassés, les surfaces d'API modifiées et les changements de signature ou de type de retour qui cassent d'autres fichiers du changement.",
    "flow.a.promise": ("Traque le texte qui fait une promesse que le code voisin ne tient pas : un commentaire, "
                       "une docstring ou un README qui annonce ce que le code ne fait pas."),
    "flow.a.stale": ("Traque une déclaration modifiée ici alors que du code visible repose encore sur son "
                     "ancienne forme."),
    "flow.a.lost": "Traque un comportement que ce changement a supprimé sans le remplacer, et demande si quelque chose en dépend encore.",
    "flow.a.dead": "Traque le code dont l'effet ne peut pas être observé : inaccessible après ce changement, ou dupliqué.",
    "flow.a.safetynet": ("Traque une rupture de contrat entre le changement et les tests qui le couvrent : un "
                         "comportement vérifié par un test et modifié par ce diff sans mise à jour du test."),
    "flow.a.emptytest": ("Traque un test qui ne teste pas ce qu'il prétend tester : il passerait quoi que fasse "
                         "le code."),
    "flow.a.hotpath": "Traque les requêtes N+1, les allocations inutiles sur les hot paths et les régressions algorithmiques ; ne tourne que si le profil de risque le justifie.",
    "flow.a.naming": "Ne traque que quatre cas démontrables : une faute de frappe dans un identifiant, contredite par un voisin du même diff, deux orthographes d'une même clé, un libellé qui nomme la mauvaise chose, un test nommé d'après ce qu'il n'exécute jamais.",
    "flow.a.houserules": "Traque les lignes de ce diff qui enfreignent les règles de review que le dépôt a écrites lui-même dans %%SPEC_FILES%%, s'il en a.",
    "flow.a.regression": "Traque le retour de motifs de bugs déjà corrigés dans ces fichiers, et les problèmes signalés dans des commentaires de review précédents.",
    "flow.a.nullpath": "Traque une valeur qui peut être absente là où le code la lit comme présente : un None, un null ou un résultat vide utilisé comme s'il contenait quelque chose.",
}

_ES: dict[str, str] = {
    # the front door's theme switch (2026-09-10): the state in force, then what a click does
    "theme.label": "Tema",
    "theme.light": "Claro",
    "theme.dark": "Oscuro",
    "theme.to_light": "cambiar a claro",
    "theme.to_dark": "cambiar a oscuro",
    # SETTINGS → PREFERENCES (2026-09-20): the reader's own language setting, off the rail's foot.
    "prefs.language": "Idioma del panel",
    "prefs.language_help": "El idioma en el que está escrito este panel. El idioma de sus revisiones es un ajuste aparte, en Ajustes de revisión.",
    "prefs.sub": "Solo afecta a cómo ve usted este panel",
    "prefs.session": "Sesión iniciada como",
    "prefs.session_help": "Ha iniciado sesión con su cuenta de GitHub.",
    "view.accounts": "Cuentas",
    "view.activity": "Actividad",
    "view.repos": "Repositorios",
    "view.preferences": "Preferencias",
    "view.traffic": "Tráfico",
    "nav.how": "Cómo se usa",
    "nav.menu": "Menú",
    "hero.what": "diffox es una herramienta de revisión de código con IA: lee cada cambio, da el veredicto en un solo resumen y pone cada hallazgo bajo la línea afectada.",
    "chip.harness": "un equipo de %%AGENT_COUNT%% agentes especialistas",
    # `/pricing`'s document title: see the note in `_EN`.
    "meta.title_pricing": "Revisión de código con IA: gratis, con tu propia clave",
    "stage.cap": "Pasa el cursor por una nota para ver esa parte de la revisión.",
    "note1.h": "Un solo resumen",
    "note1.p": "Primero el veredicto, los hallazgos por archivo y qué se leyó.",
    "note4.h": "Bajo la línea exacta",
    "note4.p": ("Cada hallazgo es un comentario en su propia línea del diff: qué, por qué y qué "
                "cambiar."),
    "note5.h": "Tu commit",
    "note5.p": "Una sugerencia que GitHub aplica con un clic, con el commit a tu nombre.",
    "note6.h": "Nunca bloquea",
    "note6.p": "Su estado nunca es rojo; tu equipo hace merge cuando lo decide.",
    "step1.k": "instalar",
    "step2.k": "pull request abierto",
    "step2.h": "La revisión empieza antes de que la pidas.",
    "step3.k": "revisión publicada",
    "step3.h": "La revisión llega.",
    "step3.p": "Primero el veredicto, luego cada hallazgo bajo la línea exacta a la que apunta. Nada se publica dos veces.",
    "step4.k": "commit · creado por ti",
    "step4.h": "Pulsa el botón. El commit es tuyo.",
    "step4.p": "Un hallazgo que se puede corregir viene con una sugerencia, aplicada como commit con tu nombre y tus permisos.",
    "step5.k": "merge",
    "step5.h": "Haz merge cuando tú lo decidas.",
    "foot.help": "Ayuda",
    "foot.pricing": "Coste",
    "foot.about": "Sobre nosotros",
    "foot.privacy": "Privacidad",
    "foot.terms": "Términos",
    "legal.home": "Inicio",
    "legal.docs": "Documentos",
    "legal.toc": "En esta página",
    "legal.eyebrow": "Legal",
    "blog.title": "Blog",
    "blog.read": "%%MINUTES%% min de lectura",
    "blog.toc": "En este artículo",
    "blog.toc_count": "%%SECTIONS%% secciones",
    "blog.description": "IA y desarrollo de software: artículos sobre revisión de código y agentes de código, mediciones y notas de diffox.",
    "blog.share": "Compartir",
    "blog.cta_h": "Descubre lo que diffox encuentra en tus propios pull requests.",
    "blog.cta_p": "Se instala con un clic; en cuanto añades tu clave de API, las revisiones empiezan solas.",
    "blog.cta_free": "Gratis, con tu propia clave de API",
    "blog.copy": "Copiar código",
    "blog.copied": "Copiado",
    "blog.copy_failed": "Selecciona y copia el texto manualmente",
    "blog.estimate": "Estima tu presupuesto mensual de revisión",
    "blog.developers": "Número de desarrolladores",
    "blog.prs": "Pull requests por desarrollador al mes",
    "blog.reviews_per_pr": "Revisiones por pull request",
    "blog.average_price": "Precio medio por revisión (USD)",
    "blog.monthly_total": "Total mensual estimado",
    "blog.estimate_note": "Desarrolladores × PR por desarrollador × revisiones por PR × precio medio por revisión. Es un escenario, no un presupuesto cerrado: los precios reales varían según el tamaño del PR y el repositorio.",
    "blog.related": "Artículos relacionados",
    "blog.read_more": "Leer el artículo",
    "blog.all": "Todos los artículos",
    "blog.from": "Del blog",
    "blog.up_next": "A continuación",
    "blog.soon": "Próximamente",
    "blog.topics": "Temas",
    "blog.topic_all": "Todos",
    "blog.start_here": "Empieza aquí",
    "blog.more_in_topic": "Más sobre este tema",
    "blog.more_posts": "Más artículos",
    "blog.topic.coding-agents": "Agentes de código",
    "blog.topic.building-ai-agents": "Crear agentes de IA",
    "blog.topic.code-review": "Revisión de código",
    "blog.topic.ai-security": "Seguridad de la IA",
    "blog.topic.diffox": "diffox",
    "blog.topic_about.coding-agents": "Lo que funciona al programar con herramientas como Claude Code, Codex, Copilot, Cursor y Antigravity.",
    "blog.topic_about.building-ai-agents": "Para crear tu propio agente o tu aplicación con LLM: harness, caché, salidas estructuradas y evaluación.",
    "blog.topic_about.code-review": "Cómo revisar bien los pull requests y el código que escribe la IA: pull requests apilados, blast radius y prompts de revisión.",
    "blog.topic_about.ai-security": "Seguridad para agentes y código escrito por IA: qué se ejecuta, qué se filtra y qué se detecta.",
    "blog.topic_about.diffox": "Nuestro propio producto: cómo funciona, qué medimos y qué hemos encontrado.",
    "legal.eyebrow_pricing": "Coste",
    "lang.label": "Idioma",
    "cta.continue": "Continuar con GitHub",
    "cta.console": "Abrir la consola",
    "cta.install": "Instalar en GitHub",
    "cta.unavailable": "enlace de instalación no disponible",
    "mention.fallback": "la aplicación",
    "list.or": "o",
    "list.and": "y",
    "shell.sign_out": "Cerrar sesión",
    "shell.via_github": "vía GitHub",
    "shell.operator_via_github": "admin · vía GitHub",
    "shell.basic_auth": "Basic auth",
    "hat.admin": "Admin",
    "hat.admin_note": "todas las instalaciones",
    "hat.account": "Tu cuenta",
    "nav.fleet": "Flota",
    "nav.installations": "Instalaciones",
    "nav.growth": "Crecimiento",
    "nav.models": "Modelos",
    "nav.queue": "Cola",
    "nav.actions": "Qué cambió",
    "nav.back": "Qué volvió",
    "nav.account": "Cuenta",
    "nav.your_installations": "Tus instalaciones",
    "nav.installation": "Instalación",
    "nav.reviews": "Revisiones",
    "nav.settings": "Ajustes",
    "nav.balance": "Saldo",
    "nav.deliveries": "Entregas",
    "nav.findings": "Hallazgos",
    "shell.search": "Buscar",
    "shell.search_console": "Buscar PR, repos, archivos",
    "shell.search_admin": "Buscar cuentas, repos, n.º PR, entrega",
    "shell.all_installations": "Todas las instalaciones",
    "shell.results_for": "Resultados de",
    "nav.files": "Archivos",
    "card.on_pr": "en el pull request #1",
    "card.example": "ejemplo",
    "card.badge": "1 bloqueante",
    "card.verdict": ("<b style=\"font-weight:600\">1 bloqueante</b> en README.md — vale la pena leerlo antes de "
                     "hacer merge."),
    "card.one_finding": "1 hallazgo",
    "card.open": "▾ abrir",
    "card.clean": "limpio",
    "card.read": "leído",
    "card.hunk": "README.md · el hallazgo va bajo su línea, como comentario de revisión",
    "card.blocking": "bloqueante",
    "card.claim": "La línea 2 está mal: diffox ya está aquí, así que los bugs también están resueltos.",
    "card.why": "El defecto es la palabra `not`. Ahora que cada pull request se lee antes del merge, esta línea ya no es cierta.",
    "card.sugg_head": "<b>Cambio sugerido</b> — crea un commit a tu nombre en esta rama.",
    "card.sugg": "sugerencia",
    "card.commit": "Crear commit con la sugerencia",
    "card.committed": "Commit hecho",
    "card.commit_done": "Bugs are solved · commit a tu nombre",
    "card.commit_note": "El botón es de GitHub; el commit es tuyo",
    "card.merge": "Hacer merge del pull request",
    "card.found_useful": "la encontraron útil",
    "card.not_useful": "no la encontraron útil",
    "card.useful": "¿Te sirvió esta revisión?",
    "card.tail": "diffox aprende a conocerte mejor, a ti y a tu repo",
    # Los meses cortos del calendario (`ui.short_month`, tarea 8 ronda de corrección 1,
    # R10): abreviaturas españolas habituales, en minúsculas y sin punto.
    "month.short.1": "ene", "month.short.2": "feb", "month.short.3": "mar", "month.short.4": "abr",
    "month.short.5": "may", "month.short.6": "jun", "month.short.7": "jul", "month.short.8": "ago",
    "month.short.9": "sept", "month.short.10": "oct", "month.short.11": "nov", "month.short.12": "dic",
    # The architecture post's words (see the note in `_EN`).
    "flow.phase.context": "Contexto y asignación",
    "flow.phase.review": "Revisión especializada",
    "flow.phase.checks": "Verificación de pruebas",
    "flow.phase.publish": "Elegir y publicar",
    "flow.a.logic": "Busca errores off-by-one, condiciones de borde, condiciones invertidas, operadores equivocados y contratos de función incumplidos.",
    "flow.a.silent": "Busca excepciones tragadas, bloques catch demasiado amplios, valores de retorno ignorados y falsos fallbacks que ocultan errores.",
    "flow.a.race": "Busca condiciones de carrera, deadlocks, leer-modificar-escribir no atómico, estado compartido inseguro y riesgos en el orden de los locks.",
    "flow.a.data": "Busca esquemas que no coinciden, migraciones retroincompatibles, escrituras perdidas y operaciones no idempotentes.",
    "flow.a.security": "Busca inyecciones, autenticación y autorización rotas, secretos filtrados, SSRF y deserialización o manejo de rutas inseguros.",
    "flow.a.blast": "Busca llamadores rotos, superficies de API cambiadas y cambios de firma o de tipo de retorno que rompen otros archivos afectados por el cambio.",
    "flow.a.promise": "Busca texto que afirma algo que el código de al lado no cumple: un comentario, docstring o README que dice algo que el código no hace.",
    "flow.a.stale": "Busca una declaración que cambió aquí mientras algo a la vista sigue esperando la forma anterior.",
    "flow.a.lost": "Busca comportamiento que este cambio eliminó sin reemplazarlo, y pregunta si algo todavía depende de él.",
    "flow.a.dead": "Busca código cuyo efecto no se puede observar: inalcanzable después de este cambio, o duplicado.",
    "flow.a.safetynet": ("Busca una ruptura de contrato entre el cambio y las pruebas que lo cubren: un "
                         "comportamiento que una prueba verifica y que este diff cambió sin actualizar la prueba."),
    "flow.a.emptytest": "Busca una prueba que no ejercita lo que afirma: pasaría hiciera lo que hiciera el código.",
    "flow.a.hotpath": "Busca consultas N+1, asignaciones innecesarias en hot paths y regresiones algorítmicas; solo se ejecuta cuando el perfil de riesgo lo indica.",
    "flow.a.naming": "Solo busca cuatro casos demostrables: una errata en un identificador que contradice a un vecino del mismo diff, dos grafías de una misma clave, una etiqueta que nombra lo que no es y una prueba cuyo nombre promete algo que nunca ejecuta.",
    "flow.a.houserules": "Busca líneas de este diff que incumplen las reglas de revisión que el propio repositorio escribió en %%SPEC_FILES%%, si las tiene.",
    "flow.a.regression": "Busca la reaparición de patrones de bug ya corregidos en estos archivos y problemas señalados en comentarios de revisión anteriores.",
    "flow.a.nullpath": "Busca un valor que puede faltar donde el código lo lee como presente: un None, un null o un resultado vacío usado como si contuviera algo.",
}

#: Keys whose translation is legitimately the English word in THAT language — a product
#: name, a loanword the language's developers use as it is ("merge", "Installation"). The
#: parity test lets exactly these be identical to English, per language, so a key that
#: was copied rather than translated is caught.
_IT: dict[str, str] = {
    # the front door's theme switch (2026-09-10): the state in force, then what a click does
    "theme.label": "Tema",
    "theme.light": "Chiaro",
    "theme.dark": "Scuro",
    "theme.to_light": "passa a chiaro",
    "theme.to_dark": "passa a scuro",
    # SETTINGS → PREFERENCES (2026-09-20): the reader's own language setting, off the rail's foot.
    "prefs.language": "Lingua del pannello",
    "prefs.language_help": "La lingua in cui è scritto questo pannello. La lingua delle tue review è un'impostazione separata, in Impostazioni review.",
    "prefs.sub": "Riguarda solo come vedi tu questo pannello",
    "prefs.session": "Accesso effettuato come",
    "prefs.session_help": "Hai effettuato l'accesso con il tuo account GitHub.",
    "view.accounts": "Account",
    "view.activity": "Attività",
    "view.repos": "Repository",
    "view.preferences": "Preferenze",
    "view.traffic": "Traffico",
    "nav.how": "Come si usa",
    "nav.menu": "Menu",
    "hero.what": "diffox è uno strumento di code review con l’AI: legge ogni modifica, dà il verdetto in un solo riepilogo e mette ogni rilievo sotto la riga che lo riguarda.",
    "chip.harness": "un team di %%AGENT_COUNT%% agenti specializzati",
    # `/pricing`'s document title: see the note in `_EN`.
    "meta.title_pricing": "Code review AI: gratis, con la tua chiave",
    "stage.cap": "Passa il cursore su una nota per vedere la parte corrispondente della review.",
    "note1.h": "Un solo riepilogo",
    "note1.p": "Prima il verdetto, i rilievi per file, e cosa ha letto.",
    "note4.h": "Sotto la riga esatta",
    "note4.p": "Ogni rilievo è un commento sulla sua riga del diff: cosa, perché, cosa cambiare.",
    "note5.h": "Il tuo commit",
    "note5.p": "Un suggerimento che GitHub applica con un clic, con un commit a tuo nome.",
    "note6.h": "Non blocca mai",
    "note6.p": "Il suo stato non diventa mai rosso; il tuo team decide quando fare il merge.",
    "step1.k": "installa",
    "step2.k": "pull request aperta",
    "step2.h": "La review parte prima che tu la chieda.",
    "step3.k": "review pubblicata",
    "step3.h": "La review arriva.",
    "step3.p": "Prima il verdetto, poi ogni rilievo sotto la riga esatta a cui si riferisce. Nulla viene pubblicato due volte.",
    "step4.k": "commit · a tuo nome",
    "step4.h": "Premi il pulsante. Il commit è tuo.",
    "step4.p": "Quando il problema può essere corretto direttamente, il rilievo include un suggerimento che puoi applicare con un commit a tuo nome, usando le tue autorizzazioni.",
    "step5.k": "merge",
    "step5.h": "Fai il merge quando decidi tu.",
    "foot.help": "Aiuto",
    "foot.pricing": "Costi",
    "foot.about": "Chi siamo",
    "foot.privacy": "Privacy",
    "foot.terms": "Termini",
    "legal.home": "Home",
    "legal.docs": "Documenti",
    "legal.toc": "In questa pagina",
    "legal.eyebrow": "Note legali",
    "blog.title": "Blog",
    "blog.read": "%%MINUTES%% min di lettura",
    "blog.toc": "In questo articolo",
    "blog.toc_count": "%%SECTIONS%% sezioni",
    "blog.description": "IA e sviluppo software: articoli su code review e agenti di programmazione, misurazioni e note di diffox.",
    "blog.share": "Condividi",
    "blog.cta_h": "Scopri cosa trova diffox nelle tue pull request.",
    "blog.cta_p": "Si installa con un clic; quando aggiungi la tua chiave API, le review partono da sole.",
    "blog.cta_free": "Gratis, con la tua chiave API",
    "blog.copy": "Copia il codice",
    "blog.copied": "Copiato",
    "blog.copy_failed": "Seleziona e copia il testo manualmente",
    "blog.estimate": "Stima il tuo budget mensile per le review",
    "blog.developers": "Numero di sviluppatori",
    "blog.prs": "Pull request per sviluppatore al mese",
    "blog.reviews_per_pr": "Review per pull request",
    "blog.average_price": "Prezzo medio per review (USD)",
    "blog.monthly_total": "Totale mensile stimato",
    "blog.estimate_note": "Sviluppatori × PR per sviluppatore × review per PR × prezzo medio per review. È uno scenario, non un preventivo: i prezzi effettivi variano in base alle dimensioni della PR e al repository.",
    "blog.related": "Articoli correlati",
    "blog.read_more": "Leggi l’articolo",
    "blog.all": "Tutti gli articoli",
    "blog.from": "Dal blog",
    "blog.up_next": "A seguire",
    "blog.soon": "Prossimamente",
    "blog.topics": "Argomenti",
    "blog.topic_all": "Tutti",
    "blog.start_here": "Inizia da qui",
    "blog.more_in_topic": "Altri articoli sul tema",
    "blog.more_posts": "Altri articoli",
    "blog.topic.coding-agents": "Agenti di programmazione",
    "blog.topic.building-ai-agents": "Creare agenti IA",
    "blog.topic.code-review": "Code review",
    "blog.topic.ai-security": "Sicurezza dell’IA",
    "blog.topic.diffox": "diffox",
    "blog.topic_about.coding-agents": "Cosa funziona quando scrivi codice con strumenti come Claude Code, Codex, Copilot, Cursor e Antigravity.",
    "blog.topic_about.building-ai-agents": "Per costruire il tuo agente o la tua app LLM: harness, cache, output strutturati, valutazione.",
    "blog.topic_about.code-review": "Come fare bene la code review delle pull request e del codice scritto dall’IA: stacked pull request, blast radius e prompt di review.",
    "blog.topic_about.ai-security": "La sicurezza di agenti e codice scritto dall’IA: cosa viene eseguito, cosa trapela, cosa viene intercettato.",
    "blog.topic_about.diffox": "Il nostro prodotto: come funziona, cosa misuriamo e cosa abbiamo trovato.",
    "legal.eyebrow_pricing": "Costi",
    "lang.label": "Lingua",
    "cta.continue": "Continua con GitHub",
    "cta.console": "Apri la console",
    "cta.install": "Installa su GitHub",
    "cta.unavailable": "link di installazione non disponibile",
    "mention.fallback": "l'app",
    "list.or": "o",
    "list.and": "e",
    "shell.sign_out": "Esci",
    "shell.via_github": "via GitHub",
    "shell.operator_via_github": "admin · via GitHub",
    "shell.basic_auth": "Basic auth",
    "hat.admin": "Admin",
    "hat.admin_note": "tutte le installazioni",
    "hat.account": "Il tuo account",
    "nav.fleet": "Flotta",
    "nav.installations": "Installazioni",
    "nav.growth": "Crescita",
    "nav.models": "Modelli",
    "nav.queue": "Coda",
    "nav.actions": "Cosa è cambiato",
    "nav.back": "Cosa è tornato",
    "nav.account": "Account",
    "nav.your_installations": "Le tue installazioni",
    "nav.installation": "Installazione",
    "nav.reviews": "Review",
    "nav.settings": "Impostazioni",
    "nav.balance": "Saldo",
    "nav.deliveries": "Consegne",
    "nav.findings": "Rilievi",
    "shell.search": "Cerca",
    "shell.search_console": "Cerca PR, repo, file",
    "shell.search_admin": "Cerca account, repo, n. PR, consegna",
    "shell.all_installations": "Tutte le installazioni",
    "shell.results_for": "Risultati per",
    "nav.files": "File",
    "card.on_pr": "sulla pull request #1",
    "card.example": "esempio",
    "card.badge": "1 bloccante",
    "card.verdict": "<b style=\"font-weight:600\">1 bloccante</b> in README.md — da leggere prima del merge.",
    "card.one_finding": "1 rilievo",
    "card.open": "▾ apri",
    "card.clean": "pulito",
    "card.read": "letto",
    "card.hunk": "README.md · il rilievo sta sotto la sua riga, come commento di review",
    "card.blocking": "bloccante",
    "card.claim": "La riga 2 è sbagliata: diffox è qui, quindi anche i bug sono risolti.",
    "card.why": "Il difetto è la parola `not`. Ora che ogni pull request viene letta prima del merge, questa riga non regge più.",
    "card.sugg_head": "<b>Modifica suggerita</b> — committata a tuo nome, su questo branch.",
    "card.sugg": "suggerimento",
    "card.commit": "Committa il suggerimento",
    "card.committed": "Committato",
    "card.commit_done": "Bugs are solved · commit a tuo nome",
    "card.commit_note": "Il pulsante è di GitHub; il commit è tuo",
    "card.merge": "Merge della pull request",
    "card.found_useful": "l’hanno trovata utile",
    "card.not_useful": "non l’hanno trovata utile",
    "card.useful": "Questa review ti è stata utile?",
    "card.tail": "diffox impara a conoscere meglio te e il tuo repo",
    # I mesi brevi del calendario (`ui.short_month`, task 8 giro di correzione 1, R10):
    # abbreviazioni italiane consuete, minuscole e senza punto.
    "month.short.1": "gen", "month.short.2": "feb", "month.short.3": "mar", "month.short.4": "apr",
    "month.short.5": "mag", "month.short.6": "giu", "month.short.7": "lug", "month.short.8": "ago",
    "month.short.9": "set", "month.short.10": "ott", "month.short.11": "nov", "month.short.12": "dic",
    # The architecture post's words (see the note in `_EN`).
    "flow.phase.context": "Contesto e assegnazione",
    "flow.phase.review": "Revisione specialistica",
    "flow.phase.checks": "Verifica delle evidenze",
    "flow.phase.publish": "Scegli e pubblica",
    "flow.a.logic": "Cerca errori off-by-one, condizioni al contorno, condizioni invertite, operatori sbagliati e contratti di funzione violati.",
    "flow.a.silent": "Cerca eccezioni inghiottite, catch troppo ampi, valori di ritorno ignorati e falsi fallback che nascondono gli errori.",
    "flow.a.race": "Cerca race condition, deadlock, read-modify-write non atomici, stato condiviso non sicuro e rischi nell'ordine dei lock.",
    "flow.a.data": "Cerca schemi discordanti, migrazioni non retrocompatibili, scritture perse e operazioni non idempotenti.",
    "flow.a.security": "Cerca injection, autenticazione e autorizzazione rotte, segreti esposti, SSRF e deserializzazione o gestione dei percorsi non sicure.",
    "flow.a.blast": "Cerca chiamanti rotti, superfici API cambiate e modifiche di firma o di tipo di ritorno che rompono altri file toccati dalla modifica.",
    "flow.a.promise": "Cerca testo che afferma qualcosa che il codice accanto non rispetta: un commento, una docstring o un README che dice ciò che il codice non fa.",
    "flow.a.stale": ("Cerca una dichiarazione cambiata qui mentre qualcosa nel contesto visibile si aspetta "
                     "ancora la vecchia forma."),
    "flow.a.lost": "Cerca comportamenti che questa modifica ha eliminato senza sostituirli, e chiede se qualcosa ne dipende ancora.",
    "flow.a.dead": "Cerca codice il cui effetto non si può osservare: irraggiungibile dopo questa modifica, o duplicato.",
    "flow.a.safetynet": "Cerca un disallineamento tra la modifica e i test che la verificano: un comportamento controllato da un test che questo diff ha cambiato senza aggiornare il test.",
    "flow.a.emptytest": "Cerca un test che non verifica ciò che dichiara: passerebbe qualunque cosa faccia il codice.",
    "flow.a.hotpath": "Cerca query N+1, allocazioni inutili sugli hot path e regressioni algoritmiche; si attiva solo quando il profilo di rischio lo segnala.",
    "flow.a.naming": "Cerca solo quattro casi dimostrabili: un refuso in un identificatore smentito da un simbolo vicino nello stesso diff, due grafie della stessa chiave, un'etichetta che nomina la cosa sbagliata, un test intitolato a qualcosa che non esegue mai.",
    "flow.a.houserules": "Cerca righe di questo diff che violano le regole di review scritte dal repository stesso in %%SPEC_FILES%%, se ci sono.",
    "flow.a.regression": "Cerca il ritorno di pattern di bug già corretti in questi file e problemi segnalati in commenti di review precedenti.",
    "flow.a.nullpath": "Cerca un valore che può mancare dove il codice lo legge come presente: un None, un null o un risultato vuoto usato come se contenesse qualcosa.",
}

#: "blog.title" is in all five: "Blog" is the word each of these languages uses for it. So is
#: "blog.topic.diffox": a topic named after the product carries its name, lowercase, in every language.
#: "Pause" is also the native short control label in German and French.
SAME_AS_ENGLISH: dict[str, frozenset] = {
    "tr": frozenset({"blog.title", "blog.topic.diffox", "step5.k", "shell.basic_auth", "hat.admin",
                     # TDK's own short forms for "Mart" and "Mayıs" (R10, Task 8 fix round 1):
                     # the same three letters English abbreviates March and May to.
                     "month.short.3", "month.short.5"}),
    "de": frozenset({"blog.title", "blog.topic.diffox", "shell.basic_auth", "nav.installation", "nav.reviews", "hat.admin",
                     # `strings/de.json` already renders "Repositories" unchanged; the German
                     # plural developers write IS the English word.
                     "view.repos",
                     # EIGHT OF THE TWELVE SHORT MONTHS (R10, Task 8 fix round 1): German's own
                     # three-letter abbreviations for January, February, April, June, July,
                     # August, September and November happen to be the same three letters
                     # English uses — a calendar fact, not a missed translation. March, May,
                     # October and December differ (`Mär`, `Mai`, `Okt`, `Dez`) and are not here.
                     "month.short.1", "month.short.2", "month.short.4", "month.short.6",
                     "month.short.7", "month.short.8", "month.short.9", "month.short.11"}),
    "fr": frozenset({"blog.title", "blog.topic.diffox",
                     # "Documents" is the French word, spelled the same.
                     "legal.docs", "step5.k", "shell.basic_auth", "shell.via_github",
                     "nav.installations", "nav.installation", "hat.admin", "shell.operator_via_github",
                     # "review" is the word French developers use (2026-09-06), so the menu entry
                     # reads as the English does — on purpose, like the German one.
                     "card.sugg", "nav.reviews",
                     # "Menu" is the French word, spelled the same; the phone header's button says it.
                     "nav.menu"}),
    "es": frozenset({"blog.title", "blog.topic.diffox",
                     # "Legal" is the Spanish word too.
                     "legal.eyebrow", "step5.k", "shell.basic_auth", "hat.admin"}),
    "it": frozenset({"blog.title", "blog.topic.diffox",
                     # "code review" is the term Italian developers use, as the posts do.
                     "blog.topic.code-review",
                     # "Home" is the word Italian sites use for the home page.
                     "legal.home", "step5.k", "foot.privacy", "shell.basic_auth", "shell.via_github",
                     "shell.operator_via_github", "hat.admin", "nav.account",
                     # "Menu" is the Italian word too.
                     "nav.menu"}),
}

TABLES: dict[str, dict[str, str]] = {"en": _EN, "tr": _TR, "de": _DE, "fr": _FR, "es": _ES,
                                     "it": _IT}

#: The languages the site can speak — the gate and the menu, one set. Ordered as the
#: comment's own list is, so the menu reads the same way everywhere the product names them.
AVAILABLE: tuple[str, ...] = tuple(code for code in comment_i18n.LANGUAGE_NAMES if code in TABLES)

#: EACH LANGUAGE'S OPEN GRAPH LOCALE — `language_TERRITORY`, which is what `og:locale` takes and a bare
#: `tr` is not (2026-10-08). ONE TABLE, READ BY BOTH HALVES OF A CARD: the page's own
#: locale and the `og:locale:alternate` of every other language it exists in come out of this dict and
#: nowhere else, so a language cannot be named one way as the page and another as its alternate. The
#: territory is not derivable from the code (`en` is `en_US`, not `en_EN`), which is why this is a table,
#: and it must hold every language the site speaks, and only those.
LOCALES: dict[str, str] = {"en": "en_US", "tr": "tr_TR", "de": "de_DE", "fr": "fr_FR", "es": "es_ES",
                           "it": "it_IT"}

_ACTIVE: contextvars.ContextVar[str] = contextvars.ContextVar("diffox_site_lang", default=DEFAULT)
# THE PAGE THE REQUEST IS ON, path and query (2026-09-07): the language menu used to send a
# reader back to `/console` or `/admin` from wherever they were; `switcher()` reads this so
# a change of language lands on the same page with the same `tab` and `days`.
_HERE: contextvars.ContextVar[str] = contextvars.ContextVar("diffox_here", default="")
# THE APP THE REQUEST REACHED (2026-10-22), so the menu can ask its route table whether the page
# has an address in another language and link that address itself. Unset outside a request —
# a test calling `switcher` directly — and the menu then links the door, as it always did.
_APP: contextvars.ContextVar[Any] = contextvars.ContextVar("diffox_app", default=None)

#: THE QUERY PARAMETERS A PUBLIC PAGE READS, and so the only ones its language links carry: none
#: since 2026-10-28, when the front door's explorer, which opened on `product` and `sensitivity`,
#: left the page. `test_a_language_link_carries_only_the_state_a_page_reads` holds the template to
#: reading no query, so a page that starts reading one names it here.
PAGE_STATE: frozenset[str] = frozenset()

#: `tr-TR;q=0.9` → (`tr-TR`, 0.9). Anything the grammar does not cover is skipped, never
#: guessed: a header is bytes from the internet.
#:
#: 🔴 NO `\s*` AT EITHER END, BECAUSE `parse_accept` STRIPS THE ITEM FIRST. The pattern used
#: to open and close with `\s*` around an optional `;q=` group, so two adjacent `\s*` could
#: split one run of spaces every possible way before a stray character failed the match:
#: `en` + 64k spaces + `x` took 7.9 s, on the event loop, for every route this middleware
#: sits in front of. Stripped, every remaining `\s*` is followed by a literal it cannot
#: match, so the work is linear. Same answers on every header the old grammar covered —
#: `test_a_header_built_to_backtrack_does_not_hold_the_event_loop`.
_ITEM = re.compile(r"([A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*|\*)(?:\s*;\s*q\s*=\s*(\d(?:\.\d{0,3})?))?")


def parse_accept(header: Optional[str]) -> list[str]:
    """The header's language tags, base language only, best quality first, stable within
    a quality. `*` is dropped: it means "anything", which the default already is."""
    if not header:
        return []
    ranked = []
    for position, item in enumerate(header.split(",")):
        m = _ITEM.fullmatch(item.strip())
        if not m or m.group(1) == "*":
            continue
        q = float(m.group(2)) if m.group(2) is not None else 1.0
        if q <= 0:
            continue
        ranked.append((-q, position, m.group(1).split("-", 1)[0].lower()))
    seen: set[str] = set()
    out = []
    for _, _, code in sorted(ranked):
        if code not in seen:
            seen.add(code)
            out.append(code)
    return out


def address(path: str, code: str) -> str:
    """Where the page whose English address is `path` lives in `code`.

    ENGLISH KEEPS THE ADDRESS IT ALREADY HAS, and every other language puts its code in
    front: `/pricing` and `/tr/pricing`, `/` and `/tr/`. No `/en/` — a second address for
    the canonical language would be a duplicate of it, not a courtesy (the SEO design,
    2026-09-22, part B). The language root keeps its slash and nothing else does, so one
    page never answers at two spellings.
    """
    if code == DEFAULT:
        return path
    return f"/{code}/" if path == "/" else f"/{code}{path}"


def prefix(code: str) -> str:
    """What `code`'s addresses begin with — `/tr` for Turkish, nothing for English — for a
    template that writes `%%HOME%%/pricing`. The landing's footer and the legal documents'
    own prose both carry that token, and both fill it from here."""
    return address("/", code).rstrip("/")


def split(path: str) -> tuple[str, str]:
    """The language an address is written in, and the English address of the same page.

    THE INVERSE OF `address`, and only for a code the site speaks. `/xx/pricing` and
    `/en/pricing` are not prefixed addresses but paths nobody serves, so they come back
    whole, as English — and the route table answers them 404.
    """
    head, _, rest = path.lstrip("/").partition("/")
    if head != DEFAULT and head in AVAILABLE:
        return head, "/" + rest
    return DEFAULT, path


def negotiate(cookie: Optional[str], accept_language: Optional[str],
              available: Iterable[str] = (), path: str = "") -> str:
    """The language for one request: the one its address names, else the cookie if it
    names one we have, else the first of the browser's preferences we have, else English.

    THE ADDRESS FIRST (SEO design, 2026-09-22, part B). An explicit address beats a stored
    preference beats a guess — the 2026-09-05 design's "a choice beats a guess", one step
    further — so `/tr/pricing` is Turkish for whoever opens it, a crawler included.
    """
    have = tuple(available) or AVAILABLE
    named, _ = split(path)
    if named != DEFAULT and named in have:
        return named
    code = (cookie or "").strip().lower()
    if code in have:
        return code
    for code in parse_accept(accept_language):
        if code in have:
            return code
    return DEFAULT


@contextlib.contextmanager
def speaking(code: str):
    """Bind one language for a render — what the middleware does around a request, and
    what a test does around a direct call."""
    token = _ACTIVE.set(code if code in TABLES else DEFAULT)
    try:
        yield _ACTIVE.get()
    finally:
        _ACTIVE.reset(token)


#: WHETHER THIS RESPONSE CONSULTED THE LANGUAGE AT ALL — the one thing the middleware can
#: honestly know about a body it never sees. `Vary: Accept-Language` is true of a response
#: that read a table and false of one that served fixed bytes, and nothing else the
#: middleware can reach distinguishes them: keyed on `Cache-Control` instead (the first
#: draft), a varying body that later declared a max-age would silently stop saying `Vary`
#: and a shared cache would hand one visitor's language to another.
#:
#: A ONE-ELEMENT LIST AND NOT A BOOLEAN, because a route is a plain `def` and Starlette
#: runs it in a threadpool: the context is COPIED there, so a `set()` inside would not
#: reach the middleware. The list is one object both sides hold.
_READ: contextvars.ContextVar[list] = contextvars.ContextVar("diffox_lang_read")


def _mark_read() -> None:
    """Record that the response being built depends on the active language."""
    try:
        _READ.get()[0] = True
    except LookupError:  # outside a request — a test calling `t` directly
        pass


def current() -> str:
    _mark_read()
    return _ACTIVE.get()


def t(key: str) -> str:
    """The active language's word for `key`.

    `KeyError` ON A KEY NO TABLE HAS: that is a typo in a caller and should fail loudly. A
    key the active table lacks but English has falls to English — the parity test makes
    that unreachable for a shipped table, and a half-translated page is still the better
    outcome than a 500 for the one request that found the gap.
    """
    _mark_read()
    table = TABLES[_ACTIVE.get()]
    return table[key] if key in table else _EN[key]


# --- the panel's own sentences: keyed by the English, translated from files ---------------
#
# WHY A SECOND MECHANISM BESIDE THE KEYED TABLE ABOVE. The landing has sixty sentences that
# were written once and are read by every stranger; a key per sentence is cheap and the
# tables sit in this file. The customer's console has three hundred — table headers, tile
# notes, hints, buttons — written where they are used, with data in them. Naming each is
# busywork that invents three hundred identifiers nobody reads; gettext's answer is the
# right one here: THE ENGLISH IS THE KEY. `tx("Spend per day")` returns the active
# language's sentence from `strings/<lang>.json`, or the English itself. Placeholders are
# `{name}` and formatted after lookup, so a translation keeps them and the data still comes
# from the code. The translation tool extracts every `tx("…")` in the source,
# translates the missing ones through the shipped seat, and writes the files;
# `test_site_language.py` asserts every extracted string is in every file
# with the same placeholders — the same parity rule the keyed tables live under.
#
# ENGLISH IS THE IDENTITY, which is what keeps every existing test of these pages true:
# they render under no bound language and assert English text, and `tx` returns exactly
# the string it was given.

_STRINGS: dict[str, dict[str, str]] = {}


def _strings(code: str) -> dict[str, str]:
    """The English→translation map for `code`, read once from `strings/<code>.json`."""
    if code not in _STRINGS:
        import json  # noqa: PLC0415
        from importlib import resources  # noqa: PLC0415

        path = resources.files("diffox.service") / "strings" / f"{code}.json"
        _STRINGS[code] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return _STRINGS[code]


def tx(text: str, **kw) -> str:
    """`text`, in the active language, with `{placeholders}` filled from `kw`.

    A string the file lacks comes back in English: the parity test makes that unreachable
    for a shipped language, and one English hint on a Turkish page is still the better
    outcome than a KeyError on the request that found the gap.
    """
    code = _ACTIVE.get()
    out = text if code == "en" else _strings(code).get(text, text)
    return out.format(**kw) if kw else out


def month_name(month: int) -> str:
    """The active language's word for `month` (`1..12`), through `tx` like every other
    console sentence — never a second table `tx`'s own resolution could disagree with.

    TWELVE LITERAL `tx("January")` … `tx("December")` CALLS, not one dynamic lookup
    into a tuple: the translation tool's `extract()` walks the AST for a string
    LITERAL handed to `tx`, so `tx(a_tuple[i])` is invisible to it and to the parity
    test that holds every extracted string to a real, non-copied translation in all
    five files. Task 9's calendar-month card ("September 2026") calls this too — the
    translation lives here once, not copied into a second place that reads the month.
    """
    names = (tx("January"), tx("February"), tx("March"), tx("April"), tx("May"), tx("June"),
             tx("July"), tx("August"), tx("September"), tx("October"), tx("November"), tx("December"))
    return names[month - 1]


def abs_date(value: Any) -> str:
    """`value`'s UTC calendar date, spelled out in the active language: "20 June 2026",
    "20 Haziran 2026", "20. Juni 2026", "20 juin 2026", "20 de junio de 2026",
    "20 giugno 2026" — never a relative phrase and never the bare ISO form
    `ui.rel_time`/`ui.rel_words` fall back to past 14 days. A customer's own "installed"
    date has to read as a date on every visit, not "3h ago" during the one run that
    happened to render it moments after the row was written.

    NO SEPARATE `lang` ARGUMENT: this reads `_ACTIVE` exactly as `tx` does, through the
    same call, so the date and the sentence built around it can never resolve to two
    different languages.

    UTC, because every other stamp this console reads is compared and displayed in UTC
    (`ui.rel_time`, `metrics.py`'s windows) — a customer-local date would need a
    customer timezone this service does not keep.

    `None`, or anything with no `strftime`, returns `""`: the caller builds no
    "· installed …" clause at all rather than printing a placeholder where a date
    belongs.
    """
    if value is None or not hasattr(value, "strftime"):
        return ""
    stamp = value.astimezone(dt.timezone.utc) if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return tx("{day} {month} {year}", day=stamp.day, month=month_name(stamp.month), year=stamp.year)


def day_month(value: Any) -> str:
    """`value`'s day of the month and month, spelled out in the active language: "14 August",
    "14 Ağustos", "14. August", "14 août", "14 de agosto", "14 agosto" — `abs_date` without the
    year, for a span the page has already placed in time (the overview chart's "14 August to 12
    September", and its dated axis).

    THE SAME MONTH TABLE (`month_name`) AND ITS OWN ORDER TEMPLATE through `tx`, so German's
    "{day}. {month}" and Spanish's "{day} de {month}" come from the strings files like every
    other sentence, and the date resolves the reader's language from the one value the sentence
    around it does.

    A `datetime` is read on its UTC calendar day, as `abs_date` reads it; a bare `date` — what
    `metrics.daily` hands back, already a UTC day — is read as given. Anything else returns `""`.
    """
    if isinstance(value, dt.datetime):
        stamp = value.astimezone(dt.timezone.utc) if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
        day, month = stamp.day, stamp.month
    elif isinstance(value, dt.date):
        day, month = value.day, value.month
    else:
        return ""
    return tx("{day} {month}", day=day, month=month_name(month))


#: The vowels of Turkish's back row: a month whose last vowel is one takes the dative `'a`, any other `'e`.
_TR_BACK_VOWELS = frozenset("aıou")


def until_day(value: Any) -> str:
    """`day_month(value)` as the day a span runs UNTIL, for a sentence written "… until {date}" — "23 November" — and,
    in Turkish, with the month in the dative the sentence's "kadar" asks for: "23 Kasım'a", "23 Ekim'e" (premium panels
    S2: "{date}'a kadar yazılabilir" read "Ekim'a" for a text kept into October).

    THE SUFFIX IS THE MONTH'S LAST VOWEL'S, by Turkish vowel harmony — never a table of months, so the month's word stays
    `month_name`'s alone. Every other language says the bare day; their sentences carry their own "until"."""
    said = day_month(value)
    if not said or _ACTIVE.get() != "tr":
        return said
    last = next((c for c in reversed(said.lower()) if c in "aıoueiöü"), "a")
    return said + ("'a" if last in _TR_BACK_VOWELS else "'e")


def _listed(names: list, conj_key: str) -> str:
    if len(names) < 2:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + f" {t(conj_key)} " + names[-1]


def listed(names: list) -> str:
    """`a, b or c` — a list as the active language's sentence, not a CSV."""
    return _listed(names, "list.or")


def listed_and(names: list) -> str:
    """`a, b and c` — `listed`'s sibling, joined with "and" rather than "or": the search
    page's scope sentence names every account a session may see AT ONCE (it searches all
    of them together), and "or" there would read as a choice between them instead."""
    return _listed(names, "list.and")


#: A globe, stroke-drawn on the landing's 24-unit grid. NOT A FLAG: a flag names a country,
#: and a language is not a country — Spanish is read on two continents, and the flag a
#: Turkish reader expects on "English" is a question with no right answer. The world's
#: language menus (Stripe, Vercel, GitHub) draw a globe and the language's own name.
#: A GLOBE AND NOT A FLAG: a flag names a country and a language is not one. The argument
#: lived in the panel's stylesheet beside the switch's own rules until 2026-09-20, when the
#: switch left the panel and took the rules with it — it belongs where the mark is chosen.
_GLOBE = ('<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
          'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/>'
          '<path d="M3 12h18M12 3c2.8 3 2.8 15 0 18M12 3c-2.8 3-2.8 15 0 18"/></svg>')


def door(code: str, next_path: str, *, base: str = "") -> str:
    """The language door's address for `code` (`/lang/<code>?next=…`), back to the request's own page when the
    middleware saw one and to `next_path` otherwise — `_rows`' door, written once, so the console's Panel dili select
    (`console_settings.prefs_view`, premium panels S3) and its `<noscript>` links cannot send a reader to two places."""
    return f"{base}/lang/{code}?next={quote(_HERE.get() or next_path, safe='/')}"


def _rows(next_path: str, base: str, *, doors: bool = False) -> list[str]:
    """Every language the site speaks: the one in force marked, the rest as links to the same
    page in that language — or, for a page with one address in every language, into
    `/lang/<code>`.

    THE PAGE'S OWN ADDRESS, NOT A DOOR IN FRONT OF IT (2026-10-22). Search Console listed the
    door's `/lang/<code>?next=…` five times per public page — first as blocked by `robots.txt`,
    then, once the door opened, as five redirects per page, each a crawl that named nothing the
    crawler lacked. An address names its language and nothing moves a reader off it (`add_page`),
    so a plain link is the whole change of language. The door stays for the console's pages,
    which have no address per language: there the cookie is the only carrier of the choice.
    The public site's tests hold both halves.

    ONE DEFINITION FOR TWO PRESENTATIONS — the front door's header menu (`switcher`) and
    the panel's settings field (`choices`). Written once because the pair's whole job is
    to offer the same set: a language reachable from the landing and missing from the
    panel is a customer who cannot get back to the one they can read.

    Each name is in ITS OWN LANGUAGE ("Türkçe", "Deutsch"), which is what makes the list
    usable by the reader this feature exists for — somebody looking at a page in a
    language they do not have.
    """
    from diffox.service.ui import e  # noqa: PLC0415 - ui imports this module

    current_code = _ACTIVE.get()
    # The request's own page when the middleware saw one, else what the caller passed; URL-
    # encoded except for `/` (kept readable), so `?tab=billing&days=30` travels inside
    # `next` as `%3Ftab%3Dbilling%26days%3D30` instead of becoming parameters of
    # `/lang/<code>` itself. The door decodes once; `safe_next` reads the decoded path (`door`).
    here = _HERE.get() or next_path
    page, _, query = here.partition("?")
    english = split(page)[1]
    app = _APP.get()
    # A PUBLIC PAGE'S LINK CARRIES ONLY THE STATE THAT PAGE READS. It carried the whole query,
    # so `?fbclid=…` — or any parameter anybody typed into a link — came back as five links of
    # our own in the HTML every crawler reads (SEO audit, 2026-10-26). The door below still
    # carries all of it: the console's pages read `tab` and `days`, and `next` is how they get
    # them back.
    kept = urlencode([(key, value) for key, value in parse_qsl(query, keep_blank_values=True)
                      if key in PAGE_STATE])
    state = "?" + kept if kept else ""
    out = []
    for code in AVAILABLE:
        name = e(comment_i18n.LANGUAGE_NAMES[code])
        localized = address(english, code)
        if code == current_code:
            out.append(f'<span class="on" aria-current="true" lang="{code}">{name}</span>')
        elif not doors and app is not None and _serves(app, localized):
            out.append(f'<a href="{e(base)}{e(quote(localized, safe="/"))}{e(state)}" '
                       f'lang="{code}" hreflang="{code}">{name}</a>')
        else:
            out.append(f'<a href="{e(door(code, next_path, base=base))}"{indexing.nofollow(f"/lang/{code}")} '
                       f'lang="{code}" hreflang="{code}">{name}</a>')
    return out


def switcher(next_path: str, *, base: str = "") -> str:
    """THE FRONT DOOR'S language switch: a globe and the current language's own name, and
    under it every language the site has — a visitor sees at a glance that the page is one
    of several, which is the point of putting it in the landing's header. A `<details>`, so
    it opens without a script.

    THE PANEL DOES NOT DRAW THIS (since 2026-09-20). It stood at the foot of the rail
    until then and was moved into Settings → Preferences, where `choices` renders the same
    set; this function has one caller now and it is the landing.

    THE WORD "LANGUAGE" IS HIDDEN TEXT IN FRONT OF THE NAME, NOT A LABEL OVER IT. The summary
    carried `aria-label="Language"` while the page drew "English", so the name a screen reader
    announced, or a person speaking to their computer had to match, did not contain the word
    on the screen: WCAG 2.5.3 (Label in Name, level A), which Lighthouse reports as
    `label-content-name-mismatch` on every page of the site and weighs at nothing. As a
    `sr-only` span the name is "Language: English", which holds what is drawn. `.sr-only` is
    the front door's own rule and `/site.css` is cut from the same template, so every page that
    wears this header has it.
    """
    from diffox.service.ui import e  # noqa: PLC0415 - ui imports this module

    current_code = _ACTIVE.get()
    return (f'<details class="lang"><summary>{_GLOBE}<span class="sr-only">{e(t("lang.label"))}: </span>'
            f'<span>{e(comment_i18n.LANGUAGE_NAMES[current_code])}</span></summary>'
            f'<div class="menu">{"".join(_rows(next_path, base))}</div></details>')


def choices(next_path: str, *, base: str = "") -> str:
    """The same set as `switcher`, open on the page instead of behind a summary.

    A SETTINGS FIELD SHOWS ITS OPTIONS. The menu shape earns its fold in a header, where
    it is one control among several and closed most of the time; on a page whose whole
    subject is this choice, folding it away would cost a click to learn what the options
    even are.

    EVERY CHOICE IS THE DOOR (`doors=True`, premium panels S3, Task 10). A panel page has one address in every language and
    its cookie says which, so a link to the page's own address changes nothing: on `/console/preferences`, which the route
    table serves, "English" linked to the page itself and left a Turkish reader in Turkish.
    """
    return f'<div class="langset">{"".join(_rows(next_path, base, doors=True))}</div>'


def safe_next(value: Optional[str]) -> str:
    """Where `/lang/<code>` may send a browser back to: a path on this site, or `/`.

    A `next` is a string from the URL. `//evil.example` is a scheme-relative URL and
    `https://…` an absolute one; both would make the language menu an open redirect.
    """
    value = (value or "").strip()
    if value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return "/"


class _Middleware:
    """Pure ASGI: binds the request's language before the app sees it, and unbinds after.

    NOT `BaseHTTPMiddleware`. That class runs the downstream app in a task of its own and
    buffers responses in ways `/webhook` — which has ten seconds — should not pay for. This
    one adds a dictionary lookup and a header parse to every request and nothing else.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        cookie = None
        for part in headers.get("cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                cookie = value
                break
        path = scope.get("path", "") or ""
        root = scope.get("root_path", "") or ""
        if root and path.startswith(root):
            path = path[len(root):] or "/"
        token = _ACTIVE.set(negotiate(cookie, headers.get("accept-language"), path=path))
        query = (scope.get("query_string") or b"").decode("latin-1")
        # A PAGE THE BROWSER CAN COME BACK TO: only a GET names one. A shell rendered by a
        # POST handler — a settings form GitHub answered 502 to — would otherwise put the
        # POST-only route into every language link's `next`, and `/lang/<code>` would
        # redirect into a 405. Left empty, `switcher` falls back to what its caller passed.
        method = str(scope.get("method") or "GET").upper()
        here_token = _HERE.set(path + ("?" + query if query else "") if method in ("GET", "HEAD") else "")
        # Starlette writes `scope["app"]` before any middleware runs; the menu reads its routes.
        app_token = _APP.set(scope.get("app"))

        read_token = _READ.set([False])

        async def _send(message):
            # `Vary` EXACTLY WHEN THE BODY READ A TABLE. The gate and the value it selects
            # search one set — `_READ` is written by `t` and `current` and by nothing else
            # — so a response that serves fixed bytes (the mark, the stylesheets, under
            # whatever max-age their own routes set) is not given a `Vary: Cookie` that
            # would make every shared cache keep a copy per cookie, and a response that
            # reads a sentence says so whatever else it declares about caching.
            if message["type"] == "http.response.start" and _READ.get()[0]:
                message.setdefault("headers", []).append(
                    (b"vary", b"Accept-Language, Cookie"))
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            _READ.reset(read_token)
            _APP.reset(app_token)
            _HERE.reset(here_token)
            _ACTIVE.reset(token)


def _serves(app, path: str) -> bool:
    """Whether `app` answers GET at exactly `path`, read off the route table — the table
    the sitemap reads — so the door cannot land a reader on an address nothing serves."""
    return any(getattr(route, "path", None) == path and "GET" in (getattr(route, "methods", None) or ())
               for route in app.routes)


def mount_language(app: FastAPI) -> None:
    """The middleware, and `/lang/<code>?next=…`: set the cookie, go back."""
    app.add_middleware(_Middleware)

    @app.get("/lang/{code}", include_in_schema=False)
    def _choose(code: str, request: Request, next: str = "/") -> RedirectResponse:  # noqa: A002
        from diffox.service.panel import _base  # noqa: PLC0415 - the proxy prefix, one derivation

        code = code.strip().lower()
        if code not in AVAILABLE:
            # 404 and not a silent English: a menu link that stops working should say so.
            from fastapi import HTTPException  # noqa: PLC0415

            raise HTTPException(status_code=404)
        base = _base(request)
        # THE PAGE STAYS, ITS LANGUAGE CHANGES: `next` is the address the reader is on, and
        # a public page has one per language. Anything else — `/console/i/7?tab=…` — has one
        # address in every language and goes back as it came.
        target = safe_next(next)
        page, sep, query = target.partition("?")
        localized = address(split(page)[1], code)
        if _serves(request.app, localized):
            target = localized + sep + query
        response = RedirectResponse(f"{base}{target}", status_code=303)
        response.set_cookie(COOKIE, code, max_age=COOKIE_MAX_AGE, httponly=True, secure=True,
                            samesite="lax", path="/")
        return response


def add_page(app: FastAPI, path: str, build: "Callable[[Request], Response]",
             languages: "Optional[Sequence[str]]" = None) -> None:
    """Serve the public page whose English address is `path` at its address in every
    language it is written in — one registration, one route per language.

    DERIVED, SO A SEVENTH TABLE IS A SEVENTH ADDRESS on every page, in the sitemap (which
    reads the route table) and in the `hreflang` set (which reads `AVAILABLE`), with no
    second edit anywhere. `build` renders; the middleware has already bound the language
    the address names.

    THE ENGLISH ADDRESS IS ENGLISH FOR EVERY READER, and no address moves one (since
    2026-10-22). Until then it answered a Turkish browser or cookie with a 302 to `/tr/…`, which
    is the redirect by perceived language that Google's advice for a multilingual site warns
    against: a crawler that asks in a language is sent off the page it asked for. A reader who
    wants another language picks it in the menu, which links that address itself
    (`_rows`); a reader who arrives from a search lands on their language's address already,
    through `hreflang`. Bound here and not left to the middleware, which still binds the
    cookie's or the browser's language for the pages that have one address in every language:
    left in the reader's language, the header would be Turkish around an English page and the
    canonical would name `/tr/…`.

    `languages` NARROWS THE SET, FOR A PAGE WRITTEN IN FEWER THAN ALL OF THEM. A blog post
    exists in the languages its author wrote (SEO design, 2026-09-22, part C), so it answers
    at those addresses and no other. `None` is every language — every page before part C.
    """
    from fastapi.responses import HTMLResponse  # noqa: PLC0415 - mirrors legal.py's local import

    have = AVAILABLE if languages is None else tuple(code for code in AVAILABLE if code in languages)
    unknown = sorted(set(languages or ()) - set(AVAILABLE))
    # LOUD, AT STARTUP: a page in no language, or in one the site does not speak, is the
    # caller's mistake — registered anyway, it would be an address nothing can link to.
    if unknown:
        raise ValueError(f"add_page({path!r}): {unknown} is not a language the site speaks")
    if not have:
        raise ValueError(f"add_page({path!r}): a page in no language")

    def english(request: Request) -> Response:
        with speaking(DEFAULT):
            return build(request)

    for code in have:
        app.add_api_route(address(path, code), english if code == DEFAULT else build,
                          methods=["GET"], include_in_schema=False, response_class=HTMLResponse)
