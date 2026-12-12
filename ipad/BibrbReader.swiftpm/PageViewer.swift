import SwiftUI
import PDFKit

/// A PDF opened at a full-text hit: starts at the page, highlights the search words, and steps
/// through the matching pages with the arrows in the toolbar.
struct PageViewer: View {
    let item: PageView
    @Environment(\.dismiss) private var dismiss
    @State private var index = 0           // position in item.pages
    @State private var current = 1         // the page shown (follows scrolling)

    var body: some View {
        NavigationStack {
            PDFPagesView(url: item.url, words: item.words, pages: item.pages,
                         target: item.pages.isEmpty ? item.start : item.pages[index], current: $current)
                .ignoresSafeArea(edges: .bottom)
                .navigationTitle(item.title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("Done") { dismiss() }
                            .keyboardShortcut(.cancelAction)
                    }
                    ToolbarItemGroup(placement: .topBarTrailing) {
                        if item.pages.count > 1 {
                            Button { index = max(0, index - 1) } label: { Image(systemName: "chevron.up") }
                                .disabled(index == 0)
                                .keyboardShortcut(.upArrow, modifiers: .command)
                                .accessibilityLabel("Previous matching page")
                            Text("p. \(current) · match \(index + 1) of \(item.pages.count)")
                                .font(.callout.monospacedDigit())
                                .foregroundStyle(.secondary)
                            Button { index = min(item.pages.count - 1, index + 1) } label: { Image(systemName: "chevron.down") }
                                .disabled(index >= item.pages.count - 1)
                                .keyboardShortcut(.downArrow, modifiers: .command)
                                .accessibilityLabel("Next matching page")
                        } else {
                            Text("p. \(current)").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                        }
                        ShareLink(item: item.url) { Image(systemName: "square.and.arrow.up") }
                    }
                }
        }
        .onAppear {
            index = item.pages.firstIndex(of: item.start) ?? 0
            current = item.start
        }
    }
}

struct PDFPagesView: UIViewRepresentable {
    let url: URL
    let words: [String]
    let pages: [Int]
    let target: Int                         // page to show (1-based)
    @Binding var current: Int

    func makeCoordinator() -> Coordinator { Coordinator(current: $current) }

    func makeUIView(context: Context) -> PDFView {
        let v = PDFView()
        v.autoScales = true
        v.displayMode = .singlePageContinuous
        v.displayDirection = .vertical
        v.document = PDFDocument(url: url)
        context.coordinator.observe(v)
        highlight(v)
        go(v, to: target)
        return v
    }

    func updateUIView(_ v: PDFView, context: Context) {
        if context.coordinator.shownTarget != target {
            context.coordinator.shownTarget = target
            go(v, to: target)
        }
    }

    private func go(_ v: PDFView, to page: Int) {
        guard let doc = v.document, let p = doc.page(at: max(0, page - 1)) else { return }
        // after the first layout, or the view would scroll back to the top
        DispatchQueue.main.async { v.go(to: p) }
    }

    /// Highlight the words on the matching pages (searching whole books would take long).
    private func highlight(_ v: PDFView) {
        guard let doc = v.document, !words.isEmpty else { return }
        var sels: [PDFSelection] = []
        for n in pages.prefix(50) {
            guard let page = doc.page(at: n - 1), let text = page.string else { continue }
            let ns = text as NSString
            for w in words {
                var r = NSRange(location: 0, length: ns.length)
                while true {
                    let f = ns.range(of: w, options: [.caseInsensitive, .diacriticInsensitive], range: r)
                    if f.location == NSNotFound { break }
                    if let s = page.selection(for: f) {
                        s.color = .systemYellow
                        sels.append(s)
                    }
                    let next = f.location + max(1, f.length)
                    r = NSRange(location: next, length: ns.length - next)
                }
            }
        }
        v.highlightedSelections = sels
    }

    final class Coordinator: NSObject {
        var current: Binding<Int>
        var shownTarget: Int? = nil
        private weak var view: PDFView?

        init(current: Binding<Int>) { self.current = current }

        func observe(_ v: PDFView) {
            view = v
            NotificationCenter.default.addObserver(self, selector: #selector(pageChanged),
                                                   name: .PDFViewPageChanged, object: v)
        }

        @objc func pageChanged() {
            guard let v = view, let p = v.currentPage, let doc = v.document else { return }
            current.wrappedValue = doc.index(for: p) + 1
        }
    }
}
