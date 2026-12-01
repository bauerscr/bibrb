import asyncio

from bibrb import lookup as L
from bibrb.app import BibApp
from bibrb.ui.modes.find import FindMode
from bibrb.config import Config
from bibrb.core import Core
from bibrb.pdfs import Library
from bibrb.sources import Hit


def hit(source, key, title, authors, arxiv=""):
    return Hit(source, key, title, authors, "2020", arxiv=arxiv,
               mrnumber=key[2:] if key.startswith("MR") else "",
               bibtex=f"@Article{{{key},\n  author = {{{' and '.join(authors)}}},\n  title  = {{{title}}},\n}}")


AX = {"1309.1380": hit("arxiv", "1309.1380", "Belief propagation and block models", ["Mossel, Elchanan"], "1309.1380"),
      "2508.13778": hit("arxiv", "2508.13778", "The subcritical sine-Gordon model", ["Pelaic, Jaka"], "2508.13778")}
MR = [hit("mathscinet", "MR3543895", "Belief propagation and block models", ["Mossel, Elchanan"], "1309.1380"),
      hit("mathscinet", "MR937825", "Functional representation for fermionic quantum fields", ["Feldman, J."])]


def fake_ax(q):
    return [h for k, h in AX.items() if k in q]


def fake_mr(q):
    ql = q.lower()
    return [h for h in MR if any(w.lower() in ql for w in h.title.split()[:2])]


TEXT = {"0036613.pdf": "~\nI\nFUNCTIONAL REPRESENTATION FOR\nFERMIONIC QUANTUM FIELDS*\nJoel Feldman\n",
        "1309.1380v2.pdf": "arXiv:1309.1380v2 [math.PR] 1 Feb 2015\nBelief Propagation\n"}


def finder(tmp_path):
    return L.Finder(fake_ax, fake_mr, cache_path=str(tmp_path / "cache.json"),
                    arxiv_rate=L.RateLimit(0), mr_rate=L.RateLimit(0),
                    read_text=lambda p: TEXT.get(p.rsplit("/", 1)[-1], ""))


def make_lib(tmp_path):
    (tmp_path / "papers").mkdir()
    for n in ["1309.1380v2.pdf", "0036613.pdf", "Smith--Nothing-to-see-here.pdf"]:
        (tmp_path / "papers" / n).write_bytes(b"%PDF-1.4")
    (tmp_path / "Pelaic2025 - The Subcritical Sine Gordon Model.pdf").write_bytes(b"%PDF-1.4")
    lib = Library(str(tmp_path), ["papers"])
    lib.scan()
    return lib


def test_guess_title():
    assert L.guess_title(TEXT["0036613.pdf"]) == "FUNCTIONAL REPRESENTATION FOR FERMIONIC QUANTUM FIELDS"
    assert L.arxiv_in_text(TEXT["1309.1380v2.pdf"]) == "1309.1380"


def test_lookup_rules(tmp_path):
    lib = make_lib(tmp_path)
    f = finder(tmp_path)
    by = {d.name: f.lookup(d) for d in lib.files}
    p = by["1309.1380v2.pdf"]                         # arXiv id + published version → MathSciNet
    assert (p.status, p.hit.key) == ("add", "MR3543895") and "published" in p.note
    p = by["Pelaic2025 - The Subcritical Sine Gordon Model.pdf"]   # arXiv only
    assert p.status == "none" or p.hit.source in ("arxiv", "mathscinet")
    p = by["0036613.pdf"]                             # cryptic name: title from the first page
    assert (p.status, p.hit.key) == ("add", "MR937825")
    assert by["Smith--Nothing-to-see-here.pdf"].status == "none"
    # cached: second run does not search
    f2 = L.Finder(lambda q: 1 / 0, lambda q: 1 / 0, cache_path=str(tmp_path / "cache.json"))
    f.save()
    f2.__post_init__()
    assert f2.lookup(lib.by_rel["papers/0036613.pdf"]).hit.key == "MR937825"


BIB = "@Article{Feld,\n  author = {Feldman, J.},\n  title = {Functional representation for fermionic quantum fields},\n}\n"


def test_find_ui(tmp_path, monkeypatch):
    make_lib(tmp_path)
    (tmp_path / "papers.bib").write_text(BIB)
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    monkeypatch.setattr(FindMode, "_get_finder", lambda self: finder(tmp_path))

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.pause(0.1)
            await pilot.press(*"/find papers", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            st = {p.file.name: (p.status, p.hit.key if p.hit else "", p.entry_key) for p in scr.proposals}
            assert st["0036613.pdf"] == ("existing", "MR937825", "Feld")     # same title as existing entry
            assert st["1309.1380v2.pdf"][:2] == ("add", "MR3543895")
            # skip the 'nothing' one
            names = [p.file.name for p in scr.items]
            scr.results.cursor = names.index("Smith--Nothing-to-see-here.pdf")
            await pilot.press("ctrl+s")
            await pilot.pause(0.1)
            assert "Smith--Nothing-to-see-here.pdf" not in [p.file.name for p in scr.proposals]
            # add + link the published paper through the add dialog
            scr.results.cursor = [p.file.name for p in scr.items].index("1309.1380v2.pdf")
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert app.screen.choices[0][0].startswith("Add and link 1309.1380v2.pdf")
            await pilot.press("1")
            for _ in range(30):
                await pilot.pause(0.1)
                if "MR3543895" in core.bib.by_key:
                    break
            await pilot.pause(0.2)
            assert scr.mode == "find"
            assert core.bib.by_key["MR3543895"].files == ["papers/1309.1380v2.pdf"]
            # accept the rest in bulk: links 0036613.pdf to the existing entry
            await pilot.press(*"/acceptall 90", "enter")
            await pilot.pause(0.2)
            await pilot.press("1")
            await pilot.pause(0.3)
    asyncio.run(main())
    assert core.bib.by_key["Feld"].files == ["papers/0036613.pdf"]


def test_find_selected_pending_is_looked_up_now(tmp_path, monkeypatch):
    make_lib(tmp_path)
    (tmp_path / "papers.bib").write_text("@Misc{Z,\n  title = {Unrelated},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    f = finder(tmp_path)
    import threading
    gate = threading.Event()
    slow_ax = f.search_arxiv

    def blocked_ax(q):                 # the background lookup is stuck on its first document
        gate.wait(10)
        return slow_ax(q)
    bg = L.Finder(blocked_ax, fake_mr, cache_path="", arxiv_rate=L.RateLimit(0), mr_rate=L.RateLimit(0),
                  read_text=f.read_text)
    calls = {"n": 0}

    def get_finder(self):
        calls["n"] += 1
        return bg if calls["n"] == 1 else f      # first call: background worker; then: priority lookup
    monkeypatch.setattr(FindMode, "_get_finder", get_finder)

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/find", "enter")
            await pilot.pause(0.3)
            names = [p.file.name for p in scr.items]
            scr.results.cursor = names.index("0036613.pdf")
            assert scr.selected().status == "pending"
            await pilot.press("enter")
            for _ in range(30):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            assert app.screen.choices[0][0] == "Add and link 0036613.pdf"
            gate.set()
    asyncio.run(main())


def test_no_match_offers_search_and_returns_to_find(tmp_path, monkeypatch):
    make_lib(tmp_path)
    (tmp_path / "papers.bib").write_text("@Misc{Z,\n  title = {Unrelated},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    monkeypatch.setattr(FindMode, "_get_finder", lambda self: finder(tmp_path))
    found = Hit("mathscinet", "MR5", "Nothing to see here", ["Smith, John"], "2001", mrnumber="5",
                bibtex="@Article{MR5,\n  author = {Smith, John},\n  title = {Nothing to see here},\n}")
    queries = []
    monkeypatch.setattr(core.msn, "search", lambda q: (queries.append(q), [found])[1])

    async def wait_choice(app, pilot):
        for _ in range(40):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Choice":
                return

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/find", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            scr.results.cursor = [p.file.name for p in scr.items].index("Smith--Nothing-to-see-here.pdf")
            await pilot.press("enter")
            await wait_choice(app, pilot)
            kinds = [c for _, c in app.screen.choices]
            assert kinds == ["mr", "arxiv", "open", "skip", None]
            assert app.screen.choices[0][0] == "Search MathSciNet:  au:Smith ti:Nothing ti:see ti:here"
            await pilot.press("1")                                 # search MathSciNet
            for _ in range(30):
                await pilot.pause(0.1)
                if scr.hits["mr"]:
                    break
            assert scr.mode == "mr" and queries == ["au:Smith ti:Nothing ti:see ti:here"]
            await pilot.press("enter")                             # add the hit …
            await wait_choice(app, pilot)
            assert app.screen.choices[0][0] == "Add and link Smith--Nothing-to-see-here.pdf"
            await pilot.press("1")
            for _ in range(30):
                await pilot.pause(0.1)
                if scr.mode == "find":
                    break
            assert scr.mode == "find"                              # … and back in /find
            assert "Smith--Nothing-to-see-here.pdf" not in [p.file.name for p in scr.proposals]
    asyncio.run(main())
    assert core.bib.by_key["MR5"].files == ["papers/Smith--Nothing-to-see-here.pdf"]


def test_find_cursor_stays_when_results_arrive(tmp_path, monkeypatch):
    (tmp_path / "papers").mkdir()
    for i in range(40):
        (tmp_path / "papers" / f"Author{i:02d}--Some-title-{i}.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text("@Misc{Z,\n  title = {Unrelated},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    import threading
    release = threading.Event()

    def slow_mr(q):
        release.wait(10)
        return []
    monkeypatch.setattr(FindMode, "_get_finder", lambda self: L.Finder(lambda q: [], slow_mr, cache_path="",
                        arxiv_rate=L.RateLimit(0), mr_rate=L.RateLimit(0), read_text=lambda p: ""))

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(120, 24)) as pilot:          # short window: the list scrolls
            scr = app.screen
            await pilot.press(*"/find papers", "enter")
            await pilot.pause(0.3)
            for _ in range(25):
                await pilot.press("down")
            await pilot.pause(0.1)
            sel, row = scr.selected().file.rel, scr.results.cursor - scr.results.top
            assert scr.results.top > 0
            release.set()                                          # results for all documents arrive
            for _ in range(60):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            assert all(p.status == "none" for p in scr.proposals)
            assert scr.selected().file.rel == sel                  # same document selected …
            assert scr.results.cursor - scr.results.top == row     # … on the same screen line
    asyncio.run(main())


def test_find_without_words_looks_nothing_up(tmp_path, monkeypatch):
    make_lib(tmp_path)
    (tmp_path / "papers.bib").write_text("@Misc{Z,\n  title = {Unrelated},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    calls = []
    monkeypatch.setattr(FindMode, "_get_finder", lambda self: L.Finder(lambda q: (calls.append(q), [])[1],
                        lambda q: (calls.append(q), [])[1], cache_path="", arxiv_rate=L.RateLimit(0),
                        mr_rate=L.RateLimit(0), read_text=lambda p: ""))

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/find", "enter")
            await pilot.pause(0.5)
            assert scr.mode == "find" and len(scr.items) == 4 and not scr.busy_msg
            assert all(p.status == "pending" for p in scr.proposals) and calls == []
    asyncio.run(main())


def test_find_link_moves_to_next_document(tmp_path, monkeypatch):
    (tmp_path / "papers").mkdir()
    for i in range(6):
        (tmp_path / "papers" / f"Author{i}--Title-number-{i}.pdf").write_bytes(b"%PDF")
    (tmp_path / "papers.bib").write_text("".join(
        f"@Article{{K{i},\n  author = {{Author{i}, A.}},\n  title = {{Title number {i}}},\n}}\n\n" for i in range(6)))
    core = Core(Config(library=str(tmp_path), folders=["papers"]))

    def proposal_for(d):
        i = int(d.name[6])
        return L.Proposal(d, "add", Hit("mathscinet", f"MR{i}", f"Title number {i}", [f"Author{i}, A."], "2000",
                                        mrnumber=str(i)), 100.0)
    monkeypatch.setattr(FindMode, "_get_finder", lambda self: type("F", (), {
        "lookup": lambda s, d, refresh=False: proposal_for(d), "cached": lambda s, d: None,
        "save": lambda s: None})())

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/find papers", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            assert all(p.status == "existing" for p in scr.proposals)      # entries exist, no file
            names = [p.file.name for p in scr.items]
            scr.results.cursor = 2
            await pilot.press("enter")                                    # link to the existing entry
            for _ in range(30):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            await pilot.press("1")
            await pilot.pause(0.3)
            assert names[2] not in [p.file.name for p in scr.items]       # linked → removed
            assert scr.results.cursor == 2 and scr.selected().file.name == names[3]   # next one
    asyncio.run(main())
