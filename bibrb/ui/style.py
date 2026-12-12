"""Colours, theme and small rendering helpers shared by the UI."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess

from rich.text import Text
from textual.theme import Theme

CORAL = "#D97757"
MUTED = "#8a8a8a"
GREEN = "#7FB685"
RED = "#E06C75"
YELLOW = "#E5C07B"
BLUE = "#7AA2F7"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

THEME = Theme(
    name="bibrb", primary=CORAL, secondary=BLUE, accent=CORAL, foreground="#E4E4E4",
    background="#151515", surface="#1d1d1d", panel="#2a2a2a", success=GREEN,
    warning=YELLOW, error=RED, dark=True,
)


def _ellip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(0, n - 1)] + "…"


_HEAD_RE = re.compile(r"^(\s*@\s*)(\w+)(\s*[{(]\s*)([^,\s]*)(.*)$")
_FIELD_RE = re.compile(r"^(\s*)([\w\-:.+/]+)(\s*=\s*)(.*)$")


def bib_highlight(raw: str) -> Text:
    out = Text()
    for i, line in enumerate(raw.rstrip().split("\n")):
        if i:
            out.append("\n")
        m = _HEAD_RE.match(line) if i == 0 else None
        if m:
            out.append(m.group(1) + m.group(2), style=MUTED)
            out.append(m.group(3), style=MUTED)
            out.append(m.group(4), style=f"bold {CORAL}")
            out.append(m.group(5), style=MUTED)
            continue
        m = _FIELD_RE.match(line)
        if m:
            out.append(m.group(1))
            out.append(m.group(2), style=BLUE)
            out.append(m.group(3), style=MUTED)
            out.append(m.group(4), style="#c8b48a")
        else:
            out.append(line, style="#c8b48a" if line.strip() not in ("}", ")") else MUTED)
    return out


def page_command(page_viewer: str, path: str, page: int) -> list[str] | None:
    """The command that opens a PDF at a page, or None if no viewer for that is known."""
    template = page_viewer or ("evince --page-index={page} {file}" if shutil.which("evince") else "")
    if not template:
        return None
    return [a.replace("{page}", str(page)).replace("{file}", path) for a in shlex.split(template)]


def open_external(viewer: str, target: str):
    # stdin must not be the terminal: a browser / viewer reading or reconfiguring it would steal
    # (or garble) the keystrokes of the TUI
    subprocess.Popen(shlex.split(viewer) + [target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
