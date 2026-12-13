import os
import asyncio

from bibrb import fetchpdf
from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core


class R:
    def __init__(self, url, content=b"", ctype="text/html", status=200, text=""):
        self.url, self.content, self.status_code, self.text = url, content, status, text
        self.headers = {"content-type": ctype}
        self.ok = status < 400

    def close(self):
        pass


class FakeSession:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, **kw):
        self.calls.append(url)
        return self.pages.get(url, R(url, status=404))


LANDING = ('<html><head><meta name="citation_title" content="X">'
           '<meta name="citation_pdf_url" content="/pdf/123.pdf"></head></html>')


def test_doi_via_citation_pdf_url():
    s = FakeSession({"https://doi.org/10.1/abc": R("https://pub.example/article/123", text=LANDING),
                     "https://pub.example/pdf/123.pdf": R("https://pub.example/pdf/123.pdf", b"%PDF-1.5 data")})
    data, url = fetchpdf.fetch("https://doi.org/10.1/abc", "", s)
    assert data.startswith(b"%PDF") and url == "https://pub.example/pdf/123.pdf"


def test_falls_back_to_arxiv_and_reports():
    s = FakeSession({"https://doi.org/10.1/abc": R("https://pub.example/a", text="<html>no pdf</html>"),
                     "https://arxiv.org/pdf/2202.02295": R("https://arxiv.org/pdf/2202.02295", b"%PDF-1.4")})
    assert fetchpdf.fetch("10.1/abc", "2202.02295", s)[1] == "https://arxiv.org/pdf/2202.02295"
    s = FakeSession({"https://doi.org/10.1/abc": R("https://pub.example/a", text="<html>no pdf</html>")})
    try:
        fetchpdf.fetch("10.1/abc", "", s)
        assert False
    except fetchpdf.FetchError as ex:
        assert "pub.example: no PDF link found" in str(ex)


def test_clean_doi():
    assert fetchpdf.clean_doi("https://dx.doi.org/10.1214/EJP.v18\\_2073") == "10.1214/EJP.v18_2073"


def test_picker_download_row(tmp_path, monkeypatch):
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, J.},\n  title = {T},\n  doi = {10.1/abc},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=[]))
    got = []
    monkeypatch.setattr(core, "download_pdf", lambda key, src, f=None, **kw: (got.append(key), ("papers/x.pdf", "u"))[1])

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.pause(0.1)
            await pilot.press("enter")              # entry without file → link picker
            await pilot.pause(0.2)
            assert app.screen.items[0][0] == "__download__" and "doi.org/10.1/abc" in app.screen.items[0][1]
            await pilot.press("enter")
            for _ in range(20):
                await pilot.pause(0.1)
                if got:
                    break
    asyncio.run(main())
    assert got == ["A"]


def test_ams_pattern():
    assert fetchpdf._patterns("10.1090/tran/7194", "https://www.ams.org/tran/2018-370-04/S0002-9947-2017-07194-4/") == [
        "https://www.ams.org/journals/tran/2018-370-04/S0002-9947-2017-07194-4/S0002-9947-2017-07194-4.pdf"]


def test_external_programs_do_not_get_the_terminal(monkeypatch):
    """Regression: a browser started from the TUI must not inherit stdin (it stole keystrokes)."""
    import subprocess
    from bibrb import app as A
    seen = {}
    monkeypatch.setattr(A.subprocess, "Popen", lambda cmd, **kw: seen.update(kw))
    A.open_external("xdg-open", "https://doi.org/10.1/x")
    assert seen["stdin"] is subprocess.DEVNULL and seen["start_new_session"]


def test_failed_download_offers_arxiv_then_browser(tmp_path, monkeypatch):
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, J.},\n  title = {T},\n  doi = {10.1/abc},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=[]))
    calls = []

    def fail(key, source, f=None, **kw):
        calls.append(source)
        raise fetchpdf.FetchError(f"{source} failed")
    monkeypatch.setattr(core, "download_pdf", fail)
    opened = []
    from bibrb import app as A
    monkeypatch.setattr(A, "open_external", lambda *a: opened.append(a))

    async def wait_choice(app, pilot):
        for _ in range(30):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Choice":
                return

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/download", "enter")
            await wait_choice(app, pilot)
            assert [c for _, c in app.screen.choices] == ["arxiv", "browser", None]
            await pilot.press("enter")                      # default: try arXiv
            await pilot.pause(0.3)
            await wait_choice(app, pilot)
            assert [c for _, c in app.screen.choices] == ["browser", None]
            await pilot.press("enter")                      # default now: Cancel
            await pilot.pause(0.2)
            assert app.screen is scr and not opened and calls == ["doi", "arxiv"]
            await pilot.press(*"doe")
            await pilot.pause(0.1)
            assert scr.input.value == "doe" and len(scr.items) == 1
    asyncio.run(main())


def test_pick_up_browser_download(tmp_path, monkeypatch):
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, Jane},\n  title = {A long enough title},\n"
                                         "  doi = {10.1/abc},\n}\n")
    (downloads / "old.pdf").write_bytes(b"%PDF-1.4 old")
    import os as _os
    _os.utime(downloads / "old.pdf", (1, 1))                 # downloaded long ago: never suggested
    core = Core(Config(library=str(tmp_path), folders=["papers"], downloads_dir=str(downloads)))
    monkeypatch.setattr(core, "download_pdf", lambda key, source, f=None, **kw: (_ for _ in ()).throw(
        fetchpdf.FetchError("blocked")))
    monkeypatch.setattr(core, "title_on_first_page", lambda key, path: 97)
    opened = []
    from bibrb import app as A
    monkeypatch.setattr(A, "open_external", lambda *a: opened.append(a))

    async def wait_choice(app, pilot, t=60):
        for _ in range(t):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Choice":
                return

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press("ctrl+d")
            await wait_choice(app, pilot)
            await pilot.press("2")                                   # open in the browser
            await pilot.pause(0.3)
            assert opened and opened[0][1] == "https://doi.org/10.1/abc"
            assert scr.busy_msg.startswith("Waiting for the PDF of A")
            (downloads / "s00440-024.pdf.crdownload").write_bytes(b"partial")   # still downloading
            await pilot.pause(1.5)
            assert type(app.screen).__name__ == "Main"
            (downloads / "s00440-024.pdf.crdownload").rename(downloads / "s00440-024.pdf")
            (downloads / "s00440-024.pdf").write_bytes(b"%PDF-1.5 the article")
            await wait_choice(app, pilot)
            assert app.screen.choices[0][1] == ("take", str(downloads / "s00440-024.pdf"))
            assert all("old.pdf" not in str(c) for _, c in app.screen.choices)
            await pilot.press("1")
            await pilot.pause(0.3)
            assert scr.busy_msg == ""
    asyncio.run(main())
    e = core.bib.by_key["A"]
    assert e.files == ["papers/Doe--A-long-enough-title.pdf"] and core.status["A"] == "ok"
    assert (tmp_path / "papers" / "Doe--A-long-enough-title.pdf").read_bytes() == b"%PDF-1.5 the article"
    assert not (downloads / "s00440-024.pdf").exists() and (downloads / "old.pdf").exists()


def test_ctrl_d_downloads(tmp_path, monkeypatch):
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, J.},\n  title = {T},\n  doi = {10.1/abc},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=[]))
    got = []
    monkeypatch.setattr(core, "download_pdf", lambda key, src, f=None, **kw: (got.append(key), ("papers/x.pdf", "u"))[1])

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.press(*"doe", "ctrl+d")
            for _ in range(20):
                await pilot.pause(0.1)
                if got:
                    break
            assert app.screen.input.value == "doe"          # ^d did not edit the prompt
    asyncio.run(main())
    assert got == ["A"]


def test_download_again_replaces_after_success(tmp_path, monkeypatch):
    (tmp_path / "papers").mkdir()
    old = tmp_path / "papers" / "Doe--T.pdf"
    old.write_bytes(b"%PDF old")
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, J.},\n  title = {T},\n  doi = {10.1/abc},\n"
                                         "  eprint = {1111.1111},\n  file = {:papers/Doe--T.pdf:PDF},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    trashed = []

    class R:
        returncode, stderr = 0, ""

    def fake_run(cmd, **kw):
        trashed.append(cmd[-1])
        os.rename(cmd[-1], str(tmp_path / "trash.pdf"))
        return R()
    monkeypatch.setattr("bibrb.core.subprocess.run", fake_run)
    results = iter([fetchpdf.FetchError("blocked"), (b"%PDF new", "https://arxiv.org/pdf/1")])

    def fake_fetch(doi, aid, s=None):
        r = next(results)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(fetchpdf, "fetch", fake_fetch)

    async def wait_choice(app, pilot):
        for _ in range(30):
            await pilot.pause(0.1)
            if type(app.screen).__name__ == "Choice":
                return

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.press("ctrl+d")
            await wait_choice(app, pilot)
            assert app.screen.choices[0][0].startswith("Download again")
            await pilot.press("enter")                       # download again
            await wait_choice(app, pilot)                    # DOI blocked → options
            assert old.exists() and not trashed              # failure so far: old PDF untouched
            await pilot.press("enter")                       # arXiv version
            for _ in range(30):
                await pilot.pause(0.1)
                if trashed:
                    break
            await pilot.pause(0.2)
    asyncio.run(main())
    assert trashed == [str(old)] and (tmp_path / "trash.pdf").read_bytes() == b"%PDF old"
    assert old.read_bytes() == b"%PDF new"                   # new file under the canonical name
    assert core.bib.by_key["A"].files == ["papers/Doe--T.pdf"]


def test_download_in_pdf_less_list_keeps_position(tmp_path, monkeypatch):
    """After a download links the entry, it leaves a -pdf list: the cursor stays at the same row
    (the next entry), not at the top."""
    (tmp_path / "papers.bib").write_text("".join(
        f"@Article{{K{i},\n  author = {{Doe{i}, J.}},\n  title = {{Title {i}}},\n  year = {{200{i}}},\n"
        f"  doi = {{10.1/{i}}},\n}}\n\n" for i in range(6)))
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    (tmp_path / "papers").mkdir()
    monkeypatch.setattr(fetchpdf, "fetch", lambda doi, aid, s: (b"%PDF-1.4 x", "https://pub.example/x.pdf"))

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"-pdf ")
            await pilot.pause()
            await pilot.press("down", "down", "down")
            await pilot.pause()
            gone = scr.selected().key
            after = scr.items[scr.results.cursor + 1].key
            await pilot.press("ctrl+d")
            for _ in range(30):
                await pilot.pause(0.1)
                if core.status.get(gone) == "ok":
                    break
            await pilot.pause(0.2)
            assert gone not in [e.key for e in scr.items]
            assert scr.results.cursor == 3 and scr.selected().key == after
    asyncio.run(main())
