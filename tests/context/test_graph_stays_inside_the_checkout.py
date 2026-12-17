"""Repository entries cannot turn the optional graph into a host-file reader."""
import os
from pathlib import Path

import pytest

from diffox.context.graph import build_graph_from_repo


def test_an_external_symlink_never_contributes_a_secret_caller(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    secret = tmp_path / "private.env"
    secret.write_text('OPENROUTER_API_KEY="fixture-secret"\n')
    (root / "leak.py").symlink_to(secret)
    (root / "entry.py").write_text("def OPENROUTER_API_KEY():\n    return None\n")
    (root / "caller.py").write_text("OPENROUTER_API_KEY()\n")

    graph = build_graph_from_repo(root)
    callers = graph.callers("entry.py", "OPENROUTER_API_KEY")

    assert [(hit.file, hit.snippet) for hit in callers] == [
        ("caller.py", "OPENROUTER_API_KEY()")]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO entries require POSIX")
def test_a_nonregular_source_is_skipped_before_any_read(tmp_path, monkeypatch):
    fifo = tmp_path / "pipe.py"
    os.mkfifo(fifo)
    (tmp_path / "entry.py").write_text("def ordinary_source():\n    return 1\n")
    original = Path.read_text

    def read_text(path, *args, **kwargs):
        assert path != fifo, "opening a FIFO would block the graph indefinitely"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    graph = build_graph_from_repo(tmp_path)
    assert [(symbol.file, symbol.name) for symbol in graph.symbols] == [
        ("entry.py", "ordinary_source")]
