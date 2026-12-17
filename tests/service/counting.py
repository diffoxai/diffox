"""A connection that counts its statements, for the tests whose claim is how many a page or a read spends.

It lived in a test file until cleanup 8d of the own-key program deleted that file with the balance it read; the pages that
borrowed it count their statements still.
"""
from __future__ import annotations


class Counting:
    """The connection, with every `execute` counted: the claim is about statements, so the test counts them."""

    def __init__(self, conn):
        self._conn, self.calls = conn, 0

    def execute(self, *args, **kwargs):
        self.calls += 1
        return self._conn.execute(*args, **kwargs)

    def cursor(self, *args, **kwargs):
        raise AssertionError("a cursor would hide its statements from this count")

    def __getattr__(self, name):
        return getattr(self._conn, name)
