# bibrb

A fast terminal UI for a BibTeX library (`~/Literature/papers.bib` plus the
documents in `papers/` and `books/`): search, match PDFs to entries, and add
new entries from arXiv and MathSciNet. Vibe-coded.

Integration with Git for syncronization of the BibTeX library and use of
Syncthing for syncronization of the papers.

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
| ^g | groups of the selected entry: ⏎ adds / removes a group, typing a new name creates one; reopens after each change, Esc closes (also `/groups`) |
| ^d | download the PDF of the selected entry (DOI, else arXiv; see below) |
| ^p | arXiv preprint: look for the published version on MathSciNet (see below) |
| del | delete what the selected row stands for (asks; Enter = cancel): the entry (library, `/check autolink`, `/check arxivids`, `/check published`, `/check updates`, `/check mismatches`; its PDF can go to the trash), one entry of a duplicate group (`/check duplicates`), or the document itself, moved to the trash (`/check unlinked`, `/check identify`). While editing text, Del deletes the character after the cursor as usual |
| ^z | undo the last change to `papers.bib` (asks first; see below) |
| ^t, shift+↑↓ | mark entries to act on them together (see below) |
| ^n | look up the new documents bibrb noticed in the library folders (see below) |
| ^r | reload `papers.bib` and rescan the folders |
| esc | clear the prompt / back to the list you came from (e.g. `/check`) / back to the library / unmark |
| ^c ^c | quit |

Search filters: `+pdf` (has a file), `-pdf` (no file), `!pdf` (file missing on disk).

### Filter and sort
```
/filter au:Bauerschmidt au:Bodineau y:2015-2024 j:Comm. Math. Phys. g:RG
/sort author        # last name, then year      (also: author desc)
/sort year desc     # newest first, then last name   (also: year)
```
* `au:` every author must match (start of a last name, accents ignored); `au:A, B` works too.
* `y:` `2020`, `2015-2020`, `2020-`, `-1990`.
* `j:` Tab autocompletes from the journals in `papers.bib` (with counts). Matching understands
  abbreviations, so `j:J. Stat. Phys.` also catches `J. Statist. Phys.` and `Journal of Statistical Physics`;
  several `j:` are OR-ed.
* `g:` group (JabRef `groups` field); Tab autocompletes the group names with counts. Whole names, case-insensitive
  (`g:Spin` is not `g:Spin glass`); several `g:` must all match.
* Filter and sort stay active (shown above the prompt) and combine with the search text.
  `/filter` + Tab edits the current filter; `/filter` alone, `/sort default`, or Esc on an empty prompt clears them.

The checks of the library are subcommands of `/check` (Tab after `/check ` lists them). Their names also
work alone (`/unlinked` = `/check unlinked`), and so do the old names (`/find`, `/files`, `/match`,
`/eprints`, `/versions`, `/uniformize`, `/acceptall`).

| command | |
|---|---|
| `/arxiv <query>` | search arXiv (`au:name ti:word cat:math.PR`, or an id), newest first, up to 100 results. With no query it uses the selected entry or file. ⏎ searches, ⏎ again adds the selected hit (and can download the PDF to `papers/`). |
| `/mr <query>` | search MathSciNet (`au:name ti:words y:2020`, or `MR1234567`). |
| `/check` | overview of all checks with counts (see below) |
| `/text <words>` | search the text of all PDFs (see below) |
| `/cites <file.tex or folder>` | write the `.bib` file of a LaTeX project: the entries it cites (see below) |
| `/undo` | undo the last change (^z) |
| `/history [key]` | the versions of the selected entry in git; ⏎ restores one (see below) |
| `/mark <words>` / `all` / `none` | mark the entries matching the words (and the active filter), all of them, or none |
| `/export marked FILE` | write the marked entries, cleaned like the export, to FILE |
| `/check unlinked` | documents not linked to any entry. ⏎ on one lists the best matching entries (type to search all) and, at the top, **Search MathSciNet** / **Search arXiv** with a query from the file name; the entry you then add is linked to that file, and you are back in the list at the next document (Esc also returns here). The cursor starts on the best entry if it matches well, else on the MathSciNet search. |
| `/check identify [words]` | look up BibTeX online for unlinked documents (see below) |
| `/check autolink` | suggested entry ↔ file links for every entry without a file. ⏎ accepts, ^s skips, `/all 95` accepts everything scoring ≥ 95. |
| `/check journals` | unify spellings of journal names (see below). `/check journals all` applies every recommendation after one confirmation. |
| `/commit [msg]` | git: commit the bib file (and push), see below |
| `/export` | writes the cleaned bibliography for LaTeX (`all.bib`, see below) |
| `/unlink` | remove the file link of the selected entry (asks first) |
| `/download` | download the PDF of the selected entry (see below); also the first row of the ^l link picker |
| `/check duplicates` | find duplicate entries and merge them (see below) |
| `/check mismatches [words]` | linked PDFs that seem to be a different paper than their entry (see below) |
| `/check published [words]` | find published versions of arXiv preprints and replace them (see below) |
| `/check updates [words]` | check linked arXiv PDFs for newer arXiv versions and replace them (see below) |
| `/check arxivids [words]` | find missing arXiv ids and add them as `eprint` (see below) |

### Checks overview
`/check` shows every check with its count: entries whose PDF is missing, linked PDFs that seem to be a
different paper, duplicates, unlinked documents, journal spelling variants, entries without a document,
an export older than `papers.bib`, uncommitted git changes, and parts of `papers.bib` that cannot be
parsed. The counts that need no network are computed in the background (about 10 s, mostly reading
PDFs); the online checks (missing arXiv ids, published versions, newer arXiv versions) run when chosen.
⏎ opens the list; Esc in it comes back to the overview, counted again.

### Project bibliographies
`/cites ~/papers/myproject` (the folder, or its main `.tex` file) writes the project's `.bib` file with
exactly the entries it cites, cleaned like the export. It reads the main file and what it `\input`s or
`\include`s (comments ignored), plus the `.aux` file if there is one (citations made by macros,
biblatex). The output is the file named by `\bibliography{…}` or `\addbibresource{…}`, else
`<main>.bib`; a file bibrb did not write is only overwritten after asking. `\nocite{*}` writes everything.

The list shows every cited key, missing ones first (with a guess when the key differs only by case or a
typo). ⏎ on a missing key searches for it (MathSciNet for `MR…` keys, arXiv for arXiv ids, else
MathSciNet with the names and year in the key); after adding you are back in the list and the `.bib` file
is rewritten. An added entry gets its own key (MR number / arXiv id): use that in the `.tex` file.
`/cites` alone repeats the last project.

### Full-text search
`/text Polchinski log-Sobolev` lists the documents whose text contains all the words (`"a phrase"` in
quotes; case and accents are ignored), shown as their entry when one links them, with the pages where
the words are (`pp. 3, 17, 42`). Documents with all the words on one page come first; when the words
are only spread over different pages, the pages of the first word are shown (dimmed). Typing in the
prompt searches again. The preview shows the passages, page by page. ⏎ opens the PDF at the page
(asking which one when there are several); ^o opens it normally; ^l links a document no entry links;
^e, ^g, ^y work as in the library.

Opening at a page uses `page_viewer` from the config, e.g. `"evince --page-index={page} {file}"`
(`okular -p {page} {file}`, `zathura -P {page} {file}`); when it is empty, evince is used if installed.

The index is built in the background when bibrb starts: the first time it reads every PDF (a few
minutes for a few thousand), afterwards only new and changed ones. It lives in `~/.cache/bibrb`
(`fulltext-….sqlite`, one row per page, only the index, not the text). Scanned PDFs without text cannot be found.
`fulltext = false` in the config switches it off.
`/export` also copies the index to `.bibrb/fulltext.sqlite` (next to the iPad index; about 200 MB, only
when it changed), so the iPad app can search the full text too.

### New documents
bibrb looks at the library folders every 15 seconds. A new document that no entry links (e.g. a PDF
saved into the library, once its size stops changing) is announced; ^n looks the new ones up right
away (as `/check identify`). Removed files disappear from the lists, and new ones are added to the
full-text index. `watch_folders = false` in the config switches this off.

### Undo
^z (or `/undo`) puts `papers.bib` back as it was before the last change of this session: an edit, link,
merge, delete, replacement by the published version, groups, … (up to 20 changes, one at a time; a
change to several entries at once is one step). Only `papers.bib`: files that were moved, downloaded or
put in the trash stay where they are. When `papers.bib` was changed in between by something else (git
pull, JabRef, an editor), undo is refused.

### History of an entry
`/history` lists the versions of the selected entry in the git history of `papers.bib`: date,
commit, and what the commit changed ("title changed; journal added", "created", "deleted"). The
preview shows how restoring a version would change the current entry; ⏎ restores it (asks; ^z undoes
it). `/history KEY` works for a deleted entry too, and restores it. A key that changed (e.g. a preprint
replaced by its published version) starts a new history.

### Marking entries
^t marks or unmarks the selected entry (and moves on); shift+↓ / shift+↑ mark while moving;
`/mark <words>` marks the entries matching the words, `/mark all` all that pass the active `/filter`.
With entries marked, ^y copies their keys (`a,b,c`, for `\cite{…}`), ^g adds them all to a group (or
removes them all), ^d downloads the PDFs of those that have none, del deletes them (one undo step), and
`/export marked FILE` writes them to a `.bib` file. Esc unmarks.

### Finding entries for documents without one
`/check identify` lists the unlinked documents; ⏎ on one looks it up online right away. `/check identify <words>` looks up all
unlinked documents whose path contains the words, in the background: `/check identify papers`, `/check identify books`,
`/check identify papers/Ab`, `/check identify inbox` (loose files in the library root). The lookup:

* **arXiv id** in the file name or in the arXiv stamp on the first page → the arXiv entry, or rather the
  **published version from MathSciNet** if there is one;
* otherwise **MathSciNet** with author/title words from the file name, or from the title on the first page
  when the name is cryptic (`0036613.pdf`); then **arXiv** if MathSciNet has nothing convincing.

Each result is scored against the file name and the first-page text (title, authors):

| | |
|---|---|
| `+ 100 MR` | new entry: ⏎ opens the add dialog ("Add and link …") |
| `⇢` | the paper is already in the library without a file: ⏎ links the file to that entry |
| `=` | already in the library *with* a file (duplicate PDF?) |
| `–` | nothing convincing: ⏎ offers to add the best guess anyway, to search MathSciNet or arXiv (query from the file name and the PDF's first page, editable), to open the PDF, or to skip; after adding (or Esc) you are back in the `/check identify` list |

⏎ on a document that is still waiting looks it up right away. ^s skips, ^o opens the PDF, `/all 95` adds/links everything scoring ≥ 95 after one confirmation, and
Esc stops the lookup. It runs at about 2 s per document (arXiv asks for ≥ 3 s between API calls). Results
are cached in `~/.cache/bibrb/lookup.json`, so stopping and re-running is cheap; `/check identify refresh …` looks
up again. Needs `pdftotext` (poppler) for the first-page text.

### Downloading PDFs
For an entry without a document: **^d**, `/download`, or the first row **⇣ Download the PDF** of the ^l link
picker. bibrb first tries the publisher via the entry's DOI (the `citation_pdf_url` the article page announces,
or a known URL pattern such as AMS journals). Requests go over IPv4, so through sshuttle / VPN your
institution's subscriptions apply. Works with e.g. AMS, APS, EMS and Annals; Springer, Elsevier, Wiley, AIP,
SIAM and Project Euclid block scripted downloads. If it fails (or there is no DOI), you choose:

* **arXiv version** (default): the entry's arXiv id, or a preprint found by searching arXiv for the title;
* **browser**: bibrb opens the article page (DOI, else the entry's URL, else a Google Scholar search) and
  watches `downloads_dir` (default `~/Downloads`). Download the PDF in the browser as usual; as soon as a new
  PDF has finished downloading, bibrb suggests the newest one, says whether its first page contains the
  entry's title, and on ⏎ **moves** it to `papers/Author1-…--Title.pdf` and links it. You can pick another
  new PDF, or keep waiting; Esc stops (and after 15 minutes it stops by itself).

On an entry that already has a PDF, ^d offers to **download it again**: the current PDF goes to the trash
only once the new one has arrived (and the new one takes its name); if the download fails, nothing changes.

AMS's PDF server takes ~20 s to answer.

### Published versions of preprints
`/check published` asks MathSciNet, for every arXiv preprint (arXiv id, no MR number), whether it has been published
(`/check published <words>`: only matching entries; about one per second, in the background). On a selected preprint,
**^p** checks just that one. A hit counts if MathSciNet links it to the preprint's arXiv id (✓, certain) or
has the same title and a common author (≈, please check); never if MathSciNet links it to a different arXiv id.

⏎ replaces the preprint by the published entry (MR key): file, groups and keywords carry over, the arXiv id
stays as `eprint`. If the published entry is already in the library (⇢), the preprint is merged into it.
`/all` replaces all ✓ matches; ≈ matches are reviewed one by one. The key changes: update `\cite`s.

### Newer arXiv versions
`/check updates` checks the linked PDFs of entries with an arXiv id (`/check updates <words>`: only matching entries).
Only arXiv PDFs are considered: the version comes from the arXiv stamp on the first page
(`arXiv:1502.04482v1 [math.CO] …`) or the file name (`1309.1380v2.pdf`); journal PDFs of published papers
(no stamp) are left alone. The latest versions are asked from arXiv in batches (~10 s for the whole library).

Entries with a newer version come first (`v1 → v4`): ⏎ downloads it and replaces the PDF under the same file
name (the entry does not change; the old version goes to the trash), `/all` updates all of them,
^o opens the arXiv page. If the title changed between versions, the preview says so.

### Missing arXiv ids
`/check arxivids` looks for the arXiv version of entries that have no arXiv id (`/check arxivids <words>`: only matching
entries):
1. **MathSciNet** for MR entries: it records the arXiv version of publications; asked 100 entries per
   request, so all MR entries take ~20 s (needs MathSciNet access: VPN / sshuttle / pairing);
2. **arXiv title search** for the others and for MR entries MathSciNet has no match for (from 1991 on);
   a hit counts only if it is the same paper (≥ 90 % title similarity and a common author). This runs in
   the background at arXiv's pace (several seconds per entry; Esc stops, results are cached).

Found ids appear at the top: ⏎ adds `eprint = {<id>}`, `archiveprefix = {arXiv}` (and `primaryclass`),
`/all` adds all found ids in one write, ^o opens the arXiv page, ^s skips.
When duplicates are merged, the arXiv id of a merged preprint is kept in the same form.

### Duplicates
`/check duplicates` lists groups of entries that are the same work:
* ■ same arXiv id, MR number or DOI;
* □ (nearly) the same title with a common author, typically a preprint (arXiv key) next to its published
  version (MR key). Never between parts of a series ("… I"/"… II"), a paper and its erratum, book
  editions, or entries with *different* MR numbers / DOIs / arXiv ids (e.g. two papers with the same title).

⏎ on a group: choose which entry to keep (recommended: published > has a file > more fields). The kept
entry gets the file, groups, keywords, DOI/URL and arXiv info the others have; the others are deleted, in
one write. ^s marks a group as "not duplicates"; `/all` merges all ■ groups with the recommended
choice after one confirmation. Deleted keys disappear: update `\cite` commands that use them.

### Mismatches
`/check mismatches` reads the first pages of every linked PDF (two for papers, eight for books, whose first
pages are often the series' cover; about 10 s in the background) and lists those that seem to be a
different paper:
* ✗ the arXiv stamp in the PDF's margin is another arXiv number than the entry's;
* ? neither the title nor most of the authors appear on the first pages.

When the PDF clearly is another entry of the library (same arXiv id, or nearly all title words on the
page), that entry is shown (→ key). The preview shows the beginning of the PDF next to the entry.
⏎ offers: move the PDF to that entry (link it there, unlink it here), link another document (^l),
unlink it, open it, or **not a mismatch**, which is remembered (`~/.cache/bibrb/mismatches-ok.json`)
so it is not reported again. ^o opens the PDF, ^s skips, del deletes the entry. PDFs without usable text
(scans, broken fonts) cannot be checked; the count is shown at the end.
`/check mismatches <words>` checks only the entries matching the words.

### Keys and duplicates
* arXiv entries use the arXiv id as the key (`2609.28091`, `@Misc`, with `eprint` and `archiveprefix`;
  the "Preprint, arXiv:…" note is only added in the export, see below).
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

### Uniformizing journal names
`/check journals` groups variant spellings of the same journal and recommends one name, e.g.

```
Commun. Math. Phys.  ←  Comm. Math. Phys. (269) · Communications in Mathematical Physics (6)
J. Stat. Phys.       ←  J. Statist. Phys. (83) · Journal of Statistical Physics (2)
Ann. Math.           ←  Ann. of Math. (2) (30)
```

* Recommendations follow **ISO 4** abbreviations: Comm.→Commun., Statist.→Stat., Amer.→Am., Nuclear→Nucl.,
  and series markers like `(2)` or `(N.S.)` are dropped. If you prefer other spellings, pin them in the config:
  `journal_names = ["Comm. Math. Phys."]`.
* Variants are found by abbreviation-aware matching and by MathSciNet's `fjournal`. Names whose
  full names differ are never merged (Annals of Physics ≠ Annalen der Physik).
* ⏎ on a journal: accept the recommendation, pick one of the existing variants, or type `/as <name>`. ^s skips it.
* Only the `journal` field changes. A spelled-out name that gets replaced is kept in `fjournal`
  if the entry has none. Each step is one atomic write (with `papers.bib.bak`).

### Export
`/export` is a built-in version of `utils/make-all-bibtex`. It writes `export_file` (default `all.bib`)
and then runs `export_run`, if set (a shell command, run in the library root; `$BIBRB_EXPORT_FILE` is the
exported file). For example, `export_run = "cp all.bib papers-f.bib"` keeps `papers-f.bib` (read by
`utils/mybib.py`) up to date, or `export_run = "./make-website.sh"`. The export file is written with:

* author first names become initials (`Newman, Charles M.` → `Newman, C.M.`);
* arXiv preprints (an arXiv id in `eprint`, key or url, and no journal / booktitle / MR number) get
  `note = "Preprint, arXiv:<id>"`; an existing note without arXiv is extended (`export_arxiv_note`);
* private fields are dropped (`file`, `groups`, `mrnumber`, `issn`, `fjournal`, `address`, …), along with
  `crossref` fields that don't name another entry;
* text replacements are applied (`Comm. Math. Phys.` → `Commun. Math. Phys.`, `\_` → `_`, …).

All of this is configurable (`export_*` in the config, see `bibrb --print-config`). Compared with the
shell script, the output is identical except that (a) no dangling `,` is left before `}`,
(b) accented initials are correct (`\'{A}.` instead of `\.`), and (c) broken `crossref` values are removed.

**Index for the iPad and Android apps.** `/export` also writes `index_file` (default `.bibrb/index.json` in
the library folder, ~3 MB): all entries with plain-text authors/title/journal, identifiers, groups, linked file
paths and a pre-normalised search text. It travels to the iPad or phone with the PDFs (Syncthing / Möbius
Sync); add `.bibrb/` to the library's `.gitignore`. `index_file = ""` switches it off. The apps are in
`ipad/` and `android/` (see their READMEs).

**Export on quit.** With `export_on_quit = true` (default), quitting after `papers.bib` changed (in bibrb or
elsewhere) first runs `/export`, then offers commit + push, so the commit includes the fresh `all.bib`.

## Keeping papers.bib in Git
A setup where `~/Literature` is a Git repository for the bib files, while Syncthing syncs the documents:

`~/Literature/.gitignore`
```
papers/
books/
*.pdf
*.djvu
*.bak
```
`~/Literature/.stignore` (Syncthing's ignore file; it is not synced, so create it on every device)
```
.git
.gitignore
.stignore
*.bib
```

The bib file can also live in any other repository: set `bibfile` to an absolute path (file links stay
relative to `library`). Whenever the bib file is inside a Git repo:

* **on start**, bibrb fetches in the background and, if another machine pushed changes, **pulls** them
  and reloads (`git_pull_on_start = true`; `false`: ask first). Also: `/pull`.
  Pulling is refused while `papers.bib` has uncommitted changes, so it can never end up with conflict markers;
* the header shows `⎇ uncommitted` / `⎇ committed`; `/commit [message]` commits and optionally pushes;
* **on quit** (`/quit`, `^c ^c`, `^q`) with uncommitted changes: commit and push / commit only / quit anyway.

Details:
* Only the bib file and the export file (if it is in the same repo) are committed, with a message generated
  from the session (`bibrb: add 2609.28091; link MR4914062`). Anything else you have staged is left alone.
* If the push is rejected because the remote moved on, bibrb rebases onto it and pushes again; edits to
  different entries merge cleanly. On a real conflict (the same entry edited on two machines) the rebase is
  aborted: your commit stays local, nothing is lost, and you resolve it with `git pull --rebase`.
* Push and fetch never ask for a password (SSH agent / credential helper only); failures are shown, not hung on.

## MathSciNet access
Full MathSciNet search needs a subscription. Access is by IP address, so it works on a subscribing
network, including through a VPN or **sshuttle**. bibrb talks to MathSciNet over **IPv4**
(`mathscinet_ipv4 = true`, the default): sshuttle only redirects IPv4, and if the machine prefers IPv6,
requests would otherwise bypass the tunnel and be rejected.

**Off campus without a tunnel:** pair bibrb once with your institution (AMS remote access, the same as
https://www.ams.org/pairing/pair_my_device.html in a browser):

```sh
bibrb --mathscinet-login      # run while on the institution's network / VPN / sshuttle
```

It shows which institution your network belongs to and the AMS Remote Access License Agreement. If you
type `accept`, it pairs and stores the key as `mathscinet_cookie` in the config (file mode 600). The
pairing lasts a limited number of days (shown); when it expires, the app says so; run the command again.

Without access, bibrb says so and falls back to the free MR Lookup (at most 3 hits for `au:name ti:words`).
Fetching BibTeX by MR number always works. Search results include MathSciNet's arXiv match, so the
published version of a preprint in your library is flagged as a duplicate (and can replace it).

The header shows whether the full MathSciNet search works (`MathSciNet ✓`, `pairing expired`,
`no access`, `offline`); bibrb checks it when it starts and with every search. When access is lost,
a warning says what to do (VPN / sshuttle, or `bibrb --mathscinet-login` for an expired pairing);
meanwhile searches fall back to MR Lookup (at most 3 hits). `/check` shows it too.

## Safety
* Edits touch only the text of the entry being changed. The rest of `papers.bib`
  stays byte-for-byte identical (tested on the real file), so JabRef formatting survives.
* Writes are atomic, and the first write of each session saves `papers.bib.bak`.
* If the file changed on disk (e.g. in JabRef), it is re-read before each change.
* Before saving, the whole new file is checked: an incomplete entry (unbalanced braces), two entries
  pasted into the editor, extra text, or a duplicate key are refused with a message; nothing is written.
* One change at a time: background jobs (downloads, git pull) and your actions never write at once.
  If a job is writing (e.g. a long `git pull`), an action says "busy, try again" instead of freezing.
* If an entry changed on disk while you edited it (or its groups), bibrb asks instead of overwriting.
* Files go to the desktop trash, never deleted, and only once the new state is saved; a PDF that another
  entry still links to is never trashed. A failed link puts a moved file back.
* git: an unfinished rebase of yours is left alone (bibrb does not pull then); only rebases bibrb
  started itself are cancelled after a failed pull or push.
* Settings of the wrong type (e.g. `folders = "papers"`) are reported instead of silently misread.

## Development
```sh
cd ~/src/bibrb && .venv/bin/python -m pytest -q
```

Code layout:

- `bibrb/bibfile.py`: the BibTeX file: a text-preserving parser and checked, atomic, incremental writes.
- `bibrb/core.py`: everything that changes the library (one writer at a time), no UI.
- `bibrb/pdfs.py`, `lookup.py`, `duplicates.py`, `mismatches.py`, `cites.py`, `fulltext.py`, `history.py`, `journals.py`, `eprints.py`, `publish.py`,
  `versions.py`, `sources/`: matching, online lookups and the logic behind each list.
- `bibrb/app.py`: the main screen: layout, prompt and commands, the library list, previews.
  It inherits the rest from mixins in `bibrb/ui/`: `online.py` (arXiv / MathSciNet search, adding),
  `downloads.py` (PDFs via DOI, arXiv or the browser), `entry.py` (link, groups, delete, edit),
  `marks.py` (marked entries), `sync.py` (git, export, MathSciNet access, new documents).
- `bibrb/ui/modes/`: one class per review list (`/check identify`, `/check unlinked`, `/check autolink`, `/check duplicates`, `/check mismatches`,
  `/check journals`, `/check arxivids`, `/check published`, `/check updates`). `base.py` describes the interface:
  the rows, how a row and its preview look, and what ⏎, ^s, ^o and /all do.
- `bibrb/ui/style.py`, `commands.py`, `dialogs.py`: colours, the command list, dialogs.
