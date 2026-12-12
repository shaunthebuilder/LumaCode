import AppKit
import WebKit

@MainActor
final class MainWindow: NSObject, WKNavigationDelegate, WKUIDelegate {
    static let shared = MainWindow()

    private var window: NSWindow!
    private var web: WKWebView!
    private var overlay: NSView!
    private var overlayLabel: NSTextField!
    private var loadedToken: String?
    var webView: WKWebView { web }
    var webWindow: NSWindow? { window }

    override init() {
        super.init()
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        cfg.userContentController.add(WeakScriptHandler(self), name: "luma")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "LumaCode"
        window.minSize = NSSize(width: 900, height: 600)
        window.isReleasedWhenClosed = false
        window.backgroundColor = canvasNS
        window.center()
        window.setFrameAutosaveName("LumaCodeMain")

        let container = NSView()
        web.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(web)

        overlay = NSView()
        overlay.wantsLayer = true
        NSApp.effectiveAppearance.performAsCurrentDrawingAppearance { overlay.layer?.backgroundColor = canvasNS.cgColor }
        overlay.translatesAutoresizingMaskIntoConstraints = false
        overlayLabel = NSTextField(wrappingLabelWithString: "Starting LumaCode...")
        overlayLabel.font = NSFont(name: "Georgia", size: 20) ?? .systemFont(ofSize: 20)
        overlayLabel.textColor = inkNS
        overlayLabel.alignment = .center
        overlayLabel.translatesAutoresizingMaskIntoConstraints = false
        overlay.addSubview(overlayLabel)
        container.addSubview(overlay)

        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            web.topAnchor.constraint(equalTo: container.topAnchor),
            web.bottomAnchor.constraint(equalTo: container.bottomAnchor),
            overlay.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            overlay.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            overlay.topAnchor.constraint(equalTo: container.topAnchor),
            overlay.bottomAnchor.constraint(equalTo: container.bottomAnchor),
            overlayLabel.centerXAnchor.constraint(equalTo: overlay.centerXAnchor),
            overlayLabel.centerYAnchor.constraint(equalTo: overlay.centerYAnchor),
            overlayLabel.widthAnchor.constraint(lessThanOrEqualToConstant: 520),
        ])
        window.contentView = container
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }

    func boot() async {
        if await Daemon.healthy() { return load() }
        guard Daemon.lumaPath() != nil else {
            return showMessage("Start LumaCode once from Terminal with bin/luma daemon start\n\nAfter that, this app can start it for you.")
        }
        showMessage("Starting LumaCode...")
        if await Daemon.start() { load() }
        else { showMessage("LumaCode did not start. Try bin/luma daemon start in Terminal, then press Cmd+R.") }
    }

    private func showMessage(_ s: String) {
        overlayLabel.stringValue = s
        overlay.isHidden = false
    }

    func load() {
        loadedToken = Daemon.token()
        var s = "http://127.0.0.1:7788/ui"
        if let t = loadedToken { s += "#token=" + t }
        overlay.isHidden = true
        web.load(URLRequest(url: URL(string: s)!))
    }

    /// Reload if the daemon restarted with a different token, or if the UI never loaded.
    func checkToken() {
        if !overlay.isHidden || Daemon.token() != loadedToken { load() }
    }

    func reload() {
        // load() only changes the #token fragment, which WebKit treats as a jump within the page, not a reload;
        // the page keeps its token in sessionStorage, so a real reload stays signed in and picks up new UI files.
        if web.url == nil || !overlay.isHidden { Task { await boot() } } else { web.reloadFromOrigin() }
    }

    func newSession() {
        show()
        web.evaluateJavaScript("window.lumaNewSession && window.lumaNewSession()", completionHandler: nil)
    }

    private func isInternal(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased() else { return true }
        if scheme != "http" && scheme != "https" { return true }
        let host = url.host?.lowercased() ?? ""
        return (host == "127.0.0.1" || host == "localhost") && (url.port == 7788 || url.port == 7789)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.allow) }
        let isMain = action.targetFrame?.isMainFrame ?? true
        if isInternal(url) || (!isMain && action.navigationType == .other && isInternal(url)) {
            return decisionHandler(.allow)
        }
        if !isMain && action.navigationType == .other { return decisionHandler(.allow) } // subresource frames
        NSWorkspace.shared.open(url)
        decisionHandler(.cancel)
    }

    // target=_blank / window.open
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url {
            if isInternal(url) { webView.load(action.request) } else { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    // Without these three, WebKit answers every confirm() with "no" and never shows it, so a button behind one looks dead.
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor () -> Void) {
        let a = NSAlert()
        a.messageText = message
        present(a) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        present(a) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor (String?) -> Void) {
        let a = NSAlert()
        a.messageText = prompt
        let f = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        f.stringValue = defaultText ?? ""
        a.accessoryView = f
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        present(a) { completionHandler($0 == .alertFirstButtonReturn ? f.stringValue : nil) }
    }

    // The clip. Without this, WebKit drops the click on a file input and shows nothing.
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.prompt = "Attach"
        panel.message = parameters.allowsMultipleSelection ? "Choose one or more files to attach" : "Choose a file to attach"
        let done: (NSApplication.ModalResponse) -> Void = { r in MainActor.assumeIsolated { completionHandler(r == .OK ? panel.urls : nil) } }
        if let w = webWindow, w.isVisible { panel.beginSheetModal(for: w, completionHandler: done) } else { done(panel.runModal()) }
    }

    private func present(_ a: NSAlert, _ done: @escaping @MainActor (NSApplication.ModalResponse) -> Void) {
        if let w = webWindow, w.isVisible {
            a.beginSheetModal(for: w) { r in MainActor.assumeIsolated { done(r) } }
        } else {
            done(a.runModal())
        }
    }

    func openLoop(_ id: String) {
        show()
        guard let data = try? JSONSerialization.data(withJSONObject: [id]), let s = String(data: data, encoding: .utf8) else { return }
        web.evaluateJavaScript("window.lumaOpenLoop && window.lumaOpenLoop(\(s)[0])", completionHandler: nil)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {}
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showMessage("Waiting for LumaCode...")
    }
}


/// Forwards script messages to a weakly held target, so the content controller doesn't retain MainWindow.
final class WeakScriptHandler: NSObject, WKScriptMessageHandler {
    weak var target: MainWindow?
    init(_ target: MainWindow) { self.target = target }
    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        let body = message.body
        MainActor.assumeIsolated { target?.handleScriptMessage(body) }
    }
}

extension MainWindow {
    func handleScriptMessage(_ body: Any) {
        guard let d = body as? [String: Any], d["type"] as? String == "pickFolder" else { return }
        pickFolder()
    }

    private func pickFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = "Use folder"
        panel.message = "Choose a folder for this task, or make a new one"
        let home = FileManager.default.homeDirectoryForCurrentUser
        let luma = home.appendingPathComponent("LumaCode")
        var isDir: ObjCBool = false
        panel.directoryURL = FileManager.default.fileExists(atPath: luma.path, isDirectory: &isDir) && isDir.boolValue ? luma : home
        let done: (NSApplication.ModalResponse) -> Void = { [weak self] resp in
            var arg = "null"
            if resp == .OK, let url = panel.url,
               let data = try? JSONSerialization.data(withJSONObject: [url.path]),
               let s = String(data: data, encoding: .utf8) {
                arg = String(s.dropFirst().dropLast())
            }
            self?.webView.evaluateJavaScript("window.lumaFolderPicked && window.lumaFolderPicked(\(arg))", completionHandler: nil)
        }
        if let w = webWindow, w.isVisible {
            panel.beginSheetModal(for: w, completionHandler: done)
        } else {
            panel.begin(completionHandler: done)
        }
    }
}
