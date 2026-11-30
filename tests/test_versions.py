import asyncio
import os

from bibrb import versions as V
from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.sources import Hit


def test_local_version():
    text = "arXiv:1502.04482v1 [math.CO] 16 Feb 2015\nA proof of Alon's second eigenvalue conjecture"
    assert V.local_version("/x/Bordenave--Alon.pdf", "1502.04482", lambda p: text) == 1
    assert V.local_version("/x/1309.1380v2.pdf", "1309.1380", lambda p: "") == 2
    assert V.local_version("/x/journal.pdf", "1502.04482", lambda p: "Journal of Something") == 0
    # a stamp of a *different* paper (e.g. a cited preprint) does not count
    assert V.local_version("/x/a.pdf", "1502.04482", lambda p: "see arXiv:1111.2222v3 [math.PR]") == 0
    assert V.local_version("/x/b.pdf", "math-ph/0607025", lambda p: "arXiv:math-ph/0607025v1 26 Jul 2006") == 1


def test_latest_versions_batches():
    calls = []

    def search(q, n):
        calls.append((q, n))
        return [Hit("arxiv", i, "T", [], "2020", arxiv=i, extra={"version": "v3", "updated": "2021-01-02T00:00:00Z"})
                for i in q.split()]
    ids = [f"2101.{i:05d}" for i in range(150)]
    out = V.latest_versions(ids, search, batch=100)
    assert len(calls) == 2 and calls[0][1] == 100 and out["2101.00007"] == (3, "2021-01-02", "T")


def test_update_replaces_and_trashes(tmp_path, monkeypatch):
    (tmp_path / "papers").mkdir()
    pdf = tmp_path / "papers" / "Bordenave--Alon-conjecture.pdf"
    pdf.write_bytes(b"%PDF old v1")
    (tmp_path / "papers.bib").write_text("@Misc{Bord15,\n  author = {Bordenave, Charles},\n  title = {Alon},\n"
                                         "  eprint = {1502.04482},\n  file = {:papers/Bordenave--Alon-conjecture.pdf:PDF},\n}\n")
    core = Core(Config(library=str(tmp_path), folders=["papers"]))
    monkeypatch.setattr(V, "local_version", lambda path, aid, read_text=None: 1)
    monkeypatch.setattr(V, "latest_versions", lambda ids, search, batch=100: {"1502.04482": (4, "2019-03-05", "Alon")})
    monkeypatch.setattr(V, "download_version", lambda aid, v: b"%PDF new v4")
    trashed = []

    class R:
        returncode, stderr = 0, ""

    def fake_run(cmd, **kw):
        trashed.append(cmd[-1])
        os.rename(cmd[-1], str(tmp_path / "trashed.pdf"))
        return R()
    monkeypatch.setattr(V.subprocess, "run", fake_run)

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            await pilot.press(*"/versions", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if not scr.busy_msg:
                    break
            assert [(c.key, c.status, c.label) for c in scr.items] == [("Bord15", "newer", "v1 → v4")]
            await pilot.press("enter")
            for _ in range(30):
                await pilot.pause(0.1)
                if scr.items and scr.items[0].status == "current":
                    break
    asyncio.run(main())
    assert pdf.read_bytes() == b"%PDF new v4"
    assert trashed == [str(pdf)] and (tmp_path / "trashed.pdf").read_bytes() == b"%PDF old v1"
    assert core.bib.by_key["Bord15"].files == ["papers/Bordenave--Alon-conjecture.pdf"]   # entry unchanged


def test_stamp_wins_over_file_name():
    # 1309.1380v1.pdf was replaced in place by v3: the stamp says v3, the name still v1
    assert V.local_version("/x/1309.1380v1.pdf", "1309.1380",
                           lambda p: "arXiv:1309.1380v3 [math.PR] 1 Feb 2015") == 3
    assert V.local_version("/x/1309.1380v2.pdf", "1309.1380", lambda p: "") == 2   # no stamp: name
