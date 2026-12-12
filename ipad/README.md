# Bibrb Reader (iPad)

A read-only, offline companion app for bibrb: search the library and open PDFs on the iPad.

* The documents come from the **Literature folder synced by Möbius Sync**; nothing is copied.
* Searching uses `.bibrb/index.json`, which bibrb writes on `/export` (and on quit after changes).
* Nothing on the iPad is modified.

## Native app (own Home Screen icon, no Swift Playgrounds)

`BibrbReader/` is the same app as a normal iPad app, built and installed from Linux with
[xtool](https://github.com/xtool-org/xtool). Its sources are symlinks to `BibrbReader.swiftpm/`, so both
versions stay identical. With a free Apple ID the installed app runs for **7 days**; re-run the install
(below) before then: your settings and folder choice are kept. With a paid developer account it lasts a year.

### One-time setup on the computer (Fedora)
1. **Swift** (6.x), with swiftly as on https://swift.org/install/linux :
   ```sh
   cd /tmp && curl -O https://download.swift.org/swiftly/linux/swiftly-$(uname -m).tar.gz
   tar zxf swiftly-$(uname -m).tar.gz && ./swiftly init
   . ~/.local/share/swiftly/env.sh && swift --version
   ```
   (swiftly lists any missing system packages to install with `sudo dnf install …`.)
2. **xtool** (AppImage):
   ```sh
   curl -fL "https://github.com/xtool-org/xtool/releases/latest/download/xtool-$(uname -m).AppImage" -o ~/.local/bin/xtool
   chmod +x ~/.local/bin/xtool && xtool --help
   ```
   If it complains about FUSE: `sudo dnf install fuse-libs`.
   `usbmuxd` (talks to the iPad over USB) is already installed; `sudo dnf install libimobiledevice-utils`
   adds `ideviceinfo` to check the connection.
3. **Xcode.xip**: download the current Xcode in a browser from https://developer.apple.com/download/all/?q=Xcode
   (sign in with your Apple ID). It is only used to extract the iOS SDK; no Mac needed.
4. `xtool setup`: choose **Password** (works with any Apple ID; it uses Apple's private sign-in, xtool's docs
   suggest a secondary Apple ID) or **API Key** (paid developer account). Give it the path to Xcode.xip.
   `swift sdk list` should then show `darwin`.

### Install on the iPad
1. Connect the iPad with a cable, unlock it, tap **Trust** and enter the passcode
   (if xtool stops with an error right after that, just run it again).
2. ```sh
   cd ~/src/bibrb/ipad/BibrbReader
   xtool dev run -c release
   ```
   xtool registers the iPad with your Apple ID, signs, installs and starts the app.
3. First time only, on the iPad:
   * if asked, turn on **Settings → Privacy & Security → Developer Mode** (the iPad restarts), then run step 2 again;
   * **Settings → General → VPN & Device Management → (your Apple ID) → Trust**.
4. The app is called **Bibrb**. Choose the Literature folder once (it is a separate app from the
   Swift Playgrounds one).

**Every few days (free Apple ID):** connect the iPad and run step 2 again before the 7 days are up.
If the app has expired, it just won't open until you re-install it; nothing is lost.

### Optional: no weekly cable, with SideStore
[SideStore](https://docs.sidestore.io) is an app on the iPad that re-signs sideloaded apps itself, so the
native app keeps running without reconnecting the computer every week. It needs the computer once.
SideStore is in public beta and Apple's changes break it from time to time; the cable install above
always works as a fallback. Use either the cable install or SideStore for Bibrb, not both.

Before you start: the iPad must be on Wi-Fi and have a passcode. Install **LocalDevVPN** from the App
Store, open it, tap **Connect** and allow the VPN (a local trick SideStore needs; it must be on whenever
SideStore installs or refreshes). The SideStore docs warn that Apple sometimes locks Apple IDs used this
way, so a secondary Apple ID is safer.

1. On the computer, install SideStore's installer **iloader**:
   ```sh
   cd ~/Downloads
   curl -fLO https://github.com/nab138/iloader/releases/latest/download/iloader-linux-x86_64.rpm
   sudo dnf install ./iloader-linux-x86_64.rpm
   ```
2. Connect the iPad by cable, unlock it, tap **Trust**. Start iloader, sign in with the Apple ID
   (case-sensitive), select the iPad, click **Install SideStore (Stable)**. It also places the pairing file
   that lets SideStore work without the computer.
   If iloader does not see the iPad: `sudo systemctl stop usbmuxd`, then `sudo usbmuxd -v -f` in a
   second terminal, and try again.
3. On the iPad: **Settings → General → VPN & Device Management →** (Apple ID) **→ Trust**;
   **Settings → Privacy & Security → Developer Mode → On** (restarts); connect LocalDevVPN; open
   SideStore, sign in with the same Apple ID; under **My Apps** tap the **7 DAYS** counter next to
   SideStore (answer **Yes** to a new certificate). Do this before installing anything else.
4. Build the app as an `.ipa` on the computer (untested: neither xtool's nor SideStore's docs cover
   this combination):
   ```sh
   cd ~/src/bibrb/ipad/BibrbReader && xtool dev build --ipa -c release
   ```
   Put the `.ipa` on the iPad (e.g. via the Möbius Sync folder or AirDrop); in SideStore tap **+** and
   choose it. From then on SideStore refreshes it in the background while LocalDevVPN is connected now
   and then; tapping an app's day counter refreshes it right away.

Limits and caveats: a free Apple ID allows 3 sideloaded apps at once (SideStore included) and 10 new
apps per week. After an iPadOS update the pairing file may stop working: reconnect the cable and in
iloader use **Manage Pairing File → Place** next to SideStore. To update Bibrb, build a new `.ipa` and
import it the same way (don't delete the app first, or its settings are lost).

## Alternative: run in Swift Playgrounds (no computer setup)
1. Get the folder `BibrbReader.swiftpm` onto the iPad (Files app), e.g. as a zip via the synced folder,
   iCloud Drive or a Git client such as Working Copy (folder `ipad/` of the repository). Unzip it in Files if needed.
2. Open it in **Swift Playgrounds** (tap it in Files, or Swift Playgrounds → "Locations").
3. Press ▶︎. On first start, choose your **Literature** folder (Möbius Sync's copy). The choice is remembered.

### Home Screen button for the Swift Playgrounds version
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
* **Full text**: switch the search to **Full text** (top of the screen) to search the text of all PDFs:
  every word must occur, `"a phrase"` in quotes, accents and case ignored; the sidebar (folders, groups,
  recent) and author / journal chips still narrow it down. Each result shows the paper (or the file), the
  pages with the words and a passage. Tap opens the PDF at the first of these pages with the words
  highlighted; ⌄ / ⌃ (or ⌘↓ / ⌘↑) jump to the next / previous matching page. Long press: open at another
  page, show the entry, copy the key, share. The index is `.bibrb/fulltext.sqlite`, copied there by
  `/export` on the computer (it is built there, in the background; `fulltext = true`, the default).
* A new index (after `/export` on the computer and a Möbius sync) is picked up when the app comes to the
  foreground, or with pull-to-refresh / "Reload index".

## Notes
* Requires iPadOS 17. If Swift Playgrounds complains about the app icon in `Package.swift`
  (`.placeholder(icon: .leaf)`), pick another icon in the app settings.
* The Swift Playgrounds version and the native app share their source files: change them in
  `BibrbReader.swiftpm/` (the native app's `Sources/` are symlinks to them).
