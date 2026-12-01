import Foundation

/// `.bibrb/index.json`, written by `/export` in bibrb (see bibrb/index.py).
struct LibraryIndex: Decodable {
    let version: Int
    let generated: String
    let bibfile: String
    let count: Int
    let journals: [String: Int]
    let entries: [BibEntry]
}

struct BibEntry: Decodable, Identifiable, Hashable {
    let key: String
    let type: String
    let authors: [String]
    let editors: [String]
    let title: String
    let year: String
    let journal: String
    let booktitle: String
    let publisher: String
    let volume: String
    let number: String
    let pages: String
    let doi: String
    let arxiv: String
    let mr: String
    let url: String
    let groups: [String]
    let files: [String]
    let status: String          // ok | missing | none (as seen on the computer)
    let search: String          // pre-normalised search text
    let names: String           // " last1 last2 …" (normalised)
    let titlewords: String      // " word word …" (normalised)
    let bibtex: String

    var id: String { key }

    static func == (a: BibEntry, b: BibEntry) -> Bool { a.key == b.key }
    func hash(into h: inout Hasher) { h.combine(key) }

    /// "Last1, Last2" or "Last1 et al."
    var shortAuthors: String {
        let people = authors.isEmpty ? editors : authors
        let last = people.map { name -> String in
            if let comma = name.firstIndex(of: ",") { return String(name[..<comma]) }
            return name.split(separator: " ").last.map(String.init) ?? name
        }
        if last.count > 3 { return "\(last[0]) et al." }
        return last.joined(separator: ", ")
    }

    var venue: String {
        if !journal.isEmpty {
            var s = journal
            if !volume.isEmpty { s += " \(volume)" }
            if !pages.isEmpty { s += ", \(pages)" }
            return s
        }
        if !booktitle.isEmpty { return booktitle }
        if !publisher.isEmpty { return publisher }
        if !arxiv.isEmpty { return "arXiv:\(arxiv)" }
        return ""
    }

    /// First four-digit year, e.g. "1980/81" → 1980.
    var yearValue: Int? {
        var digits = ""
        for ch in year {
            if ch.isNumber { digits.append(ch); if digits.count == 4 { return Int(digits) } }
            else { digits = "" }
        }
        return nil
    }

    var hasFile: Bool { !files.isEmpty }
}

/// What the sidebar shows.
enum Shelf: Hashable {
    case all, withPDF, recent
    case folder(String)
    case group(String)

    var title: String {
        switch self {
        case .all: return "All papers"
        case .withPDF: return "With PDF"
        case .recent: return "Recently opened"
        case .folder(let f): return f
        case .group(let g): return g
        }
    }
}

/// A filter shown as a token in the search field (an author, a journal, "with PDF").
struct FilterToken: Identifiable, Hashable {
    enum Kind: String { case author, journal, pdf }
    let kind: Kind
    let value: String
    var id: String { kind.rawValue + "|" + value }

    static func author(_ name: String) -> FilterToken { FilterToken(kind: .author, value: lastName(name)) }
    static let withPDF = FilterToken(kind: .pdf, value: "")

    var label: String {
        switch kind {
        case .author, .journal: return value
        case .pdf: return "with PDF"
        }
    }

    var icon: String {
        switch kind {
        case .author: return "person"
        case .journal: return "books.vertical"
        case .pdf: return "doc.fill"
        }
    }

    func matches(_ e: BibEntry) -> Bool {
        switch kind {
        case .author: return e.names.contains(" " + authorToken(value))
        case .journal: return normalize(e.journal) == normalize(value)
        case .pdf: return e.hasFile
        }
    }
}

/// A name with a count (sidebar folders and groups, journals, authors).
struct NamedCount: Identifiable {
    let name: String
    let count: Int
    var id: String { name }
}

/// "Bauerschmidt, Roland" → "Bauerschmidt"; "Roland Bauerschmidt" → "Bauerschmidt".
func lastName(_ name: String) -> String {
    if let comma = name.firstIndex(of: ",") { return String(name[..<comma]).trimmingCharacters(in: .whitespaces) }
    return name.split(separator: " ").last.map(String.init) ?? name
}
