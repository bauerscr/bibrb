import SwiftUI
import QuickLook
import UIKit
import UniformTypeIdentifiers

struct ContentView: View {
    @EnvironmentObject var store: LibraryStore
    @State private var choosingFolder = false

    var body: some View {
        Group {
            if store.folder == nil {
                Onboarding(choose: { choosingFolder = true })
            } else {
                LibraryView(choosingFolder: $choosingFolder)
            }
        }
        .fileImporter(isPresented: $choosingFolder, allowedContentTypes: [.folder]) { result in
            if case .success(let url) = result { store.setFolder(url) }
        }
    }
}

/// Sidebar (shelves, folders, groups) | full-width list with the selected paper's information
/// in a panel at the bottom. Documents open with Quick Look.
struct LibraryView: View {
    @EnvironmentObject var store: LibraryStore
    @Binding var choosingFolder: Bool
    @State private var selection: String? = nil

    private var selectedEntry: BibEntry? { store.entry(selection) }

    var body: some View {
        NavigationSplitView {
            Sidebar()
        } detail: {
            NavigationStack { content }
        }
        .quickLookPreview($store.previewURL)
    }

    private var content: some View {
        let results = store.results
        return GeometryReader { geo in
            VStack(spacing: 0) {
                entryList(results)
                if let e = selectedEntry {
                    EntryPanel(entry: e, available: geo.size.height,
                               close: { selection = nil }, searchAuthor: showAuthor)
                        .transition(.move(edge: .bottom))
                }
            }
            .animation(.snappy(duration: 0.25), value: selection)
        }
        .searchable(text: $store.query, tokens: $store.tokens,
                    placement: .navigationBarDrawer(displayMode: .always),
                    prompt: Text("Title, author, key · y:2020- · j:journal")) { token in
            Label(token.label, systemImage: token.icon)
        }
        .searchSuggestions {
            ForEach(store.suggestions(for: store.query)) { t in
                Label(t.label, systemImage: t.icon).searchCompletion(t)
            }
        }
        .textInputAutocapitalization(.never)
        .autocorrectionDisabled()
        .navigationTitle("\((store.shelf ?? .all).title) · \(results.count)\(store.onlyWithPDF ? " with PDF" : "")")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { toolbar }
    }

    private func entryList(_ results: [BibEntry]) -> some View {
        ScrollViewReader { proxy in
            List(results, selection: $selection) { e in
                EntryRow(entry: e)
                    .swipeActions(edge: .leading, allowsFullSwipe: true) {
                        Button { store.open(e) } label: { Label("Open", systemImage: "doc.richtext") }
                            .tint(.accentColor)
                    }
                    .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                        Button { UIPasteboard.general.string = e.key } label: { Label("Copy key", systemImage: "doc.on.doc") }
                            .tint(.gray)
                    }
                    .contextMenu { EntryActions(entry: e, searchAuthor: showAuthor) }
                    .onDrag { store.itemProvider(for: e) }
            }
            .listStyle(.plain)
            .refreshable { store.reload(force: true) }
            .onKeyPress(.return) {
                if let e = selectedEntry { store.open(e) }
                return .handled
            }
            .overlay {
                if store.loading && store.index == nil {
                    ProgressView("Reading index…")
                } else if let problem = store.problem, store.index == nil {
                    ContentUnavailableView("No library index", systemImage: "books.vertical",
                                           description: Text(problem))
                } else if results.isEmpty && store.index != nil {
                    if store.shelf == .recent && store.query.isEmpty && store.tokens.isEmpty {
                        ContentUnavailableView("Nothing opened yet", systemImage: "clock",
                                               description: Text("Papers you open appear here."))
                    } else {
                        ContentUnavailableView.search(text: store.query)
                    }
                }
            }
            .onChange(of: selection) { _, key in
                // keep the selected row visible above the panel
                if let key { withAnimation { proxy.scrollTo(key, anchor: .center) } }
            }
        }
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItemGroup(placement: .topBarTrailing) {
            Button {
                if let e = selectedEntry { store.open(e) }
            } label: {
                Label("Open", systemImage: "doc.richtext")
            }
            .keyboardShortcut("o", modifiers: .command)
            .disabled(selectedEntry.map { !store.canOpen($0) } ?? true)

            Menu {
                Picker("Sort", selection: $store.sort) {
                    ForEach(SortOrder.allCases) { Text($0.rawValue).tag($0) }
                }
                Section("Filter") {
                    Toggle(isOn: $store.onlyWithPDF) { Label("Only with PDF", systemImage: "doc.fill") }
                    Button {
                        let y = Calendar.current.component(.year, from: Date())
                        addFilter("y:\(y - 1)-")
                    } label: { Label("This year and last", systemImage: "calendar") }
                    Menu {
                        ForEach(store.topJournals, id: \.self) { j in
                            Button(j) { store.addToken(FilterToken(kind: .journal, value: j)) }
                        }
                    } label: { Label("Journal", systemImage: "books.vertical") }
                }
                Section {
                    Button { store.reload(force: true) } label: { Label("Reload index", systemImage: "arrow.clockwise") }
                    Button { choosingFolder = true } label: { Label("Choose library folder…", systemImage: "folder") }
                }
            } label: {
                Label("Sort and filter", systemImage: store.onlyWithPDF ? "line.3.horizontal.decrease.circle.fill"
                                                                        : "line.3.horizontal.decrease.circle")
            }
        }
    }

    private func addFilter(_ f: String) {
        let q = store.query.trimmingCharacters(in: .whitespaces)
        store.query = q.isEmpty ? f + " " : q + " " + f + " "
    }

    /// Papers by this author: an author token in the search field, in the whole library.
    private func showAuthor(_ name: String) {
        store.tokens = [FilterToken.author(name)]
        store.query = ""
        store.shelf = .all
        selection = nil
    }
}

struct Sidebar: View {
    @EnvironmentObject var store: LibraryStore

    var body: some View {
        List(selection: $store.shelf) {
            Section {
                row(.all, icon: "books.vertical", count: store.total)
                row(.recent, icon: "clock")
            }
            Section {
                Toggle(isOn: $store.onlyWithPDF) {
                    Label("Only with PDF", systemImage: "doc.fill")
                }
            }
            if !store.folders.isEmpty {
                Section("Folders") {
                    ForEach(store.folders) { f in row(.folder(f.name), icon: "folder", count: f.count) }
                }
            }
            if !store.groups.isEmpty {
                Section("Groups") {
                    ForEach(store.groups) { g in row(.group(g.name), icon: "tag", count: g.count) }
                }
            }
        }
        .navigationTitle("Library")
    }

    private func row(_ shelf: Shelf, icon: String, count: Int? = nil) -> some View {
        Label(shelf.title, systemImage: icon)
            .badge(count ?? 0)
            .tag(shelf)
    }
}

/// Long-press menu of a row.
struct EntryActions: View {
    @EnvironmentObject var store: LibraryStore
    let entry: BibEntry
    let searchAuthor: (String) -> Void

    var body: some View {
        Button { store.open(entry) } label: { Label("Open", systemImage: "doc.richtext") }
            .disabled(!store.canOpen(entry))
        if let url = store.firstFileURL(entry) {
            ShareLink(item: url) { Label("Share…", systemImage: "square.and.arrow.up") }
        }
        Section {
            Button { UIPasteboard.general.string = entry.key } label: { Label("Copy Key", systemImage: "key") }
            Button { UIPasteboard.general.string = "\\cite{\(entry.key)}" } label: {
                Label { Text(verbatim: "Copy \\cite{\(entry.key)}") } icon: { Image(systemName: "text.quote") }
            }
            Button { UIPasteboard.general.string = entry.bibtex } label: { Label("Copy BibTeX", systemImage: "curlybraces") }
        }
        let people = entry.authors.isEmpty ? entry.editors : entry.authors
        if !people.isEmpty {
            Section {
                ForEach(people.prefix(4), id: \.self) { name in
                    Button { searchAuthor(name) } label: {
                        Label("Papers by \(lastName(name))", systemImage: "person")
                    }
                }
            }
        }
    }
}

struct EntryRow: View {
    let entry: BibEntry

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: entry.hasFile ? "doc.fill" : "doc")
                .foregroundStyle(entry.hasFile ? AnyShapeStyle(.tint) : AnyShapeStyle(.quaternary))
                .font(.caption)
                .accessibilityLabel(entry.hasFile ? "Has document" : "No document")
            VStack(alignment: .leading, spacing: 3) {
                Text(entry.title.isEmpty ? entry.key : entry.title)
                    .font(.body.weight(.medium))
                    .lineLimit(2)
                HStack(spacing: 6) {
                    Text(entry.shortAuthors)
                    if !entry.year.isEmpty { Text(entry.year) }
                    if !entry.journal.isEmpty { Text(entry.journal).lineLimit(1) }
                }
                .font(.subheadline)
                .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 2)
    }
}

struct Onboarding: View {
    let choose: () -> Void

    var body: some View {
        ContentUnavailableView {
            Label("Bibrb Reader", systemImage: "books.vertical")
        } description: {
            Text("Choose your Literature folder (the one Möbius Sync keeps in sync). "
                 + "The app reads .bibrb/index.json, written by /export in bibrb, and opens the documents "
                 + "from the same folder. Nothing is changed on the iPad.")
        } actions: {
            Button(action: choose) {
                Label("Choose Literature folder…", systemImage: "folder")
            }
            .buttonStyle(.borderedProminent)
        }
    }
}
