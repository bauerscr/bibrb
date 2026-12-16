import Foundation
import PDFKit
import SwiftUI

/// The library folder (chosen once, remembered as a bookmark) and its index.
@MainActor
final class LibraryStore: ObservableObject {
    @Published var folder: URL? = nil
    @Published var index: LibraryIndex? = nil
    @Published var problem: String? = nil
    @Published var loading = false
    @Published var query = ""
    @Published var sort: SortOrder = .relevance
    @Published var shelf: Shelf? = .all
    /// Only entries with a document: a filter that stays on while you change shelves.
    @Published var onlyWithPDF: Bool = UserDefaults.standard.bool(forKey: "onlyWithPDF") {
        didSet { UserDefaults.standard.set(onlyWithPDF, forKey: "onlyWithPDF") }
    }
    @Published var tokens: [FilterToken] = []
    @Published var previewURL: URL? = nil              // shown with Quick Look
    @Published var scope: SearchScope = .papers
    @Published var pageView: PageView? = nil            // a PDF opened at a page (full-text hits)
    @Published private(set) var textIndex: FullTextIndex? = nil
    private var textIndexDate: Date? = nil
    /// Full-text hits for `textQuery`, searched in the background (FullTextIndex.queue).
    @Published private(set) var textHits: [TextHit] = []
    @Published private(set) var textSearching = false
    private(set) var textQuery = ""
    private var textTask: Task<Void, Never>? = nil
    private var snippetCache: [String: Snippet] = [:]
    @Published private(set) var recents: [String] = UserDefaults.standard.stringArray(forKey: "recentKeys") ?? []

    // derived from the index when it is loaded
    private(set) var byKey: [String: BibEntry] = [:]
    private var entriesByFile: [String: [BibEntry]] = [:]
    private var folderCounts: [NamedCount] = [], folderCountsPDF: [NamedCount] = []
    private var groupCounts: [NamedCount] = [], groupCountsPDF: [NamedCount] = []
    private var totalPDF = 0
    private var journalCounts: [NamedCount] = []
    private var authorCounts: [(token: String, name: String, count: Int)] = []

    private let bookmarkKey = "libraryFolderBookmark"
    private var indexDate: Date? = nil

    static let indexPath = ".bibrb/index.json"
    static let textIndexPath = ".bibrb/fulltext.sqlite"

    init() {
        restoreFolder()
    }

    var results: [BibEntry] {
        guard let index else { return [] }
        var pool = onlyWithPDF ? index.entries.filter { $0.hasFile } : index.entries
        let current = shelf ?? .all
        var recentPos: [String: Int] = [:]
        switch current {
        case .all: break
        case .recent:
            recentPos = Dictionary(recents.enumerated().map { ($1, $0) }, uniquingKeysWith: { a, _ in a })
            pool = pool.filter { recentPos[$0.key] != nil }
        case .folder(let f): pool = pool.filter { e in e.files.contains { $0.hasPrefix(f + "/") } }
        case .group(let g): pool = pool.filter { $0.groups.contains(g) }
        }
        if !tokens.isEmpty {
            pool = pool.filter { e in tokens.allSatisfy { $0.matches(e) } }
        }
        var res = search(pool, text: query, sort: sort)
        if current == .recent && query.trimmingCharacters(in: .whitespaces).isEmpty && sort == .relevance {
            res.sort { (recentPos[$0.key] ?? 0) < (recentPos[$1.key] ?? 0) }      // most recent first
        }
        return res
    }

    /// Sidebar counts (counting only entries with a document while that filter is on).
    var folders: [NamedCount] { onlyWithPDF ? folderCountsPDF : folderCounts }
    var groups: [NamedCount] { onlyWithPDF ? groupCountsPDF : groupCounts }
    var total: Int? { index.map { onlyWithPDF ? totalPDF : $0.count } }

    var topJournals: [String] {
        journalCounts.prefix(40).map { $0.name }
    }

    func entry(_ key: String?) -> BibEntry? {
        key.flatMap { byKey[$0] }
    }

    func addToken(_ t: FilterToken) {
        if !tokens.contains(t) { tokens.append(t) }
    }

    /// Search suggestions for the word being typed: authors (most papers first), then journals.
    func suggestions(for text: String) -> [FilterToken] {
        guard !text.hasSuffix(" "), let last = text.split(separator: " ").last else { return [] }
        let word = normalize(String(last))
        guard word.count >= 2, !word.contains(":") else { return [] }
        var out: [FilterToken] = Array(authorCounts.lazy.filter { $0.token.hasPrefix(word) }.prefix(5)
            .map { FilterToken(kind: .author, value: $0.name) })
        out += Array(journalCounts.lazy.filter { normalize($0.name).contains(word) }.prefix(3)
            .map { FilterToken(kind: .journal, value: $0.name) })
        return out.filter { !tokens.contains($0) }
    }

    private func rebuildDerived(_ idx: LibraryIndex) {
        byKey = Dictionary(idx.entries.map { ($0.key, $0) }, uniquingKeysWith: { a, _ in a })
        entriesByFile = [:]
        for e in idx.entries {
            for rel in e.files { entriesByFile[rel, default: []].append(e) }
        }
        var f: [String: Int] = [:], g: [String: Int] = [:], fp: [String: Int] = [:], gp: [String: Int] = [:]
        var a: [String: (name: String, count: Int)] = [:]
        for e in idx.entries {
            for top in Set(e.files.compactMap { $0.contains("/") ? String($0.split(separator: "/")[0]) : nil }) {
                f[top, default: 0] += 1
                if e.hasFile { fp[top, default: 0] += 1 }
            }
            for grp in e.groups {
                g[grp, default: 0] += 1
                if e.hasFile { gp[grp, default: 0] += 1 }
            }
            for name in (e.authors.isEmpty ? e.editors : e.authors) {
                let last = lastName(name)
                let tok = authorToken(last)
                a[tok] = (a[tok]?.name ?? last, (a[tok]?.count ?? 0) + 1)
            }
        }
        let byCount: (NamedCount, NamedCount) -> Bool = { $0.count != $1.count ? $0.count > $1.count : $0.name < $1.name }
        let byName: (NamedCount, NamedCount) -> Bool = { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        // only real folders of the library (not "http:" from web links, or broken paths)
        folderCounts = f.filter { !$0.key.contains(":") && folderExists($0.key) }
            .map { NamedCount(name: $0.key, count: $0.value) }.sorted(by: byCount)
        folderCountsPDF = folderCounts.map { NamedCount(name: $0.name, count: fp[$0.name] ?? 0) }
        groupCounts = g.map { NamedCount(name: $0.key, count: $0.value) }.sorted(by: byName)
        groupCountsPDF = groupCounts.map { NamedCount(name: $0.name, count: gp[$0.name] ?? 0) }
        totalPDF = idx.entries.filter { $0.hasFile }.count
        journalCounts = idx.journals.map { NamedCount(name: $0.key, count: $0.value) }.sorted(by: byCount)
        authorCounts = a.map { (token: $0.key, name: $0.value.name, count: $0.value.count) }
            .sorted { $0.count != $1.count ? $0.count > $1.count : $0.name < $1.name }
    }

    // MARK: full text

    /// Open `.bibrb/fulltext.sqlite` (written by /export) when it is new or changed.
    func loadTextIndex() {
        guard let url = fileURL(Self.textIndexPath) else { return }
        let date = (try? FileManager.default.attributesOfItem(atPath: url.path)[.modificationDate]) as? Date
        if date == nil {
            textIndex = nil
            textIndexDate = nil
            return
        }
        if date == textIndexDate, textIndex != nil { return }
        textIndex = FullTextIndex(url: url)
        textIndexDate = date
        textQuery = ""
        textHits = []
        snippetCache = [:]
        searchText()
    }

    /// Search the full text for the query, after a short pause in typing, off the main thread
    /// (a common word in a large index takes a moment).
    func searchText() {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard scope == .fullText else { return }
        if q == textQuery, textIndex != nil { return }
        textTask?.cancel()
        guard let idx = textIndex, !q.isEmpty else {
            textQuery = q
            textHits = []
            textSearching = false
            return
        }
        textTask = Task {
            try? await Task.sleep(for: .milliseconds(250))
            if Task.isCancelled { return }
            textSearching = true
            let hits = await idx.searchInBackground(q)
            if Task.isCancelled { return }
            textQuery = q
            textHits = hits
            textSearching = false
        }
    }

    /// Full-text hits for the search text, limited by the sidebar (folder, group, recent) and the tokens.
    var textResults: [TextHit] {
        if textIndex == nil || textQuery.isEmpty { return [] }
        return textHits.filter { hit in
            let es = entriesByFile[hit.rel] ?? []
            switch shelf ?? .all {
            case .all: break
            case .recent: if !es.contains(where: { recents.contains($0.key) }) { return false }
            case .folder(let f): if !hit.rel.hasPrefix(f + "/") { return false }
            case .group(let g): if !es.contains(where: { $0.groups.contains(g) }) { return false }
            }
            return tokens.isEmpty || es.contains { e in tokens.allSatisfy { $0.matches(e) } }
        }
    }

    func entry(for hit: TextHit) -> BibEntry? { entriesByFile[hit.rel]?.first }

    /// Open a document at the first page of a hit, with the words highlighted.
    func open(_ hit: TextHit, page: Int? = nil) {
        guard fileExists(hit.rel), let url = fileURL(hit.rel) else { return }
        if let e = entry(for: hit) { noteRecent(e.key) }
        let words = FullTextIndex.terms(textQuery).map { $0.trimmingCharacters(in: CharacterSet(charactersIn: "\"")) }
        pageView = PageView(url: url, title: entry(for: hit)?.title ?? (hit.rel as NSString).lastPathComponent,
                            pages: hit.pages, start: page ?? hit.pages.first ?? 1, words: words)
    }

    func cachedSnippet(_ hit: TextHit) -> Snippet? { snippetCache[hit.rel + "|" + textQuery] }

    /// The passage on the first matching page (PDFKit, off the main thread).
    func loadSnippet(_ hit: TextHit) async {
        let key = hit.rel + "|" + textQuery
        guard snippetCache[key] == nil, let url = fileURL(hit.rel), let page = hit.pages.first else { return }
        let words = FullTextIndex.terms(textQuery).map { $0.trimmingCharacters(in: CharacterSet(charactersIn: "\"")) }
        let found = await Task.detached(priority: .utility) { () -> Snippet? in
            guard let doc = PDFDocument(url: url), let text = doc.page(at: page - 1)?.string else { return nil }
            return Snippet.find(in: text, words: words, page: page)
        }.value
        if let found { snippetCache[key] = found; objectWillChange.send() }
    }

    // MARK: documents

    /// The first document of the entry that is on this iPad.
    func firstFileURL(_ e: BibEntry) -> URL? {
        guard let rel = e.files.first(where: { fileExists($0) }) else { return nil }
        return fileURL(rel)
    }

    func canOpen(_ e: BibEntry) -> Bool { firstFileURL(e) != nil }

    /// Show a document with Quick Look (PDF and other formats, with Share and Markup).
    func open(_ e: BibEntry, file rel: String? = nil) {
        let url: URL?
        if let rel { url = fileExists(rel) ? fileURL(rel) : nil } else { url = firstFileURL(e) }
        guard let url else { return }
        noteRecent(e.key)
        previewURL = url
    }

    func itemProvider(for e: BibEntry) -> NSItemProvider {
        if let url = firstFileURL(e), let p = NSItemProvider(contentsOf: url) { return p }
        return NSItemProvider(object: e.key as NSString)
    }

    private func noteRecent(_ key: String) {
        recents.removeAll { $0 == key }
        recents.insert(key, at: 0)
        if recents.count > 50 { recents.removeLast(recents.count - 50) }
        UserDefaults.standard.set(recents, forKey: "recentKeys")
    }

    // MARK: folder

    func setFolder(_ url: URL) {
        _ = url.startAccessingSecurityScopedResource()
        do {
            let data = try url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil)
            UserDefaults.standard.set(data, forKey: bookmarkKey)
        } catch {
            problem = "Could not remember the folder: \(error.localizedDescription)"
        }
        folder = url
        reload(force: true)
    }

    private func restoreFolder() {
        guard let data = UserDefaults.standard.data(forKey: bookmarkKey) else { return }
        var stale = false
        do {
            let url = try URL(resolvingBookmarkData: data, options: [], relativeTo: nil, bookmarkDataIsStale: &stale)
            _ = url.startAccessingSecurityScopedResource()
            if stale, let fresh = try? url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
                UserDefaults.standard.set(fresh, forKey: bookmarkKey)
            }
            folder = url
            reload(force: true)
        } catch {
            problem = "The library folder is no longer accessible. Please choose it again."
        }
    }

    func fileURL(_ relative: String) -> URL? {
        folder?.appendingPathComponent(relative)
    }

    func folderExists(_ relative: String) -> Bool {
        guard let url = fileURL(relative) else { return false }
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir) && isDir.boolValue
    }

    func fileExists(_ relative: String) -> Bool {
        guard let url = fileURL(relative) else { return false }
        return FileManager.default.fileExists(atPath: url.path)
    }

    // MARK: index

    /// Reload the index if it changed on disk (Möbius Sync brings a new one after /export).
    func reload(force: Bool = false) {
        guard let folder else { return }
        let indexPath = Self.indexPath
        let url = folder.appendingPathComponent(indexPath)
        let date = (try? FileManager.default.attributesOfItem(atPath: url.path)[.modificationDate]) as? Date
        loadTextIndex()                      // the full-text index may have changed on its own
        if !force, loading || (date != nil && date == indexDate) { return }
        loading = true
        Task.detached(priority: .userInitiated) {
            let result: Result<LibraryIndex, Error>
            do {
                let data = try Data(contentsOf: url)
                result = .success(try JSONDecoder().decode(LibraryIndex.self, from: data))
            } catch {
                result = .failure(error)
            }
            await MainActor.run {
                self.loading = false
                switch result {
                case .success(let idx):
                    self.rebuildDerived(idx)
                    self.index = idx
                    self.loadTextIndex()
                    self.indexDate = date
                    self.problem = nil
                case .failure(let error):
                    if FileManager.default.fileExists(atPath: url.path) {
                        self.problem = "Could not read \(indexPath): \(error.localizedDescription)"
                    } else {
                        self.problem = "No \(indexPath) in this folder yet. Run /export in bibrb on the "
                            + "computer and let Möbius Sync bring it over."
                    }
                }
            }
        }
    }
}
