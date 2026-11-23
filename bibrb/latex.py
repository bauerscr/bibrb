"""Tiny LaTeX <-> plain text helpers for display, searching and file naming."""

from __future__ import annotations

import re
import unicodedata

ARXIV_RE = re.compile(r"(?:(?<=abs/)|(?<=pdf/)|(?<![\d/]))(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?!\d)")

_ACCENTS = {
    "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
    "c": "\u0327", "k": "\u0328", "r": "\u030a", "d": "\u0323", "b": "\u0331",
}
_SPECIAL = {
    "ss": "ß", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "aa": "å", "AA": "Å",
    "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "i": "ı", "j": "ȷ",
}
_ACC_RE = re.compile(r"\\([`'^\"~=.]|[uvHckrdb](?![A-Za-z]))\s*(?:\{\s*(\\?[A-Za-z]?)\s*\}|(\\?[A-Za-z]))")
_SPEC_RE = re.compile(r"\\(ss|aa|AA|ae|AE|oe|OE|[oOlLij])(?![A-Za-z])\s*(?:\{\})?")


def to_text(s: str) -> str:
    """Convert a BibTeX field value to readable unicode text."""
    if not s:
        return ""
    if "\\" in s:
        s = _ACC_RE.sub(_acc_sub, s)
        s = _SPEC_RE.sub(lambda m: _SPECIAL[m.group(1)], s)
        s = s.replace("\\&", "&").replace("\\%", "%").replace("\\_", "_")
        s = s.replace("\\textendash", "–").replace("\\ ", " ")
        s = re.sub(r"\\(?:emph|textit|textbf|it|bf|em|rm|mathrm|textrm|mathcal|mathbb|mathbf)\b\s*", "", s)
    s = s.replace("{", "").replace("}", "").replace("---", "—").replace("--", "–").replace("~", " ")
    return re.sub(r"\s+", " ", s).strip()


def _acc_sub(m):
    letter = m.group(2) if m.group(2) is not None else m.group(3)
    if letter in ("\\i", "\\j"):
        letter = letter[1]
    return unicodedata.normalize("NFC", (letter or "") + _ACCENTS[m.group(1)])


def strip_accents(s: str) -> str:
    s = s.translate(str.maketrans({"ß": "ss", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L",
                                   "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ı": "i"}))
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normalize(s: str) -> str:
    """Lowercase, accent-free, LaTeX-free text for matching."""
    return strip_accents(to_text(s)).lower()


def split_authors(s: str) -> list[str]:
    if not s:
        return []
    s = re.sub(r"\s+", " ", s)
    parts, depth, cur = [], 0, []
    toks = re.split(r"(\{|\}|\s+and\s+)", s)
    for t in toks:
        if t == "{":
            depth += 1
        elif t == "}":
            depth -= 1
        if depth == 0 and re.fullmatch(r"\s+and\s+", t or ""):
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(t)
    parts.append("".join(cur))
    return [to_text(p) for p in parts if p.strip()]


def last_name(a: str) -> str:
    a = a.strip()
    if "," in a:
        return a.split(",")[0].strip()
    toks = a.split()
    if not toks:
        return a
    # keep particles such as "van der", "de"
    i = len(toks) - 1
    while i > 0 and toks[i - 1][:1].islower():
        i -= 1
    return " ".join(toks[i:])


def short_authors(last_names: list[str], n: int = 3) -> str:
    if not last_names:
        return ""
    if len(last_names) > n:
        return f"{last_names[0]} et al."
    return ", ".join(last_names)


# --------------------------------------------------------------- unicode -> TeX
_COMB_TO_TEX = {v: k for k, v in _ACCENTS.items()}
_SPECIAL_TO_TEX = {v: k for k, v in _SPECIAL.items() if k not in ("i", "j")}


def to_latex(s: str) -> str:
    """Convert unicode text (e.g. from arXiv) to ASCII LaTeX."""
    out = []
    for ch in s:
        if ord(ch) < 128:
            out.append(ch)
            continue
        if ch in _SPECIAL_TO_TEX:
            out.append("{\\" + _SPECIAL_TO_TEX[ch] + "}")
            continue
        d = unicodedata.normalize("NFD", ch)
        if len(d) >= 2 and d[1] in _COMB_TO_TEX and ord(d[0]) < 128:
            base = {"i": "\\i", "j": "\\j"}.get(d[0], d[0])
            cmd = _COMB_TO_TEX[d[1]]
            arg = "{" + base + "}" if cmd.isalpha() or base.startswith("\\") else base
            out.append("{\\" + cmd + arg + "}")
            continue
        out.append({"–": "--", "—": "---", "’": "'", "‘": "`", "“": "``", "”": "''",
                    "\u00a0": "~"}.get(ch, ch))
    return "".join(out)


def protect_capitals(title: str) -> str:
    """Wrap capital letters (except the first) in braces: 'Log-Sobolev' -> 'Log-{S}obolev'."""
    out, depth, math, first = [], 0, False, True
    i = 0
    while i < len(title):
        c = title[i]
        if c == "\\":  # copy control sequence verbatim
            m = re.match(r"\\([A-Za-z]+|.)", title[i:])
            out.append(m.group(0))
            i += len(m.group(0))
            first = False
            continue
        if c == "$":
            math = not math
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c.isalpha():
            if c.isupper() and not first and depth == 0 and not math:
                out.append("{" + c + "}")
                i += 1
                continue
            first = False
        out.append(c)
        i += 1
    return "".join(out)


def slug(s: str, maxlen: int = 90) -> str:
    s = strip_accents(to_text(s))
    s = re.sub(r"\$[^$]*\$", lambda m: re.sub(r"[^A-Za-z0-9]", "", m.group(0)), s)
    words = re.findall(r"[A-Za-z0-9]+", s)
    out = "-".join(words)
    if len(out) > maxlen:
        out = out[:maxlen].rsplit("-", 1)[0]
    return out


def pdf_basename(last_names: list[str], title: str, maxlen: int = 200) -> str:
    """House naming convention: 'Author1-Author2-...-Authorn--This-is-the-title'.

    All authors are kept; only if the name would exceed `maxlen` characters
    (filesystems allow 255 bytes) is the title, then the author list, shortened.
    """
    names = "-".join(slug(n, 40) for n in last_names if n)
    if len(names) > maxlen // 2:
        names = names[: maxlen // 2].rsplit("-", 1)[0] + "-et-al"
    return names + "--" + slug(title, max(40, maxlen - len(names) - 2))
