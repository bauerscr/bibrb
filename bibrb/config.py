"""Configuration: ~/.config/bibrb/config.toml (all keys optional)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field

CONFIG_PATH = os.path.expanduser("~/.config/bibrb/config.toml")

EXAMPLE = """\
# bibrb configuration
library     = "~/Literature"           # root; file paths in papers.bib are relative to this
bibfile     = "papers.bib"             # relative to library
folders     = ["papers", "books", "RB"]  # where documents live (searched recursively)
inbox       = true                     # also offer loose files in the library root
inbox_move  = true                     # when linking a loose file, move it to papers/ with a canonical name
papers_dir  = "papers"                 # where downloaded arXiv PDFs go
export_cmd  = "utils/make-all-bibtex"  # run with /export, from the library root
viewer      = "xdg-open"
# editor    = "nvim"                   # default: $VISUAL / $EDITOR / vi
# MathSciNet full search needs a subscription. On a subscribing network it just
# works; otherwise paste the Cookie header of a logged-in browser session here.
# Without it, bibrb falls back to the free MR Lookup (max 3 hits).
mathscinet_cookie = ""
"""


@dataclass
class Config:
    library: str = "~/Literature"
    bibfile: str = "papers.bib"
    folders: list[str] = field(default_factory=lambda: ["papers", "books", "RB"])
    inbox: bool = True
    inbox_move: bool = True
    papers_dir: str = "papers"
    export_cmd: str = "utils/make-all-bibtex"
    viewer: str = "xdg-open"
    editor: str = ""
    mathscinet_cookie: str = ""

    @property
    def root(self) -> str:
        return os.path.expanduser(self.library)

    @property
    def bibpath(self) -> str:
        return os.path.join(self.root, os.path.expanduser(self.bibfile))

    @property
    def editor_cmd(self) -> str:
        return self.editor or os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"


def load(path: str = CONFIG_PATH) -> Config:
    cfg = Config()
    if os.path.exists(path):
        with open(path, "rb") as f:
            data = tomllib.load(f)
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
    cfg.mathscinet_cookie = os.environ.get("BIBRB_MATHSCINET_COOKIE", cfg.mathscinet_cookie)
    return cfg
