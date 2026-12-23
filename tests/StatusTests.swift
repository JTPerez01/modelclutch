import Foundation

func runTests() throws {
    let payload = """
    {"model":"Listed","pid":42,"runtime_id":"server","model_id":"a","context":4096,
     "chain":{"selected":4096,"runtime":null},"model_busy":null,"speed":{"tokens":0},
     "warnings":["Activity unknown"],"runtimes":[{"id":"server","name":"Server",
       "models":[{"id":"a","name":"A","context":4096,"available":true}]}]}
    """
    let status = try JSONDecoder().decode(StackStatus.self, from: Data(payload.utf8))
    precondition(status.selection == Selection(runtime: "server", model: "a", context: 4096))
    precondition(status.model_busy == nil && status.speed?.tokens == 0)
    precondition(status.runtimes?.first?.models.first?.max_context == nil)

    var speed = PromptSpeed()
    func add(_ n: Double, _ time: Double) {
        speed.record(SpeedSample(tokens: n, prefill: nil, time: time))
    }
    add(0, 1)
    add(50, 6)
    add(150, 11)
    precondition(speed.title.isEmpty)
    add(150, 16)
    precondition(speed.title == "~15 t/s")
    add(10, 21)
    precondition(speed.title.isEmpty, "Old rate survived a counter reset")
    add(60, 26)
    speed.record(nil)
    add(160, 36)
    add(160, 41)
    precondition(speed.title.isEmpty, "Rate was inferred across an outage")
    speed = PromptSpeed()
    speed.record(SpeedSample(tokens: 0, prefill: nil, decode_seconds: 0, time: 2))
    speed.record(SpeedSample(tokens: 60, prefill: nil, decode_seconds: 1.5, time: 7))
    speed.record(SpeedSample(tokens: 60, prefill: nil, decode_seconds: 1.5, time: 12))
    precondition(speed.title == "40 t/s", "Engine timing should take priority over poll timing")
    let file = ModelInfo(path: "demo.gguf", kind: "gguf", bytes: 6 << 30, max_context: 65536, kv_per_token: 131072)
    precondition(!file.memory(context: 4096, physical: 16 << 30).1)
    precondition(file.memory(context: 65536, physical: 16 << 30).1)
    let refresh = try JSONDecoder().decode(CatalogRefresh.self, from: Data(#"{"changes":["stale: 1 -> 2"]}"#.utf8))
    precondition(refresh.changes == ["stale: 1 -> 2"])
    precondition(ModelClutchMenu.contextOptions(maximum: 1048576, current: 131072)
        == [2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144, 524288, 1048576])
    precondition(ModelClutchMenu.contextOptions(maximum: 147456, current: 147456)
        == [2048, 4096, 8192, 16384, 32768, 65536, 131072, 147456])
    let odd = ModelClutchMenu.contextOptions(maximum: 1048576, current: 100000)
    precondition(odd.contains(100000) && odd.last == 1048576 && odd == odd.sorted())
    print("Swift status and throughput checks passed")
}
