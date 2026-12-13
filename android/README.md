# Bibrb Reader (Android phone)

The iPad app (`../ipad`) for an Android phone: a read-only, offline companion app for bibrb that
searches the library and opens its documents.

* The documents come from the **Literature folder synced by Syncthing**; nothing is copied.
* Searching uses `.bibrb/index.json`, which bibrb writes on `/export` (and on quit after changes);
  full-text search uses `.bibrb/fulltext.sqlite`, also from `/export`.
* Nothing on the phone is changed.

## Build and install (Fedora)

Needs a JDK 17+ (here `~/src/jdk-21`, Temurin) and the Android SDK in `~/src/android-sdk` with
`platforms;android-37.2`, `build-tools;37.0.0` and `platform-tools` (the command-line tools go in
`cmdline-tools/latest/`). `local.properties` (not in git) has `sdk.dir=…/src/android-sdk`.

```sh
~/src/android-sdk/cmdline-tools/latest/bin/sdkmanager --licenses       # once
~/src/android-sdk/cmdline-tools/latest/bin/sdkmanager "platforms;android-37.2" "build-tools;37.0.0" "platform-tools"

cd ~/src/bibrb/android
export JAVA_HOME=~/src/jdk-21
./gradlew test                 # the search and full-text logic, on the computer
./gradlew assembleRelease      # → app/build/outputs/apk/release/app-release.apk
```

To install it, turn on **Developer options → USB debugging** on the phone (tap *Build number* in
*About phone* seven times), connect it by cable, allow the computer, then

```sh
adb install -r app/build/outputs/apk/release/app-release.apk
```

(`./gradlew installRelease` does the same.) Alternatively put the `.apk` into the synced folder
and tap it on the phone in a file manager (allow installing unknown apps for it). The app is signed
with the SDK's debug key; updates must come from the same computer (same key), otherwise uninstall
first (this forgets the folder and the recent papers). Unlike the iPad app, it does not expire.

## First start
1. **Allow access to all files**: Android lets an app read a synced folder in place (fast, and
   SQLite can open the full-text index there) only with this permission. The button opens the
   setting; turn it on for Bibrb and come back.
2. **Choose the Literature folder**: tap the suggested path if there is one (e.g.
   `/storage/emulated/0/Literature`), else choose it in the system's folder picker or type its path.
   It is remembered.

In Syncthing, sync the whole Literature folder including `.bibrb/` (the full-text index is
about 200 MB; leave it out with an ignore pattern if the phone is short of space: then only
full-text search is missing).

## Using it
Like the iPad app, arranged for a phone:
* **☰ drawer**: all papers, recently opened, **Only with PDF** (remembered; counts then count only
  papers with a document), the folders (papers, books, …) and your groups.
* **Search field**: all words must match (accents and case ignored), like the terminal app.
  Typing an author or journal name offers it as a chip below the field; tapping an author in a
  paper's sheet shows that author's papers. Text filters work too: `au:name`, `y:2020`,
  `y:2015-2020`, `y:2020-`, `y:-1990`, `j:journal words`, `+pdf` / `-pdf`. Tap a chip to remove it.
  Back clears the search, then returns to all papers.
* **Sort and filter** (top right): relevance / recently added, author, year; only with PDF,
  this year and last, a journal; reload the index; choose another folder.
* **List**: tap a paper for its information in a bottom sheet (drag it up for all of it): Open,
  Share, Copy (key, `\cite{…}`, BibTeX), documents, arXiv / DOI / MathSciNet links, groups, key and
  BibTeX. Swipe a row right to open the document, left to copy the key; long-press for Open,
  Share, Copy and the authors' papers.
* **Documents** open in the phone's app for the type (a PDF viewer, a DjVu reader, …), which
  handles zooming, annotations and so on.
* **Full text** (switch below the search field): searches the text of all PDFs: every word must
  occur, `"a phrase"` in quotes; drawer and chips still narrow it down. Each result shows the
  paper (or the file) and the pages with the words. Tap opens the PDF in the app's page viewer at
  the first of these pages; ⌃ / ⌄ at the bottom jump between the matching pages; pinch to zoom;
  ↗ hands the PDF to the phone's viewer. Long press: open at another page, show the entry, copy the
  key, share. On **Android 15 and newer** the results also show a passage, and the viewer
  highlights the words (older Android has no PDF text API).
* A new index (after `/export` on the computer and a Syncthing sync) is picked up when the app
  comes to the foreground, or with pull-to-refresh / "Reload index".

## Notes
* Requires Android 11. The code is a port of the Swift sources in `../ipad/BibrbReader.swiftpm/`;
  the search rules (`Search.kt`, `FullTextIndex.kt`) follow them one to one, so change both.
* Android's own SQLite has no FTS5, so the app brings its own (`androidx.sqlite:sqlite-bundled`).
