"""Full-text search (/text)."""
import asyncio
import os

from bibrb import fulltext as ft
from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.ui.modes import text as text_mode

TEXT = {
    "a.pdf": "Title page\fWe use the Polchinski equation to prove a log-Sobolev inequality.\f"
             "References\fAppendix: Polchinski once more, and Sobolev.",
    "b.pdf": "On the Gaußian free field and the Liouville measure. Ergodicité.",
    "c.pdf": "Nothing relevant here; the Polchinski name appears without the other word.",
}


class Doc:
    def __init__(self, root, rel):
        self.rel, self.path = rel, os.path.join(root, rel)


def fake_extract(path, timeout=120):
    return TEXT.get(os.path.basename(path), "")


def make_docs(tmp_path, names=("a.pdf", "b.pdf", "c.pdf")):
    (tmp_path / "papers").mkdir(exist_ok=True)
    for n in names:
        (tmp_path / "papers" / n).write_bytes(b"%PDF")
    return [Doc(str(tmp_path), f"papers/{n}") for n in names]


def rels(hits):
    return [h.rel for h in hits]


def test_index_and_search(tmp_path, monkeypatch):
    monkeypatch.setattr(ft, "extract", fake_extract)
    monkeypatch.setattr(ft, "STALE_MAX", 10)                      # no rebuild until tested below
    docs = make_docs(tmp_path)
    idx = ft.FullText(str(tmp_path / "ft.sqlite"))
    assert idx.update(docs) == 3 and idx.count() == 3
    assert idx.update(docs) == 0                                  # nothing changed
    assert set(rels(idx.search("polchinski"))) == {"papers/a.pdf", "papers/c.pdf"}
    [a] = idx.search("polchinski sobolev")                        # every word
    assert a.rel == "papers/a.pdf" and a.pages == [2, 4] and a.together
    assert idx.search('"log sobolev inequality"')[0].pages == [2]
    assert idx.search("gaussian") == []                           # ß is not ss for the tokenizer …
    assert rels(idx.search("ergodicite")) == ["papers/b.pdf"]     # … but accents are ignored
    [split] = idx.search("title appendix")                        # in the document, never on one page
    assert not split.together and split.pages == [1]
    idx.search('NOT a OR ( "')                                    # odd input does not raise
    # a changed file is read again, a removed one forgotten
    monkeypatch.setitem(TEXT, "c.pdf", "Now about the sine-Gordon model.")
    p = tmp_path / "papers" / "c.pdf"
    p.write_bytes(b"%PDF-changed")
    assert idx.update(docs) == 1 and rels(idx.search("polchinski")) == ["papers/a.pdf"]
    assert idx.update(docs[:2]) == 0 and idx.count() == 2 and idx.search("gordon") == []
    # left-over rows of replaced documents: rebuilt once too many
    monkeypatch.setattr(ft, "STALE_MAX", 0.5)
    assert idx.update(docs) == 3 and idx.count() == 3                 # 2 replaced > 0.5 * 2: rebuilt
    assert rels(idx.search("gordon")) == ["papers/c.pdf"]


def test_old_index_is_rebuilt(tmp_path):
    import sqlite3
    path = tmp_path / "ft.sqlite"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE docs (id INTEGER PRIMARY KEY, rel TEXT UNIQUE, mtime REAL, size INTEGER)")
    c.execute("INSERT INTO docs (rel, mtime, size) VALUES ('papers/old.pdf', 1, 1)")
    c.commit()
    c.close()
    assert ft.FullText(str(path)).count() == 0                    # version 1: start over


def test_passages():
    ps = ft.passages(TEXT["a.pdf"], "polchinski sobolev")
    assert [p.page for p in ps] == [2, 4] and "Polchinski" in ps[0].text
    assert [p.page for p in ft.passages(TEXT["a.pdf"], "polchinski", pages={4})] == [4]
    words = [ps[0].text[a:b] for a, b in ps[0].spans]
    assert "Polchinski" in words and "Sobolev" in words
    assert ft.match_expr('log-Sobolev "Polchinski flow"') == '"log Sobolev" AND "Polchinski flow"'


def test_text_list(tmp_path, monkeypatch):
    monkeypatch.setattr(ft, "extract", fake_extract)
    monkeypatch.setattr(text_mode, "extract", fake_extract)
    make_docs(tmp_path)
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, Jane},\n  title = {Gradient flows},\n"
                                         "  file = {:papers/a.pdf:PDF},\n}\n")
    c = Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))
    opened = []

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(150, 36)) as pilot:
            scr = app.screen
            monkeypatch.setattr(scr, "open_at_page", lambda path, page: opened.append((path, page)))
            for _ in range(50):
                await pilot.pause(0.1)
                if scr.fulltext is not None and scr.fulltext.count() == 3:
                    break
            scr.input.value = "/text polchinski"
            await pilot.press("enter")
            await pilot.pause(0.3)
            assert scr.mode == "text"
            hits = {h.rel: (h.keys, h.pages) for h in scr.items}
            assert hits == {"papers/a.pdf": (["A"], [2, 4]), "papers/c.pdf": ([], [1])}
            scr.results.cursor = [h.rel for h in scr.items].index("papers/a.pdf")
            await pilot.pause(0.5)
            assert [p.page for p in scr.modes["text"]._passages[("papers/a.pdf", "polchinski")]] == [2, 4]
            await pilot.press("enter")                           # two pages: which one?
            for _ in range(20):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            await pilot.press("2")
            await pilot.pause(0.1)
            assert opened[-1][0].endswith("a.pdf") and opened[-1][1] == 4
            await pilot.press(*" sobolev")                       # typing searches again
            await pilot.pause(0.3)
            assert [h.rel for h in scr.items] == ["papers/a.pdf"]
    asyncio.run(main())


def test_page_command(monkeypatch):
    from bibrb.ui import style
    monkeypatch.setattr(style.shutil, "which", lambda name: "/usr/bin/evince")
    assert style.page_command("", "/x/a b.pdf", 7) == ["evince", "--page-index=7", "/x/a b.pdf"]
    assert style.page_command("okular -p {page} {file}", "/x/a.pdf", 3) == ["okular", "-p", "3", "/x/a.pdf"]
    monkeypatch.setattr(style.shutil, "which", lambda name: None)
    assert style.page_command("", "/x/a.pdf", 3) is None


def test_export_for_the_ipad(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(ft, "extract", fake_extract)
    docs = make_docs(tmp_path)
    (tmp_path / "papers.bib").write_text("@Article{A,\n  title = {T},\n  file = {:papers/a.pdf:PDF},\n}\n")
    c = Core(Config(library=str(tmp_path), folders=["papers"], git_pull_on_start=False))
    ft.FullText(ft.default_path(c.cfg.root)).update(docs)
    code, msg = c.export()
    target = tmp_path / ".bibrb" / "fulltext.sqlite"
    assert code == 0 and ".bibrb/fulltext.sqlite: updated" in msg
    assert not (tmp_path / ".bibrb" / "fulltext.sqlite-wal").exists()
    db = sqlite3.connect(f"file:{target}?immutable=1", uri=True)          # as the iPad opens it
    assert db.execute("PRAGMA user_version").fetchone()[0] == ft.VERSION
    rows = db.execute("SELECT rowid FROM fts WHERE fts MATCH '\"polchinski\"'").fetchall()
    assert sorted(r[0] % ft.PAGES for r in rows if r[0] // ft.PAGES == 1) == [2, 4]
    db.close()
    code, msg = c.export()
    assert ".bibrb/fulltext.sqlite: unchanged" in msg
