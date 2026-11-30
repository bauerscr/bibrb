"""Check whether linked arXiv PDFs are the latest arXiv version, and replace them if not.

Only PDFs that *are* arXiv PDFs are considered: the version is read from the arXiv stamp on
the first page ("arXiv:1309.1380v2 [math.PR] 1 Feb 2015") or from the file name
("1309.1380v2.pdf").  Journal PDFs of published papers (no stamp) are left alone, even if
the entry has an arXiv id.  The latest versions are asked from the arXiv API in batches.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

import requests

from .lookup import first_page
from .sources import USER_AGENT

STAMP = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})v(\d+)\b")
NAME = re.compile(r"(\d{4}\.\d{4,5})v(\d+)")


@dataclass
class VersionCheck:
    key: str
    arxiv: str
    path: str
    local: int = 0               # local version (0: unknown)
    latest: int = 0
    latest_date: str = ""
    latest_title: str = ""
    status: str = "pending"      # pending | newer | current | error

    @property
    def label(self) -> str:
        return f"v{self.local} → v{self.latest}" if self.latest else f"v{self.local}"


def local_version(path: str, aid: str, read_text=first_page) -> int:
    """Version of the arXiv PDF at `path` (0 if it is not recognisably an arXiv PDF of `aid`)."""
    # the stamp inside the PDF wins: after an update the file name ("…v1.pdf") is stale
    for m in STAMP.finditer(read_text(path)[:4000]):
        if m.group(1) == aid:
            return int(m.group(2))
    m = NAME.search(os.path.basename(path))
    if m and m.group(1) == aid:
        return int(m.group(2))
    return 0


def latest_versions(ids: list[str], search, batch: int = 100) -> dict[str, tuple[int, str, str]]:
    """{arxiv id: (latest version, date of that version, title)} via the arXiv API (id_list)."""
    out = {}
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        for h in search(" ".join(chunk), len(chunk)):
            v = h.extra.get("version", "")
            if v.startswith("v") and v[1:].isdigit():
                out[h.arxiv] = (int(v[1:]), h.extra.get("updated", "")[:10], h.title)
    return out


def download_version(aid: str, version: int, timeout: float = 60) -> bytes:
    r = requests.get(f"https://arxiv.org/pdf/{aid}v{version}", timeout=timeout,
                     headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    if not r.content.startswith(b"%PDF"):
        raise ValueError("arXiv did not return a PDF")
    return r.content


def replace_file(path: str, data: bytes, trash: bool = True):
    """Write `data` to `path`; the old file goes to the trash (gio) first, if possible."""
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    if trash and os.path.exists(path):
        r = subprocess.run(["gio", "trash", path], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if r.returncode != 0:
            os.unlink(tmp)
            raise OSError(f"could not move the old version to the trash: {r.stderr.strip()}")
    os.replace(tmp, path)
