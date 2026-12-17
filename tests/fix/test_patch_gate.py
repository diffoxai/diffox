# tests/fix/test_patch_gate.py
#
# ⚠️ NOT `test_gate.py`. `tests/` has no `__init__.py`, so pytest imports every test file
# as a TOP-LEVEL module named after its basename — and another package's `test_gate.py`
# already owned that name. Two files, one module name, and the collector refuses the WHOLE
# run with "import file mismatch". Found on the first commit of this package.
"""What a synthesised patch has to survive before a reader is offered a button.

🔴 THE RULE THIS ENFORCES IS ONE HUMAN ACTION PER FINDING. There is no blanket "fix
everything": each patch is offered on its own finding and applied only when somebody
clicks that finding's button. So the blast radius of a wrong patch is exactly one
finding, and the gate below is what decides whether a patch is even offered.

THE BUTTON IS GITHUB'S. The patch ships inside a ```suggestion``` block, so GitHub draws
the control and the COMMIT IS THE READER'S — their name, their write access, and the
exact patch on screen before they click. See `fix/__init__` for the measurement that
settled that against writing the commit ourselves.

ASYMMETRIC ON PURPOSE, like `translate/gate`: refusing a good patch costs a button, and
accepting a bad one puts wrong code in somebody's branch. Measured user-facing wrongness
is 10.2% — a patch is that number applied to code rather than to prose.

A REFUSED PATCH IS A DOWNGRADE, NEVER A DISCARD. The finding still ships; it just ships
without a button, which is exactly what it did yesterday.
"""
from __future__ import annotations

from diffox.fix import gate


def test_a_patch_that_changes_nothing_is_refused():
    """A suggestion identical to the code it replaces is a button that does nothing —
    and the reader who clicks it learns the tool does not know what it is looking at."""
    assert gate.check("    return amount", "    return amount")


def test_a_patch_that_only_reindents_is_still_a_change():
    """The positive control for the rule above: whitespace IS code in Python, so a
    re-indentation is a real patch and must not be swept up by the no-op check."""
    assert gate.check("    return amount", "        return amount") == []


def test_an_EMPTY_patch_is_refused():
    """Deleting the lines may be the right fix, but an empty suggestion block renders as
    an empty box and GitHub applies it as a deletion the reader never saw."""
    assert gate.check("    return amount", "")
    assert gate.check("    return amount", "   \n  ")


def test_the_gate_does_not_SPEAK_FOR_THE_MODEL_about_an_empty_patch():
    """🔴 THE SPLIT LIVES IN `synth`, AND THIS IS WHAT SAYS SO.

    An empty answer from the patch model means "the fix needs code outside these lines" —
    `_SYSTEM` reserves it for exactly that — and `synth._answer` now names that ending
    itself, before anything reaches here. The tempting shortcut was to reword THIS
    sentence instead, and every test of that split would still have passed.

    It would be wrong: `gate.check` is total over any caller's patch and knows nothing
    about the prompt that produced it. A caller handing it a genuinely empty patch would
    be told something false about where the patch came from. So the gate keeps describing
    the DANGER — an empty block is a deletion the reader never saw — and says nothing
    about intent.

    Mutation-verified by rewording the gate's empty reason to mention a decline: this
    fails, and nothing else in the suite does.

    EVERY EMPTY SHAPE, AND THE FIRST VERSION ONLY BUILT `""`. "Empty" in this package is
    `.strip()`-empty — `check`'s own predicate — so a test naming an empty patch and
    exercising one of its two shapes asserts half of what it says. Today the predicate is
    a single `if` and both shapes take it; the mutation that separates them (an `== ""`
    branch beside a whitespace one, only the second reworded) is invisible to `""` alone,
    and to the sibling test above, which asserts truthiness rather than the words.
    """
    for empty in ["", "   ", "   \n  "]:
        reasons = gate.check("    return amount", empty)
        assert reasons and "declined" not in reasons[0], (empty, reasons)


def test_a_patch_that_LOSES_THE_INDENT_is_refused():
    """🔴 THE FAILURE THAT LOOKS FINE AND BREAKS THE FILE. A suggestion replaces WHOLE
    LINES, so a replacement whose first line lost its leading whitespace moves the code
    to column zero — valid-looking in the review, a syntax error in Python.

    Refusing costs the button on a language where indentation is free; accepting costs a
    broken branch. The asymmetry decides it.
    """
    assert gate.check("    return amount", "return amount + 1")


def test_a_patch_carrying_a_FENCE_is_refused():
    """It is rendered INSIDE a ```suggestion fence. A fence inside would close it early
    and spill the rest onto the page as text — the same defect the AI prompt block paid
    for, here with a commit button attached to whatever survives."""
    assert gate.check("    x = 1", "    x = 1\n    ```\n    y = 2")


def test_a_patch_carrying_a_MARKER_is_refused():
    """The join key is ours. A patch containing a marker-shaped string would put one in
    the reader's source file, where a verdict reader would later read it as a
    finding's identity."""
    assert gate.check("    x = 1", "    x = 2  # <!-- diffox:f=deadbeefcafe -->")


def test_a_patch_over_the_size_CAP_is_refused():
    """A big patch is a rewrite, and a rewrite is not something a reader can check by
    reading a comment. The caps match the ones the most mature competitor ships behind
    the same button: 15 lines and 1000 characters."""
    assert gate.check("    x = 1", "\n".join(f"    line{i} = {i}" for i in range(20)))
    assert gate.check("    x = 1", "    y = '" + "a" * 1100 + "'")


def test_an_ordinary_fix_passes():
    """The floor. Without it every assertion above is satisfied by a gate that refuses
    everything, which is the shape this repository has shipped four times."""
    assert gate.check(
        "    return max(amount, 0)",
        "    if amount < 0:\n        raise ValueError('negative')\n    return amount"
    ) == []


def test_a_patch_that_keeps_only_ONE_character_of_the_indent_is_refused():
    # 🔴 THE GATE READ `want[:1]`, SO FOUR SPACES AND ONE SPACE LOOKED THE SAME. A patch
    # indented one space where the block is indented four is not a syntax error in
    # Python — it is a DIFFERENT BLOCK, silently, in the gate written to stop exactly
    # this.
    #
    # The full prefix is required, and the asymmetry is this module's own: refusing a
    # legitimately re-indented patch costs a button, accepting one moves somebody's code
    # out of its scope.
    reasons = gate.check("    a()\n    b()", " a()\n b()")
    assert any("column zero" in r or "indent" in r for r in reasons), reasons


def test_a_patch_that_indents_FURTHER_is_allowed():
    # Positive control, and a real case: a fix that wraps the slice in a `with` or a
    # `try` keeps the original prefix and adds to it. Refusing that would be the gate
    # answering "the indentation changed" to every patch that fixes anything.
    assert gate.check("    a()\n    b()", "    with lock:\n        a()") == []
