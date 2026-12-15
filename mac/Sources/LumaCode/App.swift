import SwiftUI
import AppKit
import WebKit
import Carbon
import UserNotifications

// The same brick, stone and ink as ui/app.css, following light and dark.
private func pair(_ light: Int, _ dark: Int) -> NSColor {
    NSColor(name: nil) { look in
        let v = look.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
        return NSColor(red: CGFloat(v >> 16 & 255) / 255, green: CGFloat(v >> 8 & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1)
    }
}
let terracotta = Color(nsColor: pair(0xA8432B, 0xE88D70))
let canvasNS = pair(0xF3F0E9, 0x1D1C1A)
let inkNS = pair(0x2A2825, 0xECE9E2)

@main
struct LumaCodeApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @ObservedObject var model = Model.shared

    var body: some Scene {
        MenuBarExtra {
            MenuContent(model: model)
        } label: {
            Image(systemName: model.pending.isEmpty ? "sparkle" : "sparkles")
        }
        .menuBarExtraStyle(.menu)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Task") { MainWindow.shared.newSession() }
                    .keyboardShortcut("n")
            }
            CommandGroup(after: .toolbar) {
                Button("Reload") { MainWindow.shared.reload() }
                    .keyboardShortcut("r")
            }
            CommandGroup(after: .windowArrangement) {
                Button("LumaCode Window") { MainWindow.shared.show() }
                    .keyboardShortcut("l", modifiers: [.command, .option])
            }
        }
    }
}

struct MenuContent: View {
    @ObservedObject var model: Model
    var body: some View {
        Text(model.up ? "\(model.busy) busy session\(model.busy == 1 ? "" : "s")" : "Daemon not running")
        Text("\(model.pending.count) pending approval\(model.pending.count == 1 ? "" : "s")")
        Divider()
        ForEach(model.pending.prefix(5)) { a in
            Menu("\(a.session ?? "?"): \(String((a.action ?? a.reason ?? a.id).prefix(50)))") {
                Button("Approve") { Task { await model.decide(a.id, approve: true) } }
                Button("Deny") { Task { await model.decide(a.id, approve: false) } }
            }
        }
        if !model.pending.isEmpty { Divider() }
        ForEach(model.loops) { l in
            Menu("Loop: \(l.name)") {
                Button("Show") { MainWindow.shared.openLoop(l.id) }
                Button("Stop") { Task { await Daemon.stopLoop(l.id) } }
            }
        }
        if !model.loops.isEmpty { Divider() }
        Button("Open LumaCode") { MainWindow.shared.show() }
        Button("Quit") { NSApp.terminate(nil) }.keyboardShortcut("q")
    }
}

@MainActor
final class Model: ObservableObject {
    static let shared = Model()
    @Published var up = false
    @Published var busy = 0
    @Published var pending: [Approval] = []
    @Published var loops: [LoopInfo] = []
    private var seen = Set<String>()
    private var status: [String: String] = [:]
    private var v = 0
    private var boot = ""

    /// Wait for news, take it in, wait again. The service answers when something changes.
    func listen() {
        Task {
            while true {
                if let p = await Daemon.pulse(since: v, boot: boot) {
                    take(p)
                } else {
                    v = 0
                    up = await Daemon.healthy()
                    if !up { pending = []; busy = 0; loops = []; updateBadge() }
                    try? await Task.sleep(for: .seconds(3))
                }
            }
        }
    }

    private func take(_ p: Pulse) {
        let first = boot.isEmpty
        up = true
        MainWindow.shared.checkToken()
        if p.all { status = [:] }
        for s in p.sessions { status[s.id] = s.status ?? "" }
        for id in p.gone { status[id] = nil }
        busy = status.values.filter { ["busy", "running", "working"].contains($0) }.count
        if let l = p.loops { loops = l.filter(\.live) }
        if let list = p.approvals {
            pending = list.sorted { ($0.created ?? "") > ($1.created ?? "") }
            for a in pending where seen.insert(a.id).inserted && !first { Notifier.post(a) }
        }
        for n in p.news where n.kind == "finished" { Notifier.post(n) }
        (v, boot) = (p.v, p.boot)
        updateBadge()
    }

    func decide(_ id: String, approve: Bool) async {
        await Daemon.decide(id, approve: approve)  // the list follows with the next news
    }

    func updateBadge() {
        NSApp.dockTile.badgeLabel = pending.isEmpty ? nil : String(pending.count)
    }
}

enum Notifier {
    static func setup(delegate: UNUserNotificationCenterDelegate) {
        let c = UNUserNotificationCenter.current()
        c.delegate = delegate
        let approve = UNNotificationAction(identifier: "APPROVE", title: "Approve", options: [])
        let deny = UNNotificationAction(identifier: "DENY", title: "Deny", options: [.destructive])
        c.setNotificationCategories([UNNotificationCategory(identifier: "APPROVAL", actions: [approve, deny],
                                                            intentIdentifiers: [], options: [])])
        if !UserDefaults.standard.bool(forKey: "askedNotify") {
            UserDefaults.standard.set(true, forKey: "askedNotify")
            c.requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
        }
    }

    static func post(_ a: Approval) {
        let content = UNMutableNotificationContent()
        content.title = "Approval needed"
        content.subtitle = a.title ?? ""
        content.body = String((a.action ?? a.reason ?? "").prefix(160))
        content.categoryIdentifier = "APPROVAL"
        content.userInfo = ["id": a.id, "session": a.session ?? ""]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: a.id, content: content, trigger: nil))
    }

    /// A task that took a while has ended, and you're in another app.
    static func post(_ n: News) {
        let failed = n.how == "failed"
        guard !NSApp.isActive, failed || (n.seconds ?? 0) >= 60 else { return }
        let content = UNMutableNotificationContent()
        content.title = n.title ?? "LumaCode"
        let line = n.line ?? ""
        content.body = failed ? "It stopped with an error. \(line)" : line.isEmpty ? "It's finished." : line
        content.sound = .default
        content.userInfo = ["session": n.session ?? ""]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "done-\(n.session ?? "")", content: content, trigger: nil))
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    private var hotKeyRef: EventHotKeyRef?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        Notifier.setup(delegate: self)
        registerHotKey()
        MainWindow.shared.show()
        Task { @MainActor in
            await MainWindow.shared.boot()
            Model.shared.listen()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        MainWindow.shared.show(); return true
    }

    /// Loops run in the background service, so quitting the app doesn't end them. Say so, and offer to stop them.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        Task { @MainActor in
            let live = await Daemon.liveLoops()
            guard !live.isEmpty else { return sender.reply(toApplicationShouldTerminate: true) }
            let a = NSAlert()
            a.messageText = live.count == 1 ? "\u{201C}\(live[0].name)\u{201D} is still running" : "\(live.count) loops are still running"
            a.informativeText = "It can carry on in the background while LumaCode is closed. Open LumaCode again to see how it's doing."
            a.addButton(withTitle: "Keep Running and Quit")
            a.addButton(withTitle: live.count == 1 ? "Stop Loop and Quit" : "Stop Loops and Quit")
            a.addButton(withTitle: "Cancel")
            NSApp.activate(ignoringOtherApps: true)
            switch a.runModal() {
            case .alertFirstButtonReturn: sender.reply(toApplicationShouldTerminate: true)
            case .alertSecondButtonReturn:
                for l in live { await Daemon.stopLoop(l.id) }
                sender.reply(toApplicationShouldTerminate: true)
            default: sender.reply(toApplicationShouldTerminate: false)
            }
        }
        return .terminateLater
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        let id = info["id"] as? String, chat = info["session"] as? String ?? ""
        let act = response.actionIdentifier
        Task { @MainActor in
            if let id, act == "APPROVE" || act == "DENY" {
                await Model.shared.decide(id, approve: act == "APPROVE")
            } else if chat.isEmpty {
                MainWindow.shared.show()
            } else {
                MainWindow.shared.openLoop("run-" + chat)
            }
            done()
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound])
    }

    private func registerHotKey() {
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in
            DispatchQueue.main.async { MainWindow.shared.show() }
            return noErr
        }, 1, &spec, nil, nil)
        let id = EventHotKeyID(signature: OSType(0x4C554D41), id: 1) // 'LUMA'
        RegisterEventHotKey(UInt32(kVK_ANSI_L), UInt32(cmdKey | optionKey), id, GetApplicationEventTarget(), 0, &hotKeyRef)
    }
}
