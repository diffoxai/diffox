"""A comment that only QUOTES or SHOWS the App's handle asks for nothing.

🔴 EVERY SUMMARY WE POST ENDS WITH THE COMMAND THAT BUYS ANOTHER REVIEW (`tekrar: `@diffoxai review``), and GitHub's
"Quote reply" copies the comment it quotes. So a reader who quoted our summary to say "thanks, fixed" asked for a paid
review without typing one — and so did an e-mail reply to the summary's notification, which quotes it the same way.
`webhook._mentions_us` read the whole comment. The command that buys the dearer review already read only the
commenter's own words (`publish._own_words`: block quotes, fenced and indented blocks, inline code spans taken out);
a mention reads them now too, so the cheaper request is held to the same rule as the dearer one.

The front door's own test, through a real request, is in `tests/service/test_webhook.py` (that file's autouse fixture
removes the rows the front door commits).
"""
from __future__ import annotations

import pytest

from diffox.comment import summary
from diffox.service.states import KIND_MENTION
from diffox.service.webhook import _mentions_us, route_of

MENTION = "@diffox-ai"


def _mentions(text) -> bool:
    return _mentions_us({"comment": {"body": text}}, MENTION)


@pytest.mark.parametrize("text", [
    "> @diffox-ai review\n\nThanks, fixed in the last commit.",           # GitHub's "Quote reply"
    "> @diffox-ai review\r\n\r\nThanks, fixed.",                          # … as its textarea sends it
    "On Mon, 6 Oct 2026 at 09:00, diffoxai[bot] wrote:\n> tekrar: `@diffox-ai review`\n\nok",   # an e-mail reply
    "The bot answers `@diffox-ai review`, try it next time",              # shown as code
    "```\n@diffox-ai review\n```",                                        # a fenced block
    "An example:\n\n    @diffox-ai review",                               # an indented block
    "    @diffox-ai review",                                              # … which may open the comment
    "## Usage\n    @diffox-ai review",                                    # … or follow a heading
    "Here:\n```\nx\n```\n    @diffox-ai review",                         # … or a fence that closed
])
def test_a_mention_that_is_only_quoted_or_shown_as_code_asks_for_nothing(text):
    assert MENTION in text, "POSITIVE CONTROL: the handle is in the comment"
    assert _mentions(text) is False


@pytest.mark.parametrize("text", [
    "> an earlier comment\n\n@diffox-ai review this again",              # typed below a quote
    "> an earlier comment\n@diffox-ai please look",                      # … with no blank line between
    "thanks — @diffox-ai can you look at the new commit?",               # in a sentence
    "- @diffox-ai review",                                                # a list item is somebody typing
    "`the snippet` and then @diffox-ai review",                           # code beside it, not around it
    "Thanks!\n    @diffox-ai review",                                     # indented, right under a line of text:
    "- please\n    @diffox-ai review",                                    #   Markdown continues the paragraph or
    "Thanks!\n\tone more look, @diffox-ai",                                #   the list item, and shows it as text
    "> an earlier comment\n    @diffox-ai review",                         # under a quote: read as typed, as an
                                                                          #   unindented line there is
])
def test_a_mention_the_commenter_typed_still_asks(text):
    assert _mentions(text) is True


def test_quoting_our_own_summary_asks_for_nothing():
    """THE CASE THAT BOUGHT THIS: the summary as we render it — footer and all — quoted whole, with a reply under it.
    Rendered here rather than typed out, so a footer that changes its words is still the footer under test."""
    body = summary.render({"cost_usd": 0.13, "seconds": 19}, n_comments=0, lang="en", mention=MENTION,
                          sha="abc0f91879609251973408c27c3ee1491d39dbe2")
    assert f"`{MENTION} review`" in body, "POSITIVE CONTROL: the footer carries the command"
    quoted = "\n".join(f"> {line}" for line in body.splitlines()) + "\n\nThanks, fixed in the last commit."
    reply = {"action": "created", "issue": {"number": 7, "pull_request": {"url": "https://x"}},
             "comment": {"body": quoted, "author_association": "OWNER"}}
    assert route_of(reply, "issue_comment", our_mention=MENTION).queue is False
    reply["comment"]["body"] = quoted + f"\n\n{MENTION} review"
    assert route_of(reply, "issue_comment", our_mention=MENTION).kind == KIND_MENTION, \
        "POSITIVE CONTROL: the same reply with the command typed under it asks"
