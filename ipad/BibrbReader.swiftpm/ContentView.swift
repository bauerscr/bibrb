import SwiftUI
import UniformTypeIdentifiers

struct ContentView: View {
    @EnvironmentObject var store: LibraryStore
    @State private var selection: BibEntry.ID? = nil
    @State private var choosingFolder = false

    var body: some View {
        Group {
            if store.folder == nil {
                Onboarding(choose: { choosingFolder = true })
            } else {
                library
            }
        }
        .fileImporter(isPresented: $choosingFolder, allowedContentTypes: [.folder]) { result in
            if case .success(let url) = result { store.setFolder(url) }
        }
    }

    private var library: some View {
        let results = store.results
        return NavigationSplitView {
            List(results, selection: $selection) { e in
                EntryRow(entry: e).tag(e.id)
            }
            .listStyle(.plain)
            .overlay {
                if store.loading && store.index == nil {
                    ProgressView("Reading index…")
                } else if let problem = store.problem, store.index == nil {
                    ContentUnavailableView("No library index", systemImage: "books.vertical",
                                           description: Text(problem))
                } else if results.isEmpty && store.index != nil {
                    ContentUnavailableView.search(text: store.query)
                }
            }
            .searchable(text: $store.query, placement: .sidebar,
                        prompt: "words · au:name · y:2020- · j:journal")
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .navigationTitle(store.index.map { "\(results.count) of \($0.count)" } ?? "Library")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            .refreshable { store.reload(force: true) }
        } detail: {
            if let key = selection, let e = store.index?.entries.first(where: { $0.key == key }) {
                EntryDetailView(entry: e)
            } else {
                ContentUnavailableView("Select an entry", systemImage: "doc.text.magnifyingglass")
            }
        }
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            Menu {
                Picker("Sort", selection: $store.sort) {
                    ForEach(SortOrder.allCases) { Text($0.rawValue).tag($0) }
                }
                Section("Filter") {
                    Button("Only with PDF") { addFilter("+pdf") }
                    Button("This year and last") {
                        let y = Calendar.current.component(.year, from: Date())
                        addFilter("y:\(y - 1)-")
                    }
                    Menu("Journal") {
                        ForEach(store.topJournals, id: \.self) { j in
                            Button(j) { addFilter("j:\(j)") }
                        }
                    }
                }
                Section {
                    Button("Reload index") { store.reload(force: true) }
                    Button("Choose library folder…") { choosingFolder = true }
                }
            } label: {
                Image(systemName: "line.3.horizontal.decrease.circle")
            }
        }
    }

    private func addFilter(_ f: String) {
        let q = store.query.trimmingCharacters(in: .whitespaces)
        store.query = q.isEmpty ? f + " " : q + " " + f + " "
    }
}

struct EntryRow: View {
    let entry: BibEntry

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(entry.title.isEmpty ? entry.key : entry.title)
                .font(.subheadline.weight(.semibold))
                .lineLimit(2)
            HStack(spacing: 6) {
                if entry.hasFile {
                    Image(systemName: "doc.fill").foregroundStyle(.tint).font(.caption2)
                }
                Text(entry.shortAuthors).foregroundStyle(.blue)
                if !entry.year.isEmpty { Text(entry.year).foregroundStyle(.secondary) }
                if !entry.journal.isEmpty {
                    Text(entry.journal).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .font(.caption)
        }
        .padding(.vertical, 2)
    }
}

struct Onboarding: View {
    let choose: () -> Void

    var body: some View {
        VStack(spacing: 18) {
            Image(systemName: "books.vertical").font(.system(size: 56)).foregroundStyle(.tint)
            Text("Bibrb Reader").font(.largeTitle.bold())
            Text("Choose your Literature folder (the one Möbius Sync keeps in sync). "
                 + "The app reads .bibrb/index.json, written by /export in bibrb, and opens the PDFs "
                 + "from the same folder. Nothing is changed on the iPad.")
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
                .frame(maxWidth: 460)
            Button(action: choose) {
                Label("Choose Literature folder…", systemImage: "folder")
            }
            .buttonStyle(.borderedProminent)
        }
        .padding()
    }
}
