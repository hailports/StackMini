import Cocoa
import ApplicationServices

/// Onboarding window. The model writes the draft.
final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

struct LocalHop {
    var host = ""
    var remote = ""
    var url = ""
    var model = "local"
}

struct ApiHop {
    var url = ""
    var model = ""
    var key = ""
    var hasKey = false
}

final class SetupBoard: NSObject, NSWindowDelegate {
    let window: NSWindow
    let titleField = NSTextField(labelWithString: "")
    let body = NSTextField(wrappingLabelWithString: "")
    let extra = FlippedView()
    let footer = NSTextField(wrappingLabelWithString: "paisty doesn't keep your mail. Your AI writes the draft; only the starter AI runs on paisty's server.")
    let statusField = NSTextField(wrappingLabelWithString: "")
    let backButton = NSButton(title: "Back", target: nil, action: nil)
    let nextButton = NSButton(title: "Next", target: nil, action: nil)
    let accessButton = NSButton(title: "Turn on Accessibility", target: nil, action: nil)
    var sawUntrusted = false
    var page = 0
    var loaded = false
    var link = "local"
    var pickedApp = ""
    var showCustom = false
    var locals: [LocalHop] = [LocalHop()]
    var apis: [ApiHop] = [ApiHop()]
    var mailFront = true
    var chatFront = true
    var notesOn = false
    var notesPath = ""
    var calendarOn = false
    var calendarPath = ""
    var obsidian = ""
    var foundModels: [[String: String]] = []
    var foundVaults: [String] = []
    var mailApps: [String] = []
    var chatApps: [String] = []
    var littlebirdOn = false
    var scanning = true
    var scanned = false
    var showManualLocal = false
    var showLocalAssist = false
    var feedNote = ""
    var linkControl: NSSegmentedControl?
    var fields: [String: NSTextField] = [:]
    var toggles: [String: NSButton] = [:]
    var extraHeight: CGFloat = 220
    var scrollHeight: NSLayoutConstraint?
    var linkSaved = false
    var suggestAI: [String: Any] = [:]
    var suggestNotes: [String: Any] = [:]
    var scanApps: [[String: Any]] = []
    var scanKeys: [[String: Any]] = []
    var autoRunning = false
    var autoDone = false
    var autoNeeds: [String] = []
    var autoLine = ""
    var pendingAuto = false
    var licenseOnly = false
    var licenseInput = ""
    /// First launch: nothing is scanned and no permission prompt is triggered until they leave this screen.
    var choicePassed = false
    var chosenSources: Set<String> = FirstRun.defaultOn

    static let pricingURL = URL(string: "https://www.paisty.com/pricing")!
    /// The trial starts on the website with just an email (on paisty.com since 2026-11-26). There is no trial key.
    static let signupURL = URL(string: "https://www.paisty.com/download")!

    enum LicenseState {
        case missing, valid, expiredOrInvalid
    }

    static func hexData(_ hex: String) -> Data? {
        let s = hex.lowercased()
        guard !s.isEmpty, s.count % 2 == 0, s.allSatisfy({ $0.isHexDigit }) else { return nil }
        var data = Data(capacity: s.count / 2)
        var i = s.startIndex
        while i < s.endIndex {
            let j = s.index(i, offsetBy: 2)
            guard let byte = UInt8(s[i..<j], radix: 16) else { return nil }
            data.append(byte)
            i = j
        }
        return data
    }

    /// Tokens are hex(json).hex(sig), not JWT. Lifetime keys use exp 0.
    static func licenseState() -> LicenseState {
        let url = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".config/paiste/license")
        guard let key = try? String(contentsOf: url, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              !key.isEmpty else { return .missing }
        return licenseState(of: key, device: PaistyLicense.deviceID)
    }

    static func licenseState(of key: String, device: String, now: Date = Date()) -> LicenseState {
        PaistyLicense.valid(key, device: device, now: now) ? .valid : .expiredOrInvalid
    }

    static func needsLicense() -> Bool {
        licenseState() != .valid
    }

    static func hasExpiredOrInvalidLicense() -> Bool {
        licenseState() == .expiredOrInvalid
    }

    /// License, running trial, ended trial, expired key, or nothing yet. See PaistyAccess.
    static func access() -> PaistyAccess {
        PaistyAccess.current()
    }

    /// "Your trial is on until Saturday, November 28." Empty when the end is unknown.
    static func trialLine(_ ent: PaistyEntitlement.Stored?) -> String {
        guard let ent, ent.ends.timeIntervalSince1970 > 0 else { return "Your trial is on. There is no key to paste." }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US")
        f.dateFormat = "EEEE, MMMM d"
        return "Your trial is on until " + f.string(from: ent.ends) + ". There is no key to paste."
    }

    /// OpenAI-compatible chat services. The address and a starting model fill in; the model stays editable.
    static let providers: [(id: String, name: String, url: String, model: String)] = [
        ("openai", "OpenAI", "https://api.openai.com/v1", "gpt-4.1-mini"),
        ("anthropic", "Anthropic", "https://api.anthropic.com/v1", "claude-sonnet-5-5"),
        ("xai", "xAI Grok", "https://api.x.ai/v1", "grok-4"),
        ("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
        ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openrouter/auto"),
        ("groq", "Groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"),
        ("mistral", "Mistral", "https://api.mistral.ai/v1", "mistral-large-latest"),
        ("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
        ("together", "Together", "https://api.together.xyz/v1", "meta-llama/Llama-3.3-70B-Instruct-Turbo"),
        ("custom", "Custom (any OpenAI-compatible URL)", "", ""),
    ]

    override init() {
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 560, height: 780),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        window.title = "paisty"
        window.appearance = NSAppearance(named: .aqua)
        window.isReleasedWhenClosed = false
        super.init()
        window.delegate = self
        backButton.target = self
        backButton.action = #selector(back)
        nextButton.target = self
        nextButton.action = #selector(forward)
        accessButton.target = self
        accessButton.action = #selector(turnOnAccess)
        accessButton.bezelStyle = .rounded
        buildChrome()
        render()
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }

    func buildChrome() {
        guard let content = window.contentView else { return }
        content.appearance = NSAppearance(named: .aqua)
        content.wantsLayer = true
        content.layer?.backgroundColor = NSColor(srgbRed: 0.953, green: 0.937, blue: 0.902, alpha: 1).cgColor
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false
        titleField.font = NSFont.systemFont(ofSize: 22, weight: .semibold)
        titleField.textColor = NSColor(srgbRed: 0.16, green: 0.13, blue: 0.10, alpha: 1)
        body.font = NSFont.systemFont(ofSize: 13)
        body.textColor = NSColor(srgbRed: 0.16, green: 0.13, blue: 0.10, alpha: 1)
        body.preferredMaxLayoutWidth = 480
        body.maximumNumberOfLines = 12
        footer.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        footer.textColor = NSColor(srgbRed: 0.45, green: 0.28, blue: 0.16, alpha: 1)
        footer.preferredMaxLayoutWidth = 480
        footer.maximumNumberOfLines = 3
        statusField.font = NSFont.systemFont(ofSize: 12)
        statusField.textColor = NSColor(srgbRed: 0.25, green: 0.22, blue: 0.18, alpha: 1)
        statusField.preferredMaxLayoutWidth = 480
        extra.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(stack)
        let mark = NSImageView()
        mark.image = PaisteApp.logo(64)
        mark.imageScaling = .scaleProportionallyUpOrDown
        mark.imageAlignment = .alignCenter
        mark.translatesAutoresizingMaskIntoConstraints = false
        stack.addArrangedSubview(mark)
        NSLayoutConstraint.activate([
            mark.widthAnchor.constraint(equalTo: stack.widthAnchor),
            mark.heightAnchor.constraint(equalToConstant: 64),
        ])
        stack.addArrangedSubview(titleField)
        stack.addArrangedSubview(body)
        let scroll = NSScrollView()
        scroll.translatesAutoresizingMaskIntoConstraints = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.drawsBackground = false
        scroll.documentView = extra
        stack.addArrangedSubview(scroll)
        stack.addArrangedSubview(statusField)
        stack.addArrangedSubview(footer)
        let buttons = NSStackView()
        buttons.orientation = .horizontal
        buttons.spacing = 8
        buttons.addArrangedSubview(backButton)
        buttons.addArrangedSubview(nextButton)
        stack.addArrangedSubview(accessButton)
        stack.addArrangedSubview(buttons)
        let listHeight = scroll.heightAnchor.constraint(equalToConstant: 300)
        scrollHeight = listHeight
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 28),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -28),
            stack.topAnchor.constraint(equalTo: content.topAnchor, constant: 24),
            stack.bottomAnchor.constraint(lessThanOrEqualTo: content.bottomAnchor, constant: -16),
            scroll.widthAnchor.constraint(equalTo: stack.widthAnchor),
            listHeight,
        ])
        window.center()
    }

    func show() {
        // A new install stays on the explanation until they choose. Opening the window does not scan.
        if !licenseOnly && FirstRun.needsExplanation(configured: alreadyConfigured(), passed: choicePassed) {
            page = -1
        }
        render()
        window.level = .floating
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
            guard let self, self.window.isVisible else { return }
            self.window.level = .normal
        }
        // License entry does not scan. A fresh install does not scan until they leave the explanation.
        if !loaded && page >= 0 && !licenseOnly {
            loaded = true
            load()
        }
    }

    /// A saved model or a license means this Mac was already set up. Do not show the first-run screen
    /// and do not rewrite that setup from here.
    func alreadyConfigured() -> Bool {
        let route = ProcessInfo.processInfo.environment["PAISTE_ROUTE"] ?? (NSHomeDirectory() + "/.config/paiste/route.yaml")
        if SetupGate.routeHasModel(atPath: route) { return true }
        if Self.licenseState() != .missing { return true }
        if PaistyEntitlement.read() != nil { return true }
        return false
    }

    func showLicense() {
        // Key entry is for paid keys only, never during a running trial.
        guard PaistyAccess.showsKeyEntry(Self.access()) else { return }
        licenseOnly = true
        page = 3
        statusField.stringValue = ""
        show()
    }

    /// `sources` nil is the full look used for someone already set up. A list is what they checked.
    /// `skipDocuments` keeps --show from stating ~/Documents when Notes was not checked.
    func load(sources: String? = nil, skipDocuments: Bool = false) {
        if !FirstRun.mayScan(configured: alreadyConfigured(), passed: choicePassed) {
            scanning = false
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            var showArgs = ["onboard", "--show"]
            if skipDocuments { showArgs.append("--skip-documents") }
            let text = SetupBoard.run(showArgs).out
            DispatchQueue.main.async {
                if let data = text.data(using: .utf8),
                   let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    self.applyShow(doc)
                    self.render()
                }
            }
            var scanArgs = ["onboard", "--scan"]
            if let sources { scanArgs += ["--sources", sources] }
            let scanText = SetupBoard.run(scanArgs).out
            DispatchQueue.main.async {
                if let data = scanText.data(using: .utf8),
                   let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    self.applyScan(doc)
                } else {
                    self.scanning = false
                    self.scanned = true
                }
                self.render()
                if self.pendingAuto {
                    self.pendingAuto = false
                    self.runAuto()
                }
            }
        }
    }

    func applyShow(_ doc: [String: Any]) {
        link = (doc["link"] as? String) ?? "api"
        if !["local", "api", "both", "app"].contains(link) { link = "api" }
        pickedApp = doc["app"] as? String ?? ""
        if !["claude", "codex", "cursor", "grok", "starter"].contains(pickedApp) { pickedApp = "" }
        showCustom = false
        if let rows = doc["locals"] as? [[String: Any]], !rows.isEmpty {
            locals = rows.map { row in
                LocalHop(
                    host: row["host"] as? String ?? "",
                    remote: row["remote"] as? String ?? "",
                    url: row["url"] as? String ?? "",
                    model: row["model"] as? String ?? "local"
                )
            }
        } else {
            locals = [parsedLocal(doc["local"] as? String ?? "", doc["local_model"] as? String ?? "local")]
        }
        if let rows = doc["apis"] as? [[String: Any]], !rows.isEmpty {
            apis = rows.map { row in
                ApiHop(
                    url: row["url"] as? String ?? "",
                    model: row["model"] as? String ?? "",
                    key: "",
                    hasKey: (row["has_key"] as? Bool) ?? false
                )
            }
        } else if let url = doc["api_url"] as? String, !url.isEmpty {
            apis = [ApiHop(url: url, model: doc["api_model"] as? String ?? "", key: "", hasKey: (doc["has_key"] as? Bool) ?? false)]
        }
        if locals.isEmpty { locals = [LocalHop()] }
        if apis.isEmpty { apis = [ApiHop()] }
        if !choicePassed {
            mailFront = (doc["mail"] as? String) != "off"
            chatFront = (doc["chat"] as? String) != "off"
            notesOn = (doc["notes"] as? String) == "folder"
            notesPath = doc["notes_path"] as? String ?? ""
            calendarOn = (doc["calendar"] as? String) == "folder"
            calendarPath = doc["calendar_path"] as? String ?? ""
            obsidian = doc["obsidian"] as? String ?? ""
        } else if chosenSources.contains("notes"), notesPath.isEmpty {
            obsidian = doc["obsidian"] as? String ?? obsidian
        }
        linkSaved = !pickedApp.isEmpty
            || apis.contains { !$0.url.isEmpty }
            || locals.contains { !$0.url.isEmpty || !$0.host.isEmpty }
    }

    func capture() {
        if let linkControl {
            let names = ["local", "api", "both"]
            let index = linkControl.selectedSegment
            if names.indices.contains(index) { link = names[index] }
        }
        if fields["host-0"] != nil || fields["url-0"] != nil || fields["remote-0"] != nil {
            var next: [LocalHop] = []
            for i in 0..<locals.count {
                guard fields["model-\(i)"] != nil || fields["host-\(i)"] != nil else { continue }
                let previous = i < locals.count ? locals[i].model : "local"
                next.append(LocalHop(
                    host: fields["host-\(i)"]?.stringValue ?? "",
                    remote: fields["remote-\(i)"]?.stringValue ?? "",
                    url: fields["url-\(i)"]?.stringValue ?? "",
                    model: fields["model-\(i)"]?.stringValue ?? previous
                ))
            }
            if !next.isEmpty { locals = next }
        }
        if fields["api-url-0"] != nil {
            var next: [ApiHop] = []
            for i in 0..<apis.count {
                guard fields["api-url-\(i)"] != nil else { continue }
                var row = i < apis.count ? apis[i] : ApiHop()
                row.url = fields["api-url-\(i)"]?.stringValue ?? ""
                row.model = fields["api-model-\(i)"]?.stringValue ?? ""
                if let field = fields["api-key-\(i)"], !field.stringValue.isEmpty {
                    row.key = field.stringValue
                }
                next.append(row)
            }
            if !next.isEmpty { apis = next }
        }
        if let field = fields["notes_path"] { notesPath = field.stringValue }
        if let field = fields["calendar_path"] { calendarPath = field.stringValue }
        if let box = toggles["mail"] { mailFront = box.state == .on }
        if let box = toggles["chat"] { chatFront = box.state == .on }
        if let box = toggles["notes"] { notesOn = box.state == .on }
        if let box = toggles["calendar"] { calendarOn = box.state == .on }
    }

    @objc func back() {
        capture()
        if page > 0 { page = page == 3 ? 1 : page - 1 }
        statusField.stringValue = ""
        render()
    }

    @objc func forward() {
        capture()
        if page < 3 {
            page = page == 1 ? 3 : page + 1
            statusField.stringValue = ""
            render()
            return
        }
        save()
    }

    @objc func saveLicense() {
        capture()
        let key = (fields["license"]?.stringValue ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard PaistyLicense.plausible(key) else {
            statusField.stringValue = "That key was not kept."
            return
        }
        let dir = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".config/paiste")
        let url = dir.appendingPathComponent("license")
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try key.write(to: url, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
            fields["license"]?.stringValue = ""
            licenseInput = ""
            licenseOnly = false
            PaistyEntitlement.clear()
            render()
            statusField.stringValue = "Key saved. Try drafting again."
        } catch {
            statusField.stringValue = "That key was not kept."
        }
    }

    @objc func buy() {
        NSWorkspace.shared.open(Self.pricingURL)
    }

    /// The trial starts on the website with just an email. paisty turns itself on after that.
    @objc func startTrial() {
        NSWorkspace.shared.open(Self.signupURL)
        statusField.stringValue = "Enter your email on the page that opened. paisty turns itself on. There is no key to paste."
        PaistyLicense.claimUntilActive { [weak self] in
            self?.licenseOnly = false
            self?.statusField.stringValue = "paisty is on. Nothing to paste."
            self?.render()
        }
    }

    @objc func hint() {
        capture()
        statusField.stringValue = "Local needs a model already running on this Mac, or on a computer you can ssh to. Host name, then http://127.0.0.1:18080/v1. Paid works online: enter the service URL, model name, and key. Press Connect."
    }

    func save() {
        var localRows: [[String: String]] = []
        for row in locals {
            let host = row.host.trimmingCharacters(in: .whitespacesAndNewlines)
            let remote = row.remote.trimmingCharacters(in: .whitespacesAndNewlines)
            let url = row.url.trimmingCharacters(in: .whitespacesAndNewlines)
            if host.isEmpty && url.isEmpty { continue }
            localRows.append([
                "host": host,
                "remote": remote,
                "url": url,
                "model": row.model.trimmingCharacters(in: .whitespacesAndNewlines),
            ])
        }
        var apiRows: [[String: String]] = []
        var keyed: [Int] = []
        for (index, row) in apis.enumerated() {
            let url = row.url.trimmingCharacters(in: .whitespacesAndNewlines)
            if url.isEmpty { continue }
            var item = ["url": url, "model": row.model.trimmingCharacters(in: .whitespacesAndNewlines)]
            if !row.key.isEmpty {
                item["key"] = row.key
                keyed.append(index)
            }
            apiRows.append(item)
        }
        let hasLocal = !localRows.isEmpty
        let hasApi = !apiRows.isEmpty
        let mode: String
        if !pickedApp.isEmpty && !hasApi {
            mode = "app"
        } else if hasApi && hasLocal {
            mode = "both"
        } else if hasApi {
            mode = "api"
        } else if hasLocal {
            mode = "local"
        } else {
            mode = "api"
        }
        var doc: [String: Any] = [
            "link": mode,
            "locals": localRows,
            "apis": apiRows,
            "mail": mailFront ? "front" : "off",
            "chat": chatFront ? "front" : "off",
            "notes": notesOn ? "folder" : "off",
            "notes_path": notesPath,
            "calendar": calendarOn ? "folder" : "off",
            "calendar_path": calendarPath,
        ]
        if !pickedApp.isEmpty { doc["app"] = pickedApp }
        guard let data = try? JSONSerialization.data(withJSONObject: doc) else {
            statusField.stringValue = "Could not save."
            return
        }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("paisty-onboard.json")
        do {
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch {
            statusField.stringValue = "Could not save."
            return
        }
        let wroteKey = !keyed.isEmpty
        for index in apis.indices { apis[index].key = "" }
        nextButton.isEnabled = false
        statusField.stringValue = "Saving on this Mac."
        let route = ProcessInfo.processInfo.environment["PAISTE_ROUTE"] ?? ""
        DispatchQueue.global(qos: .userInitiated).async {
            var args = ["onboard", "--answers", url.path]
            if !route.isEmpty { args += ["--route-out", route] }
            let done = SetupBoard.run(args)
            try? FileManager.default.removeItem(at: url)
            let line = done.out.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                self.nextButton.isEnabled = true
                if done.code == 0 {
                    if wroteKey {
                        for index in keyed { self.apis[index].hasKey = true }
                    }
                    self.statusField.stringValue = "Saved on this Mac. Nothing was sent. paisty did not connect to your systems, and it did not keep the window."
                } else {
                    let reason = line.split(separator: "\n").first.map(String.init) ?? "That was not saved."
                    self.statusField.stringValue = reason
                }
            }
        }
    }

    func render() {
        if let license = fields["license"] { licenseInput = license.stringValue }
        fields = [:]
        toggles = [:]
        linkControl = nil
        extra.subviews.forEach { $0.removeFromSuperview() }
        backButton.isHidden = page <= 0 || licenseOnly
        nextButton.isHidden = licenseOnly || page < 0
        nextButton.title = page == 3 ? "Save setup" : (page == 0 ? "Customize" : "Next")
        switch page {
        case -1:
            titleField.stringValue = "Before paisty looks at this Mac"
            body.stringValue = "paisty drafts a reply in the window you are already using. It does not send mail or messages. Press " + DraftHotkey.label + ", or click the p icon. Both do the same thing. macOS asks for a permission only after this screen, and only when that permission is actually needed. Nothing is scanned until you choose."
            explainPage()
        case 0:
            titleField.stringValue = "The icon is in the menu bar."
            let next = autoDone && autoNeeds.isEmpty
                ? "Click the p icon in any reply box."
                : "Next, set up the AI you already use. One click can do that. paisty doesn't keep your mail. Your AI writes the draft; only the starter AI runs on paisty's server."
            body.stringValue = SetupBoard.menuGuide + " " + next + " " + SetupBoard.lookupNote
            autoPage()
        case 1:
            titleField.stringValue = "Pick your AI."
            body.stringValue = "No AI yet? Start now with paisty's starter AI. Or bring your own: Claude, ChatGPT, or Cursor, or paste a key from OpenAI, Anthropic, Grok, Gemini, and more."
            aiPage()
        case 2:
            titleField.stringValue = "A local model is optional."
            body.stringValue = "Most people already finished on the last screen. Next keeps that AI. This page is only if you still want a local model."
            localPage()
        default:
            let access = Self.access()
            // A key that works or a running trial: nothing to enter. Key entry is for paid keys only.
            if licenseOnly && PaistyAccess.showsKeyEntry(access) {
                titleField.stringValue = access == .none ? "Start your free trial" : "Your trial ended"
                body.stringValue = access == .none
                    ? "Start the 7-day free trial at paisty.com with just your email. No card, and nothing is charged when it ends. paisty turns itself on. Bought a key? Paste it below."
                    : "Pick a plan to keep using paisty. If you bought one, paste the key from your email."
            } else {
                titleField.stringValue = "Save setup."
                body.stringValue = reviewCopy()
            }
            if access == .trial {
                let line = NSTextField(labelWithString: Self.trialLine(PaistyEntitlement.read()))
                line.frame = NSRect(x: 0, y: 8, width: 484, height: 22)
                extra.addSubview(line)
                extraHeight = 60
            } else if access == .licensed {
                extraHeight = 40
            } else {
                if access == .none {
                    let start = NSButton(title: "Start free trial", target: self, action: #selector(startTrial))
                    start.frame = NSRect(x: 0, y: 44, width: 170, height: 28)
                    start.bezelStyle = .rounded
                    extra.addSubview(start)
                }
                _ = field("license", "Paid key from the email", licenseInput, 84)
                let saveKey = NSButton(title: "Save key", target: self, action: #selector(saveLicense))
                saveKey.frame = NSRect(x: 0, y: 120, width: 140, height: 28)
                saveKey.bezelStyle = .rounded
                extra.addSubview(saveKey)
                let buyButton = NSButton(title: "Buy", target: self, action: #selector(buy))
                buyButton.frame = NSRect(x: 150, y: 120, width: 100, height: 28)
                buyButton.bezelStyle = .rounded
                extra.addSubview(buyButton)
                extraHeight = 160
            }
        }
        if !body.stringValue.contains("doesn't keep your mail") {
            body.stringValue += "\n\npaisty doesn't keep your mail. Your AI writes the draft; only the starter AI runs on paisty's server."
        }
        // Save and license pages have a long body: they keep the shorter list so their buttons stay in the window.
        scrollHeight?.constant = (page >= 3 || licenseOnly) ? 220 : 300
        extra.frame = NSRect(x: 0, y: 0, width: 484, height: max(extraHeight, 40))
        refreshTrust()
    }

    /// Where the menu-bar icon is, and the same draft shortcut. Control-Option-P is registered at launch.
    static let menuGuide = "The paisty icon is the p icon in the menu bar, at the top right. Click it in a reply box to draft, or press " + DraftHotkey.label + ". If the icon is hidden, open paisty from Spotlight or Applications and this window comes back. Press Turn on Accessibility to paste into the reply. Until then a click copies the draft. To try it first with copy and paste, before turning anything on: copy a message, right-click the p icon and pick Draft from copied text. The reply lands on the clipboard."
    static let lookupNote = "Look things up before drafting is in the menu. It stays off until you turn it on, and it only reads."

    func refreshTrust() {
        // The explanation lists Accessibility. The system prompt waits until they leave this page.
        if page < 0 {
            accessButton.isHidden = true
            return
        }
        let trusted = AXIsProcessTrusted()
        accessButton.isHidden = trusted
        if !trusted {
            sawUntrusted = true
            if statusField.stringValue.isEmpty || statusField.stringValue.hasPrefix("Accessibility") {
                statusField.stringValue = "Accessibility is off. Paste copies until you turn it on. Try it first with copy and paste: copy a message, right-click the p icon, pick Draft from copied text."
            }
            return
        }
        if sawUntrusted {
            statusField.stringValue = "Accessibility is on."
            sawUntrusted = false
        }
    }

    @objc func turnOnAccess() {
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }

    func notesCopy() -> String {
        if foundVaults.isEmpty && obsidian.isEmpty {
            return "No notes folder yet. One click asks the setup assist, which is not your Cursor key and is not stored in the app. It writes a starter from the mail and calendar you just connected. A click then searches that folder."
        }
        return "A notes folder is already on this Mac. One click uses it and remembers the mail and calendar from the last steps."
    }

    func reviewCopy() -> String {
        let localCount = locals.filter { !$0.host.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !$0.url.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.count
        let remoteCount = locals.filter { !$0.host.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.count
        let apiCount = apis.filter { !$0.url.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.count
        let model: String
        if !pickedApp.isEmpty {
            let name = ["claude": "Claude", "codex": "Codex", "cursor": "Cursor", "grok": "Grok", "starter": "paisty's starter AI"][pickedApp] ?? pickedApp
            if pickedApp == "starter" {
                model = "paisty's starter AI is the model a click asks. It runs on paisty's server, stores nothing, and is capped per day. Connect your own AI anytime for unlimited drafts that stay private."
            } else if localCount == 0 {
                model = name + " is the model a click asks. A local model is optional and was not added."
            } else {
                model = name + " is the model a click asks. \(localCount) local " + (localCount == 1 ? "model is" : "models are") + " optional and run after " + name + "."
            }
        } else if link == "both" {
            model = "\(localCount) local, \(remoteCount) on another Mac, then \(apiCount) paid."
        } else if link == "api" {
            model = "\(apiCount) paid."
        } else {
            model = "\(localCount) local, \(remoteCount) on another Mac."
        }
        let mail = mailFront ? "Mail window, once." : "Mail stays with your model."
        let chat = chatFront ? "Chat window, once." : "Chat stays with your model."
        let notes = notesOn ? "A notes folder, read on the click." : "Notes stay with your model."
        let calendar = calendarOn ? "A calendar folder, read on the click." : "Calendar stays with your model."
        let known = establishedLocal()
        let shown = known.isEmpty ? model : known + ". " + model
        return "A click asks your AI to search all connected mail, calendar, and notes.\n" + shown + "\n" + mail + " " + chat + "\n" + notes + " " + calendar + "\n\nA local model is optional. The AI login works without one.\n\nSaving writes the choice on this Mac. paisty does not sign into mail, calendar, or notes."
    }

    func mailPage() {
        var y = CGFloat(0)
        if !mailApps.isEmpty {
            y = caption("On this Mac: " + mailApps.joined(separator: ", ") + ".", y)
        } else if scanned {
            y = caption("No Mail, Outlook, or Spark app turned up. The buttons still open your AI.", y)
        } else {
            y = caption("Looking at this Mac.", y)
        }
        y = linkButton("Connect mail in Claude", "https://claude.ai/settings/connectors", y)
        y = linkButton("Connect mail in ChatGPT", "https://chatgpt.com/settings/connectors", y)
        y = tagButton("Connect mail in Cursor", #selector(openCursor(_:)), 0, y)
        toggle("mail", "Also read the mail window that is already open", mailFront, y)
        extraHeight = y + 36
    }

    func calendarPage() {
        var y = linkButton("Connect calendar in Claude", "https://claude.ai/settings/connectors", 0)
        y = linkButton("Connect calendar in ChatGPT", "https://chatgpt.com/settings/connectors", y)
        y = tagButton("Connect calendar in Cursor", #selector(openCursor(_:)), 1, y)
        extraHeight = y + 8
    }

    func notesPage() {
        var y = CGFloat(0)
        let paths = notePaths()
        if paths.isEmpty {
            y = tagButton("Create my notes folder", #selector(makeNotes(_:)), 0, y)
        }
        for (i, path) in paths.enumerated() {
            let name = URL(fileURLWithPath: path).lastPathComponent
            y = tagButton("Use " + (name.isEmpty ? "this folder" : name), #selector(useVault(_:)), i, y)
        }
        if !paths.isEmpty {
            y = tagButton("Start a new notes folder", #selector(makeNotes(_:)), 0, y)
        }
        if !notesPath.isEmpty {
            y = caption("Ready. A click searches " + URL(fileURLWithPath: notesPath).lastPathComponent + ".", y)
        }
        let done = [mailFront ? "mail" : "", calendarOn ? "calendar" : ""].filter { !$0.isEmpty }
        if !done.isEmpty {
            y = caption("From the last steps: " + done.joined(separator: " and ") + ".", y)
        }
        extraHeight = y + 8
    }

    // Loud on purpose: some buyers come for the offline story, so the one server path says so up front.
    static let starterNote = "Runs on paisty's server, not on this Mac. The text you select is sent there to draft and is not stored. Capped per day. For drafts that never leave this Mac, connect a local model (Ollama, LM Studio, oMLX) or your own AI."

    func aiPage() {
        var y = cliDetectBlock(0)
        y = choiceButton("Start now (paisty's starter AI)", "starter", y)
        y = caption(Self.starterNote, y, loud: true)
        y = choiceButton(cliButtonTitle("cursor", "Connect Cursor"), "cursor", y)
        y = choiceButton(cliButtonTitle("claude", "Connect Claude"), "claude", y)
        y = choiceButton(cliButtonTitle("codex", "Connect ChatGPT / Codex"), "codex", y)
        y = choiceButton(cliButtonTitle("grok", "Connect Grok"), "grok", y)
        y = choiceButton(showCustom ? "API key ▾" : "Use an API key (OpenAI, Anthropic, Gemini, xAI…)", "custom", y)
        if showCustom {
            y = caption("Pick the service. The address and model fill in. You can change the model. The key is saved on this Mac only (0600).", y)
            if !scanKeys.isEmpty {
                let names = scanKeys.compactMap { $0["label"] as? String }.filter { !$0.isEmpty }
                if !names.isEmpty {
                    y = caption("Already on this Mac: " + names.joined(separator: ", ") + ".", y)
                }
            }
            for (i, row) in apis.enumerated() {
                y = providerPopup(i, row.url, y)
                y = field("api-url-\(i)", "https://…/v1", row.url, y)
                y = field("api-model-\(i)", "Model name", row.model, y)
                let placeholder = row.hasKey || !row.key.isEmpty ? "Key already saved. Leave blank to keep it." : "API key"
                y = field("api-key-\(i)", placeholder, "", y, secure: true)
                y = rowButtons(probe: 2000 + i, remove: 4000 + i, showRemove: apis.count > 1, y)
            }
            if apis.count < 4 {
                y = addButton("Add another key", #selector(addPaid), y)
            }
        }
        y = tagButton(showLocalAssist ? "▾ Hide the local model" : "▸ Use a local model instead", #selector(openLocalHelp(_:)), 0, y)
        if showLocalAssist {
            y = localAssist(y)
        }
        extraHeight = y + 8
    }

    /// Status of one scanned CLI. Empty when the scan has not finished.
    func cliRow(_ name: String) -> [String: Any]? {
        scanApps.first { ($0["name"] as? String) == name }
    }

    func cliButtonTitle(_ name: String, _ base: String) -> String {
        guard let row = cliRow(name) else { return base }
        let status = (row["status"] as? String) ?? ""
        if status == "signed-in" { return base + " — signed in" }
        if status == "login" { return base + " — installed, sign in" }
        if (row["installed"] as? Bool) == true { return base + " — installed" }
        return base + " — not installed"
    }

    func cliDetectBlock(_ y: CGFloat) -> CGFloat {
        if scanning && !scanned {
            return caption("Looking for Claude, Codex, Cursor, Grok, and API keys on this Mac…", y)
        }
        var y = y
        let drive = scanApps.filter { ($0["drives"] as? Bool) ?? false }
        if drive.isEmpty && scanKeys.isEmpty {
            return caption("No AI CLI found yet. Connect one below, or paste an API key.", y)
        }
        y = caption("On this Mac right now:", y)
        for row in drive {
            let name = (row["name"] as? String) ?? ""
            let label = (row["label"] as? String) ?? (Self.appLabels[name] ?? name)
            let status = (row["status"] as? String) ?? ""
            let mark: String
            if status == "signed-in" { mark = "✓ " + label + " signed in" }
            else if status == "login" { mark = "○ " + label + " installed — sign in to use it" }
            else if (row["installed"] as? Bool) == true { mark = "○ " + label + " installed" }
            else { mark = "○ " + label + " not installed" }
            y = caption(mark, y)
        }
        for row in scanApps where !((row["drives"] as? Bool) ?? true) {
            let label = (row["label"] as? String) ?? (row["name"] as? String) ?? ""
            if (row["installed"] as? Bool) == true {
                y = caption("○ " + label + " found (API key path for now)", y)
            }
        }
        if !scanKeys.isEmpty {
            let names = scanKeys.compactMap { $0["label"] as? String }.filter { !$0.isEmpty }
            if !names.isEmpty {
                y = caption("✓ API keys ready: " + names.joined(separator: ", "), y)
            }
        }
        return y
    }

    func providerPopup(_ index: Int, _ url: String, _ y: CGFloat) -> CGFloat {
        let pop = NSPopUpButton(frame: NSRect(x: 0, y: y, width: 320, height: 26), pullsDown: false)
        pop.addItems(withTitles: Self.providers.map { $0.name })
        let clean = url.trimmingCharacters(in: .whitespacesAndNewlines)
        let match = Self.providers.firstIndex { !$0.url.isEmpty && $0.url == clean }
        pop.selectItem(at: match ?? (clean.isEmpty ? 0 : Self.providers.count - 1))
        pop.tag = 5000 + index
        pop.target = self
        pop.action = #selector(providerPicked(_:))
        extra.addSubview(pop)
        return y + 34
    }

    @objc func providerPicked(_ sender: NSPopUpButton) {
        capture()
        let index = sender.tag - 5000
        let pick = sender.indexOfSelectedItem
        guard apis.indices.contains(index), Self.providers.indices.contains(pick) else { return }
        let preset = Self.providers[pick]
        apis[index].url = preset.url
        apis[index].model = preset.model
        render()
    }

    func presetFromKeys() -> Int {
        let id = (scanKeys.first?["provider"] as? String) ?? "openai"
        return Self.providers.firstIndex { $0.id == id } ?? 0
    }

    func localPage() {
        extraHeight = localAssist(0) + 8
    }

    func localAssist(_ y: CGFloat) -> CGFloat {
        var y = y
        let known = establishedLocal()
        if !known.isEmpty {
            y = caption("Connected: " + known, y)
        }
        y = caption("It has to already be running on this Mac, or on a computer you already ssh to. We look for it. You do not type a name.", y)
        if scanning {
            y = caption("Looking now.", y)
        } else if foundModels.isEmpty {
            y = caption("Nothing answered. Start your model server (oMLX, Ollama, LM Studio, llama.cpp) and press Look again, or type its address below. The AI login above still works if you skip this.", y)
        }
        for (i, row) in foundModels.enumerated() {
            let name = (row["model"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let whereText = row["where"] ?? "This Mac"
            let title = name.isEmpty ? "Use the model on " + whereText : name + " on " + whereText
            y = tagButton(title, #selector(useFoundModel(_:)), i, y)
        }
        y = tagButton("Look again", #selector(lookAgain(_:)), 0, y)
        if !showManualLocal && !foundModels.isEmpty {
            return tagButton("It is on another computer", #selector(showManual(_:)), 0, y)
        }
        y = caption("Type the address your model server uses, then press Connect. The model name shows after it answers.", y)
        for (i, row) in locals.enumerated() {
            // The address on this Mac comes first; the host pair is for a model on another computer.
            y = field("url-\(i)", "On this Mac, e.g. http://127.0.0.1:8000/v1", row.url, y)
            y = field("host-\(i)", "Or on another computer: its ssh host name", row.host, y)
            y = field("remote-\(i)", "and the address there, e.g. http://127.0.0.1:18080/v1", row.remote, y)
            y = rowButtons(probe: 1000 + i, remove: 3000 + i, showRemove: locals.count > 1, y)
        }
        if locals.count < 4 {
            y = addButton("Add another address", #selector(addLocal), y)
        }
        return y
    }

    func establishedLocal() -> String {
        for row in locals {
            let name = row.model.trimmingCharacters(in: .whitespacesAndNewlines)
            let host = row.host.trimmingCharacters(in: .whitespacesAndNewlines)
            let url = row.url.trimmingCharacters(in: .whitespacesAndNewlines)
            let remote = row.remote.trimmingCharacters(in: .whitespacesAndNewlines)
            if host.isEmpty && url.isEmpty && remote.isEmpty { continue }
            if name.isEmpty || name == "local" { continue }
            let whereText = host.isEmpty ? "this Mac" : host
            return name + " on " + whereText
        }
        return ""
    }

    func applyScan(_ doc: [String: Any]) {
        mailApps = doc["mail_apps"] as? [String] ?? []
        chatApps = doc["chat_apps"] as? [String] ?? []
        littlebirdOn = (doc["littlebird"] as? Bool) ?? chatApps.contains("Littlebird")
        foundVaults = doc["vaults"] as? [String] ?? []
        if choicePassed {
            // Their checkboxes win. A scan must not turn on a source they left off, or point notes at Documents.
            mailFront = chosenSources.contains("mail")
            chatFront = chosenSources.contains("chat")
            calendarOn = chosenSources.contains("calendar")
            if chosenSources.contains("notes") {
                notesOn = true
                if notesPath.isEmpty, let vault = foundVaults.first, !vault.isEmpty {
                    notesPath = vault
                    obsidian = vault
                }
            } else {
                notesOn = false
                if notesPath.isEmpty { obsidian = "" }
            }
        } else {
            if !mailApps.isEmpty { mailFront = true }
            if !chatApps.isEmpty { chatFront = true }
            if notesPath.isEmpty, let vault = foundVaults.first, !vault.isEmpty {
                notesOn = true
                notesPath = vault
                obsidian = vault
            }
        }
        var rows: [[String: String]] = []
        if let found = doc["models"] as? [[String: Any]] {
            for row in found {
                let url = row["url"] as? String ?? ""
                if url.isEmpty { continue }
                rows.append([
                    "where": row["where"] as? String ?? "This Mac",
                    "host": row["host"] as? String ?? "",
                    "url": url,
                    "model": row["model"] as? String ?? "",
                ])
            }
        }
        foundModels = rows
        scanApps = doc["apps"] as? [[String: Any]] ?? []
        scanKeys = doc["keys"] as? [[String: Any]] ?? []
        let suggest = doc["suggest"] as? [String: Any] ?? [:]
        suggestAI = suggest["ai"] as? [String: Any] ?? [:]
        suggestNotes = suggest["notes"] as? [String: Any] ?? [:]
        if !linkSaved && !choicePassed {
            let signedIn = scanApps.contains { ($0["status"] as? String) == "signed-in" && (($0["drives"] as? Bool) ?? true) }
            link = signedIn ? "app" : "api"
            showCustom = !signedIn
            if showCustom && apis.count == 1 && apis[0].url.isEmpty {
                let preset = Self.providers[presetFromKeys()]
                apis[0].url = preset.url
                apis[0].model = preset.model
            }
        }
        scanning = false
        scanned = true
    }

    @discardableResult
    func choiceButton(_ title: String, _ name: String, _ y: CGFloat) -> CGFloat {
        var label = title
        if name == "custom" && showCustom {
            label = "API key"
        } else if name == "starter" && pickedApp == name {
            label = "Using paisty's starter AI"
        } else if pickedApp == name {
            label = title.replacingOccurrences(of: "Connect ", with: "") + ", connected"
        }
        let button = NSButton(title: label, target: self, action: #selector(pickApp(_:)))
        button.identifier = NSUserInterfaceItemIdentifier(name)
        button.frame = NSRect(x: 0, y: y, width: 460, height: 36)
        button.bezelStyle = .rounded
        extra.addSubview(button)
        return y + 44
    }

    @objc func pickApp(_ sender: NSButton) {
        let name = sender.identifier?.rawValue ?? ""
        if name == "custom" {
            capture()
            showCustom = true
            if apis.count == 1 && apis[0].url.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                let preset = Self.providers[presetFromKeys()]
                apis[0].url = preset.url
                apis[0].model = preset.model
            }
            render()
            return
        }
        if name == "starter" {
            let ask = NSAlert()
            ask.messageText = "The starter AI runs on paisty's server"
            ask.informativeText = "It does not run on this Mac. When you click the p, the text you select and the message you are answering are sent to paisty's server to write the draft. Nothing is stored there.\n\nWant drafts that never leave this Mac? Connect a local model like Ollama, LM Studio, or oMLX instead."
            ask.addButton(withTitle: "Use the starter AI")
            ask.addButton(withTitle: "Cancel")
            if ask.runModal() != .alertFirstButtonReturn { return }
            statusField.stringValue = "Turning on the starter AI."
            DispatchQueue.global(qos: .userInitiated).async {
                let saved = SetupBoard.run(["onboard", "--use", "starter"])
                let wrote = saved.out.trimmingCharacters(in: .whitespacesAndNewlines)
                DispatchQueue.main.async {
                    if wrote == "using" {
                        self.pickedApp = "starter"
                        self.showCustom = false
                        self.statusField.stringValue = "A click will use paisty's starter AI, on paisty's server. Click the p icon, or press " + DraftHotkey.label + "."
                        self.render()
                    } else {
                        self.statusField.stringValue = "The starter AI was not turned on. Try again, or connect your own AI."
                    }
                }
            }
            return
        }
        guard ["claude", "codex", "cursor", "grok"].contains(name) else { return }
        statusField.stringValue = "Checking the login on this Mac."
        DispatchQueue.global(qos: .userInitiated).async {
            let done = SetupBoard.run(["onboard", "--connect", name])
            let word = done.out.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                if word == "signed-in" {
                    let saved = SetupBoard.run(["onboard", "--use", name])
                    let wrote = saved.out.trimmingCharacters(in: .whitespacesAndNewlines)
                    if wrote == "using" {
                        self.pickedApp = name
                        self.showCustom = false
                        let label = ["claude": "Claude", "codex": "Codex", "cursor": "Cursor", "grok": "Grok"][name] ?? name
                        self.statusField.stringValue = "A click will use " + label + "."
                        self.render()
                    } else {
                        self.statusField.stringValue = "That login was not written."
                    }
                } else if word == "missing" {
                    self.openBrowser(name)
                    self.statusField.stringValue = "The browser is open. Sign in, install the app, then press the button again."
                } else {
                    _ = SetupBoard.run(["onboard", "--login", name])
                    self.statusField.stringValue = "The browser is open. Finish signing this Mac in, then press the button again."
                }
            }
        }
    }

    @discardableResult
    func linkButton(_ title: String, _ url: String, _ y: CGFloat) -> CGFloat {
        let button = NSButton(title: title, target: self, action: #selector(openLink(_:)))
        button.identifier = NSUserInterfaceItemIdentifier(url)
        button.frame = NSRect(x: 0, y: y, width: 460, height: 36)
        button.bezelStyle = .rounded
        extra.addSubview(button)
        return y + 44
    }

    @discardableResult
    func tagButton(_ title: String, _ action: Selector, _ tag: Int, _ y: CGFloat) -> CGFloat {
        let button = NSButton(title: title, target: self, action: action)
        button.tag = tag
        button.frame = NSRect(x: 0, y: y, width: 460, height: 36)
        button.bezelStyle = .rounded
        extra.addSubview(button)
        return y + 44
    }

    @objc func openLink(_ sender: NSButton) {
        let raw = sender.identifier?.rawValue ?? ""
        guard let url = URL(string: raw) else { return }
        NSWorkspace.shared.open(url)
        statusField.stringValue = "The browser is open. Turn it on there, then press Next."
    }

    @objc func openCursor(_ sender: NSButton) {
        let app = URL(fileURLWithPath: "/Applications/Cursor.app")
        if FileManager.default.fileExists(atPath: app.path) {
            NSWorkspace.shared.open(app)
            statusField.stringValue = "Cursor is open. In Settings, add the account, then press Next."
            return
        }
        if let url = URL(string: "https://cursor.com/dashboard") {
            NSWorkspace.shared.open(url)
            statusField.stringValue = "The browser is open. Sign in, then press Next."
        }
    }

    func notePaths() -> [String] {
        if !foundVaults.isEmpty { return foundVaults }
        return obsidian.isEmpty ? [] : [obsidian]
    }

    @objc func makeNotes(_ sender: NSButton) {
        seedNotes(path: "")
    }

    func seedNotes(path: String) {
        capture()
        var payload: [String: Any] = ["mail": mailFront, "calendar": calendarOn, "app": pickedApp]
        if !path.isEmpty { payload["path"] = path }
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("paisty-notes.json")
        do {
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch {
            feedNote = "The notes folder was not created."
            render()
            return
        }
        statusField.stringValue = "Writing the starter."
        DispatchQueue.global(qos: .userInitiated).async {
            let done = SetupBoard.run(["onboard", "--pull", "notes", "--answers", url.path])
            try? FileManager.default.removeItem(at: url)
            let lines = done.out.split(separator: "\n").map { String($0) }
            let folder = lines.first { $0.hasPrefix("path ") }.map { String($0.dropFirst(5)) } ?? ""
            DispatchQueue.main.async {
                if folder.isEmpty || done.code != 0 {
                    self.feedNote = "The notes folder was not created."
                    self.statusField.stringValue = self.feedNote
                    self.render()
                    return
                }
                self.notesOn = true
                self.notesPath = folder
                self.feedNote = "Notes are ready."
                self.statusField.stringValue = "A click searches that folder."
                let app = "/Applications/Obsidian.app"
                if FileManager.default.fileExists(atPath: app) {
                    NSWorkspace.shared.open(
                        [URL(fileURLWithPath: folder)],
                        withApplicationAt: URL(fileURLWithPath: app),
                        configuration: NSWorkspace.OpenConfiguration()
                    )
                }
                self.render()
            }
        }
    }

    @objc func useVault(_ sender: NSButton) {
        let paths = notePaths()
        guard paths.indices.contains(sender.tag) else { return }
        seedNotes(path: paths[sender.tag])
    }

    @objc func useFoundModel(_ sender: NSButton) {
        guard foundModels.indices.contains(sender.tag) else { return }
        let row = foundModels[sender.tag]
        let host = (row["host"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let url = (row["url"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let name = (row["model"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let hop = LocalHop(host: host, remote: host.isEmpty ? "" : url, url: host.isEmpty ? url : "", model: name.isEmpty ? "local" : name)
        if locals.count == 1 && locals[0].host.isEmpty && locals[0].url.isEmpty && locals[0].remote.isEmpty {
            locals = [hop]
        } else if !locals.contains(where: { $0.host == hop.host && $0.url == hop.url && $0.remote == hop.remote }) {
            locals.insert(hop, at: 0)
            if locals.count > 4 { locals = Array(locals.prefix(4)) }
        }
        statusField.stringValue = name.isEmpty ? "That model will be tried first." : name
        render()
    }

    func explainPage() {
        var y = CGFloat(0)
        let look = NSButton(title: "Look for what I checked", target: self, action: #selector(lookChosen))
        look.frame = NSRect(x: 0, y: y, width: 280, height: 36)
        look.bezelStyle = .rounded
        look.keyEquivalent = "\r"
        extra.addSubview(look)
        let hand = NSButton(title: "Set up by hand", target: self, action: #selector(handChosen))
        hand.frame = NSRect(x: 0, y: y + 44, width: 280, height: 32)
        hand.bezelStyle = .rounded
        extra.addSubview(hand)
        y += 88
        y = caption("What macOS may ask, and why:", y)
        for item in FirstRun.permissions {
            y = caption(item.name + ". " + item.why, y)
        }
        y = caption("Choose what to set up. Leave Notes off and paisty does not read Documents.", y)
        for source in FirstRun.sources {
            y = sourceToggle(source, y)
        }
        extraHeight = y + 8
    }

    func sourceToggle(_ source: SetupSource, _ y: CGFloat) -> CGFloat {
        let box = NSButton(checkboxWithTitle: source.title, target: self, action: #selector(sourceFlipped(_:)))
        box.identifier = NSUserInterfaceItemIdentifier(source.id)
        box.state = chosenSources.contains(source.id) ? .on : .off
        box.frame = NSRect(x: 0, y: y, width: 460, height: 22)
        extra.addSubview(box)
        toggles["source-" + source.id] = box
        return caption(source.detail, y + 24)
    }

    @objc func sourceFlipped(_ sender: NSButton) {
        let id = sender.identifier?.rawValue ?? ""
        guard FirstRun.sources.contains(where: { $0.id == id }) else { return }
        if sender.state == .on { chosenSources.insert(id) } else { chosenSources.remove(id) }
    }

    func readSourceToggles() {
        for source in FirstRun.sources {
            guard let box = toggles["source-" + source.id] else { continue }
            if box.state == .on { chosenSources.insert(source.id) } else { chosenSources.remove(source.id) }
        }
    }

    func applyChosenSurfaces() {
        mailFront = chosenSources.contains("mail")
        chatFront = chosenSources.contains("chat")
        calendarOn = chosenSources.contains("calendar")
        notesOn = chosenSources.contains("notes")
        if !notesOn && notesPath.isEmpty { obsidian = "" }
    }

    /// Leave the explanation. Scan only when they asked, and only for what they checked.
    func passChoice(scan: Bool) {
        readSourceToggles()
        choicePassed = true
        applyChosenSurfaces()
        let list = FirstRun.sourceList(chosenSources)
        if scan && !list.isEmpty {
            page = 0
            scanning = true
            scanned = false
            loaded = true
            statusField.stringValue = "Looking only at what you checked."
            render()
            load(sources: list, skipDocuments: !FirstRun.readsDocuments(chosenSources))
            return
        }
        page = scan ? 0 : 1
        scanning = false
        scanned = true
        loaded = true
        statusField.stringValue = list.isEmpty
            ? "Nothing was checked, so paisty did not scan this Mac. The setup pages are still here."
            : "paisty did not scan this Mac. The setup pages are still here."
        render()
    }

    @objc func lookChosen() { passChoice(scan: true) }

    @objc func handChosen() { passChoice(scan: false) }

    @objc func lookAgain(_ sender: NSButton) {
        lookAgain(sender, full: false)
    }

    func lookAgain(_ sender: NSButton, full: Bool) {
        if !FirstRun.mayScan(configured: alreadyConfigured(), passed: choicePassed) {
            page = -1
            statusField.stringValue = "Choose what to look for first. paisty has not scanned this Mac."
            render()
            return
        }
        scanning = true
        statusField.stringValue = "Looking on this Mac and on your ssh computers."
        render()
        let fullLook = full || !choicePassed || alreadyConfigured()
        var scanArgs = ["onboard", "--scan"]
        if !fullLook {
            let list = FirstRun.sourceList(chosenSources.union(["ai"]))
            if !list.isEmpty { scanArgs += ["--sources", list] }
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let scanText = SetupBoard.run(scanArgs).out
            DispatchQueue.main.async {
                if let data = scanText.data(using: .utf8),
                   let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    self.applyScan(doc)
                } else {
                    self.scanning = false
                    self.scanned = true
                }
                self.render()
                if self.pendingAuto {
                    self.pendingAuto = false
                    self.runAuto()
                }
            }
        }
    }

    @objc func openLocalHelp(_ sender: NSButton) {
        capture()
        if showLocalAssist {
            showLocalAssist = false
            render()
            return
        }
        showLocalAssist = true
        if !scanned {
            lookAgain(sender)
            return
        }
        render()
    }

    @objc func showManual(_ sender: NSButton) {
        capture()
        showManualLocal = true
        render()
    }

    static let appLabels = ["claude": "Claude", "codex": "Codex", "cursor": "Cursor", "grok": "Grok", "gemini": "Gemini"]

    static func appFoundLine(_ names: [String]) -> String {
        let clean = names.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        if clean.isEmpty { return "" }
        if clean.count == 1 { return clean[0] + " app found." }
        if clean.count == 2 { return clean[0] + " and " + clean[1] + " apps found." }
        return clean.dropLast().joined(separator: ", ") + ", and " + clean[clean.count - 1] + " apps found."
    }

    func checklist() -> [String] {
        var lines: [String] = []
        let aiKind = suggestAI["kind"] as? String ?? "none"
        let aiReason = suggestAI["reason"] as? String ?? ""
        if !aiReason.isEmpty { lines.append((aiKind == "none" ? "○ " : "✓ ") + aiReason) }
        let signed = scanApps.filter {
            (($0["drives"] as? Bool) ?? false) && (($0["status"] as? String) ?? "") == "signed-in"
        }
        if signed.count > 1 {
            let names = signed.compactMap { ($0["label"] as? String) ?? ($0["name"] as? String) }.filter { !$0.isEmpty }
            if !names.isEmpty {
                lines.append("✓ Signed-in CLIs: " + names.joined(separator: ", ") + ". One click wires them; Cursor stays preferred when it is signed in.")
            }
        } else if signed.isEmpty && !scanKeys.isEmpty {
            let names = scanKeys.compactMap { $0["label"] as? String }.filter { !$0.isEmpty }
            if !names.isEmpty {
                lines.append("✓ API keys ready: " + names.joined(separator: ", ") + ".")
            }
        }
        lines.append(mailApps.isEmpty ? "○ No mail app found." : "✓ " + SetupBoard.appFoundLine(mailApps))
        let chats = chatApps.filter { $0 != "Littlebird" }
        lines.append(chats.isEmpty ? "○ No chat app found." : "✓ " + SetupBoard.appFoundLine(chats))
        let notesReason = suggestNotes["reason"] as? String ?? ""
        if !notesReason.isEmpty { lines.append("✓ " + notesReason) }
        return lines
    }

    func autoPage() {
        var y = CGFloat(0)
        if autoDone && autoNeeds.isEmpty {
            if !autoLine.isEmpty { y = caption(autoLine, y) }
            extraHeight = y + 8
            return
        }
        if scanning && !scanned {
            y = caption("Looking at this Mac…", y)
        } else {
            for line in checklist() { y = caption(line, y) }
        }
        if autoDone {
            if !autoLine.isEmpty { y = caption(autoLine, y) }
            y = caption("Still to do:", y)
            for need in autoNeeds { y = needButton(need, y) }
            extraHeight = y + 8
            return
        }
        let goTitle: String
        if autoRunning {
            goTitle = "Setting up…"
        } else if (suggestAI["kind"] as? String) == "app", let name = suggestAI["name"] as? String {
            goTitle = "Set up with " + (Self.appLabels[name] ?? name)
        } else if (suggestAI["kind"] as? String) == "api" {
            goTitle = "Set up with your API key"
        } else if (suggestAI["kind"] as? String) == "local" {
            goTitle = "Set up with your local model"
        } else {
            goTitle = "Set up automatically"
        }
        let go = NSButton(title: goTitle, target: self, action: #selector(runAuto))
        go.frame = NSRect(x: 0, y: y + 4, width: 460, height: 40)
        go.bezelStyle = .rounded
        go.controlSize = .large
        go.keyEquivalent = "\r"
        go.isEnabled = !autoRunning && !(scanning && !scanned)
        extra.addSubview(go)
        extraHeight = y + 56
    }

    func needButton(_ need: String, _ y: CGFloat) -> CGFloat {
        let low = need.lowercased()
        if low.hasPrefix("sign in to ") {
            let label = String(need.dropFirst("sign in to ".count))
            let name = Self.appLabels.first { $0.value.lowercased() == label.lowercased() }?.key ?? ""
            if !name.isEmpty {
                let button = NSButton(title: "Sign in to " + label, target: self, action: #selector(pickApp(_:)))
                button.identifier = NSUserInterfaceItemIdentifier(name)
                button.frame = NSRect(x: 0, y: y, width: 460, height: 36)
                button.bezelStyle = .rounded
                extra.addSubview(button)
                return y + 44
            }
        }
        if low.contains("local model address") {
            let top = caption("No running model was found on this Mac.", y)
            let button = NSButton(title: "Enter a local model address", target: self, action: #selector(enterLocal(_:)))
            button.frame = NSRect(x: 0, y: top, width: 460, height: 36)
            button.bezelStyle = .rounded
            extra.addSubview(button)
            return top + 44
        }
        if low.contains("api key") {
            return tagButton("Paste an API key", #selector(pasteKey(_:)), 0, y)
        }
        if low.contains("apple notes") {
            return tagButton("Add Apple Notes", #selector(pullSource(_:)), 1, y)
        }
        return caption("• " + need, y)
    }

    /// No server answered the scan: open the local model page with the address fields showing.
    @objc func enterLocal(_ sender: NSButton) {
        page = 2
        showManualLocal = true
        statusField.stringValue = "Enter the address your model server uses, for example http://127.0.0.1:8000/v1 (oMLX, vLLM, llama.cpp), http://127.0.0.1:11434/v1 (Ollama) or http://127.0.0.1:1234/v1 (LM Studio). Then press Connect."
        render()
    }

    @objc func pasteKey(_ sender: NSButton) {
        showCustom = true
        page = 1
        if apis.count == 1 && apis[0].url.isEmpty {
            let preset = Self.providers[presetFromKeys()]
            apis[0].url = preset.url
            apis[0].model = preset.model
        }
        render()
    }

    /// One click: apply what the scan found. The key, when one is used, goes to a 0600 file and is never shown.
    @objc func runAuto() {
        if autoRunning { return }
        if !FirstRun.mayScan(configured: alreadyConfigured(), passed: choicePassed) {
            page = -1
            statusField.stringValue = "Choose what to look for first. paisty has not scanned this Mac."
            render()
            return
        }
        page = 0
        autoDone = false
        if scanning && !scanned {
            pendingAuto = true
            statusField.stringValue = "Looking at this Mac first."
            render()
            return
        }
        autoRunning = true
        statusField.stringValue = "Setting up on this Mac. paisty doesn't keep your mail. Your AI writes the draft; only the starter AI runs on paisty's server."
        render()
        let route = ProcessInfo.processInfo.environment["PAISTE_ROUTE"] ?? ""
        let limited = choicePassed && !alreadyConfigured()
        let sourceArg = limited ? FirstRun.sourceList(chosenSources) : nil
        let skipDocs = limited && !FirstRun.readsDocuments(chosenSources)
        DispatchQueue.global(qos: .userInitiated).async {
            var args = ["onboard", "--auto"]
            if let sourceArg { args += ["--sources", sourceArg] }
            if !route.isEmpty { args += ["--route-out", route] }
            let done = SetupBoard.run(args)
            var showArgs = ["onboard", "--show"]
            if skipDocs { showArgs.append("--skip-documents") }
            let shown = SetupBoard.run(showArgs).out
            DispatchQueue.main.async {
                self.autoRunning = false
                guard done.code == 0,
                      let data = done.out.data(using: .utf8),
                      let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    self.statusField.stringValue = "Setup did not finish. Press Customize to pick by hand."
                    self.render()
                    return
                }
                if let showData = shown.data(using: .utf8),
                   let showDoc = try? JSONSerialization.jsonObject(with: showData) as? [String: Any] {
                    self.applyShow(showDoc)
                }
                self.autoDone = true
                self.autoNeeds = doc["needs"] as? [String] ?? []
                self.autoLine = SetupBoard.summaryLine(doc)
                self.statusField.stringValue = ""
                self.render()
            }
        }
    }

    static func summaryLine(_ doc: [String: Any]) -> String {
        var parts: [String] = []
        let ai = doc["ai"] as? String ?? ""
        if !ai.isEmpty {
            var name = appLabels[ai] ?? providers.first { $0.id == ai }?.name ?? (ai == "local" ? "a local model" : ai)
            // Name the model, so a wrong pick (an MTP or embedding id) is visible right here.
            if ai == "local", let model = doc["model"] as? String, !model.isEmpty {
                let host = doc["host"] as? String ?? ""
                name = model + (host.isEmpty ? " on this Mac" : " on " + host)
            }
            parts.append("AI: " + name + ".")
        }
        let notes = doc["notes"] as? String ?? ""
        if !notes.isEmpty { parts.append("Notes: " + URL(fileURLWithPath: notes).lastPathComponent + ".") }
        let mail = doc["mail"] as? [String] ?? []
        if !mail.isEmpty { parts.append(appFoundLine(mail)) }
        let chat = (doc["chat"] as? [String] ?? []).filter { $0 != "Littlebird" }
        if !chat.isEmpty { parts.append(appFoundLine(chat)) }
        return parts.joined(separator: " ")
    }

    /// Menu: open setup and look again. A full look, including Documents, only after the explanation.
    func rescan() {
        if !FirstRun.mayScan(configured: alreadyConfigured(), passed: choicePassed) {
            page = -1
            statusField.stringValue = "Choose what to look for first. paisty has not scanned this Mac."
            render()
            return
        }
        page = 0
        autoDone = false
        if scanning && !scanned { render(); return }
        lookAgain(nextButton, full: true)
    }

    func feedPage() {
        var y = tagButton("Add Apple Notes", #selector(pullSource(_:)), 1, 0)
        y = tagButton("Add OneNote", #selector(pullSource(_:)), 2, y)
        y = tagButton("Add Monday", #selector(pullSource(_:)), 3, y)
        y = field("monday", "Monday token", "", y, secure: true)
        y = tagButton("Add Littlebird", #selector(pullSource(_:)), 4, y)
        y = tagButton("Add Zoom call notes", #selector(pullSource(_:)), 5, y)
        y = tagButton("Add a notes file", #selector(pickFeed(_:)), 6, y)
        y = tagButton("Add a mail export", #selector(pickFeed(_:)), 7, y)
        y = tagButton("Add a calendar file", #selector(pickFeed(_:)), 8, y)
        if !feedNote.isEmpty {
            y = caption(feedNote, y)
        }
        extraHeight = y + 8
    }

    @objc func pickFeed(_ sender: NSButton) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.prompt = "Add"
        panel.message = "The next click can search what you add. The password is not read."
        panel.beginSheetModal(for: window) { response in
            guard response == .OK else { return }
            self.ingest(panel.urls.map { $0.path })
        }
    }

    func ingest(_ paths: [String]) {
        guard !paths.isEmpty else { return }
        let payload: [String: Any] = ["paths": paths]
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("paisty-ingest.json")
        do {
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch {
            feedNote = "Those files were not added."
            render()
            return
        }
        statusField.stringValue = "Adding those files."
        DispatchQueue.global(qos: .userInitiated).async {
            let done = SetupBoard.run(["onboard", "--ingest", "--answers", url.path])
            try? FileManager.default.removeItem(at: url)
            let line = done.out.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                if line.hasPrefix("added 0") || done.code != 0 {
                    self.feedNote = "Nothing in that choice could be added. Use notes, mail, calendar, or a text file."
                } else {
                    self.feedNote = "Added. The next click can search them."
                }
                self.statusField.stringValue = self.feedNote
                self.render()
            }
        }
    }

    @objc func pullSource(_ sender: NSButton) {
        capture()
        let names = [1: "apple-notes", 2: "onenote", 3: "monday", 4: "littlebird", 5: "zoom"]
        guard let name = names[sender.tag] else { return }
        let apps = [
            "onenote": "/Applications/Microsoft OneNote.app",
            "littlebird": "/Applications/Littlebird.app",
        ]
        if let path = apps[name], FileManager.default.fileExists(atPath: path) {
            NSWorkspace.shared.open(URL(fileURLWithPath: path))
        }
        var payload: [String: Any] = [:]
        if name == "monday" {
            let token = fields["monday"]?.stringValue ?? ""
            if !token.isEmpty { payload["token"] = token }
        }
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("paisty-pull.json")
        do {
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch {
            feedNote = "That source was not added."
            render()
            return
        }
        statusField.stringValue = "Adding that source."
        DispatchQueue.global(qos: .userInitiated).async {
            let done = SetupBoard.run(["onboard", "--pull", name, "--answers", url.path])
            try? FileManager.default.removeItem(at: url)
            let line = done.out.trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async {
                if line.contains("need-token") {
                    self.feedNote = "Paste the Monday token in the field."
                } else if line.hasPrefix("added 0") || done.code != 0 {
                    self.feedNote = "No text notes were there yet. Export from that app, then press the button again."
                } else {
                    self.feedNote = "Added. The next click can search them."
                }
                self.statusField.stringValue = self.feedNote
                self.render()
            }
        }
    }

    func openBrowser(_ name: String) {
        let pages = [
            "claude": "https://claude.ai/login",
            "codex": "https://chatgpt.com/",
            "cursor": "https://cursor.com/login",
            "grok": "https://grok.x.ai/",
        ]
        guard let raw = pages[name], let url = URL(string: raw) else { return }
        NSWorkspace.shared.open(url)
    }

    @objc func addLocal() {
        capture()
        if locals.count < 4 { locals.append(LocalHop()) }
        render()
    }

    @objc func addPaid() {
        capture()
        if apis.count < 4 { apis.append(ApiHop()) }
        render()
    }

    @objc func removeRow(_ sender: NSButton) {
        capture()
        if sender.tag >= 4000 {
            let index = sender.tag - 4000
            if apis.count > 1, apis.indices.contains(index) { apis.remove(at: index) }
        } else if sender.tag >= 3000 {
            let index = sender.tag - 3000
            if locals.count > 1, locals.indices.contains(index) { locals.remove(at: index) }
        }
        render()
    }

    @objc func probeRow(_ sender: NSButton) {
        capture()
        let tag = sender.tag
        var line = ""
        var key = ""
        if tag >= 2000 {
            let index = tag - 2000
            guard apis.indices.contains(index) else { return }
            line = apis[index].url.trimmingCharacters(in: .whitespacesAndNewlines)
            key = apis[index].key
        } else {
            let index = tag - 1000
            guard locals.indices.contains(index) else { return }
            line = localLine(locals[index])
        }
        guard !line.isEmpty else {
            statusField.stringValue = "Add the address first."
            return
        }
        statusField.stringValue = "Checking that address. Nothing from the window is sent."
        let payload: [String: String] = ["line": line, "key": key]
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { return }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("paisty-probe.json")
        do {
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        } catch {
            statusField.stringValue = "That address was not checked."
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let done = SetupBoard.run(["onboard", "--probe", "--answers", url.path])
            try? FileManager.default.removeItem(at: url)
            let text = done.out.trimmingCharacters(in: .whitespacesAndNewlines)
            let localIndex = tag >= 2000 ? -1 : tag - 1000
            DispatchQueue.main.async {
                if localIndex >= 0, text.hasPrefix("Connected.") {
                    let rest = text.dropFirst("Connected.".count).trimmingCharacters(in: .whitespacesAndNewlines)
                    if !rest.isEmpty, !rest.hasPrefix("The key"), self.locals.indices.contains(localIndex) {
                        self.locals[localIndex].model = String(rest.prefix(64))
                    }
                }
                self.statusField.stringValue = text.isEmpty ? "Not reachable." : String(text.prefix(200))
                if localIndex >= 0 { self.render() }
            }
        }
    }

    func localLine(_ row: LocalHop) -> String {
        let host = row.host.trimmingCharacters(in: .whitespacesAndNewlines)
        if !host.isEmpty {
            var remote = row.remote.trimmingCharacters(in: .whitespacesAndNewlines)
            if remote.isEmpty { remote = "http://127.0.0.1:18080/v1" }
            return "ssh \(host) \(remote)"
        }
        return row.url.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func parsedLocal(_ line: String, _ model: String) -> LocalHop {
        let parts = line.split(separator: " ")
        if parts.count >= 3, parts[0] == "ssh" {
            return LocalHop(host: String(parts[1]), remote: String(parts[2]), url: "", model: model)
        }
        if line.isEmpty { return LocalHop() }
        return LocalHop(url: line, model: model)
    }

    @discardableResult
    func caption(_ text: String, _ y: CGFloat, loud: Bool = false) -> CGFloat {
        // Wraps to as many lines as the text needs (it used to clip mid-word). One line keeps its 32-point slot.
        let label = NSTextField(wrappingLabelWithString: text)
        label.isSelectable = false
        label.font = NSFont.systemFont(ofSize: 12, weight: loud ? .bold : .medium)
        label.textColor = loud ? NSColor(srgbRed: 0.62, green: 0.30, blue: 0.0, alpha: 1) : NSColor(srgbRed: 0.25, green: 0.22, blue: 0.18, alpha: 1)
        label.preferredMaxLayoutWidth = 460
        let fit = label.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: 460, height: 400)).height ?? 16
        let height = max(32, ceil(fit) + 4)
        label.frame = NSRect(x: 0, y: y, width: 460, height: height)
        extra.addSubview(label)
        return y + height + 4
    }

    @discardableResult
    func rowButtons(probe: Int, remove: Int, showRemove: Bool, _ y: CGFloat) -> CGFloat {
        let connect = NSButton(title: "Connect", target: self, action: #selector(probeRow(_:)))
        connect.tag = probe
        connect.frame = NSRect(x: 0, y: y, width: 110, height: 26)
        connect.bezelStyle = .rounded
        extra.addSubview(connect)
        if showRemove {
            let cut = NSButton(title: "Remove", target: self, action: #selector(removeRow(_:)))
            cut.tag = remove
            cut.frame = NSRect(x: 118, y: y, width: 90, height: 26)
            cut.bezelStyle = .rounded
            extra.addSubview(cut)
        }
        return y + 34
    }

    @discardableResult
    func addButton(_ title: String, _ action: Selector, _ y: CGFloat) -> CGFloat {
        let button = NSButton(title: title, target: self, action: action)
        button.frame = NSRect(x: 0, y: y, width: 180, height: 26)
        button.bezelStyle = .rounded
        extra.addSubview(button)
        return y + 34
    }

    @objc func pickLink() {
        capture()
        render()
    }

    func toggle(_ key: String, _ title: String, _ on: Bool, _ y: CGFloat) {
        let box = NSButton(checkboxWithTitle: title, target: nil, action: nil)
        box.frame = NSRect(x: 0, y: y, width: 460, height: 22)
        box.state = on ? .on : .off
        toggles[key] = box
        extra.addSubview(box)
    }

    @discardableResult
    func field(_ key: String, _ placeholder: String, _ value: String, _ y: CGFloat, secure: Bool = false) -> CGFloat {
        let input: NSTextField = secure
            ? NSSecureTextField(frame: NSRect(x: 0, y: y, width: 480, height: 24))
            : NSTextField(frame: NSRect(x: 0, y: y, width: 480, height: 24))
        input.placeholderString = placeholder
        if !secure { input.stringValue = value }
        fields[key] = input
        extra.addSubview(input)
        return y + 32
    }

    struct Done {
        var out = ""
        var code: Int32 = 1
    }

    static func run(_ args: [String], env extra: [String: String] = [:]) -> Done {
        let task = Process()
        let script = paisteCommand()
        if script == "hailports" {
            task.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            task.arguments = ["hailports", "clip"] + args
        } else {
            task.executableURL = URL(fileURLWithPath: script)
            task.arguments = args
        }
        var env = ProcessInfo.processInfo.environment
        for (key, value) in extra { env[key] = value }
        task.environment = env
        let out = Pipe()
        let err = Pipe()
        task.standardOutput = out
        task.standardError = err
        do { try task.run() } catch { return Done() }
        task.waitUntilExit()
        _ = err.fileHandleForReading.readDataToEndOfFile()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        return Done(out: String(data: data, encoding: .utf8) ?? "", code: task.terminationStatus)
    }
}
