import SwiftUI
import AppKit
import WebKit
import Carbon
import UserNotifications

let terracotta = Color(red: 0xC2/255, green: 0x62/255, blue: 0x3F/255)
let canvasNS = NSColor(red: 0xF7/255, green: 0xF3/255, blue: 0xEC/255, alpha: 1)
let inkNS = NSColor(red: 0x2B/255, green: 0x26/255, blue: 0x22/255, alpha: 1)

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
                Button("New Session") { MainWindow.shared.newSession() }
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
    private var seen = Set<String>()
    private var first = true
    private var timer: Timer?

    func startPolling() {
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { _ in
            Task { @MainActor in await Model.shared.poll() }
        }
        Task { await poll() }
    }

    func poll() async {
        up = await Daemon.healthy()
        guard up else { pending = []; busy = 0; updateBadge(); return }
        MainWindow.shared.checkToken()
        if let s = await Daemon.get("sessions", as: [SessionInfo].self) {
            busy = s.filter { ["busy", "running", "working"].contains($0.status ?? "") }.count
        }
        let list = await Daemon.get("approvals?status=pending", as: [Approval].self) ?? []
        pending = list.filter { ($0.status ?? "pending") == "pending" }
            .sorted { ($0.created ?? "") > ($1.created ?? "") }
        for a in pending where !seen.contains(a.id) {
            seen.insert(a.id)
            if !first { Notifier.post(a) }
        }
        first = false
        updateBadge()
    }

    func decide(_ id: String, approve: Bool) async {
        await Daemon.decide(id, approve: approve)
        await poll()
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
        content.body = "\(a.session ?? ""): \(String((a.action ?? a.reason ?? "").prefix(160)))"
        content.categoryIdentifier = "APPROVAL"
        content.userInfo = ["id": a.id]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: a.id, content: content, trigger: nil))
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
            Model.shared.startPolling()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        MainWindow.shared.show(); return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let id = response.notification.request.content.userInfo["id"] as? String
        let act = response.actionIdentifier
        Task { @MainActor in
            if let id, act == "APPROVE" || act == "DENY" {
                await Model.shared.decide(id, approve: act == "APPROVE")
            } else {
                MainWindow.shared.show()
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
