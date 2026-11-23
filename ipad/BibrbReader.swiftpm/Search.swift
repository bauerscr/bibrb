import Foundation

/// Same search rules as the terminal app: every word must occur (accents / case ignored);
/// filters `au:name` (start of a last name; all must match), `y:2020`, `y:2015-2020`, `y:2020-`,
/// `y:-1990`, `j:journal words` (runs to the next filter; several j: are OR-ed), `+pdf` / `-pdf`.
struct SearchQuery {
    var terms: [String] = []
    var authors: [String] = []
    var journals: [String] = []
    var yearLo: Int? = nil
    var yearHi: Int? = nil
    var pdf: Bool? = nil

    var isEmpty: Bool {
        terms.isEmpty && authors.isEmpty && journals.isEmpty && yearLo == nil && yearHi == nil && pdf == nil
    }

    init(_ text: String) {
        var terms: [String] = [], authors: [String] = [], journals: [String] = []
        var lo: Int? = nil, hi: Int? = nil, pdf: Bool? = nil
        var journalWords: [String]? = nil          // collecting the words of a j: filter

        for raw in text.split(whereSeparator: { $0 == " " || $0 == "\t" }) {
            let tok = String(raw)
            let low = tok.lowercased()
            let isFilter = low.hasPrefix("au:") || low.hasPrefix("a:") || low.hasPrefix("y:")
                || low.hasPrefix("j:") || low == "+pdf" || low == "-pdf"
            if isFilter, let words = journalWords {
                if !words.isEmpty { journals.append(normalize(words.joined(separator: " "))) }
                journalWords = nil
            }
            if low.hasPrefix("au:") || low.hasPrefix("a:") {
                let value = tok.split(separator: ":", maxSplits: 1).dropFirst().first.map(String.init) ?? ""
                if !value.isEmpty { authors.append(normalize(value)) }
            } else if low.hasPrefix("y:") {
                let parts = tok.dropFirst(2).split(separator: "-", omittingEmptySubsequences: false).map { Int($0) }
                if parts.count == 1 { lo = parts[0]; hi = parts[0] }
                else if parts.count == 2 { lo = parts[0]; hi = parts[1] }
            } else if low.hasPrefix("j:") {
                let value = String(tok.dropFirst(2))
                journalWords = value.isEmpty ? [] : [value]
            } else if low == "+pdf" || low == "-pdf" {
                pdf = (low == "+pdf")
            } else if journalWords != nil {
                journalWords?.append(tok)
            } else {
                terms.append(normalize(tok))
            }
        }
        if let words = journalWords, !words.isEmpty {
            journals.append(normalize(words.joined(separator: " ")))
        }
        self.terms = terms
        self.authors = authors
        self.journals = journals
        self.yearLo = lo
        self.yearHi = hi
        self.pdf = pdf
    }

    func matches(_ e: BibEntry) -> Bool {
        if let pdf = pdf, e.hasFile != pdf { return false }
        if yearLo != nil || yearHi != nil {
            guard let y = e.yearValue else { return false }
            if let lo = yearLo, y < lo { return false }
            if let hi = yearHi, y > hi { return false }
        }
        for a in authors where !e.names.contains(" " + a) { return false }
        if !journals.isEmpty {
            let j = normalize(e.journal)
            if !journals.contains(where: { j.contains($0) }) { return false }
        }
        for t in terms where !e.search.contains(t) { return false }
        return true
    }

    /// Like the TUI: key 5, last name (word start) 3, title (word start) 2.
    func score(_ e: BibEntry) -> Int {
        var s = 0
        for t in terms {
            if t == e.key.lowercased() { s += 5 }
            else if e.names.contains(" " + t) { s += 3 }
            else if e.titlewords.contains(" " + t) { s += 2 }
        }
        return s
    }
}

enum SortOrder: String, CaseIterable, Identifiable {
    case relevance = "Relevance / recently added"
    case author = "Author, then year"
    case yearNew = "Year (newest first)"
    case yearOld = "Year (oldest first)"
    var id: String { rawValue }
}

/// Search token for an author: the last word of the last name ("van der Berg" → "berg",
/// "Lévy-Bruhl" → "bruhl"), normalised; matched at word starts of the entry's last names.
func authorToken(_ name: String) -> String {
    let last: String
    if let comma = name.firstIndex(of: ",") {
        last = String(name[..<comma])
    } else {
        last = name.split(separator: " ").last.map(String.init) ?? name
    }
    let words = normalize(last).split(whereSeparator: { !$0.isLetter && !$0.isNumber })
    return words.last.map(String.init) ?? normalize(last)
}

/// Lowercase, without accents and the usual special letters, like bibrb's latex.normalize.
func normalize(_ s: String) -> String {
    var t = s.folding(options: [.diacriticInsensitive, .caseInsensitive, .widthInsensitive], locale: nil)
    for (a, b) in [("ß", "ss"), ("ø", "o"), ("ł", "l"), ("æ", "ae"), ("œ", "oe"), ("ı", "i")] {
        t = t.replacingOccurrences(of: a, with: b)
    }
    return t
}

func search(_ entries: [BibEntry], text: String, sort: SortOrder) -> [BibEntry] {
    let q = SearchQuery(text)
    // index order is file order; recently added entries are at the end
    var res: [(Int, BibEntry)] = []
    for (i, e) in entries.enumerated() where q.matches(e) { res.append((i, e)) }
    switch sort {
    case .relevance:
        if q.terms.isEmpty {
            res.sort { $0.0 > $1.0 }
        } else {
            res.sort { (a, b) in
                let sa = q.score(a.1), sb = q.score(b.1)
                return sa != sb ? sa > sb : a.0 > b.0
            }
        }
    case .author:
        res.sort { (a, b) in
            if a.1.names != b.1.names { return a.1.names < b.1.names }
            return (a.1.yearValue ?? 9999) < (b.1.yearValue ?? 9999)
        }
    case .yearNew, .yearOld:
        let newest = (sort == .yearNew)
        res.sort { (a, b) in
            let ya = a.1.yearValue, yb = b.1.yearValue
            if ya != yb {
                guard let ya = ya else { return false }      // no year: last
                guard let yb = yb else { return true }
                return newest ? ya > yb : ya < yb
            }
            return a.1.names < b.1.names
        }
    }
    return res.map { $0.1 }
}
