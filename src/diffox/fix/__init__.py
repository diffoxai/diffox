"""Turning a finding into a patch a reader can apply with one click.

ONE HUMAN ACTION PER FINDING, and that is the rule the whole package is shaped around.
There is no blanket "fix everything": a patch is offered on its own finding and applied
only when somebody clicks THAT finding's button. The blast radius of a wrong patch is
therefore exactly one finding, and one deliberate click.

🔴 GITHUB APPLIES IT, NOT US — AND THAT WAS DECIDED BY A MEASUREMENT AFTER BEING ARGUED
THE OTHER WAY. The patch ships inside a ```suggestion``` block: GitHub renders the
button, and the commit is the READER'S, under their name and their write access, with
the exact patch on screen before they click. We need no `contents: write`, no webhook,
no "the box is ticked and nothing happened" failure, and we never write code into
somebody's branch.

The case for committing it ourselves was that a suggestion can only ever replace the
lines it is anchored to — no import at the top, no call site, no second file. That is a
real limit, and it was argued here without a number until one was taken: over 1,563
published findings carrying a `fix`, at most **4.0%** mention another file or an
import/caller/top-of-file change (24 and 39 respectively, a deliberately generous upper
bound). One permission, one webhook path, one commit builder and one conflict story, for
four per cent — and the other ninety-six lose nothing.

WHAT THE 4% GETS is what every refused patch gets: the finding ships without a button,
which is what every finding did before this package existed. A downgrade, never a
discard.
"""
