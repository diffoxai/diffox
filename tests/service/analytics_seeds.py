"""The reviews and settings the console's analysis was tested over, kept for the tests that read them when the page this server drew left (2026-12-11)."""
from __future__ import annotations
from diffox.service.settings import Settings
from tests.service import ledger_before  # noqa: E402


def _settings(**over):
    base = dict(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                github_client_id="Iv1.client", github_client_secret="cs",
                session_secret="s" * 32, daily_review_cap=50)
    base.update(over)
    return Settings(**base)


def _seed(db):
    # `charged_usd = dollars` HERE ON PURPOSE: this file asserts what the CONSOLE PAGE
    # prints for `t["charged"]` (Task 4 — the console shows only the price, never the
    # cost), not what `diffox.pricing` computes from a given cost — that formula has its
    # own test (`test_price_book.py`). Setting the two equal keeps every existing
    # dollar-figure assertion below true under the new field.
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (42, 'acme', 'allowed', 'en')")
    ledger_before.credit(db, 42, "20.00")
    import json
    for rid, repo, days_ago, usd, secs, up in (("r1", "acme/api", 0, 0.40, 90, 2),
                                                ("r2", "acme/web", 1, 0.60, 300, 0),
                                                ("r3", "acme/api", 40, 0.10, 50, 0)):
        db.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, usage, "
            "  dollars, seconds, completed, created_at, reaction_up, reaction_down, "
            "  charged_usd, price_version) "
            "VALUES (%s, 42, %s, 1, %s, '{}'::jsonb, %s::jsonb, %s, %s, true, "
            "        now() - make_interval(days => %s), %s, 0, %s, '2026-09/normal')",
            (rid, repo, "sha" + rid, json.dumps({"models": {"finder": "gemini-3.7-flash"}}),
             usd, secs, days_ago, up, usd))
        db.execute("INSERT INTO balance_events (installation_id, amount_usd, kind, review_id, at) "
                   "VALUES (42, %s, 'review', %s, now() - make_interval(days => %s))",
                   (-usd, rid, days_ago))
    db.execute("INSERT INTO findings (review_id, fingerprint, category, severity, lens, published) VALUES "
               "('r1', 'f1', 'security', 'blocking', 'Security', true), "
               "('r1', 'f2', 'naming', 'minor', 'Style', false), "
               "('r2', 'f3', 'nullability', 'minor', 'Nullability', true)")
    # "FOUND USEFUL" READS THE FINDINGS' OWN COMMENTS since 2026-10-08 (the summary stopped asking): the seeded
    # reviews' thumbs are hung on each review's first finding, as the thumbs scan would have read them.
    db.execute("UPDATE findings f SET comment_id = 7000 + f.seq, reaction_up = r.reaction_up, "
               "  reaction_down = r.reaction_down FROM reviews r WHERE r.review_id = f.review_id "
               "  AND f.seq IN (SELECT min(seq) FROM findings GROUP BY review_id)")
