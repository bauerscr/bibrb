"""Headless UI tests (Textual pilot) on a small sandbox library."""
import asyncio

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core

BIB = "\n\n".join(
    f"@Article{{K{i},\n  author  = {{Author{i}, A.}},\n  title   = {{Title {i}}},\n"
    f"  journal = {{{j}}},\n  year    = {{{2000 + i}}},\n}}"
    for i, j in enumerate(["Comm. Math. Phys.", "Commun. Math. Phys.", "J. Statist. Phys.", "J. Stat. Phys."]))


def run(tmp_path, script):
    (tmp_path / "papers.bib").write_text(BIB + "\n")
    core = Core(Config(library=str(tmp_path), folders=[]))

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.pause(0.1)
            await script(app, app.screen, pilot)
    asyncio.run(main())
    return core


def test_command_acts_on_previous_selection(tmp_path):
    async def script(app, scr, pilot):
        await pilot.press("down", "down")
        want = scr.selected().key
        await pilot.press(*"/copy", "enter")
        await pilot.pause(0.1)
        assert app.clipboard == want
    run(tmp_path, script)


def test_filter_sort_and_uniformize(tmp_path):
    async def script(app, scr, pilot):
        await pilot.press(*"/filter j:J. Stat. Phys.", "enter")
        await pilot.pause(0.1)
        assert {e.key for e in scr.items} == {"K2", "K3"}
        await pilot.press(*"/sort year", "enter")
        await pilot.pause(0.1)
        assert [e.key for e in scr.items] == ["K2", "K3"]
        await pilot.press("escape")
        await pilot.pause(0.1)
        assert scr.total == 4
        await pilot.press(*"/uniformize all", "enter")
        for _ in range(50):
            await pilot.pause(0.1)
            if hasattr(app.screen, "choices"):
                break
        await pilot.press("1")
        await pilot.pause(0.2)
    core = run(tmp_path, script)
    assert {e.get("journal") for e in core.entries} == {"Commun. Math. Phys.", "J. Stat. Phys."}


def test_focus_stays_in_prompt(tmp_path):
    async def script(app, scr, pilot):
        await pilot.click("#preview")                        # e.g. clicking back into the terminal
        await pilot.pause(0.1)
        assert app.focused is scr.input
        scr.query_one("#results").focus()                    # whatever takes focus: back to the prompt
        await pilot.pause(0.1)
        assert app.focused is scr.input
        scr.input.blur()
        app.post_message(__import__("textual.events", fromlist=["AppFocus"]).AppFocus())
        await pilot.pause(0.1)
        assert app.focused is scr.input
        await pilot.press(*"Title 2")
        await pilot.pause(0.1)
        assert scr.input.value == "Title 2" and scr.items[0].key == "K2"
    run(tmp_path, script)
