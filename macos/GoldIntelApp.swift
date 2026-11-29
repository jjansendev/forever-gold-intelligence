// Gold Intel — native macOS window for the dashboard (AppKit + WebKit, no browser needed).
// Built by macos/install.command with:  swiftc -O GoldIntelApp.swift -o GoldIntel
// The background service (LaunchAgent com.goldintel.server) serves http://127.0.0.1:8765;
// this app starts/restarts it when needed and shows the dashboard in its own window.

import Cocoa
import WebKit

let dashboardURL = URL(string: "http://127.0.0.1:8765/")!
let healthURL = URL(string: "http://127.0.0.1:8765/healthz")!

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var loadedDashboard = false
    var attempts = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()             // keeps dashboard filters/settings between launches
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.setValue(false, forKey: "drawsBackground") // no white flash; page paints its own dark background

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 920),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Gold Intel"
        window.minSize = NSSize(width: 900, height: 600)
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(calibratedRed: 0.05, green: 0.06, blue: 0.075, alpha: 1)
        window.contentView = webView
        window.center()
        window.setFrameAutosaveName("GoldIntelMainWindow") // remembers size and position
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        showStatus("Starting Gold Intel…")
        // GB-119: the prelaunch script may restart the service (kickstart -k); wait for it (up to
        // 30 s) before polling /healthz, so the page never loads from the old service it then stops
        runPrelaunch { [weak self] in self?.waitForServer() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    // MARK: service startup

    /// Runs the bundled prelaunch script (starts/restarts the service, offers addon updates).
    func runPrelaunch(then done: @escaping () -> Void) {
        var finished = false
        let finish = {                       // called on the main queue only: runs `done` once
            if finished { return }
            finished = true
            done()
        }
        guard let script = Bundle.main.path(forResource: "prelaunch", ofType: "sh") else { finish(); return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [script, "--prepare"]
        p.terminationHandler = { _ in DispatchQueue.main.async { finish() } }
        do { try p.run() } catch { finish(); return }
        // the script can wait for an answer (addon update dialog): don't hold the window for it
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { finish() }
    }

    func waitForServer() {
        attempts += 1
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 2
        URLSession.shared.dataTask(with: req) { [weak self] data, _, _ in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let d = data, String(decoding: d, as: UTF8.self).contains("\"ok\"") {
                    self.loadedDashboard = true
                    self.webView.load(URLRequest(url: dashboardURL))
                } else if self.attempts < 60 {
                    if self.attempts == 12 { self.showStatus("Still starting… (first launch after an update can take a few seconds)") }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForServer() }
                } else {
                    self.showStatus("Gold Intel's service didn't start.<br>Details: ~/Library/Logs/GoldIntel/server.log<br><br>"
                                    + "Try quitting and reopening the app, or run macos/install.command again.")
                }
            }
        }.resume()
    }

    func showStatus(_ html: String) {
        let page = """
        <html><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
        background:#0d0f13;color:#8a93a6;font:14px -apple-system,system-ui;text-align:center;line-height:1.6">
        <div><div style="font-size:20px;color:#d4af37;margin-bottom:10px">Gold Intel</div>\(html)</div></body></html>
        """
        webView.loadHTMLString(page, baseURL: nil)
    }

    // MARK: navigation — keep the app on the dashboard; open other links in the default browser

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host,
           host != "127.0.0.1", host != "localhost", url.scheme == "http" || url.scheme == "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { retryLater() }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { retryLater() }

    func retryLater() {
        guard loadedDashboard else { return }
        loadedDashboard = false
        attempts = 0
        showStatus("Reconnecting…")
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.waitForServer() }
    }

    // links with target=_blank
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    // MARK: JavaScript dialogs and file pickers (WebKit needs native implementations)

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.addButton(withTitle: "OK")
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String,
                 defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = field
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.beginSheetModal(for: window) { r in completionHandler(r == .OK ? panel.urls : nil) }
    }

    // MARK: menu

    @objc func reload(_ sender: Any?) {
        if loadedDashboard { webView.reload() } else { attempts = 0; waitForServer() }
    }
    @objc func goHome(_ sender: Any?) { webView.load(URLRequest(url: dashboardURL)) }
    @objc func goBack(_ sender: Any?) { webView.goBack() }
    @objc func goForward(_ sender: Any?) { webView.goForward() }
    @objc func openInBrowser(_ sender: Any?) { NSWorkspace.shared.open(webView.url ?? dashboardURL) }
    @objc func openLogs(_ sender: Any?) {
        let log = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/GoldIntel/server.log")
        NSWorkspace.shared.open(log)
    }
    @objc func zoomIn(_ sender: Any?) { webView.pageZoom = min(webView.pageZoom + 0.1, 2.0) }
    @objc func zoomOut(_ sender: Any?) { webView.pageZoom = max(webView.pageZoom - 0.1, 0.6) }
    @objc func zoomReset(_ sender: Any?) { webView.pageZoom = 1.0 }

    func buildMenu() {
        let main = NSMenu()

        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Gold Intel", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Gold Intel", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Gold Intel", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        // Edit menu: required for copy/paste/select-all in text fields
        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let viewItem = NSMenuItem(); main.addItem(viewItem)
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(reload(_:)), keyEquivalent: "r")
        view.addItem(withTitle: "Overview", action: #selector(goHome(_:)), keyEquivalent: "1")
        view.addItem(withTitle: "Back", action: #selector(goBack(_:)), keyEquivalent: "[")
        view.addItem(withTitle: "Forward", action: #selector(goForward(_:)), keyEquivalent: "]")
        view.addItem(.separator())
        view.addItem(withTitle: "Zoom In", action: #selector(zoomIn(_:)), keyEquivalent: "+")
        view.addItem(withTitle: "Zoom Out", action: #selector(zoomOut(_:)), keyEquivalent: "-")
        view.addItem(withTitle: "Actual Size", action: #selector(zoomReset(_:)), keyEquivalent: "0")
        view.addItem(.separator())
        view.addItem(withTitle: "Open in Browser", action: #selector(openInBrowser(_:)), keyEquivalent: "")
        view.addItem(withTitle: "Show Service Log", action: #selector(openLogs(_:)), keyEquivalent: "")
        viewItem.submenu = view

        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.windowsMenu = win

        for item in view.items { item.target = self }
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
