import Foundation

enum Controller {
    struct Failure: Decodable, LocalizedError {
        let error: String
        var errorDescription: String? { error }
    }

    // Call from a worker queue. Status, inspection and setup all use the same bundled code.
    static func call<T: Decodable>(_ command: String, _ arguments: [String] = []) throws -> T {
        let process = Process()
        let helper = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/ModelClutchHelper.app/Contents/MacOS/ModelClutchHelper")
        if FileManager.default.isExecutableFile(atPath: helper.path) {
            process.executableURL = helper
            process.arguments = [command] + arguments
        } else if let script = Bundle.main.url(forResource: "control", withExtension: "py") {
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = ["-B", "-E", "-s", script.path, command] + arguments
        } else {
            throw Failure(error: "Missing controller. Rebuild ModelClutch.app.")
        }
        let output = Pipe()
        process.standardOutput = output
        try process.run()
        if ["status", "discover", "inspect"].contains(command) {
            DispatchQueue.global().asyncAfter(deadline: .now() + 20) {
                if process.isRunning { process.terminate() }
            }
        }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        let decoder = JSONDecoder()
        if let problem = try? decoder.decode(Failure.self, from: data) { throw problem }
        guard process.terminationStatus == 0, !data.isEmpty else {
            throw Failure(error: "Controller failed or timed out. Check the app installation and catalog.")
        }
        return try decoder.decode(T.self, from: data)
    }
}
