"""Undo (^z): papers.bib back to how it was before the last change."""
import asyncio
import os

import pytest

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import ConflictError, Core

BIB = "".join(f"@Article{{K{i},\n  author = {{Doe{i}, J.}},\n  title = {{Title {i}}},\n  year = {{20{i:02d}}},\n}}\n\n"
              for i in range(5))


def make(tmp_path):
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers.bib").write_text(BIB)
    return Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))


def test_undo_steps(tmp_path):
    c = make(tmp_path)
    path = tmp_path / "papers.bib"
    assert c.undo_stack == []                                 # loading and refreshing are no changes
    c.set_groups("K1", ["A"])
    after_groups = path.read_text()
    c.merge("K2", ["K3"])                                     # several writes, one step
    c.delete("K4")
    assert [s.label for s in c.undo_stack] == ["group K1", "merge K3 → K2", "delete K4"]
    assert c.undo() == "delete K4"
    assert "K4" in c.bib.by_key
    assert c.undo() == "merge K3 → K2"
    assert path.read_text() == after_groups and "K3" in c.bib.by_key
    assert c.undo() == "group K1"
    assert path.read_text() == BIB                            # byte for byte
    with pytest.raises(ValueError):
        c.undo()


def test_no_undo_after_outside_change(tmp_path):
    c = make(tmp_path)
    c.set_groups("K1", ["A"])
    path = tmp_path / "papers.bib"
    path.write_text(path.read_text().replace("Title 0", "Title 0 (JabRef)"))
    os.utime(path, None)
    with pytest.raises(ConflictError):
        c.undo()
    assert "JabRef" in path.read_text() and c.undo_stack == []


def test_ctrl_z(tmp_path):
    c = make(tmp_path)
    c.set_groups("K1", ["A"])

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.press("ctrl+z")
            for _ in range(20):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            assert type(app.screen).__name__ == "Choice"
            await pilot.press("enter")                        # Undo is the default
            await pilot.pause(0.3)
            assert c.bib.by_key["K1"].get("groups") == ""
            await pilot.press("ctrl+z")                       # nothing left
            await pilot.pause(0.2)
            assert type(app.screen).__name__ == "Main"
    asyncio.run(main())
