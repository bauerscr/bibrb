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
    monkeypatch.setattr(core, "download_for_entry", lambda key, f=None: (got.append(key), ("papers/x.pdf", "u"))[1])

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


def test_failed_download_dialog_defaults_to_ok(tmp_path, monkeypatch):
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, J.},\n  title = {T},\n  doi = {10.1/abc},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=[]))

    def fail(key, f=None):
        raise fetchpdf.FetchError("link.springer.com: not a PDF (no access?)")
    monkeypatch.setattr(core, "download_for_entry", fail)
    opened = []
    from bibrb import app as A
    monkeypatch.setattr(A, "open_external", lambda *a: opened.append(a))

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/download", "enter")
            for _ in range(30):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            assert app.screen.choices[0] == ("OK", None)
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert app.screen is scr and not opened
            await pilot.press(*"doe")
            await pilot.pause(0.1)
            assert scr.input.value == "doe" and len(scr.items) == 1
    asyncio.run(main())


def test_ctrl_d_downloads(tmp_path, monkeypatch):
    (tmp_path / "papers.bib").write_text("@Article{A,\n  author = {Doe, J.},\n  title = {T},\n  doi = {10.1/abc},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=[]))
    got = []
    monkeypatch.setattr(core, "download_for_entry", lambda key, f=None: (got.append(key), ("papers/x.pdf", "u"))[1])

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
