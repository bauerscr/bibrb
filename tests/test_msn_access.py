"""MathSciNet access: tracked, shown in the header, warned about once when lost."""
import asyncio

import pytest
import requests

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.sources.mathscinet import MathSciNet


def test_access_state(monkeypatch):
    m = MathSciNet(cookie="session=x")
    changes = []
    m.on_access_change = lambda old, new: changes.append((old, new))
    monkeypatch.setattr(m, "_mrlookup", lambda q: [])
    monkeypatch.setattr(m, "fetch", lambda ids: [])
    monkeypatch.setattr(m, "_api_search", lambda q, limit: None)          # refused
    m.search("au:Doe ti:gap")
    assert m.access == "expired" and "expired" in m.last_mode
    monkeypatch.setattr(m, "_api_search", lambda q, limit: [])            # works again
    m.search("au:Doe ti:gap")
    m.search("au:Doe ti:gap")                                             # no change: no callback

    def offline(q, limit):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(m, "_api_search", offline)
    with pytest.raises(requests.ConnectionError):
        m.search("au:Doe")
    assert changes == [("", "expired"), ("expired", "ok"), ("ok", "offline")]
    assert MathSciNet()._no_access() == "none"                            # no pairing: no access


def test_warning_and_header(tmp_path):
    (tmp_path / "papers.bib").write_text("@Article{K,\n  title = {T},\n}\n")
    c = Core(Config(library=str(tmp_path), folders=[], git_pull_on_start=False, fulltext=False))

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(170, 36)) as pilot:
            scr = app.screen
            c.msn._set_access("expired")
            await pilot.pause(0.1)
            assert "pairing expired" in str(scr.query_one("#header").render())
            assert any("--mathscinet-login" in n.message for n in app._notifications)
            c.msn._set_access("ok")
            await pilot.pause(0.1)
            assert "MathSciNet ✓" in str(scr.query_one("#header").render())
            assert any("access is back" in n.message for n in app._notifications)
    asyncio.run(main())
