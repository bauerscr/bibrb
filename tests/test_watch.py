"""New documents in the library folders are noticed; ^n looks them up."""
import asyncio

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.ui.modes.find import FindMode


def test_new_documents(tmp_path, monkeypatch):
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers" / "old.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers" / "gone.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text("@Article{K,\n  title = {T},\n  file = {:papers/old.pdf:PDF},\n}\n")
    c = Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False, fulltext=False))
    looked_up = []
    monkeypatch.setattr(FindMode, "_find_worker", lambda self, todo, refresh: looked_up.append(
        [p.file.rel for p in todo]))

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen

            async def look():
                scr._folders_seen(c.lib.snapshot())
                await pilot.pause(0.05)
            await look()                                         # the first look: nothing to compare
            (tmp_path / "papers" / "gone.pdf").unlink()
            new = tmp_path / "Doe2024 - A new paper.pdf"         # loose, in the library root
            new.write_bytes(b"%PDF-part")
            await look()
            assert "papers/gone.pdf" not in c.lib.by_rel          # removed: gone at once
            assert scr.new_docs == []                             # new: maybe still being written
            new.write_bytes(b"%PDF-partial-and-more")
            await look()
            assert scr.new_docs == []                             # still growing
            await look()
            assert scr.new_docs == [new.name] and new.name in c.lib.by_rel
            assert any("^n looks it up" in n.message for n in app._notifications)
            await pilot.press("ctrl+n")
            await pilot.pause(0.1)
            assert scr.mode == "find" and looked_up == [[new.name]] and scr.new_docs == []
    asyncio.run(main())
