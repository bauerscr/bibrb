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
