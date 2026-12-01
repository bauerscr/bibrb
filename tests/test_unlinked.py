"""/unlinked: ⏎ on a document offers the matching entries and the online searches."""
import asyncio

from bibrb.app import BibApp, Main
from bibrb.config import Config
from bibrb.core import Core
from bibrb.ui.modes.files import SearchRow

BIB = ("@Article{K1,\n  author = {Doe, Jane},\n  title = {Spectral gap of something},\n  year = {2020},\n}\n\n"
       "@Article{K2,\n  author = {Roe, Rick},\n  title = {Other things},\n  year = {2021},\n}\n")


def make(tmp_path):
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers.bib").write_text(BIB)
    (tmp_path / "papers" / "Doe--Spectral-gap-of-something.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers" / "Bauerschmidt--Hierarchical-sinh-Gordon.pdf").write_bytes(b"%PDF")
    return Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))


def test_unlinked_offers_entries_and_online_search(tmp_path, monkeypatch):
    c = make(tmp_path)
    searched = []
    monkeypatch.setattr(Main, "online_search", lambda self, source, q: searched.append((source, q)))

    async def open_picker(app, pilot, name):
        scr = app.screen if type(app.screen).__name__ == "Main" else None
        scr.results.cursor = [d.name for d in scr.items].index(name)
        await pilot.press("enter")
        for _ in range(20):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Picker":
                return app.screen

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/unlinked", "enter")
            await pilot.pause(0.2)
            assert scr.mode == "files"
            # a convincing entry: the cursor starts on it, the searches are above
            p = await open_picker(app, pilot, "Doe--Spectral-gap-of-something.pdf")
            kinds = [x.source if isinstance(x, SearchRow) else x[0].key for x in p.items[:3]]
            assert kinds[:2] == ["mr", "arxiv"] and kinds[2] == "K1"
            assert p.query_one("#pick-list").selected[0].key == "K1"
            await pilot.press("escape")
            await pilot.pause(0.1)
            # nothing convincing: the cursor starts on "Search MathSciNet"; ⏎ searches for this file
            p = await open_picker(app, pilot, "Bauerschmidt--Hierarchical-sinh-Gordon.pdf")
            sel = p.query_one("#pick-list").selected
            assert isinstance(sel, SearchRow) and sel.source == "mr" and "Bauerschmidt" in sel.query
            await pilot.press("down", "enter")                     # arXiv instead
            await pilot.pause(0.2)
            assert scr.mode == "arxiv" and scr.pending_file.name == "Bauerschmidt--Hierarchical-sinh-Gordon.pdf"
            assert searched and searched[-1][0] == "arxiv" and "Bauerschmidt" in searched[-1][1]
            # typing searches all entries; the search rows then use the typed words
            await pilot.press("escape")
            await pilot.press(*"/unlinked", "enter")
            await pilot.pause(0.2)
            p = await open_picker(app, pilot, "Bauerschmidt--Hierarchical-sinh-Gordon.pdf")
            await pilot.press(*"sinh gordon")
            await pilot.pause(0.2)
            assert isinstance(p.items[0], SearchRow) and p.items[0].query == "sinh gordon"
    asyncio.run(main())


def test_back_to_unlinked_after_adding(tmp_path, monkeypatch):
    c = make(tmp_path)
    (tmp_path / "papers" / "Zed--Something-else.pdf").write_bytes(b"%PDF")
    c.refresh(rescan=True)
    monkeypatch.setattr(Main, "online_search", lambda self, source, q: None)

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/unlinked", "enter")
            await pilot.pause(0.2)
            names = [d.name for d in scr.items]
            i = names.index("Doe--Spectral-gap-of-something.pdf")
            scr.results.cursor = i
            await pilot.press(*"/mr", "enter")                       # search for this file …
            await pilot.pause(0.2)
            assert scr.mode == "mr"
            await pilot.press("escape", "escape")                      # … Esc: back at the same document
            await pilot.pause(0.2)
            assert scr.mode == "files" and scr.selected().name == names[i]
            await pilot.press(*"/mr", "enter")
            await pilot.pause(0.2)
            c.link("K1", scr.pending_file)                             # the add links the file …
            scr._add_done("K1", None, "add")
            await pilot.pause(0.2)
            assert scr.mode == "files"                                 # … back in the list, on the next one
            assert scr.selected().name == [n for n in names if n != names[i]][min(i, len(names) - 2)]
    asyncio.run(main())
