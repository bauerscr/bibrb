# Bibrb Reader (iPad)

A read-only, offline companion app for bibrb: search the library and open PDFs on the iPad.

* The documents come from the **Literature folder synced by Möbius Sync**; nothing is copied.
* Searching uses `.bibrb/index.json`, which bibrb writes on `/export` (and on quit after changes).
* Nothing on the iPad is modified.

## Install (Swift Playgrounds, no Mac needed)
1. Get the folder `BibrbReader.swiftpm` onto the iPad (Files app), e.g. as a zip via the synced folder,
   iCloud Drive or a Git client such as Working Copy (branch `ipad-app`). Unzip it in Files if needed.
2. Open it in **Swift Playgrounds** (tap it in Files, or Swift Playgrounds → "Locations").
3. Press ▶︎. On first start, choose your **Literature** folder (Möbius Sync's copy). The choice is remembered.

## Using it
* Search field: all words must match (accents and case ignored), like the terminal app.
  Filters: `au:name` (start of a last name; several must all match), `y:2020`, `y:2015-2020`, `y:2020-`,
  `y:-1990`, `j:journal words` (several `j:` = any of them), `+pdf` / `-pdf`.
  The ⏷ menu adds filters (journals with counts), sorts (relevance/recent, author, year), reloads.
* Entry: title, authors, venue, key (copy), **Open PDF** (PDFKit), other formats (DjVu) via
  "Open in…", links to arXiv / DOI / MathSciNet, groups, BibTeX (copy).
* A new index (after `/export` on the computer and a Möbius sync) is picked up when the app comes to the
  foreground, or with pull-to-refresh / "Reload index".

## Notes
* Requires iPadOS 17. If Swift Playgrounds complains about the app icon in `Package.swift`
  (`.placeholder(icon: .leaf)`), pick another icon in the app settings.
* Runs inside Swift Playgrounds. A standalone Home Screen app needs an Apple Developer account
  (TestFlight); the code stays the same.
