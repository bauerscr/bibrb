"""/check: one overview of the library's checks."""
import asyncio

from bibrb import mismatches as mm_mod
from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core

BIB = r"""@Article{A,
  author  = {Doe, Jane},
  title   = {Spectral gap for the stochastic quantization equation},
  journal = {Comm. Math. Phys.},
  file    = {:papers/a.pdf:PDF},
}

@Article{A2,
  author  = {Doe, Jane},
  title   = {Spectral gap for the stochastic quantization equation},
  journal = {Commun. Math. Phys.},
}

@Article{B,
  author  = {Smith, Ann},
  title   = {Large deviations for random walks in random environments},
  journal = {Commun. Math. Phys.},
  file    = {:papers/gone.pdf:PDF},
}

@Article{C,
  author = {Black, Bob},
  title  = {Mixing times of Glauber dynamics on trees},
  file   = {:papers/c.pdf:PDF},
}
"""

FILLER = ("We prove that the result holds and that this is the case which we study in the paper. "
          "The method is based on estimates that are uniform in the volume, and this is new. ") * 3
TEXT = {"a.pdf": "Spectral gap for the stochastic quantization equation\nJane Doe\n" + FILLER,
        "c.pdf": "Percolation on hyperbolic lattices\nTom Miller\n" + FILLER}


def test_check_overview(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    (tmp_path / "papers").mkdir()
    for n in ("a.pdf", "c.pdf", "loose.pdf"):
        (tmp_path / "papers" / n).write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text(BIB)
    c = Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))
    monkeypatch.setattr(mm_mod, "read_pages", lambda path, pages=2: TEXT[path.rsplit("/", 1)[-1]])

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/check", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            counts = {r.id: r.count for r in scr.items}
            assert counts["broken"] == 1 and counts["unlinked"] == 1 and counts["nopdf"] == 1
            assert counts["dups"] == 1 and counts["journals"] == 1 and counts["mismatches"] == 1
            assert all(r.online for r in scr.items if r.id in ("eprints", "publish", "versions"))
            # ⏎ on duplicates opens the list with the groups found; Esc comes back
            scr.results.cursor = [r.id for r in scr.items].index("dups")
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert scr.mode == "dups" and {"A", "A2"} == set(scr.items[0].keys)
            await pilot.press("escape")
            await pilot.pause(0.2)
            assert scr.mode == "check"
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            scr.results.cursor = [r.id for r in scr.items].index("mismatches")
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert scr.mode == "mismatches" and [m.key for m in scr.items] == ["C"]
    asyncio.run(main())


def test_check_subcommands(tmp_path):
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers" / "loose.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text(BIB)
    c = Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/check ")
            await pilot.pause(0.2)
            names = [x.insert.split()[1] for x in scr.items]
            assert {"unlinked", "duplicates", "mismatches", "published"} <= set(names)
            assert "unlinked" not in [x.name for x in __import__("bibrb.ui.commands").ui.commands.COMMANDS]
            await pilot.press(*"unl", "enter")              # a unique prefix is enough
            await pilot.pause(0.2)
            assert scr.mode == "files"
            await pilot.press("escape")
            await pilot.press(*"/unlinked", "enter")         # the name alone still works
            await pilot.pause(0.2)
            assert scr.mode == "files"
            await pilot.press("escape")
            await pilot.press(*"/check nopdf", "enter")
            await pilot.pause(0.2)
            assert scr.mode == "library" and scr.input.value == "-pdf "
    asyncio.run(main())
