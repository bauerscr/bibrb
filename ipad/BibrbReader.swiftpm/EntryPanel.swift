import SwiftUI
import PDFKit
import UIKit

/// Information about the selected paper, shown in the panel at the bottom of the list.
struct EntryPanel: View {
    @EnvironmentObject var store: LibraryStore
    let entry: BibEntry
    let close: () -> Void
    let searchAuthor: (String) -> Void
    @State private var openPDF: PDFItem? = nil
    @State private var copied: String? = nil
    @State private var showBibtex = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .top) {
                    Text(entry.title).font(.title3.weight(.semibold)).textSelection(.enabled)
                    Spacer()
                    Button(action: close) {
                        Image(systemName: "xmark.circle.fill").font(.title2).foregroundStyle(.secondary)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("Close")
                }
                if !entry.authors.isEmpty || !entry.editors.isEmpty {
                    // each name is a link: tap → search for papers by that author
                    Text(authorsText)
                        .tint(.blue)
                        .environment(\.openURL, OpenURLAction { url in
                            let prefix = "bibrb-author:"
                            let s = url.absoluteString
                            if s.hasPrefix(prefix), let name = String(s.dropFirst(prefix.count)).removingPercentEncoding {
                                searchAuthor(name)
                                return .handled
                            }
                            return .systemAction
                        })
                }
                Text([entry.venue, entry.year].filter { !$0.isEmpty }.joined(separator: " · "))
                    .foregroundStyle(.secondary)

                HStack {
                    Text(entry.key).font(.body.monospaced().weight(.semibold)).foregroundStyle(.tint)
                    Button { copy(entry.key, what: "key") } label: { Image(systemName: "doc.on.doc") }
                        .buttonStyle(.borderless)
                    Spacer()
                }

                HStack(alignment: .center, spacing: 16) {
                    documents
                    Spacer(minLength: 0)
                    links
                }

                if !entry.groups.isEmpty {
                    HStack {
                        ForEach(entry.groups, id: \.self) { g in
                            Text(g).font(.caption).padding(.horizontal, 8).padding(.vertical, 3)
                                .background(.quaternary, in: Capsule())
                        }
                    }
                }

                // BibTeX: collapsed by default, copy without expanding
                HStack {
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) { showBibtex.toggle() }
                    } label: {
                        Label("BibTeX", systemImage: showBibtex ? "chevron.down" : "chevron.right")
                    }
                    .buttonStyle(.borderless)
                    Spacer()
                    Button { copy(entry.bibtex, what: "BibTeX") } label: { Label("Copy", systemImage: "doc.on.doc") }
                        .buttonStyle(.borderless)
                }
                if showBibtex {
                    Text(entry.bibtex)
                        .font(.caption.monospaced())
                        .textSelection(.enabled)
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
                }
                if let copied {
                    Text("Copied \(copied)").font(.caption).foregroundStyle(.secondary)
                }
            }
            .padding()
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(.background)
        .onChange(of: entry.key) { _, _ in showBibtex = false; copied = nil }
        .fullScreenCover(item: $openPDF) { item in
            PDFScreen(url: item.url, title: entry.title)
        }
    }

    @ViewBuilder
    private var documents: some View {
        if entry.files.isEmpty {
            Label("No document", systemImage: "doc").foregroundStyle(.secondary)
        } else {
            VStack(alignment: .leading, spacing: 6) {
            ForEach(entry.files, id: \.self) { rel in
                let exists = store.fileExists(rel)
                let url = store.fileURL(rel)
                HStack {
                    if exists, let url, url.pathExtension.lowercased() == "pdf" {
                        Button { openPDF = PDFItem(url: url) } label: { Label("Open PDF", systemImage: "doc.richtext") }
                            .buttonStyle(.borderedProminent)
                    } else if exists, let url {
                        ShareLink(item: url) { Label("Open in…", systemImage: "square.and.arrow.up") }
                            .buttonStyle(.bordered)
                    } else {
                        Label("not on this iPad (yet)", systemImage: "icloud.slash").foregroundStyle(.secondary)
                    }
                    Text(rel).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
            }
            }
        }
    }

    @ViewBuilder
    private var links: some View {
        HStack(spacing: 16) {
            if !entry.arxiv.isEmpty, let u = URL(string: "https://arxiv.org/abs/\(entry.arxiv)") {
                Link("arXiv:\(entry.arxiv)", destination: u)
            }
            if !entry.doi.isEmpty, let u = URL(string: "https://doi.org/\(entry.doi)") {
                Link("DOI", destination: u)
            }
            if !entry.mr.isEmpty, let u = URL(string: "https://mathscinet.ams.org/mathscinet/article?mr=\(entry.mr)") {
                Link("MR\(entry.mr)", destination: u)
            }
        }
        .font(.callout)
    }

    private var authorsText: AttributedString {
        var out = AttributedString()
        let people = entry.authors.isEmpty ? entry.editors : entry.authors
        for (i, name) in people.enumerated() {
            if i > 0 { out += AttributedString("; ") }
            var part = AttributedString(name)
            if let enc = name.addingPercentEncoding(withAllowedCharacters: .alphanumerics),
               let url = URL(string: "bibrb-author:" + enc) {
                part.link = url
            }
            out += part
        }
        return out
    }

    private func copy(_ s: String, what: String) {
        UIPasteboard.general.string = s
        copied = what
    }
}

struct PDFItem: Identifiable {
    let url: URL
    var id: String { url.absoluteString }
}

struct PDFScreen: View {
    let url: URL
    let title: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            PDFKitView(url: url)
                .ignoresSafeArea(edges: .bottom)
                .navigationTitle(title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) { Button("Done") { dismiss() } }
                    ToolbarItem(placement: .topBarTrailing) {
                        ShareLink(item: url) { Image(systemName: "square.and.arrow.up") }
                    }
                }
        }
    }
}

struct PDFKitView: UIViewRepresentable {
    let url: URL

    func makeUIView(context: Context) -> PDFView {
        let v = PDFView()
        v.autoScales = true
        v.displayMode = .singlePageContinuous
        v.displayDirection = .vertical
        v.document = PDFDocument(url: url)
        return v
    }

    func updateUIView(_ v: PDFView, context: Context) {
        if v.document?.documentURL != url { v.document = PDFDocument(url: url) }
    }
}
