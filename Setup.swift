import AppKit
import SwiftUI

private struct Inventory: Decodable {
    struct Server: Decodable {
        struct Model: Decodable {
            let id, state: String
            let context: Int?
        }
        let name, url: String
        var identity: String { name + url }
        let online, installed: Bool
        let models: [Model]
    }
    let paths, environments: [String]
    let limited: Bool
    let llama, mlx: String?
    let servers: [Server]
}

struct ModelInfo: Decodable {
    let path, kind: String
    let bytes: Int64
    let max_context, kv_per_token: Int?

    func memory(context: Int, physical: UInt64) -> (String, Bool) {
        let gib = 1_073_741_824.0
        var estimate = Double(bytes)
        var detail = String(format: "%.1f GiB files", estimate / gib)
        if let kv_per_token, (1...Int(Int32.max)).contains(context) {
            let cache = Double(kv_per_token) * Double(context)
            estimate += cache
            detail += String(format: " + ~%.1f GiB FP16 cache", cache / gib)
        } else {
            detail += " · cache unknown"
        }
        detail += String(format: " · %.0f GiB Mac", Double(physical) / gib)
        return (detail, estimate >= Double(physical) * 0.8)
    }
}

private struct Addition: Encodable {
    let path, executable, name: String
    let port, context, maximum: Int
    let allow_unverified_stop: Bool
}

struct SetupView: View {
    let didSave: () -> Void
    @State private var inventory: Inventory?
    @State private var servers = false
    @State private var scanning = false
    @State private var saving = false
    @State private var selection: String?
    @State private var chosenFiles: [String] = []
    @State private var model: ModelInfo?
    @State private var name = ""
    @State private var executable = ""
    @State private var port = "18080"
    @State private var context = "4096"
    @State private var maximum = "8192"
    @State private var allowUnverified = false
    @State private var error: String?
    @State private var success: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Picker("Source", selection: $servers) {
                    Text("Local models").tag(false)
                    Text("Running servers").tag(true)
                }
                .labelsHidden().pickerStyle(.segmented).frame(width: 300)
                Spacer()
                if scanning || saving { ProgressView().controlSize(.small) }
                Button("Rescan") { scan() }.disabled(scanning || saving)
            }
            Divider()
            if servers { serverList } else { localModels }
            Divider()
            if let error {
                Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
                    .lineLimit(2).help(error).textSelection(.enabled)
            } else if let success {
                Label(success, systemImage: "checkmark.circle").foregroundStyle(.green)
            } else {
                Text(servers ? "Read-only snapshot. Rescan to refresh loaded models." :
                        "Adding a model saves its profile. Start it from the menu bar when ready.")
                    .foregroundStyle(.secondary)
            }
        }
        .padding(20).frame(width: 820, height: 575)
        .onAppear { scan() }
        .task(id: selection) { inspect(selection) }
    }

    private var localModels: some View {
        HStack(alignment: .top, spacing: 18) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Model files").font(.headline)
                List(selection: $selection) {
                    ForEach(chosenFiles + (inventory?.paths ?? []).filter { !chosenFiles.contains($0) }, id: \.self) { path in
                        let url = URL(fileURLWithPath: path)
                        VStack(alignment: .leading) {
                            Text(url.lastPathComponent).lineLimit(1).truncationMode(.middle)
                            Text(url.deletingLastPathComponent().path).font(.caption)
                                .foregroundStyle(.secondary).lineLimit(1).truncationMode(.head)
                        }.tag(path).help(path)
                    }
                }.border(Color.secondary.opacity(0.2))
                if inventory?.limited == true {
                    Text("Scan limit reached. Choose a smaller folder.").font(.caption)
                }
                HStack {
                    Button("Choose Model…") {
                        if let path = pick(files: true, folders: true, title: "Choose GGUF or MLX Folder") {
                            if !chosenFiles.contains(path) { chosenFiles.insert(path, at: 0) }
                            if selection == path { inspect(path) } else { selection = path }
                        }
                    }
                    Button("Scan Folder…") {
                        if let path = pick(files: false, folders: true, title: "Scan Folder") { scan(path) }
                    }
                }
            }
            .frame(width: 270).disabled(scanning || saving)
            Divider()
            if let model {
                editor(model).disabled(saving || scanning)
            } else {
                VStack(spacing: 12) {
                    Image(systemName: "folder.badge.plus").font(.system(size: 36)).foregroundStyle(.secondary)
                    Text("Select a local model").font(.title2)
                    Text("Choose a GGUF file or an MLX model folder containing config.json and safetensors weights.")
                        .multilineTextAlignment(.center).foregroundStyle(.secondary).frame(maxWidth: 330)
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }.frame(maxHeight: .infinity)
    }

    private func editor(_ file: ModelInfo) -> some View {
        let mlx = file.kind == "mlx"
        let (estimate, tight) = file.memory(context: Int(context) ?? 0, physical: ProcessInfo.processInfo.physicalMemory)
        return VStack(alignment: .leading, spacing: 11) {
            Text(mlx ? "MLX LM" : "llama.cpp").font(.title2.bold())
            Text(file.path).font(.caption).lineLimit(1).truncationMode(.middle)
                .textSelection(.enabled).help(file.path)
            LabeledContent("Display name") { TextField("Name", text: $name).labelsHidden() }
            HStack {
                TextField(mlx ? "Path to mlx_lm.server" : "Path to llama-server", text: $executable)
                Button("Browse…") {
                    if let path = pick(files: true, folders: false, title: "Choose Server Executable") {
                        executable = path
                    }
                }
            }
            if mlx, let options = inventory?.environments, !options.isEmpty {
                Menu("Detected MLX environments") {
                    ForEach(options, id: \.self) { path in
                        Button(path) { executable = path }
                    }
                }
            }
            HStack {
                Text("127.0.0.1 :")
                TextField("Port", text: $port).frame(width: 75)
                Text("/v1").foregroundStyle(.secondary)
            }
            if mlx {
                if let max = file.max_context {
                    Text("Runtime-managed · model limit \(max.formatted()) tokens")
                } else {
                    LabeledContent("Reference tokens") { TextField("Context", text: $context).labelsHidden() }
                }
                Toggle("Allow stops without an activity check", isOn: $allowUnverified)
                Text("MLX LM cannot confirm idle requests. Stopping may interrupt work.").font(.caption)
            } else {
                HStack {
                    Text("Context")
                    TextField("Tokens", text: $context)
                    Text("Maximum")
                    TextField("Tokens", text: $maximum)
                }
            }
            GroupBox {
                VStack(alignment: .leading, spacing: 5) {
                    Label(estimate, systemImage: "memorychip").font(.callout)
                    Text(tight ? "Little headroom for macOS and runtime overhead. Try a smaller window or model." :
                            "Size estimate only. Excludes macOS, other apps and runtime overhead.")
                        .font(.caption).foregroundStyle(tight ? Color.orange : Color.secondary)
                    if mlx { Text("Cache shown for the reference limit, not initial allocation.").font(.caption) }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(4)
            }
            Spacer(minLength: 0)
            HStack {
                Spacer()
                Button("Add to Menu") { save(file) }.keyboardShortcut(.defaultAction)
                    .disabled(executable.isEmpty || name.isEmpty || (mlx && !allowUnverified))
            }
        }
    }

    private var serverList: some View {
        ScrollView {
            VStack(spacing: 14) {
                ForEach(inventory?.servers ?? [], id: \.identity) { server in
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text(server.name).font(.headline)
                                Text(server.online ? "Online" : (server.installed ? "Installed · API unavailable" : "Not detected"))
                                    .foregroundStyle(.secondary)
                                Spacer()
                                Text(server.url).monospaced().textSelection(.enabled)
                            }
                            ForEach(server.models.indices, id: \.self) { index in
                                let row = server.models[index]
                                Divider()
                                HStack {
                                    Text(row.id).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                                    Spacer()
                                    if let window = row.context { Text("\(window.formatted()) tokens") }
                                    Text(row.state).foregroundStyle(row.state == "Loaded" ? Color.green : Color.secondary)
                                }
                            }
                        }.padding(8)
                    }
                }
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func pick(files: Bool, folders: Bool, title: String) -> String? {
        let panel = NSOpenPanel()
        panel.canChooseFiles = files
        panel.canChooseDirectories = folders
        panel.prompt = title
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    private func scan(_ folder: String? = nil) {
        scanning = true
        success = nil
        error = nil
        Task {
            defer { scanning = false }
            do {
                let result = try await Task.detached {
                    try Controller.call("discover", folder.map { [$0] } ?? []) as Inventory
                }.value
                if inventory == nil && result.servers.contains(where: \.online) && selection == nil {
                    servers = true
                }
                inventory = result
                if let selection, !result.paths.contains(selection), !chosenFiles.contains(selection) { self.selection = nil }
                if selection == nil, result.paths.count == 1 { selection = result.paths.first }
            } catch { self.error = error.localizedDescription }
        }
    }

    private func inspect(_ path: String?) {
        success = nil
        error = nil
        model = nil
        guard let path else { return }
        Task {
            do {
                let info = try await Task.detached { try Controller.call("inspect", [path]) as ModelInfo }.value
                guard selection == path else { return }
                let mlx = info.kind == "mlx"
                model = info
                allowUnverified = false
                executable = (mlx ? inventory?.mlx : inventory?.llama) ?? ""
                name = URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent
                maximum = String(info.max_context ?? 8192)
                context = String(mlx ? (info.max_context ?? 4096) : min(info.max_context ?? 4096, 4096))
            } catch {
                if selection == path { self.error = error.localizedDescription }
            }
        }
    }

    private func save(_ file: ModelInfo) {
        let request = Addition(path: file.path, executable: executable, name: name, port: Int(port) ?? 0,
                               context: Int(context) ?? 0, maximum: Int(maximum) ?? 0, allow_unverified_stop: allowUnverified)
        saving = true
        success = nil
        error = nil
        Task {
            defer { saving = false }
            do {
                let arg = String(decoding: try JSONEncoder().encode(request), as: UTF8.self)
                _ = try await Task.detached { try Controller.call("add", [arg]) as [String: String] }.value
                success = "Added \(request.name). Choose it in the ModelClutch menu."
                didSave()
            } catch { self.error = error.localizedDescription }
        }
    }
}
