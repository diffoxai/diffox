"""The review comment: how it is rendered, and the marker that identifies it.

`render` and `MARKER` are what a caller needs. Everything else here is either a
dependency of the renderer (`fingerprint`, `i18n`, `untrusted`) or its internals.

THE MODULE IS `summary`, NOT `render`, and that is not a preference. A package that
exports a FUNCTION called `render` and also holds a MODULE called `render` makes
`diffox.comment.render` mean one thing to `import` and another to attribute access —
measured here before the rename, where it resolved to the function and hid the module.
"""
from diffox.comment.summary import MARKER, render

__all__ = ["MARKER", "render"]
