import SwiftUI
import UIKit

/// Information about the selected paper, in a panel at the bottom of the list (like a sheet in
/// Maps): drag the grabber up to enlarge it, down to shrink or close it; tap it to toggle; Esc closes.
struct EntryPanel: View {
    @EnvironmentObject var store: LibraryStore
    let entry: BibEntry
    let available: CGFloat                  // height of the area the list and panel share
    let close: () -> Void
    let searchAuthor: (String) -> Void
    @State private var expanded = false
    @State private var copied: String? = nil
    @GestureState(resetTransaction: Transaction(animation: .snappy)) private var drag: CGFloat = 0

    private var baseHeight: CGFloat { available * (expanded ? 0.85 : 0.28) }
    private var height: CGFloat { min(available * 0.92, max(90, baseHeight - drag)) }

    var body: some View {
        VStack(spacing: 0) {
            grabber
            ScrollView {
                details
                    .padding([.horizontal, .bottom])
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .frame(height: height)
        .frame(maxWidth: .infinity)
        .background(.regularMaterial, in: UnevenRoundedRectangle(topLeadingRadius: 14, topTrailingRadius: 14))
        .shadow(color: .black.opacity(0.12), radius: 10, y: -2)
        .onChange(of: entry.key) { _, _ in copied = nil }
    }

    private var grabber: some View {
        Capsule()
            .fill(.tertiary)
            .frame(width: 40, height: 5)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            .contentShape(Rectangle())
            .gesture(
                DragGesture()
                    .updating($drag) { v, state, _ in state = v.translation.height }
                    .onEnded { v in
                        let end = baseHeight - v.predictedEndTranslation.height
                        if end < available * 0.15 {
                            close()
                        } else {
                            withAnimation(.snappy) { expanded = end > available * 0.55 }
                        }
                    }
            )
            .onTapGesture { withAnimation(.snappy) { expanded.toggle() } }
            .accessibilityElement()
            .accessibilityLabel(expanded ? "Make the panel smaller" : "Make the panel larger")
            .accessibilityAddTraits(.isButton)
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                Text(entry.title.isEmpty ? entry.key : entry.title)
                    .font(.title3.weight(.semibold))
                    .textSelection(.enabled)
                Spacer()
                Button(action: close) {
                    Image(systemName: "xmark.circle.fill")
                        .font(.title2)
                        .symbolRenderingMode(.hierarchical)
                        .foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.cancelAction)
                .accessibilityLabel("Close")
            }

            if !entry.authors.isEmpty || !entry.editors.isEmpty {
                // each name is a link: tap → papers by that author
                Text(authorsText)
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
            let venue = [entry.venue, entry.year].filter { !$0.isEmpty }.joined(separator: " · ")
            if !venue.isEmpty {
                Text(venue).foregroundStyle(.secondary)
            }

            actions
            documents
            links

            if !entry.groups.isEmpty {
                HStack {
                    ForEach(entry.groups, id: \.self) { g in
                        Label(g, systemImage: "tag")
                            .font(.caption)
                            .padding(.horizontal, 8).padding(.vertical, 3)
                            .background(.quaternary, in: Capsule())
                    }
                }
            }

            LabeledContent("Key") {
                Text(entry.key).font(.body.monospaced()).textSelection(.enabled)
            }
            DisclosureGroup("BibTeX") {
                Text(entry.bibtex)
                    .font(.caption.monospaced())
                    .textSelection(.enabled)
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }

    /// Open · Share · Copy
    private var actions: some View {
        HStack(spacing: 10) {
            if store.canOpen(entry) {
                Button { store.open(entry) } label: { Label("Open", systemImage: "doc.richtext") }
                    .buttonStyle(.borderedProminent)
            }
            if let url = store.firstFileURL(entry) {
                ShareLink(item: url) { Label("Share", systemImage: "square.and.arrow.up") }
                    .buttonStyle(.bordered)
            }
            Menu {
                Button("Key") { copy(entry.key, what: "key") }
                Button { copy("\\cite{\(entry.key)}", what: "\\cite") } label: {
                    Text(verbatim: "\\cite{\(entry.key)}")
                }
                Button("BibTeX") { copy(entry.bibtex, what: "BibTeX") }
            } label: {
                Label("Copy", systemImage: "doc.on.doc")
            }
            .menuStyle(.button)
            .buttonStyle(.bordered)
            if let copied {
                Text("Copied \(copied)").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    /// Only shown when there is something to say: several documents, or one not on this iPad.
    @ViewBuilder
    private var documents: some View {
        if entry.files.isEmpty {
            Label("No document", systemImage: "doc").foregroundStyle(.secondary)
        } else if entry.files.count > 1 || !store.canOpen(entry) {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(entry.files, id: \.self) { rel in
                    if store.fileExists(rel) {
                        Button { store.open(entry, file: rel) } label: {
                            Label((rel as NSString).lastPathComponent, systemImage: "doc")
                                .lineLimit(1).truncationMode(.middle)
                        }
                    } else {
                        Label("\((rel as NSString).lastPathComponent): not on this iPad (yet)",
                              systemImage: "icloud.slash")
                            .foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.middle)
                    }
                }
            }
            .font(.callout)
        }
    }

    private struct WebLink: Identifiable {
        let label: String
        let url: URL
        var id: String { label }
    }

    private var webLinks: [WebLink] {
        var out: [WebLink] = []
        if !entry.arxiv.isEmpty, let u = URL(string: "https://arxiv.org/abs/\(entry.arxiv)") {
            out.append(WebLink(label: "arXiv:\(entry.arxiv)", url: u))
        }
        if !entry.doi.isEmpty, let u = URL(string: "https://doi.org/\(entry.doi)") {
            out.append(WebLink(label: "DOI", url: u))
        }
        if !entry.mr.isEmpty, let u = URL(string: "https://mathscinet.ams.org/mathscinet/article?mr=\(entry.mr)") {
            out.append(WebLink(label: "MR\(entry.mr)", url: u))
        }
        if entry.arxiv.isEmpty && entry.doi.isEmpty, !entry.url.isEmpty, let u = URL(string: entry.url),
           u.scheme == "http" || u.scheme == "https" {
            out.append(WebLink(label: u.host ?? "Web page", url: u))
        }
        return out
    }

    @ViewBuilder
    private var links: some View {
        if !webLinks.isEmpty {
            HStack(spacing: 16) {
                ForEach(webLinks) { l in
                    Link(destination: l.url) { Label(l.label, systemImage: "safari") }
                }
            }
            .font(.callout)
        }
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
