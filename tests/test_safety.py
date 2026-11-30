"""Data safety: one writer at a time, safe file handling, conflicts, refused operations."""
import asyncio
import os
import threading
import time

import pytest

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import BusyError, ConflictError, Core

BIB = "".join(f"@Article{{K{i},\n  author = {{Doe{i}, J.}},\n  title = {{Title {i}}},\n}}\n\n" for i in range(8))


def make(tmp_path, bib=BIB):
    (tmp_path / "papers").mkdir(exist_ok=True)
    (tmp_path / "papers.bib").write_text(bib)
    return Core(Config(library=str(tmp_path), folders=["papers"]))


def test_concurrent_writers_lose_nothing(tmp_path):
    c = make(tmp_path)
    errors = []

    def work(i):
        try:
            for n in range(5):
                c.set_groups(f"K{i}", [f"G{i}-{n}"] + [f"G{i}-{m}" for m in range(n)])
        except Exception as ex:  # pragma: no cover
            errors.append(ex)
    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    c.reload_if_changed()
    for i in range(8):                                   # every thread's last write survived
        assert c.bib.by_key[f"K{i}"].get("groups").split(", ")[0] == f"G{i}-4"
    assert len(c.entries) == 8


def test_ui_thread_gets_busy_instead_of_freezing(tmp_path):
    c = make(tmp_path)
    holding, release = threading.Event(), threading.Event()

    def background():
        with c.lock:
            holding.set()
            release.wait(5)
    t = threading.Thread(target=background)
    t.start()
    holding.wait(5)
    t0 = time.monotonic()
    with pytest.raises(BusyError):
        c.set_groups("K1", ["X"])                        # main thread: waits at most ~0.5 s
    assert time.monotonic() - t0 < 2
    release.set()
    t.join()
    c.set_groups("K1", ["X"])                            # free again
    assert c.bib.by_key["K1"].get("groups") == "X"


def test_shared_pdf_is_not_trashed(tmp_path, monkeypatch):
    bib = ("@Misc{2202.02295,\n  title = {T},\n  file = {:papers/shared.pdf:PDF},\n}\n\n"
           "@Article{MR1,\n  title = {T},\n  file = {:papers/shared.pdf:PDF},\n}\n")
    c = make(tmp_path, bib)
    (tmp_path / "papers" / "shared.pdf").write_bytes(b"%PDF")
    c.refresh(rescan=True)
    calls = []
    monkeypatch.setattr("bibrb.core.subprocess.run", lambda cmd, **kw: calls.append(cmd))
    assert c.delete("2202.02295", trash_files=True) == []
    assert not calls and (tmp_path / "papers" / "shared.pdf").exists()
    assert c.last_kept and "also linked by MR1" in c.last_kept[0]


def test_failed_link_puts_the_file_back(tmp_path, monkeypatch):
    c = make(tmp_path)
    loose = tmp_path / "Doe1 - Title 1.pdf"
    loose.write_bytes(b"%PDF")
    c.refresh(rescan=True)
    d = next(d for d in c.lib.files if d.folder == "")

    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(c.bib, "set_field", broken)
    with pytest.raises(OSError):
        c.link("K1", d)
    assert loose.exists() and not list((tmp_path / "papers").glob("*.pdf"))


def test_edit_and_group_conflicts(tmp_path):
    c = make(tmp_path)
    original = c.bib.by_key["K2"].raw
    # JabRef changes the entry while it is open in the editor
    path = tmp_path / "papers.bib"
    path.write_text(path.read_text().replace("Title 2", "Title 2 (changed elsewhere)"))
    os.utime(path, None)
    with pytest.raises(ConflictError):
        c.replace_raw("K2", original.replace("Title 2", "My edit"), original=original)
    assert "changed elsewhere" in c.bib.by_key["K2"].get("title")
    c.set_groups("K3", ["A"])
    with pytest.raises(ConflictError):
        c.set_groups("K3", ["B"], expected=[])           # the dialog saw no groups
    assert c.bib.by_key["K3"].get("groups") == "A"


def test_acceptall_refused_outside_review_lists(tmp_path):
    c = make(tmp_path)

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(140, 36)) as pilot:
            scr = app.screen
            doc = type("D", (), {"rel": "papers/x.pdf", "name": "x.pdf", "path": "/nonexistent"})()
            scr.match_pairs = [(c.bib.by_key["K1"], doc, 99.0)]     # left over from a /match
            await pilot.press(*"/acceptall", "enter")
            await pilot.pause(0.2)
            assert type(app.screen).__name__ == "Main"                # no dialog, nothing linked
            assert c.bib.by_key["K1"].files == []
    asyncio.run(main())
