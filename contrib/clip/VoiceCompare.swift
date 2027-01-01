import Cocoa

/// One side of a voice comparison: the draft text, or a short note when that side produced none.
struct VoiceSide {
    var text: String
    var note: String

    var draft: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    var hasDraft: Bool { !draft.isEmpty }
}

/// Both drafts of the same message. `name` is the voice file's name.
struct VoicePair {
    var name: String
    var off: VoiceSide
    var on: VoiceSide

    static func parse(_ raw: String) -> VoicePair? {
        guard let data = raw.data(using: .utf8),
              let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        func text(_ key: String) -> String { doc[key] as? String ?? "" }
        return VoicePair(
            name: text("name"),
            off: VoiceSide(text: text("off"), note: text("off_error")),
            on: VoiceSide(text: text("on"), note: text("on_error"))
        )
    }
}

/// Side-by-side drafts: the voice file off, and the voice file on. Copy or use either one.
final class VoiceCompare: NSObject, NSWindowDelegate {
    let window: NSWindow
    var onUse: ((String) -> Void)?
    var onClose: (() -> Void)?
    private let offView = VoiceCompare.editor()
    private let onView = VoiceCompare.editor()
    private let offCopy = NSButton(title: "Copy", target: nil, action: nil)
    private let offUse = NSButton(title: "Use this", target: nil, action: nil)
    private let onCopy = NSButton(title: "Copy", target: nil, action: nil)
    private let onUseButton = NSButton(title: "Use this", target: nil, action: nil)
    private var offDraft = ""
    private var onDraft = ""
    private var closing = false

    override init() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 780, height: 560),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        window.title = "Compare voice"
        window.appearance = NSAppearance(named: .aqua)
        window.isReleasedWhenClosed = false
        super.init()
        window.delegate = self
        build()
    }

    func show(pair: VoicePair) {
        let rawName = pair.name.isEmpty ? "voice file" : pair.name
        let name = rawName.count > 42 ? String(rawName.prefix(41)) + "…" : rawName
        offDraft = fill(offView, side: pair.off, copy: offCopy, use: offUse)
        onDraft = fill(onView, side: pair.on, copy: onCopy, use: onUseButton)
        if let title = window.contentView?.viewWithTag(1) as? NSTextField {
            title.stringValue = "Without the voice file, and with \(name)"
        }
        if let head = window.contentView?.viewWithTag(2) as? NSTextField {
            head.stringValue = "With \(name)"
        }
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) {
        if closing { return }
        closing = true
        onClose?()
    }

    private func build() {
        guard let content = window.contentView else { return }
        content.appearance = NSAppearance(named: .aqua)
        content.wantsLayer = true
        content.layer?.backgroundColor = NSColor(srgbRed: 0.953, green: 0.937, blue: 0.902, alpha: 1).cgColor

        let title = NSTextField(labelWithString: "Without the voice file, and with the voice file")
        title.tag = 1
        title.font = .boldSystemFont(ofSize: 15)
        title.textColor = NSColor(srgbRed: 0.22, green: 0.18, blue: 0.12, alpha: 1)
        title.frame = NSRect(x: 24, y: 522, width: 732, height: 22)

        let note = NSTextField(wrappingLabelWithString: "Same message, same model. Only the voice file changes.")
        note.font = .systemFont(ofSize: 12)
        note.textColor = NSColor(srgbRed: 0.38, green: 0.32, blue: 0.24, alpha: 1)
        note.frame = NSRect(x: 24, y: 500, width: 732, height: 16)

        let leftHead = columnHead("Without voice file", x: 24, tag: 0)
        let rightHead = columnHead("With voice file", x: 402, tag: 2)
        let leftScroll = scroll(offView, frame: NSRect(x: 24, y: 72, width: 354, height: 396))
        let rightScroll = scroll(onView, frame: NSRect(x: 402, y: 72, width: 354, height: 396))

        wire(offCopy, #selector(copyOff), frame: NSRect(x: 24, y: 24, width: 92, height: 32))
        wire(offUse, #selector(useOff), frame: NSRect(x: 124, y: 24, width: 110, height: 32))
        wire(onCopy, #selector(copyOn), frame: NSRect(x: 402, y: 24, width: 92, height: 32))
        wire(onUseButton, #selector(useOn), frame: NSRect(x: 502, y: 24, width: 110, height: 32))

        for view in [title, note, leftHead, rightHead, leftScroll, rightScroll, offCopy, offUse, onCopy, onUseButton] as [NSView] {
            content.addSubview(view)
        }
    }

    private func columnHead(_ text: String, x: CGFloat, tag: Int) -> NSTextField {
        let label = NSTextField(labelWithString: text)
        label.tag = tag
        label.font = .boldSystemFont(ofSize: 12)
        label.textColor = NSColor(srgbRed: 0.28, green: 0.22, blue: 0.14, alpha: 1)
        label.frame = NSRect(x: x, y: 476, width: 354, height: 16)
        return label
    }

    private static func editor() -> NSTextView {
        let text = NSTextView()
        text.isEditable = false
        text.isSelectable = true
        text.isRichText = false
        text.font = .systemFont(ofSize: 13)
        text.textColor = NSColor(srgbRed: 0.16, green: 0.13, blue: 0.09, alpha: 1)
        text.drawsBackground = true
        text.backgroundColor = NSColor(srgbRed: 0.99, green: 0.98, blue: 0.96, alpha: 1)
        text.textContainerInset = NSSize(width: 10, height: 10)
        text.isAutomaticQuoteSubstitutionEnabled = false
        text.isAutomaticDashSubstitutionEnabled = false
        text.isVerticallyResizable = true
        text.isHorizontallyResizable = false
        text.autoresizingMask = [.width]
        text.textContainer?.widthTracksTextView = true
        return text
    }

    private func scroll(_ text: NSTextView, frame: NSRect) -> NSScrollView {
        let scroll = NSScrollView(frame: frame)
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        scroll.drawsBackground = false
        text.minSize = NSSize(width: 0, height: frame.height)
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.frame = NSRect(origin: .zero, size: frame.size)
        text.textContainer?.containerSize = NSSize(width: frame.width - 20, height: CGFloat.greatestFiniteMagnitude)
        scroll.documentView = text
        return scroll
    }

    private func wire(_ button: NSButton, _ action: Selector, frame: NSRect) {
        button.target = self
        button.action = action
        button.bezelStyle = .rounded
        button.frame = frame
    }

    private func fill(_ view: NSTextView, side: VoiceSide, copy: NSButton, use: NSButton) -> String {
        if side.hasDraft {
            view.string = side.draft
            view.textColor = NSColor(srgbRed: 0.16, green: 0.13, blue: 0.09, alpha: 1)
            copy.isEnabled = true
            use.isEnabled = true
            return side.draft
        }
        view.string = VoiceCompare.note(side.note)
        view.textColor = NSColor(srgbRed: 0.45, green: 0.38, blue: 0.28, alpha: 1)
        copy.isEnabled = false
        use.isEnabled = false
        return ""
    }

    private static func note(_ error: String) -> String {
        if error == "license" { return "This side needs a license." }
        if error.hasPrefix("model offline") { return "The model did not answer." }
        if error == "empty" || error.isEmpty { return "No draft." }
        return error
    }

    @objc private func copyOff() { copyDraft(offDraft, button: offCopy) }
    @objc private func copyOn() { copyDraft(onDraft, button: onCopy) }
    @objc private func useOff() { useDraft(offDraft) }
    @objc private func useOn() { useDraft(onDraft) }

    private func copyDraft(_ text: String, button: NSButton) {
        guard !text.isEmpty else { return }
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(text, forType: .string)
        let title = "Copy"
        button.title = "Copied"
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { button.title = title }
    }

    private func useDraft(_ text: String) {
        guard !text.isEmpty else { return }
        let use = onUse
        window.close()
        use?(text)
    }
}
