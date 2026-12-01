"""/mismatches: linked PDFs that seem to be another paper."""
import asyncio

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.mismatches import Checker
from bibrb.ui.modes import mismatches as mm_mode

BIB = r"""@Article{A,
  author = {Doe, Jane and Roe, Rick},
  title  = {Spectral gap for the stochastic quantization equation},
  eprint = {2101.00001},
  file   = {:papers/a.pdf:PDF},
}

@Article{B,
  author = {Smith, Ann},
  title  = {Large deviations for random walks in random environments},
  file   = {:papers/b.pdf:PDF},
}

@Article{C,
  author = {Miller, Tom},
  title  = {Percolation thresholds of hyperbolic lattices revisited},
  eprint = {2202.00002},
}

@Article{D,
  author = {Black, Bob},
  title  = {Mixing times of Glauber dynamics on trees},
  file   = {:papers/d.pdf:PDF},
}
"""

FILLER = ("We prove that the result holds and that this is the case which we study in the paper. "
          "The method is based on estimates that are uniform in the volume, and this is new. ") * 3

TEXT = {
    # the PDF of C (different arXiv stamp), linked to A
    "a.pdf": "arXiv:2202.00002v2 [math.PR] 3 Feb 2022\nPercolation thresholds of hyperbolic lattices revisited\n"
             "Tom Miller\n" + FILLER,
    # the right paper
    "b.pdf": "Large deviations for random walks in random environments\nAnn Smith\n" + FILLER,
    # a different paper without arXiv stamp: title and author missing; it is C
    "d.pdf": "Percolation thresholds of hyperbolic lattices revisited\nTom Miller\n" + FILLER,
}


def make(tmp_path):
    (tmp_path / "papers").mkdir()
    for n in ("a.pdf", "b.pdf", "d.pdf"):
        (tmp_path / "papers" / n).write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text(BIB)
    return Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))


def test_checker(tmp_path):
    c = make(tmp_path)
    ck = Checker(c.entries)
    by = c.bib.by_key
    a = ck.check(by["A"], "papers/a.pdf", "", TEXT["a.pdf"])
    assert a.reason == "arxiv" and a.suggestion == "C" and "2202.00002" in a.detail
    assert ck.check(by["B"], "papers/b.pdf", "", TEXT["b.pdf"]) is None
    d = ck.check(by["D"], "papers/d.pdf", "", TEXT["d.pdf"])
    assert d.reason == "content" and d.suggestion == "C"
    # scans with broken fonts or a watermark only are not judged
    assert ck.check(by["D"], "papers/d.pdf", "", "Downloaded from www.example.com by X on 1/1/14. " * 10) is None
    # a cited arXiv number (no margin stamp) is not the PDF's own
    cited = "Spectral gap for the stochastic quantization equation\nJane Doe, Rick Roe\nSee arXiv:2202.00002.\n" + FILLER
    assert ck.check(by["A"], "papers/a.pdf", "", cited) is None


def test_mismatches_list(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    c = make(tmp_path)
    monkeypatch.setattr(mm_mode, "read_pages", lambda path, pages=2: TEXT[path.rsplit("/", 1)[-1]])

    async def until(app, pilot, name):
        for _ in range(30):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == name:
                return app.screen

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/mismatches", "enter")
            for _ in range(30):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            assert scr.mode == "mismatches"
            assert [(m.key, m.reason) for m in scr.items] == [("A", "arxiv"), ("D", "content")]
            # ⏎ on A: move the PDF to C (link it there, unlink it from A)
            scr.results.cursor = 0
            await pilot.press("enter")
            ch = await until(app, pilot, "Choice")
            assert ch.choices[0][1] == "move"
            await pilot.press("1")
            await pilot.pause(0.3)
            assert c.bib.by_key["C"].files == ["papers/a.pdf"] and c.bib.by_key["A"].files == []
            assert [m.key for m in scr.items] == ["D"]
            # D: not a mismatch → not reported again
            await pilot.press("enter")
            ch = await until(app, pilot, "Choice")
            await pilot.press(str([v for _, v in ch.choices].index("ok") + 1))
            await pilot.pause(0.2)
            assert scr.items == []
            await pilot.press("escape")
            await pilot.press(*"/mismatches", "enter")
            for _ in range(30):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            assert scr.items == []
    asyncio.run(main())
