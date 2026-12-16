import Foundation
import SQLite3

/// A document found by full-text search, with the pages where the words are.
struct TextHit: Identifiable, Hashable {
    let rel: String             // path relative to the library folder
    let pages: [Int]            // pages with all the words (else: with the first word)
    let together: Bool          // all words on one page somewhere
    let score: Double           // relevance of the best page (bm25: lower is better)
    var id: String { rel }
}

/// `.bibrb/fulltext.sqlite`, written by /export in bibrb: an SQLite FTS5 index with one row per
/// page (row id = document id * 100000 + page). Read-only; same search rules as the terminal app:
/// every word (or "quoted phrase") must occur in the document; documents with the words together
/// on a page come first, ordered by their best page.
final class FullTextIndex: @unchecked Sendable {     // used only on `queue`, one search at a time
    static let version: Int32 = 3      // bibrb/fulltext.py VERSION
    static let pagesPerDoc: Int64 = 100_000

    private var db: OpaquePointer?
    private(set) var docs: [Int64: String] = [:]     // document id -> relative path

    init?(url: URL) {
        // immutable: no locking or journal files next to it (the folder is synced, maybe read-only)
        let uri = url.absoluteString + "?immutable=1"
        guard sqlite3_open_v2(uri, &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_URI, nil) == SQLITE_OK else {
            sqlite3_close(db)
            return nil
        }
        guard userVersion() == FullTextIndex.version else {
            sqlite3_close(db)
            db = nil
            return nil
        }
        _ = query("SELECT id, rel FROM docs", []) { stmt in
            let id = sqlite3_column_int64(stmt, 0)
            if let c = sqlite3_column_text(stmt, 1) {
                self.docs[id] = String(cString: c)
            }
        }
    }

    /// All searches run here: SQLite connections are not to be used from two threads at once.
    private let queue = DispatchQueue(label: "bibrb.fulltext", qos: .userInitiated)

    func searchInBackground(_ text: String) async -> [TextHit] {
        await withCheckedContinuation { cont in
            queue.async { cont.resume(returning: self.search(text)) }
        }
    }

    deinit {
        sqlite3_close(db)
    }

    var count: Int { docs.count }

    private func userVersion() -> Int32 {
        var v: Int32 = -1
        _ = query("PRAGMA user_version", []) { stmt in v = sqlite3_column_int(stmt, 0) }
        return v
    }

    /// Run a statement with text arguments; calls `row` for each result row. False on an error
    /// (e.g. a query FTS5 cannot parse).
    @discardableResult
    private func query(_ sql: String, _ args: [String], row: (OpaquePointer) -> Void) -> Bool {
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else { return false }
        defer { sqlite3_finalize(stmt) }
        let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        for (i, a) in args.enumerated() {
            sqlite3_bind_text(stmt, Int32(i + 1), a, -1, transient)
        }
        while true {
            let rc = sqlite3_step(stmt)
            if rc == SQLITE_ROW { row(stmt) } else { return rc == SQLITE_DONE }
        }
    }

    /// FTS5 terms: each word (a hyphenated word is a phrase) or "quoted phrase", quoted for FTS5.
    static func terms(_ text: String) -> [String] {
        var out: [String] = []
        var inQuote = false
        var current = ""
        func phrase(_ s: Substring) {
            let words = s.split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "_") })
            if !words.isEmpty { out.append("\"" + words.joined(separator: " ") + "\"") }
        }
        func flush() {
            if inQuote {
                phrase(Substring(current))
            } else {                          // each token; "log-Sobolev" is the phrase "log Sobolev"
                current.split(whereSeparator: { $0 == " " || $0 == "\t" || $0 == "\n" }).forEach(phrase)
            }
            current = ""
        }
        for ch in text {
            if ch == "\"" {
                flush()
                inQuote.toggle()
            } else {
                current.append(ch)
            }
        }
        flush()
        return out
    }

    /// doc id -> (pages, best bm25 score) for an FTS5 expression.
    private func pages(_ expr: String) -> [Int64: (Set<Int>, Double)]? {
        var out: [Int64: (Set<Int>, Double)] = [:]
        let ok = query("SELECT rowid, bm25(fts) FROM fts WHERE fts MATCH ?", [expr]) { stmt in
            let rowid = sqlite3_column_int64(stmt, 0)
            let score = sqlite3_column_double(stmt, 1)
            let d = rowid / FullTextIndex.pagesPerDoc
            let p = Int(rowid % FullTextIndex.pagesPerDoc)
            var entry = out[d] ?? (Set<Int>(), 0)
            entry.0.insert(p)
            entry.1 = min(entry.1, score)
            out[d] = entry
        }
        return ok ? out : nil
    }

    func search(_ text: String, limit: Int = 1000) -> [TextHit] {
        let ts = FullTextIndex.terms(text)
        guard !ts.isEmpty, let together = pages(ts.joined(separator: " AND ")) else { return [] }
        var perTerm: [[Int64: (Set<Int>, Double)]] = [together]
        if ts.count > 1 {
            perTerm = []
            for t in ts {
                guard let p = pages(t) else { return [] }
                perTerm.append(p)
            }
        }
        var ids = Set(perTerm[0].keys)
        for p in perTerm.dropFirst() { ids.formIntersection(p.keys) }
        var hits: [TextHit] = []
        for d in ids {
            guard let rel = docs[d] else { continue }
            if let (both, score) = together[d], !both.isEmpty {
                hits.append(TextHit(rel: rel, pages: both.sorted(), together: true, score: score))
            } else {
                hits.append(TextHit(rel: rel, pages: (perTerm[0][d]?.0 ?? []).sorted(), together: false, score: 0))
            }
        }
        hits.sort { a, b in
            if a.together != b.together { return a.together }
            if a.score != b.score { return a.score < b.score }
            return a.rel < b.rel
        }
        return Array(hits.prefix(limit))
    }
}
