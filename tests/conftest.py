import pytest


@pytest.fixture(autouse=True)
def private_cache(tmp_path_factory, monkeypatch):
    """Caches (lookups, full-text index, …) go to a temporary folder, never to ~/.cache; the
    background full-text indexer reads no PDFs (tests of it set their own text); the MathSciNet
    access check at startup makes no request."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
    from bibrb import fulltext
    from bibrb.ui.modes import text
    monkeypatch.setattr(fulltext, "extract", lambda path, timeout=120: "")
    monkeypatch.setattr(text, "extract", lambda path, timeout=120: "")
    from bibrb.sources.mathscinet import MathSciNet
    monkeypatch.setattr(MathSciNet, "check_access", lambda self: self.access)   # no request at startup
