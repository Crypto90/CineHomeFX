// The Mac window around the program. It starts Python, shows the program's page and switches everything off when it closes.
// Built by app/build_macos.py.
import Cocoa
import UniformTypeIdentifiers
@preconcurrency import WebKit

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandlerWithReply {
    let ground = NSColor(red: 0.094, green: 0.082, blue: 0.071, alpha: 1)
    var window: NSWindow!
    var page: WKWebView!
    var child: Process?
    var lifeline: Pipe?                       // while this is open, the program runs; when it closes, for whatever reason, the program switches everything off
    var said = ""                             // the last things Python reported, for the error page
    var live = false, quitting = false

    // MARK: start

    func applicationDidFinishLaunching(_ note: Notification) {
        NSApp.mainMenu = menu()
        let settings = WKWebViewConfiguration()
        settings.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "cinehomefx")
        page = WKWebView(frame: .zero, configuration: settings)
        page.navigationDelegate = self
        page.uiDelegate = self
        page.underPageBackgroundColor = ground
        page.setValue(false, forKey: "drawsBackground")
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1360, height: 880), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "CineHomeFX"
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = ground
        window.minSize = NSSize(width: 420, height: 480)
        window.contentView = page
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.center()
        window.setFrameAutosaveName("main")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        DispatchQueue.global(qos: .userInitiated).async { self.launch() }
    }

    /// The program's code: the project folder this app lies in, otherwise the copy inside the app.
    func code() -> URL {
        let beside = Bundle.main.bundleURL.deletingLastPathComponent()
        let there = { (p: String) in FileManager.default.fileExists(atPath: beside.appendingPathComponent(p).path) }
        return there("cinehomefx/program.py") && there("setup.example.json") ? beside : Bundle.main.resourceURL!.appendingPathComponent("program")
    }

    func python(_ code: URL) -> String? {
        let built = Bundle.main.object(forInfoDictionaryKey: "CineHomeFXPython") as? String ?? ""
        var options = [Bundle.main.resourceURL!.appendingPathComponent("python/bin/python3").path, code.appendingPathComponent(".venv/bin/python3").path, built,
                       "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"]
        if FileManager.default.fileExists(atPath: "/Library/Developer/CommandLineTools/usr/bin/python3") { options.append("/usr/bin/python3") }
        return options.first { path in
            guard FileManager.default.isExecutableFile(atPath: path) else { return false }
            let test = Process()
            test.executableURL = URL(fileURLWithPath: path)
            test.arguments = ["-c", "import sys, numpy; sys.exit(sys.version_info < (3, 10))"]
            test.standardOutput = FileHandle.nullDevice
            test.standardError = FileHandle.nullDevice
            guard (try? test.run()) != nil else { return false }
            test.waitUntilExit()
            return test.terminationStatus == 0
        }
    }

    func launch() {
        let code = code()
        guard let python = python(code) else {
            return fail("Python is missing", "CineHomeFX needs Python 3.10 or newer with the package numpy. Install Python from python.org, add numpy, then open CineHomeFX again.")
        }
        let child = Process(), life = Pipe(), out = Pipe(), err = Pipe()
        child.executableURL = URL(fileURLWithPath: python)
        child.arguments = ["-m", "cinehomefx", "app", "--window", "host"]
        child.currentDirectoryURL = code
        var surroundings = ProcessInfo.processInfo.environment
        surroundings["PYTHONPATH"] = code.path
        surroundings["PYTHONDONTWRITEBYTECODE"] = "1"      // nothing may change inside a signed app
        surroundings["PYTHONUTF8"] = "1"
        child.environment = surroundings
        child.standardInput = life
        child.standardOutput = out
        child.standardError = err
        var heard = ""
        out.fileHandleForReading.readabilityHandler = { [weak self] file in
            let data = file.availableData
            guard !data.isEmpty else { file.readabilityHandler = nil; return }
            heard += String(decoding: data, as: UTF8.self)
            for line in heard.split(separator: "\n", omittingEmptySubsequences: false).dropLast() where line.hasPrefix("READY ") {
                if let url = URL(string: String(line.dropFirst(6))) { DispatchQueue.main.async { _ = self?.page.load(URLRequest(url: url)) } }
            }
            if let last = heard.lastIndex(of: "\n") { heard = String(heard[heard.index(after: last)...]) }
        }
        err.fileHandleForReading.readabilityHandler = { [weak self] file in
            let data = file.availableData
            guard !data.isEmpty else { file.readabilityHandler = nil; return }
            let text = String(decoding: data, as: UTF8.self)
            DispatchQueue.main.async { if let self { self.said = String((self.said + text).suffix(3000)) } }
        }
        child.terminationHandler = { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                guard let self else { return }
                self.live = false
                if self.quitting { NSApp.reply(toApplicationShouldTerminate: true) } else if child.terminationStatus == 0 { NSApp.terminate(nil) } else {
                    self.fail("The program stopped", self.said.isEmpty ? "It gave no reason." : self.said)
                }
            }
        }
        do { try child.run() } catch { return fail("The program could not be started", error.localizedDescription) }
        DispatchQueue.main.async { self.child = child; self.lifeline = life }
    }

    func fail(_ title: String, _ text: String) {
        let safe = { (s: String) in s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;") }
        DispatchQueue.main.async {
            self.page.loadHTMLString("""
                <meta charset=utf-8><style>body{background:#181512;color:#f2e9dd;font:16px/1.5 -apple-system;max-width:46em;margin:12vh auto;padding:0 2em}
                pre{white-space:pre-wrap;color:#b5a999;font:13px/1.5 ui-monospace,Menlo;user-select:text}</style><h1>\(safe(title))</h1><pre>\(safe(text))</pre>
                """, baseURL: nil)
        }
    }

    // MARK: end

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting { return .terminateLater }
        guard let child, child.isRunning else { return .terminateNow }
        if live {
            let question = NSAlert()
            question.messageText = "Stop the effects and quit?"
            question.informativeText = "The devices are following the film. They are switched off or set back before the program closes."
            question.addButton(withTitle: "Stop and quit")
            question.addButton(withTitle: "Keep running")
            guard question.runModal() == .alertFirstButtonReturn else { return .terminateCancel }
        }
        quitting = true
        window.orderOut(nil)
        try? lifeline?.fileHandleForWriting.close()
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { if child.isRunning { child.terminate() } }
        return .terminateLater
    }

    // MARK: what the page asks for

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.host == "127.0.0.1", let asked = message.body as? [String: Any] else { return replyHandler(nil, "refused") }
        if asked["ask"] as? String == "file" {
            let choice = NSOpenPanel()
            choice.canChooseDirectories = false
            choice.allowedContentTypes = [.movie] + ["mkv", "mp4", "m4v", "mov", "avi", "ts", "m2ts", "webm", "wmv", "mpg", "json"].compactMap { UTType(filenameExtension: $0) }
            choice.message = "Choose a film or a finished effect file (.fx.json)"
            choice.beginSheetModal(for: window) { answer in replyHandler(answer == .OK ? choice.url?.path as Any? : nil, nil) }
            return
        }
        live = asked["running"] as? Bool == true && asked["live"] as? Bool == true
        window.isDocumentEdited = live                     // the dot in the close button
        replyHandler(nil, nil)
    }

    /// Other websites open in the browser, never in this window.
    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, ["http", "https"].contains(url.scheme ?? ""), url.host != "127.0.0.1" else { return decisionHandler(.allow) }
        NSWorkspace.shared.open(url)
        decisionHandler(.cancel)
    }

    func webView(_ view: WKWebView, createWebViewWith settings: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url, ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
        return nil
    }

    func webViewWebContentProcessDidTerminate(_ view: WKWebView) { view.reload() }

    // MARK: menu. Without it, copy and paste would not work in the text fields.

    func menu() -> NSMenu {
        func part(_ title: String, _ items: [NSMenuItem]) -> NSMenuItem {
            let top = NSMenuItem(), menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            top.submenu = menu
            return top
        }
        let main = NSMenu()
        main.addItem(part("CineHomeFX", [
            NSMenuItem(title: "About CineHomeFX", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: ""), .separator(),
            NSMenuItem(title: "Hide CineHomeFX", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"),
            NSMenuItem(title: "Quit CineHomeFX", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")]))
        main.addItem(part("Edit", [
            NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z"), NSMenuItem(title: "Redo", action: Selector(("redo:")), keyEquivalent: "Z"), .separator(),
            NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"), NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"),
            NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"), NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")]))
        let view = part("View", [NSMenuItem(title: "Reload", action: #selector(WKWebView.reload(_:)), keyEquivalent: "r"),
                                 NSMenuItem(title: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")])
        view.submenu!.items.last!.keyEquivalentModifierMask = [.command, .control]
        main.addItem(view)
        let windows = part("Window", [NSMenuItem(title: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"),
                                      NSMenuItem(title: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")])
        main.addItem(windows)
        return main
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
