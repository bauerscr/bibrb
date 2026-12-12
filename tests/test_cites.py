"""/cites: the .bib file of a LaTeX project."""
import asyncio

import pytest

from bibrb import cites
from bibrb.app import BibApp, Main
from bibrb.config import Config
from bibrb.core import Core
from bibrb.ui.modes.cites import query_for_key

BIB = r"""@Article{MR1,
  author  = {Doe, Jane and Roe, Rick},
  title   = {First paper},
  journal = {Ann. Probab.},
  year    = {2020},
  mrnumber = {1},
  file    = {:papers/x.pdf:PDF},
}

@Misc{2101.00001,
  author = {Smith, Ann},
  title  = {A preprint},
  eprint = {2101.00001},
  year   = {2021},
}

@InProceedings{Part,
  author    = {Black, Bob},
  title     = {In a volume},
  crossref  = {Vol},
}

@Proceedings{Vol,
  title = {The volume},
  year  = {2019},
}

@Article{Unused,
  author = {Nobody, N.},
  title  = {Not cited},
}
"""

MAIN = r"""\documentclass{amsart}
\begin{document}
As in \cite[Thm.~2]{MR1, 2101.00001} and \citep{Part}.
% \cite{Commented}
\input{sec}
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
"""


def make(tmp_path):
    lib = tmp_path / "lib"
    (lib / "papers").mkdir(parents=True)
    (lib / "papers.bib").write_text(BIB)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.tex").write_text(MAIN)
    (proj / "sec.tex").write_text(r"See \textcite{mr1} and \cite{MR9999999}." "\n")
    (proj / "main.aux").write_text(r"\citation{FromMacro}" "\n" r"\abx@aux@cite{0}{2101.00001}" "\n")
    return Core(Config(library=str(lib), folders=["papers"], git_pull_on_start=False)), proj


def test_scan_and_write(tmp_path):
    c, proj = make(tmp_path)
    p = cites.scan(str(proj), c.bib.by_key)                  # a folder: finds main.tex
    assert p.tex.endswith("main.tex") and p.out == str(proj / "refs.bib")
    assert [x.key for x in p.cited] == ["MR1", "2101.00001", "Part", "mr1", "MR9999999", "FromMacro"]
    assert [x.key for x in p.missing] == ["mr1", "MR9999999", "FromMacro"]
    assert p.missing[0].near == "MR1"                         # wrong case
    assert c.write_cites(p) == 4                              # MR1, 2101.00001, Part and its crossref Vol
    out = (proj / "refs.bib").read_text()
    assert out.startswith(cites.MARK) and "Unused" not in out
    assert "@Proceedings{Vol," in out
    assert "Preprint, arXiv:2101.00001" in out and "Doe, J." in out   # cleaned like the export
    assert cites.is_generated(str(proj / "refs.bib"))


def test_never_overwrites_papers_bib(tmp_path):
    c, proj = make(tmp_path)
    (proj / "main.tex").write_text(MAIN.replace(r"\bibliography{refs}", r"\bibliography{../lib/papers}"))
    p = cites.scan(str(proj / "main.tex"), c.bib.by_key)
    with pytest.raises(ValueError):
        c.write_cites(p)
    assert "Unused" in (tmp_path / "lib" / "papers.bib").read_text()


def test_query_for_missing_keys():
    assert query_for_key("MR4914062") == ("mr", "MR4914062")
    assert query_for_key("2310.04609") == ("arxiv", "2310.04609")
    assert query_for_key("BauerschmidtBodineau2019") == ("mr", "au:Bauerschmidt au:Bodineau y:2019")


def test_cites_list_lookup_and_return(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    c, proj = make(tmp_path)
    (proj / "refs.bib").write_text("% my own file\n")
    searched = []
    monkeypatch.setattr(Main, "online_search", lambda self, source, q: searched.append((source, q)))

    async def until(app, pilot, name):
        for _ in range(30):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == name:
                return app.screen

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            scr.input.value = f"/cites {proj}"
            await pilot.press("enter")
            await until(app, pilot, "Choice")                 # refs.bib is not ours: ask first
            await pilot.press("enter")                        # default: Cancel
            await pilot.pause(0.2)
            assert (proj / "refs.bib").read_text() == "% my own file\n"
            scr.input.value = "/cites"                        # again, the same project
            await pilot.press("enter")
            await until(app, pilot, "Choice")
            await pilot.press("1")
            await pilot.pause(0.3)
            assert scr.mode == "cites" and (proj / "refs.bib").read_text().startswith(cites.MARK)
            assert [x.key for x in scr.items[:3]] == ["mr1", "MR9999999", "FromMacro"]   # missing first
            scr.results.cursor = 1
            await pilot.press("enter")                        # look up MR9999999 …
            await pilot.pause(0.2)
            assert scr.mode == "mr" and searched[-1] == ("mr", "MR9999999")
            c.bib.append_entry("@Article{MR9999999,\n  author = {New, A.},\n  title = {Found it},\n}")
            c.refresh()
            scr._add_done("MR9999999", None, "add")           # … added: back, .bib rewritten
            await pilot.pause(0.3)
            assert scr.mode == "cites"
            assert "MR9999999" in (proj / "refs.bib").read_text()
            assert [x.key for x in scr.items if not x.found] == ["mr1", "FromMacro"]
            assert scr.selected().key == "FromMacro"          # the next missing key
    asyncio.run(main())
