import asyncio
import json
import subprocess
import time

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core

BIB = r"""@Article{MR4914062,
  author   = {Bauerschmidt, Roland and Bodineau, Thierry and Dagallier, Beno{\^\i}t},
  title    = {Kawasaki dynamics beyond the uniqueness threshold},
  journal  = {Probab. Theory Related Fields},
  year     = {2025},
  volume   = {192},
  doi      = {10.1007/s00440-024-01326-9},
  eprint   = {2310.04609},
  groups   = {Glauber, LSI},
  file     = {:papers/BBD--Kawasaki.pdf:PDF},
}

@Book{B,
  editor    = {M{\"u}ller, Stefan},
  title     = {A book},
  publisher = {Springer},
  year      = {2001},
}
"""


def make(tmp_path, **kw):
    (tmp_path / "papers").mkdir(exist_ok=True)
    (tmp_path / "papers" / "BBD--Kawasaki.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "papers.bib").write_text(BIB)
    return Core(Config(library=str(tmp_path), folders=["papers"], **kw))


def test_index_contents(tmp_path):
    c = make(tmp_path)
    code, msg = c.export()
    assert code == 0 and ".bibrb/index.json: 2 entries" in msg
    d = json.loads((tmp_path / ".bibrb" / "index.json").read_text())
    assert d["version"] == 1 and d["count"] == 2 and d["journals"] == {"Probab. Theory Related Fields": 1}
    e = d["entries"][0]
    assert e["key"] == "MR4914062" and e["authors"][2] == "Dagallier, Benoît"
    assert (e["arxiv"], e["mr"], e["doi"]) == ("2310.04609", "4914062", "10.1007/s00440-024-01326-9")
    assert e["files"] == ["papers/BBD--Kawasaki.pdf"] and e["status"] == "ok"
    assert e["groups"] == ["Glauber", "LSI"]
    assert "dagallier, benoit" in e["search"] and "kawasaki" in e["search"]
    assert e["names"].startswith(" bauerschmidt bodineau") and e["bibtex"].startswith("@Article{MR4914062,")
    b = d["entries"][1]
    assert b["authors"] == ["Müller, Stefan"] and b["status"] == "none"


def test_web_links_in_file_field_are_not_files(tmp_path):
    bib = BIB.replace("@Book{B,", "@Misc{W,\n  title = {Web},\n"
                      "  file = {online:http\\://arxiv.org/pdf/1701.09064v2:PDF;:papers/BBD--Kawasaki.pdf:PDF},\n}\n\n@Book{B,")
    c = make(tmp_path)
    (tmp_path / "papers.bib").write_text(bib)
    c.reload_if_changed()
    c.export()
    d = json.loads((tmp_path / ".bibrb" / "index.json").read_text())
    w = next(e for e in d["entries"] if e["key"] == "W")
    assert w["files"] == ["papers/BBD--Kawasaki.pdf"] and w["url"] == "http://arxiv.org/pdf/1701.09064v2"


def test_index_can_be_switched_off(tmp_path):
    c = make(tmp_path, index_file="")
    code, msg = c.export()
    assert "index" not in msg and not (tmp_path / ".bibrb").exists()


def test_needs_export(tmp_path):
    c = make(tmp_path)
    assert c.needs_export()                        # nothing exported yet
    c.export()
    assert not c.needs_export()
    time.sleep(0.01)
    c.delete("B")
    assert c.needs_export()


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def test_quit_exports_then_commits(tmp_path):
    lib, remote = tmp_path / "Literature", tmp_path / "remote.git"
    lib.mkdir()
    git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    git("init", "-q", "-b", "main", cwd=lib)
    git("config", "user.email", "t@example.org", cwd=lib)
    git("config", "user.name", "T", cwd=lib)
    (lib / ".gitignore").write_text("papers/\n.bibrb/\n*.bak\n")
    c = make(lib)
    c.export()
    git("add", ".", cwd=lib)
    git("commit", "-qm", "init", cwd=lib)
    git("remote", "add", "origin", str(remote), cwd=lib)
    git("push", "-q", "-u", "origin", "main", cwd=lib)
    c = Core(Config(library=str(lib), folders=["papers"]))
    time.sleep(0.01)
    c.delete("B")
    assert "@Book{B" in (lib / "all.bib").read_text()          # all.bib is stale now

    async def main():
        app = BibApp(c)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.pause(0.1)
            await pilot.press(*"/quit", "enter")
            for _ in range(50):
                await pilot.pause(0.1)
                if type(app.screen).__name__ == "Choice":
                    break
            assert app.screen.choices[0][1] == "push"                # export happened first, now git
            await pilot.press("1")
            for _ in range(50):
                await pilot.pause(0.1)
                if app._exit:
                    break
    asyncio.run(main())
    assert "@Book{B" not in (lib / "all.bib").read_text()           # fresh export …
    assert "all.bib" in git("show", "--stat", "--format=", "origin/main", cwd=lib)   # … committed and pushed
    assert json.loads((lib / ".bibrb" / "index.json").read_text())["count"] == 1
    assert git("status", "--porcelain", cwd=lib) == ""
