"""/history: the versions of an entry in git, and restoring one."""
import asyncio
import subprocess

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.history import describe, versions

A1 = "@Article{A,\n  author = {Doe, Jane},\n  title = {First title},\n}"
A2 = "@Article{A,\n  author = {Doe, Jane},\n  title = {Better title},\n  journal = {Ann. Probab.},\n}"
B = "@Article{B,\n  title = {Other},\n}"


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def make(tmp_path):
    lib, repo = tmp_path / "lib", tmp_path / "bib"
    lib.mkdir()
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    git("config", "user.email", "t@example.org", cwd=repo)
    git("config", "user.name", "T", cwd=repo)
    bib = repo / "papers.bib"
    for text, msg in [(B + "\n", "start"), (B + "\n\n" + A1 + "\n", "add A"), (B + "\n\n" + A2 + "\n", "edit A"),
                      (B + "\n\n" + A2 + "\n", None), (B + "\n", "delete A")]:
        bib.write_text(text)
        if msg:
            git("add", "papers.bib", cwd=repo)
            git("commit", "-qm", msg, cwd=repo)
    return Core(Config(library=str(lib), bibfile=str(bib), folders=[], git_pull_on_start=False, fulltext=False))


def test_versions(tmp_path):
    c = make(tmp_path)
    vs = versions(c.repo, c.bib.path, "A")
    assert [(v.subject, v.change) for v in vs] == [("delete A", "deleted"), ("edit A", "title changed; journal added"),
                                                    ("add A", "created")]
    assert vs[1].raw == A2 and vs[2].raw == A1 and vs[0].raw is None
    assert versions(c.repo, c.bib.path, "Nope") == []
    assert describe(A2, A1) == "title changed; journal removed"


def test_restore(tmp_path):
    c = make(tmp_path)

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            scr.input.value = "/history A"                      # deleted: by key
            await pilot.press("enter")
            for _ in range(30):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            assert scr.mode == "history" and len(scr.items) == 3
            scr.results.cursor = 1                              # "edit A": add it back
            await pilot.press("enter")
            for _ in range(20):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert c.bib.by_key["A"].get("title") == "Better title"
            scr.results.cursor = 2                              # "add A": the first version
            await pilot.press("enter")
            for _ in range(20):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert c.bib.by_key["A"].get("title") == "First title"
            assert c.undo() and c.bib.by_key["A"].get("title") == "Better title"     # undoable
    asyncio.run(main())
