# Bibrb Reader (iPad)

A read-only, offline companion app for bibrb: search the library and open PDFs on the iPad.

* The documents come from the **Literature folder synced by Möbius Sync**; nothing is copied.
* Searching uses `.bibrb/index.json`, which bibrb writes on `/export` (and on quit after changes).
* Nothing on the iPad is modified.

## Install (Swift Playgrounds, no Mac needed)
1. Get the folder `BibrbReader.swiftpm` onto the iPad (Files app), e.g. as a zip via the synced folder,
   iCloud Drive or a Git client such as Working Copy (folder `ipad/` of the repository). Unzip it in Files if needed.
2. Open it in **Swift Playgrounds** (tap it in Files, or Swift Playgrounds → "Locations").
3. Press ▶︎. On first start, choose your **Literature** folder (Möbius Sync's copy). The choice is remembered.

## Home Screen button (free)
Apps that run inside Swift Playgrounds have no Home Screen icon of their own; a Shortcut gives one:
1. **Shortcuts** app → **+** → add the action **Open File**, and pick `BibrbReader.swiftpm` in the
   Literature folder (if it cannot be selected: use **Open App → Swift Playgrounds** instead).
2. Tap the name at the top: rename it (e.g. "Bibrb"), choose an icon, then **Add to Home Screen**.
3. Tapping the button opens the project in Swift Playgrounds; press ▶︎.

When updating the app, delete the old `BibrbReader.swiftpm` before unzipping the new one, otherwise
Files creates `BibrbReader.swiftpm 2` and the shortcut keeps pointing to the old copy.

## Using it
* **Sidebar**: all papers, recently opened, the folders (papers, books, RB) and your groups.
  In portrait it slides in from the left edge. **Only with PDF** (sidebar switch, also in the ⏷ menu)
  stays on while you switch between them, and is remembered; the counts then count only papers with
  a document.
* **Search field**: all words must match (accents and case ignored), like the terminal app.
  Typing an author or journal name suggests it as a filter token (a chip in the field); tapping an
  author in the panel shows that author's papers. Text filters still work: `au:name`, `y:2020`,
  `y:2015-2020`, `y:2020-`, `y:-1990`, `j:journal words`, `+pdf` / `-pdf`.
  The ⏷ menu sorts (relevance/recent, author, year), filters (only with PDF, recent years, journals),
  reloads the index and changes the folder.
* **List**: tap a paper to show its information in the panel at the bottom. Drag the panel's grabber up
  to enlarge it, down to shrink or close it (or tap ✕ / Esc). Swipe right to open the document, left
  to copy the key; long-press for Open, Share, Copy key / `\cite{…}` / BibTeX and the authors' papers.
  Drag a row into another app (Split View) to hand over the PDF.
* **Documents** open in Quick Look (PDF and other formats it knows), with page thumbnails, search,
  Share and "Open in…" another app (e.g. a PDF annotator). DjVu files are offered via Share.
* **Keyboard**: ↑↓ move, Return or ⌘O opens, Esc closes the panel.
* A new index (after `/export` on the computer and a Möbius sync) is picked up when the app comes to the
  foreground, or with pull-to-refresh / "Reload index".

## Notes
* Requires iPadOS 17. If Swift Playgrounds complains about the app icon in `Package.swift`
  (`.placeholder(icon: .leaf)`), pick another icon in the app settings.
* Runs inside Swift Playgrounds. A standalone Home Screen app needs an Apple Developer account
  (TestFlight); the code stays the same.
