import asyncio

from bibrb import filters as F
from bibrb.app import BibApp
from bibrb.bibfile import parse_entry
from bibrb.config import Config
from bibrb.core import Core

BIB = r"""@Article{A,
  author = {Doe, Jane},
  title  = {First},
  year   = {2020},
  groups = {Spin, Spin dynamics},
}

@Article{B,
  author = {Roe, Rick},
  title  = {Second},
  year   = {2021},
  groups = {Spin glass},
}

@Article{C,
  author = {Poe, Pat},
  title  = {Third},
  year   = {2022},
}
"""


def E(raw):
    return parse_entry(raw)


def test_group_filter():
    es = [E(x) for x in BIB.strip().split("\n\n")]
    m = lambda q: [e.key for e in es if F.Filter.parse(q).matches(e)]
    assert m("g:Spin") == ["A"]                          # whole names: not "Spin glass"
    assert m("g:spin dynamics") == ["A"]                 # case-insensitive, value with spaces
    assert m("g:Spin g:Spin dynamics") == ["A"] and m("g:Spin g:Spin glass") == []    # all must match
    assert m("g:Spin glass y:2021") == ["B"]
    assert F.Filter.parse(F.Filter.parse("au:Doe g:Spin dynamics").describe()) == F.Filter.parse("au:Doe g:Spin dynamics")
    counts = F.group_counts(es)
    labels = [c[0] for c in F.complete("g:spin", {}, {}, groups=counts)]
    assert labels[:3] == ["Spin", "Spin dynamics", "Spin glass"] and "g:" in labels


def test_set_groups(tmp_path):
    (tmp_path / "papers.bib").write_text(BIB)
    c = Core(Config(library=str(tmp_path), folders=[]))
    c.set_groups("C", ["RG"])
    assert c.bib.by_key["C"].get("groups") == "RG" and c.groups["RG"] == 1
    c.set_groups("A", ["Spin dynamics"])
    assert c.bib.by_key["A"].get("groups") == "Spin dynamics"
    c.set_groups("B", [])
    assert "groups" not in c.bib.by_key["B"].fields


def test_ctrl_g_picker(tmp_path):
    (tmp_path / "papers.bib").write_text(BIB)
    c = Core(Config(library=str(tmp_path), folders=[]))

    async def wait_picker(app, pilot):
        for _ in range(30):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Picker":
                return

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.press(*"Third")
            await pilot.pause(0.1)
            await pilot.press("ctrl+g")
            await wait_picker(app, pilot)
            assert [g for _, g in app.screen.items] == ["Spin", "Spin dynamics", "Spin glass"]
            await pilot.press(*"spin glass", "enter")                 # add an existing group
            await wait_picker(app, pilot)                             # reopened
            assert c.bib.by_key["C"].get("groups") == "Spin glass"
            await pilot.press(*"Lace expansion")                      # a new group
            await pilot.pause(0.1)
            assert app.screen.items[-1] == ("new", "Lace expansion")
            await pilot.press("enter")
            await wait_picker(app, pilot)
            assert c.bib.by_key["C"].get("groups") == "Spin glass, Lace expansion"
            await pilot.press(*"spin glass", "enter")                 # toggle off again
            await wait_picker(app, pilot)
            await pilot.press("escape")
            await pilot.pause(0.1)
            assert c.bib.by_key["C"].get("groups") == "Lace expansion"
            await pilot.press("ctrl+u", *"/filter g:Lace expansion", "enter")
            await pilot.pause(0.2)
            assert [e.key for e in app.screen.items] == ["C"]
    asyncio.run(main())
