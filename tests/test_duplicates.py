import asyncio
import os

from bibrb.app import BibApp
from bibrb.bibfile import parse_entry
from bibrb.config import Config
from bibrb.core import Core

BIB = r"""@Misc{2202.02295,
  author        = {Bauerschmidt, Roland and Dagallier, Benoit},
  title         = {Log-{S}obolev inequality for the $\varphi^4_2$ and $\varphi^4_3$ measures},
  year          = {2022},
  eprint        = {2202.02295},
  archiveprefix = {arXiv},
  groups        = {LSI},
  file          = {:papers/BD.pdf:PDF},
}

@Article{MR4720217,
  author   = {Bauerschmidt, Roland and Dagallier, Benoit},
  title    = {Log-{S}obolev inequality for the {$\varphi^4_2$} and {$\varphi^4_3$} measures},
  journal  = {Comm. Pure Appl. Math.},
  year     = {2024},
  groups   = {RG},
  mrnumber = {4720217},
}

@Article{Aiz1,
  author   = {Aizenman, Michael},
  title    = {Rigorous studies of critical behavior},
  year     = {1984},
  mrnumber = {781958},
}

@Article{Aiz2,
  author   = {Aizenman, Michael},
  title    = {Rigorous studies of critical behavior},
  year     = {1986},
  mrnumber = {873969},
}

@Article{S1,
  author = {Fr{\"o}hlich, J{\"u}rg},
  title  = {Schwinger functions and their generating functionals. I},
  year   = {1974},
}

@Article{S2,
  author = {Fr{\"o}hlich, J{\"u}rg},
  title  = {Schwinger functions and their generating functionals. II},
  year   = {1977},
}

@Article{P1,
  author = {Doe, Jane},
  title  = {A long enough title about random matrices},
  year   = {2015},
}

@Article{P1err,
  author = {Doe, Jane},
  title  = {Erratum: A long enough title about random matrices},
  year   = {2016},
}

@Article{X1,
  author = {Roe, Rick},
  title  = {Spectral gap for something},
  doi    = {10.1000/XYZ},
}

@Article{X2,
  author = {Roe, R.},
  title  = {A different title},
  doi    = {https://doi.org/10.1000/xyz},
}
"""


def core(tmp_path):
    (tmp_path / "papers").mkdir(exist_ok=True)
    (tmp_path / "papers" / "BD.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "papers.bib").write_text(BIB)
    return Core(Config(library=str(tmp_path), folders=["papers"]))


def test_groups(tmp_path):
    c = core(tmp_path)
    gs = {frozenset(g.keys): g for g in c.duplicate_groups()}
    assert set(gs) == {frozenset({"2202.02295", "MR4720217"}), frozenset({"X1", "X2"})}
    g = gs[frozenset({"2202.02295", "MR4720217"})]
    assert g.keep == "MR4720217" and not g.strong and g.reasons == ["same title"]
    assert gs[frozenset({"X1", "X2"})].strong                      # DOI, case/prefix-insensitive


def test_merge(tmp_path):
    c = core(tmp_path)
    c.merge("MR4720217", ["2202.02295"])
    assert "2202.02295" not in c.bib.by_key
    e = c.bib.by_key["MR4720217"]
    assert e.files == ["papers/BD.pdf"] and c.status["MR4720217"] == "ok"   # file carried over
    assert e.get("groups") == "RG, LSI"
    assert e.get("eprint") == "2202.02295" and e.get("archiveprefix") == "arXiv"
    assert parse_entry(e.raw).key == "MR4720217"
    assert not c.duplicate_groups()[0].keys.count("2202.02295")
    assert "\n\n\n" not in c.bib.text                                       # no holes left


def test_delete_with_trash(tmp_path, monkeypatch):
    c = core(tmp_path)
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        os.remove(cmd[-1])

        class R:
            returncode, stderr = 0, ""
        return R()
    monkeypatch.setattr("bibrb.core.subprocess.run", fake_run)
    assert c.delete("2202.02295", trash_files=True) == ["papers/BD.pdf"]
    assert calls == [["gio", "trash", str(tmp_path / "papers" / "BD.pdf")]]
    assert "2202.02295" not in c.bib.by_key


def test_delete_key_and_dups_ui(tmp_path):
    c = core(tmp_path)

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.pause(0.1)
            await pilot.press(*"Aiz1")
            await pilot.press("home", "delete")                   # Del while typing: deletes a char
            await pilot.pause(0.1)
            assert scr.input.value == "iz1"
            await pilot.press("end", "ctrl+u", *"Aiz2")             # search, cursor at the end
            await pilot.pause(0.1)
            assert [e.key for e in scr.items] == ["Aiz2"]
            await pilot.press("delete")                            # nothing after the cursor → delete entry
            await pilot.pause(0.2)
            assert [c_[1] for c_ in app.screen.choices] == ["entry", None]
            await pilot.press("enter")                             # default is Cancel
            await pilot.pause(0.2)
            assert "Aiz2" in c.bib.by_key and app.screen is scr
            await pilot.press("delete")
            await pilot.pause(0.2)
            await pilot.press("1")
            await pilot.pause(0.2)
            assert "Aiz2" not in c.bib.by_key
            await pilot.press("end", "ctrl+u")
            await pilot.pause(0.1)
            await pilot.press(*"/duplicates", "enter")
            await pilot.pause(0.2)
            assert scr.mode == "dups" and len(scr.items) == 2
            await pilot.press(*"/acceptall", "enter")                # merges the DOI group only
            await pilot.pause(0.2)
            await pilot.press("1")
            await pilot.pause(0.2)
            assert {"X1", "X2"} & set(c.bib.by_key) and len({"X1", "X2"} & set(c.bib.by_key)) == 1
            assert len(scr.items) == 1
            await pilot.press("enter")                                # title group: dialog
            await pilot.pause(0.2)
            assert app.screen.choices[0][1] == "MR4720217"
            await pilot.press("1")
            await pilot.pause(0.2)
            assert "2202.02295" not in c.bib.by_key and scr.items == []
    asyncio.run(main())


def test_merge_normalises_arxiv_id():
    from bibrb.duplicates import merged_raw
    keep = parse_entry("@Article{MR1,\n  title = {T},\n  mrnumber = {1},\n}")
    for other in ["@Misc{1504.05170,\n  title = {T},\n  note = {Preprint},\n}",                       # key only
                  "@Misc{X,\n  title = {T},\n  eprint = {arXiv:1504.05170},\n}",                     # prefix
                  "@Misc{Y,\n  title = {T},\n  eprint = {https://arxiv.org/abs/1504.05170v3},\n}",   # url + version
                  "@Misc{Z,\n  title = {T},\n  note = {Preprint, arXiv:1504.05170v2},\n}"]:         # note only
        m = parse_entry(merged_raw(keep, [parse_entry(other)], {}))
        assert (m.get("eprint"), m.get("archiveprefix")) == ("1504.05170", "arXiv"), other
    # an arXiv id the kept entry already has stays as it is
    k2 = parse_entry("@Article{MR2,\n  title = {T},\n  eprint = {arXiv:1111.1111},\n}")
    m = parse_entry(merged_raw(k2, [parse_entry("@Misc{1504.05170,\n  title = {T},\n}")], {}))
    assert m.get("eprint") == "arXiv:1111.1111" and not m.get("archiveprefix")


def test_delete_key_in_other_modes(tmp_path, monkeypatch):
    c = core(tmp_path)
    (tmp_path / "papers" / "loose.pdf").write_bytes(b"%PDF")
    c.lib.scan()
    c.refresh()
    trashed = []

    class R:
        returncode, stderr = 0, ""

    def fake_run(cmd, **kw):
        trashed.append(cmd[-1])
        os.remove(cmd[-1])
        return R()
    monkeypatch.setattr("bibrb.core.subprocess.run", fake_run)

    async def until_choice(app, pilot):
        for _ in range(30):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Choice":
                return

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            # duplicates: choose which entry of the group to delete
            await pilot.press(*"/duplicates", "enter")
            await pilot.pause(0.2)
            scr.results.cursor = [set(g.keys) for g in scr.items].index({"2202.02295", "MR4720217"})
            await pilot.press("delete")
            await until_choice(app, pilot)
            assert [k for _, k in app.screen.choices] == ["2202.02295", "MR4720217", None]
            await pilot.press("1")                                  # delete 2202.02295 …
            await until_choice(app, pilot)
            await pilot.press("1")                                  # … entry only (keep the PDF)
            await pilot.pause(0.3)
            assert "2202.02295" not in c.bib.by_key
            assert all("2202.02295" not in g.keys for g in scr.dup_groups) and len(scr.items) == 1
            # files: Delete moves an unlinked document to the trash
            await pilot.press("escape")
            await pilot.press(*"/files", "enter")
            await pilot.pause(0.2)
            names = [d.name for d in scr.items]
            scr.results.cursor = names.index("loose.pdf")
            await pilot.press("delete")
            await until_choice(app, pilot)
            await pilot.press("enter")                              # default: Cancel
            await pilot.pause(0.1)
            assert not trashed
            await pilot.press("delete")
            await until_choice(app, pilot)
            await pilot.press("1")
            await pilot.pause(0.3)
            assert trashed and trashed[0].endswith("loose.pdf")
            assert "loose.pdf" not in [d.name for d in scr.items]
    asyncio.run(main())
