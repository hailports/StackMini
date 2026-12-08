import Foundation

// What launch shows. Pure logic, no AppKit, so tests compile it alone
// (contrib/clip/tests/setupgate/main.swift). A user who is already set up never gets the
// onboarding pages again just because an update dropped a privacy grant.

enum SetupStep: Equatable {
    case nothing   // set up and trusted
    case reenable  // set up, but Accessibility (or a Screen Recording grant they had) is gone
    case full      // never set up: the whole onboarding
}

enum SetupGate {
    /// Set up = route.yaml has at least one model, or a license key is saved.
    static func decide(routeHasModel: Bool, licensePresent: Bool, axTrusted: Bool,
                       screenWasGranted: Bool = false, screenGranted: Bool = true) -> SetupStep {
        guard routeHasModel || licensePresent else { return .full }
        if !axTrusted { return .reenable }
        if screenWasGranted && !screenGranted { return .reenable }
        return .nothing
    }

    /// True when the route text has a `models:` block with at least one entry.
    /// Matches the writer in hailports/config.py (two-space indents, empty map = bare `models:`).
    static func routeHasModel(_ text: String) -> Bool {
        let lines = text.components(separatedBy: "\n")
        var inside: Int? = nil
        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty || trimmed.hasPrefix("#") { continue }
            let indent = line.prefix { $0 == " " }.count
            if let depth = inside {
                if indent > depth, trimmed.hasSuffix(":") || trimmed.contains(": ") { return true }
                if indent <= depth { inside = nil }
            }
            if inside == nil, trimmed == "models:" { inside = indent }
        }
        return false
    }

    static func routeHasModel(atPath path: String) -> Bool {
        guard let text = try? String(contentsOfFile: path, encoding: .utf8) else { return false }
        return routeHasModel(text)
    }
}

/// Global draft shortcut. Control-Option-P, not Command: Command-letter is Spotlight, screenshots,
/// and the shortcuts almost every Mac app already uses. The menu-bar click stays.
enum DraftHotkey {
    static let label = "Control-Option-P"
    static let keyCode: UInt32 = 0x23 // kVK_ANSI_P
    static let carbonModifiers: UInt32 = 0x1000 | 0x0800 // controlKey | optionKey
    static let usesCommand = false
    static let usesShift = false
}

struct ExplainedPermission: Equatable {
    var name: String
    var why: String
}

struct SetupSource: Equatable {
    var id: String
    var title: String
    var detail: String
    var onByDefault: Bool
}

/// First launch, before any permission prompt or system scan. Copy lives here so tests can
/// check it without AppKit. The window in Onboard.swift renders these strings.
enum FirstRun {
    static let permissions: [ExplainedPermission] = [
        ExplainedPermission(
            name: "Documents",
            why: "Only if you check Notes. Setup then looks in Documents for an Obsidian vault. It does not read your other documents, and it does not upload them."
        ),
        ExplainedPermission(
            name: "Screen Recording",
            why: "Outlook, Slack, Zoom, and web pages often do not share their text. If Accessibility cannot read the window, paisty may take a screenshot of the window you clicked and read the text on this Mac. The text used for the draft goes to the model you chose. If you use paisty's starter AI, that text goes to paisty's server and is not stored. paisty does not keep a screen recording."
        ),
        ExplainedPermission(
            name: "Accessibility",
            why: "So a click or Control-Option-P can paste the draft into the reply box. Until you turn it on, the draft is copied and you paste it yourself. You can try that before turning Accessibility on."
        ),
    ]

    static let sources: [SetupSource] = [
        SetupSource(
            id: "mail",
            title: "Mail",
            detail: "Look for Mail, Outlook, or Spark. A draft reads the message already open in the window. paisty does not sign in and does not keep your mail.",
            onByDefault: true
        ),
        SetupSource(
            id: "chat",
            title: "Chat",
            detail: "Look for Slack, Teams, Zoom, or Messages. A draft reads the open chat. paisty does not send the chat.",
            onByDefault: true
        ),
        SetupSource(
            id: "notes",
            title: "Notes and Obsidian",
            detail: "Look for an Obsidian vault, including one in Documents. This is the choice that asks macOS for Documents access. Leave it off and Documents is not read.",
            onByDefault: false
        ),
        SetupSource(
            id: "calendar",
            title: "Calendar folder",
            detail: "A calendar folder you pick later. paisty does not sign into Calendar and does not send invites.",
            onByDefault: false
        ),
        SetupSource(
            id: "ai",
            title: "AI already on this Mac",
            detail: "Look for Claude, Codex, Cursor, Grok, a local model server, or a saved API key. This does not read your mail.",
            onByDefault: true
        ),
    ]

    static var defaultOn: Set<String> {
        Set(sources.filter { $0.onByDefault }.map { $0.id })
    }

    /// A person who already has a model or a license never sees this screen again.
    static func needsExplanation(configured: Bool, passed: Bool) -> Bool {
        !configured && !passed
    }

    /// Existing setups can scan as they do today. A new install scans only after this screen.
    static func mayScan(configured: Bool, passed: Bool) -> Bool {
        configured || passed
    }

    static func readsDocuments(_ chosen: Set<String>) -> Bool {
        chosen.contains("notes")
    }

    /// Stable order, only the ids this screen offers. Empty when nothing is checked.
    static func sourceList(_ chosen: Set<String>) -> String {
        sources.map { $0.id }.filter { chosen.contains($0) }.joined(separator: ",")
    }
}
