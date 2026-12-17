"""Model maliyetleri (`/admin/models`) and Çağrılar (`/admin/models?view=calls`), the operator's cost by model and by call, and `model_word` (premium panels S5, Tasks 9 and 10).

A LEAF MODULE: it imports none of `ui`, `console`, `panel`, so a page body is a pure renderer of what the route read and handed over.

MODEL MALİYETLERİ READS THE CALL LEDGER (`llm_calls`) AND NEVER THE REVIEWS' BILL (decisions.md, map-models D1-D5). Its first
card is the calls' own sum, its second the same sum over the reviews that own a priced call (`metrics.models_usage`), its
third the last day split by model, its fourth the 14-day pace in place of a vendor balance nobody reads. A model is named in
words (`model_word`) and a stage in words (`price_words.call_stage_word`), the key on neither. A figure whose measurement is
absent is "—", never "$0,00": a ledger nobody could read draws every figure of it as a dash and says so in ONE notice.

ÇAĞRILAR IS AN AGGREGATE PAGE (no per-call list exists to inherit: nothing outside `metrics.py` reads an `llm_calls` row). Its
ledger half (four cards, the usage chart, the models, the providers, the calls that did not succeed, the top accounts) reads
`metrics.models_usage`; its two BILL sections read each review's own usage record (`metrics.cost_by_stage`, `metrics.models_mix`)
and are named as the reviews' bill — the two sums differ, so no table holds a row of each. The bill is another population: it
still draws when the ledger is unreadable.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional

from diffox.service import admin_account, admin_overview, admin_reviews, fmt, kit, metrics, price_words
from diffox.service.language import tx

#: The page's one window, in days: the overview's (spec §4.1 — a period control only where it changes the page).
MODELS_DAYS = admin_overview.OVERVIEW_DAYS

#: The page's route name: the `data-route` every rule of `admin-layout.css` is scoped to.
ROUTE = "operasyon-modeller"

#: The ids of the page's two sections: the second is where the old `?view=stages` bookmark lands.
MODEL_ID = "mod-h-model"
STAGE_ID = "mod-h-stage"

#: How many models the third card names before it sums the rest into "diğer".
LAST_DAY_NAMED = 2

_CLAUDE = re.compile(r"^claude-(opus|sonnet|haiku)-(\d+)(?:-(\d{1,2}))?$")


class ModelFacts(NamedTuple):
    """What the route read for Model maliyetleri, one connection, one ledger guard.

    `usage` is `metrics.models_usage` and `last_day` is `{"total": float|None, "by_model": [(model, spend, calls)]}`
    (`metrics.model_spend`'s last day beside `metrics.models_last_day`); `pace` is `{"per_day", "over_days"}`, the spend's
    own pace. `ledger_error` is the error's type name when the ledger could not be read —
    and then `usage`, `last_day` and `pace` are all `None`: one state, one set of dashes."""

    usage: Optional[dict]
    ledger_error: Optional[str]
    last_day: Optional[dict]
    pace: Optional[dict]


def model_word(model_id: Optional[str]) -> str:
    """A model in words: `claude-haiku-5-5` is "Haiku 5.5", `claude-sonnet-5` is "Sonnet 5"; any other id is printed as
    recorded (the caller escapes it), and none at all is "bilinmiyor". The id itself is on a tooltip only where a title is
    markup (Çağrılar' table): a `bar_list` title is text."""
    if not model_id:
        return tx("unknown model")
    found = _CLAUDE.match(model_id)
    if found is None:
        return model_id
    family, major, minor = found.groups()
    return f"{family.capitalize()} {major}" + (f".{minor}" if minor is not None else "")


def _money(value: Optional[float]) -> str:
    return fmt.usd(value)


def _calls_said(calls: int) -> str:
    return tx("1 call") if calls == 1 else tx("{n} calls", n=fmt.number(calls))


def _share_said(spend: Optional[float], total: float) -> Optional[str]:
    """"harcamanın %72'si" for a priced row, `None` for one with no price (it has no share, not a share of nothing)."""
    if spend is None or not total:
        return None
    return tx("{share} of the spend", share=fmt.possessive_percent(int(round(100 * spend / total))))


# --- the four cards ----------------------------------------------------------------------------------------------------------

def _last_day_sub(last_day: Optional[dict]) -> str:
    """The models of the last day in words (each part ONE unbreakable run: the word, its number and its amount are joined by
    no-break spaces, so a narrow card breaks between parts and never inside a model's name), the costliest `LAST_DAY_NAMED` and the rest as "diğer", each with its spend: the
    parts are the figure above them (all priced spends of `last_day["by_model"]`). A model none of whose calls carries a price
    has no amount to sum and is left out; a day with none priced has no split to give."""
    priced = [(model, spend) for model, spend, _calls in (last_day or {}).get("by_model", ()) if spend is not None]
    if not priced:
        return tx("no priced call")
    nb = admin_account.NBSP
    parts = [f"{model_word(model).replace(' ', nb)}{nb}{_money(spend)}" for model, spend in priced[:LAST_DAY_NAMED]]
    rest = priced[LAST_DAY_NAMED:]
    if rest:
        parts.append(f"{tx('other').replace(' ', nb)}{nb}{_money(sum(spend for _m, spend in rest))}")
    return " · ".join(parts)


def _daily_card(pace: Optional[dict]) -> str:
    """"Günlük harcama": the pace of the last `over_days` days over every priced call, and ONE POPULATION on the card: the line
    under the figure names the figure's own basis. THERE IS NO VENDOR BALANCE READER for Anthropic (D5), so the prototype's
    "Anthropic bakiyesi" is not invented; OpenRouter's, which the (i) once quoted, left with the signup credit's brake
    (cleanup 8b of the own-key program)."""
    over = metrics.RUNWAY_WINDOW_DAYS if pace is None else int(pace["over_days"])
    per_day = None if pace is None else pace["per_day"]
    if pace is None:
        sub = "—"
    elif per_day is None:
        sub = tx("no priced call")
    else:
        sub = tx("the average of the last {days} days", days=fmt.number(over))
    tip = tx("Based on the average of the last {days} days: {amount} a day. No Anthropic balance is read.",
             days=fmt.number(over), amount=_money(per_day))
    return kit.metric(tx("Daily spend"), _money(per_day), sub, info=(tip, tx("How is the daily spend calculated?")))


def metrics_row(f: ModelFacts) -> list[str]:
    """The four cards, each named for its population: the calls' own cost, that cost per review that owns a priced call, the
    last day split by model, the daily pace. A ledger nobody could read is four dashes."""
    now = None if f.usage is None else f.usage["now"]
    unread = "—"
    spend = kit.metric(
        tx("Model spend"), _money(now["spend"]) if now else "—", _calls_said(now["calls"]) if now else unread,
        info=(tx("The total in the model calls' own record; it is not the reviews' bill. A cache's storage fee is not written "
                 "to any call."), tx("What does this cost count?")))
    if now is None:
        per_review_sub = unread
    elif now["reviews"]:
        per_review_sub = tx("1 review") if now["reviews"] == 1 else tx("{n} reviews", n=fmt.number(now["reviews"]))
    else:
        per_review_sub = tx("no review with a priced call")
    per_review = kit.metric(
        tx("Per review"), _money(now["per_review"]) if now else "—", per_review_sub,
        info=(tx("The priced calls in the call ledger, divided by the reviews that have a priced call; every attempt "
                 "included. This is not the reviews' bill."), tx("How is the cost per review calculated?")))
    day = None if f.last_day is None else f.last_day["total"]
    last_day = kit.metric(tx("Last {hours} hours", hours=metrics.LAST_DAY_HOURS), _money(day),
                          unread if f.last_day is None else _last_day_sub(f.last_day))
    return [spend, per_review, last_day, _daily_card(f.pace)]


# --- the two lists -----------------------------------------------------------------------------------------------------------

def _bars(rows: list[tuple[str, Optional[float], int]], *, label: str) -> str:
    """A list card of bar rows `(title, spend, calls)`: each row's bar is its share of the PRICED total, its line says so and
    how many calls; a row nothing priced has a dash and no bar."""
    total = sum(spend for _t, spend, _c in rows if spend is not None)
    lines = []
    for title, spend, calls in rows:
        said = _share_said(spend, total)
        share = None if spend is None or not total else spend / total
        lines.append((title, " · ".join([*([said] if said else []), _calls_said(calls)]), share, _money(spend)))
    return kit.card(kit.bar_list(lines, label=label), kind="list")


def by_model_section(usage: dict, *, base: str) -> str:
    """"Modele göre": a row for every model the window's calls name, the costliest first and an unpriced one last. NO PRODUCT
    WORD: a model does not determine a product (`arms.READER_SEATS` runs every arm's reader stages on one Haiku), so
    Kârlılık's "Ürüne göre" is where products are split. The head link opens Çağrılar."""
    rows = [(model_word(model), spend, calls) for model, spend, calls, _tokens in usage["by_model"]]
    return kit.section(tx("By model"), _bars(rows, label=tx("Call cost by model")), id=MODEL_ID,
                       link=(tx("Calls"), f"{base}/admin/models?view=calls"))


def stage_groups(by_stage: list) -> list[tuple[str, Optional[float], int]]:
    """The ledger's `(stage, spend, calls)` rows folded into the bill's stages (`price_words.call_stage_group`), the costliest
    group first. A group whose rows are all unpriced stays `None`, never a zero, and sorts last."""
    folded: dict[str, list] = {}
    for stage, spend, calls in by_stage:
        group = folded.setdefault(price_words.call_stage_group(stage), [None, 0])
        if spend is not None:
            group[0] = (group[0] or 0.0) + spend
        group[1] += calls
    return sorted(((g, spend, calls) for g, (spend, calls) in folded.items()),
                  key=lambda r: (r[1] is None, -(r[1] or 0.0), r[0]))


def by_stage_section(usage: dict) -> str:
    """"Aşamaya göre": the ledger's stages folded into the bill's words (İnceleme, Çeviri, PR özeti başlıkları…, Bilinmeyen),
    never a stage key."""
    rows = [(price_words.call_stage_word(group), spend, calls) for group, spend, calls in stage_groups(usage["by_stage"])]
    return kit.section(tx("By stage"), _bars(rows, label=tx("Call cost by stage")), id=STAGE_ID)


# --- the notice and the page ---------------------------------------------------------------------------------------------------

def notice(ledger_error: Optional[str], unpriced: Optional[int]) -> str:
    """At most ONE notice: a ledger nobody could read (`bad`, naming the error — and nothing on the page is a zero), else the
    calls that recorded no cost over the page's days (`warn`, with its window). It takes the two values and not
    `ModelFacts`, so Çağrılar shares it."""
    if ledger_error:
        return kit.notice("bad", tx("<b>The call ledger could not be read.</b> {why} — nothing on this page is a zero.",
                                    why=kit.e(ledger_error)))
    if unpriced:
        days = fmt.number(MODELS_DAYS)
        return kit.notice("warn", kit.e(
            tx("In the last {days} days, 1 call recorded no cost: it is counted in the calls and left out of the costs on "
               "this page.", days=days) if unpriced == 1 else
            tx("In the last {days} days, {n} calls recorded no cost: they are counted in the calls and left out of the "
               "costs on this page.", days=days, n=fmt.number(unpriced))))
    return ""


def models_page(f: ModelFacts, *, base: str) -> str:
    """Model maliyetleri (`kit.page(ROUTE, …)`), top to bottom: the title and its lede, the one notice, the four cards, the
    models and the stages. A ledger nobody could read draws the dashes and the notice and no list; a window with no call at
    all, the cards and one empty sentence."""
    heading = kit.title_row(kit.h1(tx("Model costs")),
                            lede=tx("What was paid for model use in the last {days} days, by model and by stage.",
                                    days=fmt.number(MODELS_DAYS)))
    said = notice(f.ledger_error, None if f.usage is None else f.usage["now"]["unpriced"])
    body = ""
    if f.usage is not None:
        body = (by_model_section(f.usage, base=base) + by_stage_section(f.usage) if f.usage["now"]["calls"] else
                kit.card(kit.empty(tx("No model call in the last {days} days.", days=fmt.number(MODELS_DAYS)), icon="cpu")))
    return kit.page(ROUTE, heading + said + kit.metrics(metrics_row(f)) + body)


# --- Çağrılar --------------------------------------------------------------------------------------------------------------------

#: Çağrılar's route name, and the ids of its seven sections: the ledger's five, then the two that are the reviews' bill.
CALLS_ROUTE = "operasyon-cagrilar"
USAGE_ID, MODEL_TABLE_ID, PROVIDER_ID, FAILED_ID, ACCOUNT_ID = ("cag-h-usage", "cag-h-model", "cag-h-provider", "cag-h-failed",
                                                              "cag-h-account")
STAGE_BILL_ID, SEAT_ID = "cag-h-stage", "cag-h-seat"

#: How many models the chart names before it folds the rest into "diğer".
CHART_NAMED = 2
#: How many models first seen inside the window the usage card's foot names, the newest first.
FIRST_SEEN_NAMED = 3

#: Table widths (`kit.COL_WIDTHS` keys): the models, and the three two-measure tables.
MODEL_COLUMNS = ["", "96px", "120px", "144px", "96px"]
PAIR_COLUMNS = ["", "96px", "144px"]


class CallsFacts(NamedTuple):
    """What the route read for Çağrılar, one connection: `usage` is `metrics.models_usage` (`None` when the ledger could not be
    read, and then `ledger_error` is the error's type name), `stages` is `metrics.cost_by_stage` and `mix` `metrics.models_mix` —
    the reviews' bill, read from another table and kept whatever the ledger did."""

    usage: Optional[dict]
    ledger_error: Optional[str]
    stages: list
    mix: list


def tokens_said(n: Optional[int]) -> str:
    """A token count as an operator reads it: `12,3M`, `840k`, `—` for none recorded."""
    if n is None:
        return "—"
    if n >= 1_000_000:
        return fmt.number(n / 1e6, 1, grouped=False) + "M"
    return f"{n / 1e3:.0f}k" if n >= 10_000 else fmt.number(n)


def outcome_word(outcome: Optional[str]) -> str:
    """How a call ended, in words. One this build has no word for — a kind from a newer build after a rollback — is worded as
    exactly that and never printed as recorded."""
    words = {"error": tx("Errored"), "failed": tx("Failed"), "retried": tx("Retried"), "discarded": tx("Discarded"),
             "invalid": tx("Invalid reply")}
    return words[outcome] if outcome in words else tx("A result this version has no word for")


def _call_cards(usage: Optional[dict]) -> list[str]:
    """The four cards, each over the ledger's window: the calls' cost with a million tokens' price, the calls with their tokens,
    the cache's hit rate, the calls that recorded no cost. A ledger nobody could read is four dashes."""
    now = None if usage is None else usage["now"]
    days = fmt.number(MODELS_DAYS)
    dash = "—"
    cost = kit.metric(
        tx("Model spend"), _money(now["spend"]) if now else dash,
        tx("{usd} per 1M tokens", usd=_money(now["per_million"])) if now and now["per_million"] is not None else dash,
        info=(tx("The sum of the model calls' own cost over the last {days} days, from the call ledger; it is not the reviews' "
                 "bill. A cache's storage fee is not written to any call. The line under it is the cost of a million tokens, "
                 "over the calls that recorded a cost and both token counts.", days=days), tx("What does this cost count?")))
    calls = kit.metric(
        tx("Calls"), fmt.number(now["calls"]) if now else dash,
        tx("{n} tokens in total, over the calls that recorded them", n=tokens_said(now["tokens"])) if now and now["tokens"] is not None else dash,
        info=(tx("How many model calls the last {days} days hold, and the tokens they used, input and output, over the calls "
                 "that recorded both.", days=days), tx("What do these calls count?")))
    cache = kit.metric(
        tx("Cache hit rate"), fmt.percent(now["cache_hit"] * 100, 1) if now and now["cache_hit"] is not None else dash,
        tx("of the input that recorded a cache reading") if now and now["cache_hit"] is not None else dash,
        info=(tx("Of the input tokens of the last {days} days' calls that recorded a cache reading, the share the cache "
                 "answered.", days=days), tx("How is the cache hit rate calculated?")))
    unpriced = kit.metric(
        tx("Calls with no price"), fmt.number(now["unpriced"]) if now else dash, tx("Left out of the spend total") if now else dash,
        info=(tx("Calls of the last {days} days that recorded no cost: they are counted in the calls and left out of every cost "
                 "on this page.", days=days), tx("What are the calls with no price?")))
    return [cost, calls, cache, unpriced]


# --- the usage chart ---------------------------------------------------------------------------------------------------------

def _folded(daily: dict) -> list[tuple[str, list[float]]]:
    """The drawn models folded to at most three series for the line chart: the first `CHART_NAMED` keys of the fold (busiest
    first) in words, and "diğer" — every other drawn key and the fold's own `others` summed a day at a time — when there is any.
    EVERY DAY'S TOTAL IS KEPT: the series add up, day by day, to the sum of all the keys and the rest."""
    keys = daily["keys"]
    series = [(model_word(key), [float(v) for v in daily["values"][key]]) for key in keys[:CHART_NAMED]]
    rest_keys = keys[CHART_NAMED:]
    if rest_keys or daily["others"] is not None:
        n = len(daily["days"])
        rest = [0.0] * n
        for key in rest_keys:
            rest = [a + float(b) for a, b in zip(rest, daily["values"][key])]
        if daily["others"] is not None:
            rest = [a + float(b) for a, b in zip(rest, daily["others"])]
        series.append((tx("other"), rest))
    return series


def usage_chart(usage: dict) -> str:
    """"Modele göre kullanım"'s chart: what the priced calls of each day cost, the top two models and "diğer" (`_folded`), the last
    day today and still counting. No priced call in the window is a sentence and no chart: a line at zero would be a measurement."""
    daily = usage["daily"]
    if not daily["keys"]:
        return kit.empty(tx("No priced call in the last {days} days.", days=fmt.number(MODELS_DAYS)), icon="chart-column")
    return kit.line_chart(_folded(daily), [fmt.short_day(day) for day in daily["days"]], figure=fmt.usd,
                          label=tx("model spend each day of the last {days} days", days=fmt.number(MODELS_DAYS)),
                          partial_last=True, tick=lambda v, places: fmt.usd(v, places))


def _first_seen_foot(usage: dict) -> str:
    """The models whose first call fell inside the window, the newest `FIRST_SEEN_NAMED` of them, as the usage card's foot facts —
    where the old chart marked "{model} from here". A model older than the window is not new; none new is no foot."""
    first_day = usage["daily"]["days"][0]
    fresh = sorted(((model, day) for model, day in usage["first_seen"].items() if day >= first_day),
                   key=lambda item: (item[1], item[0]), reverse=True)[:FIRST_SEEN_NAMED]
    if not fresh:
        return ""
    return kit.card_foot([f"<b>{kit.e(model_word(model))}</b> "
                          f"{kit.e(tx('first call on {day}', day=fmt.short_day(day)))}" for model, day in fresh])


def usage_section(usage: dict) -> str:
    return kit.section(tx("Usage by model"), kit.card(usage_chart(usage), foot=_first_seen_foot(usage)), id=USAGE_ID)


# --- the tables --------------------------------------------------------------------------------------------------------------

def _n(value: int) -> str:
    return kit.e(fmt.number(value))


def models_table(usage: dict) -> str:
    """"Modeller": a row a model the window's calls name, the costliest first — its word (the id on its tooltip), calls, tokens,
    what it cost and its share of the PRICED total (a model nothing priced has a dash and no share)."""
    priced = sum(spend for _m, spend, _c, _t in usage["by_model"] if spend is not None)
    head = [(tx("Model"), ""), (tx("Calls"), "num narrow-hide"), (tx("Tokens"), "num narrow-hide"), (tx("Model spend"), "num"), (tx("Share"), "num")]
    rows = []
    for model, spend, calls, tokens in usage["by_model"]:
        word = kit.e(model_word(model))
        title = f'<span tabindex="0" data-tip="{kit.e(model)}">{word}</span>' if model else word
        share = fmt.percent(100 * spend / priced, 1) if spend is not None and priced else "—"
        rows.append(f'<tr><td class="td-pr">{title}</td><td class="num narrow-hide">{_n(calls)}</td><td class="num narrow-hide">{kit.e(tokens_said(tokens))}</td>'
                    f'<td class="td-cost num">{admin_reviews.figure(spend)}</td><td class="td-when num">{kit.e(share)}</td></tr>')
    return kit.card(kit.table(head, rows, caption=tx("Call cost by model, the costliest first"), cols=MODEL_COLUMNS),
                    kind="tbl")


def providers_table(usage: dict) -> str:
    """"Sağlayıcılar": who served the calls — a call made straight to the vendor (`None`) is "Doğrudan sağlayıcıya"."""
    head = [(tx("Provider"), ""), (tx("Calls"), "num narrow-hide"), (tx("Model spend"), "num")]
    rows = [f'<tr><td class="td-pr">{kit.e(tx("Direct to the vendor") if provider is None else provider)}</td><td class="num narrow-hide">{_n(calls)}</td>'
            f'<td class="td-cost num">{admin_reviews.figure(spend)}</td></tr>' for provider, spend, calls in usage["by_provider"]]
    return kit.card(kit.table(head, rows, caption=tx("Calls and cost by provider"), cols=PAIR_COLUMNS), kind="tbl")


def failures_table(usage: dict) -> str:
    """"Başarıyla tamamlanmayan çağrılar": a row for every way a call ended other than well, in words, with what those calls
    cost; a window where every call succeeded says so and draws no table."""
    failed = [(outcome, spend, calls) for outcome, spend, calls in usage["by_outcome"] if outcome != "ok"]
    if not failed:
        return kit.card(kit.empty(tx("Every call in the window succeeded."), icon="check"))
    head = [(tx("Outcome"), ""), (tx("Calls"), "num narrow-hide"), (tx("Model spend"), "num")]
    rows = [f'<tr><td class="td-pr">{kit.e(outcome_word(outcome))}</td><td class="num narrow-hide">{_n(calls)}</td>'
            f'<td class="td-cost num">{admin_reviews.figure(spend)}</td></tr>' for outcome, spend, calls in failed]
    return kit.card(kit.table(head, rows, caption=tx("Calls that did not succeed, by how they ended"), cols=PAIR_COLUMNS),
                    kind="tbl")


def accounts_table(usage: dict) -> str:
    """"Hesaba göre": the accounts whose reviews made the most expensive calls, through the review that made each."""
    head = [(tx("Account"), ""), (tx("Calls"), "num narrow-hide"), (tx("Model spend"), "num")]
    rows = [f'<tr><td class="td-pr">{kit.e(login or "—")}</td><td class="num narrow-hide">{_n(calls)}</td>'
            f'<td class="td-cost num">{admin_reviews.figure(spend)}</td></tr>' for login, spend, calls in usage["by_account"]]
    return kit.card(kit.table(head, rows, caption=tx("Calls and cost by account, the costliest first"), cols=PAIR_COLUMNS),
                    kind="tbl")


def _qualifier(text: str) -> str:
    return f'<span class="ch-q">{kit.e(text)}</span>'


def accounts_section(usage: dict) -> str:
    """The accounts, named as a cut when it is one: `metrics.models_usage` returns its top `MODELS_TOP`, so a full list says "the top
    5 accounts by spend" and a short one — every account with a call — says "every account"; never a list that reads like all."""
    cut = len(usage["by_account"]) >= metrics.MODELS_TOP
    said = (tx("the top {n} accounts by spend", n=fmt.number(metrics.MODELS_TOP)) if cut else tx("every account, by spend"))
    return kit.section(tx("By account"), accounts_table(usage), id=ACCOUNT_ID, aside=_qualifier(said))


def models_section(usage: dict) -> str:
    return kit.section(tx("Models"), models_table(usage), id=MODEL_TABLE_ID)


def providers_section(usage: dict) -> str:
    return kit.section(tx("Providers"), providers_table(usage), id=PROVIDER_ID)


def failures_section(usage: dict) -> str:
    return kit.section(tx("Calls that did not succeed"), failures_table(usage), id=FAILED_ID)


# --- the reviews' bill --------------------------------------------------------------------------------------------------------

def _bill_aside() -> str:
    return _qualifier(tx("The reviews' bill · last {days} days", days=fmt.number(MODELS_DAYS)))


def seat_card(mix: list) -> str:
    """"Okumayı hangi koltuk yaptı": reviews per finder model from each review's own usage record, and what those reviews cost to
    run — the model in words, its bar the share of the bill."""
    if not mix:
        return kit.card(kit.empty(tx("No review of the last {days} days recorded which model read it.", days=fmt.number(MODELS_DAYS)),
                                  icon="inbox"), kind="list")
    cost = sum(float(dollars) for _model, _n_, dollars in mix)
    rows = []
    for model, reviews, dollars in mix:
        word = model_word(None if model == "unknown" else model)
        said = tx("1 review") if reviews == 1 else tx("{n} reviews", n=fmt.number(reviews))
        share = float(dollars) / cost if cost else None
        rows.append((word, " · ".join([*([tx("{share} of the bill", share=fmt.possessive_percent(int(round(100 * share))))]
                                        if share is not None else []), said]), share, _money(float(dollars))))
    return kit.card(kit.bar_list(rows, label=tx("Which seat did the reading")), kind="list")


def bill_sections(stages: list, mix: list) -> str:
    """The two sections that are the REVIEWS' BILL and not the call ledger, each naming itself so and its window: the bill by stage
    (`admin_account.stage_card`, the card Özet draws, over this page's days) and the reading seat."""
    return (kit.section(tx("Stages, by the reviews' bill"), admin_account.stage_card(stages, days=MODELS_DAYS), id=STAGE_BILL_ID,
                        aside=_bill_aside())
            + kit.section(tx("Which seat did the reading"), seat_card(mix), id=SEAT_ID, aside=_bill_aside()))


def calls_page(f: CallsFacts, *, base: str) -> str:
    """Çağrılar (`kit.page(CALLS_ROUTE, …)`), top to bottom: the title, its lede and the way back to Model maliyetleri, at most one
    notice (`notice`), the four cards, the ledger's five sections, then the reviews' bill's two. A ledger nobody could read draws
    its dashes, its notice and none of its sections; a window with no call, one empty sentence in their place — and the bill, which
    is another population, draws in both."""
    heading = kit.title_row(
        kit.h1(tx("Calls")),
        lede=tx("Model calls of the last {days} days: what they cost, who served them, which did not succeed — and, beside "
                "them, the reviews' bill by stage.", days=fmt.number(MODELS_DAYS)),
        back=(tx("Model costs"), f"{base}/admin/models"))
    said = notice(f.ledger_error, None if f.usage is None else f.usage["now"]["unpriced"])
    body = ""
    if f.usage is not None:
        body = (usage_section(f.usage) + models_section(f.usage) + providers_section(f.usage) + failures_section(f.usage)
                + accounts_section(f.usage) if f.usage["now"]["calls"] else
                kit.card(kit.empty(tx("No model call in the last {days} days.", days=fmt.number(MODELS_DAYS)), icon="cpu")))
    return kit.page(CALLS_ROUTE, heading + said + kit.metrics(_call_cards(f.usage)) + body + bill_sections(f.stages, f.mix))
