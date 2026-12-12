"""Marking several entries (^t, shift+↑↓, /mark) and acting on them together."""
import asyncio

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core

BIB = "".join(f"@Article{{K{i},\n  author = {{Doe{i}, J.}},\n  title = {{Title {i}}},\n  year = {{20{i:02d}}},\n}}\n\n"
              for i in range(6))


async def until(app, pilot, name):
    for _ in range(30):
        await pilot.pause(0.1)
        if type(app.screen).__name__ == name:
            return app.screen


def test_marks(tmp_path, monkeypatch):
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers.bib").write_text(BIB)
    c = Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))
    copied = []

    async def main():
        app = BibApp(c)
        monkeypatch.setattr(app, "copy_to_clipboard", copied.append)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/sort author", "enter")
            await pilot.pause(0.2)
            keys = [e.key for e in scr.items]
            await pilot.press("ctrl+t")                     # marks K0, moves on
            await pilot.press("shift+down")                 # marks K1 and K2
            assert list(scr.marked) == keys[:3]
            await pilot.press("ctrl+y")
            assert copied[-1] == ",".join(keys[:3])
            # ^g: a new group for all three
            await pilot.press("ctrl+g")
            await until(app, pilot, "Picker")
            await pilot.press(*"Reading", "enter")
            await pilot.pause(0.3)
            assert all(c.bib.by_key[k].get("groups") == "Reading" for k in keys[:3])
            assert c.bib.by_key[keys[3]].get("groups") == ""
            # del: delete them; one undo step brings all back
            await pilot.press("delete")
            await until(app, pilot, "Choice")
            await pilot.press("1")
            for _ in range(30):
                await pilot.pause(0.1)
                if keys[0] not in c.bib.by_key:
                    break
            await pilot.pause(0.2)
            assert not any(k in c.bib.by_key for k in keys[:3]) and not scr.marked
            assert c.undo_stack[-1].label.startswith("delete")
            c.undo()
            assert all(k in c.bib.by_key for k in keys)
            # /mark <words> marks the matching entries; /export marked writes them; esc unmarks
            scr.input.value = "/mark Title 4"
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert list(scr.marked) == ["K4"]
            out = tmp_path / "sel.bib"
            scr.input.value = f"/export marked {out}"
            await pilot.press("enter")
            await pilot.pause(0.3)
            assert "@Article{K4," in out.read_text() and "K3" not in out.read_text()
            scr.input.value = ""
            await pilot.press("escape")
            await pilot.pause(0.1)
            assert not scr.marked
    asyncio.run(main())
