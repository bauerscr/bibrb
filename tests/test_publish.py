import asyncio

from bibrb import publish as P
from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.sources import Hit

BIB = r"""@Misc{Bord15,
  author        = {Bordenave, Charles},
  title         = {A new proof of {F}riedman's second eigenvalue theorem},
  year          = {2015},
  note          = {Preprint, arXiv:1502.04482},
  groups        = {Random graphs},
  file          = {:papers/Bordenave--Alon.pdf:PDF},
}

@Misc{1510.08605,
  author = {Ameur, Yacin},
  title  = {A density theorem for weighted {F}ekete sets},
  year   = {2015},
}

@Article{MR3687124,
  author   = {Ameur, Yacin},
  title    = {A density theorem for weighted {F}ekete sets},
  journal  = {Int. Math. Res. Not. IMRN},
  year     = {2017},
  mrnumber = {3687124},
}
"""

BORD = Hit("mathscinet", "MR4203039", "A new proof of Friedman's second eigenvalue theorem and its extension "
           "to random lifts", ["Bordenave, Charles"], "2020", venue="Ann. Sci. Éc. Norm. Supér.", mrnumber="4203039",
           arxiv="1502.04482",
           bibtex="@Article{MR4203039,\n  author = {Bordenave, Charles},\n  title = {A new proof of {F}riedman's second eigenvalue theorem},\n"
                  "  journal = {Ann. Sci. \\'Ec. Norm. Sup\\'er. (4)},\n  year = {2020},\n  mrnumber = {4203039},\n}")
AMEUR = Hit("mathscinet", "MR3687124", "A density theorem for weighted Fekete sets", ["Ameur, Yacin"], "2017",
            mrnumber="3687124", arxiv="",
            bibtex="@Article{MR3687124,\n  author = {Ameur, Yacin},\n  title = {A density theorem},\n  mrnumber = {3687124},\n}")


def core(tmp_path):
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers" / "Bordenave--Alon.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text(BIB)
    return Core(Config(library=str(tmp_path), folders=["papers"]))


def test_matching_rules(tmp_path):
    c = core(tmp_path)
    b, a = c.bib.by_key["Bord15"], c.bib.by_key["1510.08605"]
    assert P.find_published(b, "q", lambda q: [BORD]) == (BORD, "arXiv id")
    assert P.find_published(a, "q", lambda q: [AMEUR]) == (AMEUR, "title")
    other = Hit("mathscinet", "MR1", AMEUR.title, AMEUR.authors, "2017", arxiv="9999.99999")
    assert P.find_published(a, "q", lambda q: [other]) == (None, "")      # linked to a different preprint
    assert [e.key for e in P.candidates(c.entries)] == ["Bord15", "1510.08605"]
    assert P.lookup(a, "q", lambda q: [AMEUR], c.bib.by_key).status == "exists"


def test_publish_replaces_and_merges(tmp_path):
    c = core(tmp_path)
    assert c.publish("Bord15", BORD) == "MR4203039"
    e = c.bib.by_key["MR4203039"]
    assert "Bord15" not in c.bib.by_key
    assert e.files == ["papers/Bordenave--Alon.pdf"] and c.status["MR4203039"] == "ok"
    assert (e.get("eprint"), e.get("archiveprefix"), e.get("groups")) == ("1502.04482", "arXiv", "Random graphs")
    assert c.publish("1510.08605", AMEUR) == "MR3687124"                 # already there: merged
    assert "1510.08605" not in c.bib.by_key and len(c.entries) == 2
    assert c.bib.by_key["MR3687124"].get("eprint") == "1510.08605"


def test_ctrl_p_on_selected_preprint(tmp_path, monkeypatch):
    c = core(tmp_path)
    monkeypatch.setattr(c.msn, "search", lambda q: [BORD])

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"friedman")
            await pilot.pause(0.1)
            await pilot.press("ctrl+p")
            for _ in range(30):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            assert app.screen.choices[0][0] == "Replace Bord15 by MR4203039"
            await pilot.press("1")
            await pilot.pause(0.3)
            assert "MR4203039" in c.bib.by_key
            assert scr.selected().key == "MR4203039"
    asyncio.run(main())


def test_publish_mode_acceptall_only_certain(tmp_path, monkeypatch):
    c = core(tmp_path)
    monkeypatch.setattr(c.msn, "search", lambda q: [BORD] if "Bordenave" in q else [AMEUR])
    monkeypatch.setattr(P, "lookup", P.lookup)

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/published", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            st = {p.key: (p.status, p.how) for p in scr.publish_props}
            assert st == {"Bord15": ("found", "arXiv id"), "1510.08605": ("exists", "title")}
            await pilot.press(*"/acceptall", "enter")
            await pilot.pause(0.2)
            await pilot.press("1")
            await pilot.pause(0.3)
            assert "MR4203039" in c.bib.by_key and "1510.08605" in c.bib.by_key   # title match left for review
            assert [p.key for p in scr.publish_props] == ["1510.08605"]
    asyncio.run(main())
