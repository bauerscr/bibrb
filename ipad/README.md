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
* Search field: all words must match (accents and case ignored), like the terminal app.
  Filters: `au:name` (start of a last name; several must all match), `y:2020`, `y:2015-2020`, `y:2020-`,
  `y:-1990`, `j:journal words` (several `j:` = any of them), `+pdf` / `-pdf`.
  The ⏷ menu adds filters (journals with counts), sorts (relevance/recent, author, year), reloads.
* The list uses the full width. Tapping an entry opens its information in a panel at the bottom
  (tap again or ✕ to close): title, authors (tap a name to search for that author's papers), venue, key (copy), **Open PDF** (PDFKit), other formats
  (DjVu) via "Open in…", links to arXiv / DOI / MathSciNet, groups. The BibTeX is collapsed
  (tap "BibTeX" to show it; "Copy" works without expanding).
* A new index (after `/export` on the computer and a Möbius sync) is picked up when the app comes to the
  foreground, or with pull-to-refresh / "Reload index".

## Notes
* Requires iPadOS 17. If Swift Playgrounds complains about the app icon in `Package.swift`
  (`.placeholder(icon: .leaf)`), pick another icon in the app settings.
* Runs inside Swift Playgrounds. A standalone Home Screen app needs an Apple Developer account
  (TestFlight); the code stays the same.
