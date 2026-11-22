# bibrb

A fast terminal UI for a BibTeX library (`~/Literature/papers.bib` plus the
documents in `papers/` and `books/`): search, match PDFs to entries, and add
new entries from arXiv and MathSciNet.

## Install / run

```sh
pipx install -e ~/src/bibrb      # puts `bibrb` on your PATH
bibrb                            # or: ~/src/bibrb/.venv/bin/bibrb
bibrb --print-config > ~/.config/bibrb/config.toml   # optional
```

## Using it

Everything happens in the prompt at the bottom. Type to filter, use ↑/↓ to
move, and press ⏎ to act. Type `/` to open the command menu, or `?` for help.

| key | action |
|---|---|
| ⏎ | library: open the PDF (or link one if it has none) |
| ^l | link a document to the selected entry (ranked guesses, or type to search all files) |
| ^o | open the document / the arXiv or MathSciNet page |
| ^e | edit the entry in `$EDITOR` (validated before saving) |
| ^y | copy the citation key |
| ^r | reload `papers.bib` and rescan the folders |
| esc | clear the prompt / back to the library |
| ^c ^c | quit |

Search filters: `+pdf` (has a file), `-pdf` (no file), `!pdf` (file missing on disk).

| command | |
|---|---|
| `/arxiv <query>` | search arXiv (`au:name ti:word cat:math.PR`, or an id), newest first, up to 100 results. With no query it uses the selected entry or file. ⏎ searches, ⏎ again adds the selected hit (and can download the PDF to `papers/`). |
| `/mr <query>` | search MathSciNet (`au:name ti:words y:2020`, or `MR1234567`). |
| `/files` | documents not linked to any entry. ⏎ links one to an entry; `/arxiv` or `/mr` searches online using the file name, and the new entry is linked to that file. |
| `/match` | suggested entry ↔ file links for every entry without a file. ⏎ accepts, ^s skips, `/acceptall 95` accepts everything scoring ≥ 95. |
| `/export` | runs `utils/make-all-bibtex` (→ `all.bib`) |
| `/unlink`, `/delete` | remove the file link, or the whole entry (both ask first) |

### Keys and duplicates
* arXiv entries use the arXiv id as the key (`2609.28091`, `@Misc`, with `eprint` and a `note`).
* MathSciNet entries keep their MR key (`MR4914062`).
* Before adding, bibrb checks for duplicates (key, arXiv id, MR number, DOI, similar title).
  When a MathSciNet hit is the published version of an arXiv preprint already in the
  library, you can **replace** the preprint: file, groups, and arXiv info carry over, and the
  key changes to the MR key, so update your `\cite`s.

### Files
* Loose PDFs in `~/Literature/` itself (browser downloads) are offered too, marked ⇣.
  Linking one moves it to `papers/Author1-Author2--Title-words.pdf` (set `inbox_move = false` to turn this off).
* Downloaded arXiv PDFs go to `papers/Author1-Author2-...-Authorn--This-is-the-title.pdf`, with every author listed.
  For an arXiv entry already in the library without a PDF, the add dialog offers to download just the PDF.

## MathSciNet access
Full search uses the MathSciNet API and needs a subscription: it works on a
subscribing network (or VPN), or with `mathscinet_cookie` in the config (copy
the `Cookie` header from a logged-in browser). Otherwise bibrb falls back to
the free MR Lookup service, which returns at most 3 hits for a search like
`au:name ti:words`. Fetching BibTeX by MR number always works.

## Safety
* Edits touch only the text of the entry being changed. The rest of `papers.bib`
  stays byte-for-byte identical (tested on the real file), so JabRef formatting survives.
* Writes are atomic, and the first write of each session saves `papers.bib.bak`.
* If the file changed on disk (e.g. in JabRef), it is re-read before each change.

## Development
```sh
cd ~/src/bibrb && .venv/bin/python -m pytest -q
```
