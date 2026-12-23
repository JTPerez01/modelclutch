import AppKit
import SwiftUI

struct ModelOption: Decodable {
    let id: String
    let name: String
    let available: Bool
    let path: String?
    let context: Int
    let max_context: Int?
}

struct RuntimeOption: Decodable {
    let id: String
    let name: String
    let models: [ModelOption]
}

struct Selection: Equatable {
    let runtime: String
    let model: String
    let context: Int
}

struct CatalogRefresh: Decodable {
    let changes: [String]
}

struct StackStatus: Decodable {
    let model: String?
    let model_id: String?
    let runtime_id: String?
    let runtimes: [RuntimeOption]?
    let context: Int?

    var selection: Selection? {
        guard let runtime_id, let model_id, let context else { return nil }
        return Selection(runtime: runtime_id, model: model_id, context: context)
    }
    let model_busy: Bool?
    let stop_blocker: String?
    let stop_confirmation_pid: Int?
    let warnings: [String]?
    let pid: Int?
    let speed: SpeedSample?
    let requests_active: Int?
    let requests_waiting: Int?
    let ttft_ms: Double?
    let pressure: String?
    let base_url: String?
    let chain: [String: Int?]?
    let model_gib: Double?
    let model_cpu: String?
    let gateway: String?
    let telegram: String?
    let dashboard: String?
    let enabled: Bool?
}

struct SpeedSample: Decodable {
    let tokens: Double
    let prefill: Double?
    var decode_seconds: Double? = nil
    var time: TimeInterval = ProcessInfo.processInfo.systemUptime
    enum CodingKeys: String, CodingKey { case tokens, prefill, decode_seconds }
}

struct PromptSpeed {
    private var previous: SpeedSample?
    private var start: SpeedSample?
    private var last: (decode: Double, prefill: Double?, measured: Bool)?
    mutating func record(_ sample: SpeedSample?) {
        defer { previous = sample }
        guard let sample, let previous, sample.time > previous.time,
              sample.time - previous.time < 12, sample.tokens >= previous.tokens else {
            start = nil
            last = nil
            return
        }
        if let seconds = sample.decode_seconds, let old = previous.decode_seconds, seconds < old {
            start = nil
            last = nil
        } else if sample.tokens > previous.tokens {
            if start == nil { start = previous }
        } else if let start {
            // The flat interval confirms completion but isn't part of the burst.
            var duration = previous.time - start.time
            var measured = false
            if let end = previous.decode_seconds, let begin = start.decode_seconds, end > begin {
                duration = end - begin
                measured = true
            }
            let decode = (previous.tokens - start.tokens) / duration
            last = decode.isFinite ? (decode, previous.prefill, measured) : nil
            self.start = nil
        }
    }

    var title: String {
        guard start == nil, let last else { return "" }
        return last.decode < 1 ? "<1 t/s" : String(format: last.measured ? "%.0f t/s" : "~%.0f t/s", last.decode)
    }

    var detail: String {
        if start != nil { return "Generating…" }
        guard let last else { return "Throughput · Waiting for activity" }
        let prefix = last.measured ? "Engine time · " : "Last burst · ~"
        var text = prefix + String(format: "%.1f tok/s decode", last.decode)
        if let prefill = last.prefill {
            text += " · \(prefill.formatted(.number.precision(.fractionLength(0)))) tok/s prefill"
        }
        return text
    }
}

final class ModelClutchMenu: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let menu = NSMenu()
    private let summary = NSMenuItem()
    private let model = NSMenuItem()
    private let speedRow = NSMenuItem()
    private var speed = PromptSpeed()
    private let liveContext = NSMenuItem()
    private let estimate = NSMenuItem()
    private var estimatePath: String?
    private var estimateFile: ModelInfo?
    private var estimateTime: TimeInterval = 0
    private let activity = NSMenuItem()
    private let endpoint = NSMenuItem()
    private let identifier = NSMenuItem()
    private let gateway = NSMenuItem()
    private let dashboard = NSMenuItem()
    private let notice = NSMenuItem()
    private let toggle = NSMenuItem()
    private let openDashboard = NSMenuItem()
    private let runtimeRow = NSMenuItem(title: "Runtime", action: nil, keyEquivalent: "")
    private let modelRow = NSMenuItem(title: "Model", action: nil, keyEquivalent: "")
    private let runtimeMenu = NSMenu()
    private let modelMenu = NSMenu()
    private let contextRow = NSMenuItem(title: "Context", action: nil, keyEquivalent: "")
    private let contextMenu = NSMenu()
    private var contextValues: [Int] = []
    private let restart = NSButton(title: "Apply & Restart", target: nil, action: nil)
    private var draft: Selection?
    private var menuRuntimeIDs: [String] = []
    private var menuModels: [String] = []
    private var current: StackStatus?
    private var timer: Timer?
    private var pending = false
    private var transition: String?
    private var lastError: String?
    private var statusError: String?
    private var setupWindow: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        menu.autoenablesItems = false
        menu.delegate = self
        for row in [summary, model, liveContext, activity, speedRow, gateway, dashboard] {
            row.isEnabled = false
            menu.addItem(row)
        }
        configure(endpoint, title: "Copy API URL", action: #selector(copyValue(_:)))
        configure(identifier, title: "Copy Model ID", action: #selector(copyValue(_:)))
        menu.addItem(.separator())
        addSelectors()
        menu.addItem(.separator())
        configure(toggle, title: "Start Model", action: #selector(toggled))
        configure(openDashboard, title: "Open Hermes Dashboard", action: #selector(showDashboard))
        notice.isEnabled = false
        menu.addItem(notice)
        menu.addItem(.separator())
        configure(NSMenuItem(), title: "Set Up Models…", action: #selector(showSetup))
        configure(NSMenuItem(), title: "Edit Catalog…", action: #selector(editCatalog))
        let quit = NSMenuItem(title: "Quit ModelClutch", action: #selector(quitApp), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)
        item.menu = menu
        render()
        if CommandLine.arguments.contains("--open-dashboard") {
            showDashboard()
        } else {
            refresh()
        }
        if CommandLine.arguments.contains("--setup") { showSetup() }
        syncContextCeilings(retries: 1)
        let timer = Timer(timeInterval: 5, repeats: true) { [weak self] _ in
            self?.refresh()
        }
        self.timer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    @objc private func showSetup() {
        if setupWindow?.isVisible != true {
            let view = SetupView { [weak self] in
                self?.lastError = nil
                self?.refresh()
            }
            let window = NSWindow(contentViewController: NSHostingController(rootView: view))
            window.title = "ModelClutch — Set Up Models"
            window.styleMask = [.titled, .closable, .miniaturizable]
            window.isReleasedWhenClosed = false
            window.center()
            setupWindow = window
        }
        NSApp.activate(ignoringOtherApps: true)
        setupWindow?.makeKeyAndOrderFront(nil)
    }

    @objc private func copyValue(_ sender: NSMenuItem) {
        guard let value = sender.representedObject as? String else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(value, forType: .string)
    }

    private func showCopy(_ row: NSMenuItem, title: String, value: String?) {
        row.isHidden = value == nil
        row.representedObject = value
        row.toolTip = value
        if let value {
            let label = value.count > 45 ? "…" + value.suffix(44) : value
            row.title = "\(title) · \(label)"
        }
    }

    @objc private func editCatalog() {
        let fm = FileManager.default
        let folder = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/ModelClutch")
        let file = folder.appendingPathComponent("catalog.json")
        do {
            try fm.createDirectory(at: folder, withIntermediateDirectories: true)
            if !fm.fileExists(atPath: file.path) {
                guard let example = Bundle.main.url(forResource: "catalog.example", withExtension: "json")
                else { throw CocoaError(.fileNoSuchFile) }
                try fm.copyItem(at: example, to: file)
            }
            NSWorkspace.shared.open([file], withApplicationAt: URL(fileURLWithPath: "/System/Applications/TextEdit.app"),
                                    configuration: NSWorkspace.OpenConfiguration()) { _, error in
                if error != nil { NSWorkspace.shared.activateFileViewerSelecting([file]) }
            }
        } catch {
            NSAlert(error: error).runModal()
        }
    }

    private func addSelectors() {
        for submenu in [runtimeMenu, modelMenu, contextMenu] {
            submenu.autoenablesItems = false
        }
        runtimeRow.submenu = runtimeMenu
        modelRow.submenu = modelMenu
        menu.addItem(runtimeRow)
        menu.addItem(modelRow)
        menu.addItem(contextRow)
        estimate.isEnabled = false
        menu.addItem(estimate)

        let container = NSView(frame: NSRect(x: 0, y: 0, width: 260, height: 36))
        restart.target = self
        restart.action = #selector(applySelection)
        restart.bezelStyle = .rounded
        restart.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(restart)
        NSLayoutConstraint.activate([
            restart.leadingAnchor.constraint(equalTo: container.leadingAnchor, constant: 14),
            restart.trailingAnchor.constraint(equalTo: container.trailingAnchor, constant: -14),
            restart.centerYAnchor.constraint(equalTo: container.centerYAnchor)
        ])
        let row = NSMenuItem()
        row.view = container
        menu.addItem(row)
    }

    private func option(_ title: String, id: String, action: Selector) -> NSMenuItem {
        let row = NSMenuItem(title: title, action: action, keyEquivalent: "")
        row.target = self
        row.representedObject = id
        return row
    }

    private func renderSelectors() {
        let runtimes = current?.runtimes ?? []
        let selected = draft ?? current?.selection
        let activeRuntime = runtimes.first { $0.id == selected?.runtime }
        let activeModel = activeRuntime?.models.first { $0.id == selected?.model }
        runtimeRow.title = activeRuntime.map { "Runtime · \($0.name)" } ?? "Runtime"
        modelRow.title = activeModel.map { "Model · \($0.name)" } ?? "Model"

        let runtimeIDs = runtimes.map(\.id)
        if menuRuntimeIDs != runtimeIDs {
            runtimeMenu.removeAllItems()
            for runtime in runtimes {
                runtimeMenu.addItem(option(runtime.name, id: runtime.id, action: #selector(chooseRuntime(_:))))
            }
            menuRuntimeIDs = runtimeIDs
        }
        let models = activeRuntime?.models ?? []
        if menuModels != models.map(\.id) {
            modelMenu.removeAllItems()
            for model in models {
                modelMenu.addItem(option(model.name, id: model.id, action: #selector(chooseModel(_:))))
            }
            menuModels = models.map(\.id)
        }
        let canChoose = transition == nil
        for (row, runtime) in zip(runtimeMenu.items, runtimes) {
            row.title = runtime.name
            row.state = runtime.id == selected?.runtime ? .on : .off
            row.isEnabled = canChoose && runtime.models.contains { $0.available }
        }
        for (row, model) in zip(modelMenu.items, models) {
            row.title = model.name
            row.state = model.id == selected?.model ? .on : .off
            row.isEnabled = canChoose && model.available
            row.toolTip = model.available ? nil : "Model files are missing"
        }
        runtimeRow.isEnabled = canChoose && !runtimes.isEmpty
        modelRow.isEnabled = canChoose && !models.isEmpty

        renderContext(selected, model: activeModel, enabled: canChoose)
        renderEstimate(selected, model: activeModel)
        let changed = selected != current?.selection
        restart.title = current?.enabled == true ? "Apply & Restart" : "Apply & Start"
        restart.isEnabled = canChoose && changed && activeModel?.available == true && current?.stop_blocker == nil
        restart.bezelColor = restart.isEnabled ? .systemGreen : nil
        restart.toolTip = current?.stop_blocker ?? "Apply the selected runtime and model"
    }

    private func renderEstimate(_ selected: Selection?, model: ModelOption?) {
        let path = model?.available == true ? model?.path : nil
        if path != estimatePath {
            estimatePath = path
            estimateFile = nil
            estimateTime = ProcessInfo.processInfo.systemUptime
            if let path {
                DispatchQueue.global(qos: .utility).async { [weak self] in
                    let file: ModelInfo? = try? Controller.call("inspect", [path])
                    DispatchQueue.main.async {
                        guard let self, self.estimatePath == path else { return }
                        self.estimateFile = file
                        self.renderSelectors()
                    }
                }
            }
        }
        estimate.isHidden = estimateFile == nil
        if let file = estimateFile, let selected {
            let (detail, tight) = file.memory(context: selected.context, physical: ProcessInfo.processInfo.physicalMemory)
            estimate.title = (tight ? "⚠ Low headroom · " : "Estimate · ") + detail
            estimate.toolTip = "File size plus estimated full-window cache where available. Excludes runtime and system overhead."
        }
    }

    @objc private func chooseRuntime(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String,
              let runtime = current?.runtimes?.first(where: { $0.id == id }),
              let first = runtime.models.first(where: { $0.available }) else { return }
        if id == (draft ?? current?.selection)?.runtime { return }
        draft = current?.selection?.runtime == id ? current?.selection : Selection(runtime: id, model: first.id, context: first.context)
        render()
    }

    @objc private func chooseModel(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String,
              let selected = draft ?? current?.selection,
              id != selected.model,
              let model = current?.runtimes?.first(where: { $0.id == selected.runtime })?.models.first(where: { $0.id == id })
        else { return }
        draft = Selection(runtime: selected.runtime, model: id, context: model.context)
        render()
    }

    // Options derive from the model's own ceiling: powers of two from 2,048 up,
    // plus the exact ceiling and whatever window is currently selected.
    static func contextOptions(maximum: Int, current: Int) -> [Int] {
        var values: Set<Int> = [maximum, current]
        var power = 2048
        while power <= maximum {
            values.insert(power)
            power *= 2
        }
        return values.sorted()
    }

    private func renderContext(_ selected: Selection?, model: ModelOption?, enabled: Bool) {
        guard let selected, let model else {
            contextRow.title = "Context"
            contextRow.submenu = nil
            contextRow.isEnabled = false
            return
        }
        let label = "Context · \(selected.context.formatted()) tokens"
        guard let maximum = model.max_context else {
            contextRow.title = label + " · Runtime managed"
            contextRow.submenu = nil
            contextRow.isEnabled = false
            return
        }
        contextRow.title = label
        contextRow.submenu = contextMenu
        contextRow.isEnabled = enabled
        let values = Self.contextOptions(maximum: maximum, current: selected.context)
        if values != contextValues {
            contextMenu.removeAllItems()
            for value in values {
                contextMenu.addItem(option("\(value.formatted()) tokens", id: String(value), action: #selector(chooseContext(_:))))
            }
            contextMenu.addItem(.separator())
            let custom = NSMenuItem(title: "Custom…", action: #selector(customContext), keyEquivalent: "")
            custom.target = self
            contextMenu.addItem(custom)
            contextValues = values
        }
        for (row, value) in zip(contextMenu.items, values) {
            row.state = selected.context == value ? .on : .off
            row.isEnabled = enabled
        }
    }

    @objc private func chooseContext(_ sender: NSMenuItem) {
        guard let value = sender.representedObject as? String, let context = Int(value),
              let selection = draft ?? current?.selection else { return }
        draft = Selection(runtime: selection.runtime, model: selection.model, context: context)
        render()
    }

    @objc private func customContext() {
        guard let selection = draft ?? current?.selection,
              let maximum = current?.runtimes?.first(where: { $0.id == selection.runtime })?.models
                .first(where: { $0.id == selection.model })?.max_context else { return }
        menu.cancelTracking()
        let alert = NSAlert()
        alert.messageText = "Context window"
        alert.informativeText = "Enter a window from 2,048 to \(maximum.formatted()) tokens."
        alert.addButton(withTitle: "Set Context")
        alert.addButton(withTitle: "Cancel")
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 220, height: 24))
        input.stringValue = String(selection.context)
        input.setAccessibilityLabel("Context window in tokens")
        alert.accessoryView = input
        alert.window.initialFirstResponder = input
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let value = input.stringValue.filter { !$0.isWhitespace && $0 != "," }
        guard let context = Int(value), (2048...maximum).contains(context) else {
            lastError = "Context must be 2,048–\(maximum.formatted()) tokens."
            render()
            return
        }
        lastError = nil
        draft = Selection(runtime: selection.runtime, model: selection.model, context: context)
        render()
    }

    @objc private func applySelection() {
        guard restart.isEnabled, let draft else { return }
        menu.cancelTracking()
        guard let confirmation = confirmSplashStop(button: "Switch Model") else { return }
        run("restart", arguments: [draft.runtime, draft.model, String(draft.context)] + confirmation,
            transition: "Restarting…")
    }

    private func configure(_ row: NSMenuItem, title: String, action: Selector) {
        row.title = title
        row.action = action
        row.target = self
        menu.addItem(row)
    }

    func menuWillOpen(_ menu: NSMenu) {
        if ProcessInfo.processInfo.systemUptime - estimateTime > 60 { estimatePath = nil }
        refresh()
    }

    private func renderSpeed() {
        speedRow.isHidden = current?.speed == nil || transition != nil
        let title = speedRow.isHidden ? "" : speed.title
        let detail = speed.detail
        speedRow.title = detail
        item.button?.title = title
        item.button?.imagePosition = title.isEmpty ? .imageOnly : .imageLeading
        let description = speedRow.isHidden ? summary.title : summary.title + " · " + detail
        item.button?.setAccessibilityLabel(description)
        item.button?.toolTip = description
    }

    private static let customMenuIcon: NSImage? = {
        guard let url = Bundle.main.url(forResource: "MenuIcon@3x", withExtension: "png"),
              let image = NSImage(contentsOf: url) else { return nil }
        image.size = NSSize(width: 18, height: 18)
        image.isTemplate = false
        return image
    }()

    private func render() {
        let ready = current?.model == "Ready" && (current?.gateway == nil || current?.gateway == "Running")
        let enabled = current?.enabled == true
        let state = current?.model ?? (statusError == nil ? "Checking…" : "Check setup")
        let label = transition ?? (current?.model_busy == true ? "Working" : state)
        item.button?.image = Self.customMenuIcon ?? NSImage(systemSymbolName: "switch.2", accessibilityDescription: "ModelClutch")
        item.button?.alphaValue = ready || current?.model == "Listed" ? 1 : 0.65
        summary.title = "ModelClutch · \(label)"
        renderSpeed()
        let configuredRuntime = current?.runtimes?.first { $0.id == current?.runtime_id }
        let modelName = configuredRuntime?.models.first { $0.id == current?.model_id }?.name ?? "Model"
        model.isHidden = current == nil
        var modelLabel = "\(configuredRuntime?.name ?? "Runtime") · \(modelName)"
        if let ram = current?.model_gib {
            modelLabel += String(format: " · %.1f GiB process", ram)
        }
        if let cpu = current?.model_cpu, !cpu.isEmpty {
            modelLabel += " · \(cpu)% CPU"
        }
        model.title = modelLabel
        liveContext.isHidden = current?.pid == nil
        let reported = current?.chain?["runtime"] ?? nil
        liveContext.title = "Reported context · " + (reported.map { "\($0.formatted()) tokens" } ?? "Unknown")
        var signals: [String] = []
        if let count = current?.requests_active { signals.append("\(count) active") }
        if let count = current?.requests_waiting { signals.append("\(count) queued") }
        if let ms = current?.ttft_ms { signals.append(String(format: "First token p50 %.0f ms", ms)) }
        if let pressure = current?.pressure { signals.append("Memory pressure: \(pressure)") }
        activity.isHidden = signals.isEmpty
        activity.title = signals.joined(separator: " · ")
        showCopy(endpoint, title: "Copy API URL", value: current?.base_url)
        showCopy(identifier, title: "Copy Model ID", value: current?.model_id)
        gateway.isHidden = current?.gateway == nil
        dashboard.isHidden = current?.dashboard == nil
        openDashboard.isHidden = dashboard.isHidden
        gateway.title = "Hermes gateway · \(current?.gateway ?? "Checking")"
        if let telegram = current?.telegram {
            gateway.title += " · Telegram \(telegram)"
        }
        dashboard.title = "Hermes dashboard · \(current?.dashboard ?? "Checking")"
        toggle.title = enabled ? "Stop Model" : "Start Model"
        toggle.isEnabled = transition == nil && current != nil && current?.stop_blocker == nil
            && (enabled || draft == nil || draft == current?.selection)
        toggle.toolTip = current?.stop_blocker
        openDashboard.isEnabled = transition == nil && current?.gateway == "Running" && current?.dashboard != "Port in use"
        renderSelectors()
        let messages = [statusError, lastError, current?.stop_blocker].compactMap { $0 } + (current?.warnings ?? [])
        notice.isHidden = messages.isEmpty
        if let first = messages.first {
            notice.title = String(first.prefix(90))
            notice.toolTip = messages.joined(separator: "\n")
        }
    }

    private func refresh() {
        guard !pending else { return }
        run("status")
    }

    // The running server only echoes the window we ask for, so model files are
    // the source of truth for context ceilings. Correct stale catalog values
    // once per launch; this is background housekeeping and never surfaces errors.
    private func syncContextCeilings(retries: Int) {
        worker.async {
            do {
                let result: CatalogRefresh = try Controller.call("refresh")
                if !result.changes.isEmpty {
                    DispatchQueue.main.async { [weak self] in self?.refresh() }
                }
            } catch {
                guard retries > 0 else { return }
                DispatchQueue.global().asyncAfter(deadline: .now() + 2) { [weak self] in
                    self?.syncContextCeilings(retries: retries - 1)
                }
            }
        }
    }

    @objc private func toggled() {
        let turnOff = current?.enabled == true
        guard toggle.isEnabled else { return }
        guard let confirmation = confirmSplashStop(button: "Stop Model") else { return }
        run(turnOff ? "off" : "on", arguments: confirmation, transition: turnOff ? "Stopping…" : "Starting…")
    }

    private func confirmSplashStop(button: String) -> [String]? {
        guard let pid = current?.stop_confirmation_pid else { return [] }
        menu.cancelTracking()
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Can’t check whether Splash is idle"
        alert.informativeText = "Any requests still running in Splash may be interrupted. Continue only if your requests have finished."
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: button)
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertSecondButtonReturn ? [String(pid)] : nil
    }

    @objc private func showDashboard() {
        run("dashboard", transition: "Opening dashboard…")
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }

    private func run(_ command: String, arguments: [String] = [], transition: String? = nil) {
        guard !pending || (self.transition == nil && transition != nil) else { return }
        pending = true
        self.transition = transition
        if transition != nil { lastError = nil }
        render()
        worker.async { [weak self] in
            do {
                let status: StackStatus = try Controller.call(command, arguments)
                let resultError = command == "dashboard" ? try Self.launchHermesDashboard() : nil
                DispatchQueue.main.async { self?.finished(command, status: status, error: resultError) }
            } catch {
                DispatchQueue.main.async { self?.finished(command, status: nil, error: error.localizedDescription) }
            }
        }
    }

    // control.py starts the service on demand. Reattach through Hermes so it
    // opens a private one-use link without passing credentials to this app.
    private static func launchHermesDashboard() throws -> String? {
        let launcher = Process()
        let home = FileManager.default.homeDirectoryForCurrentUser
        launcher.executableURL = home.appendingPathComponent(".local/bin/hermes")
        launcher.currentDirectoryURL = home
        launcher.arguments = ["dashboard", "--host", "127.0.0.1", "--port", "9119", "--skip-build"]
        launcher.standardInput = FileHandle.nullDevice
        launcher.standardError = FileHandle.nullDevice
        let output = Pipe()
        launcher.standardOutput = output
        try launcher.run()
        // If the service disappeared between checks, do not keep a second server.
        DispatchQueue.global().asyncAfter(deadline: .now() + 20) {
            if launcher.isRunning { launcher.terminate() }
        }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        launcher.waitUntilExit()
        guard launcher.terminationStatus == 0,
              String(decoding: data, as: UTF8.self).contains("Opened it in your browser") else {
            return "Hermes could not confirm browser sign-in. Try hermes dashboard in Terminal."
        }
        return nil
    }

    private let worker = DispatchQueue(label: "local.modelclutch.menu.control", qos: .utility)

    private func finished(_ command: String, status: StackStatus?, error: String?) {
        if command == "status" && transition != nil { return }
        pending = false
        transition = nil
        if let error {
            if command == "status" {
                statusError = error
                current = nil
                draft = nil
                speed = PromptSpeed()
            } else {
                lastError = error
            }
        } else if let status {
            statusError = nil
            if current?.selection != status.selection || current?.pid != status.pid || command != "status" {
                speed = PromptSpeed()
            }
            speed.record(status.speed)
            current = status
            if command == "restart" || draft == status.selection {
                draft = nil
            } else if let selection = draft {
                let runtime = status.runtimes?.first { $0.id == selection.runtime }
                if !((runtime?.models.contains { $0.id == selection.model && $0.available }) ?? false) {
                    draft = nil
                }
            }
        }
        render()
        if error != nil && command != "status" { refresh() }
    }
}

#if TESTING
try runTests()
#else
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = ModelClutchMenu()
app.delegate = delegate
app.run()
#endif
