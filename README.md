<img src="docs/icon.png" width="92" align="right" alt="">

# ModelClutch — local LLM switcher for macOS

**Switch between llama.cpp and MLX LM from your Mac’s menu bar.** Run GGUF files or local MLX models, estimate memory for a context window, and monitor server activity and tokens per second where available. ModelClutch attempts to restore the previous model if a switch fails.

**Alpha · macOS 13+**. You can also check what Ollama and LM Studio already have loaded in a read-only view. ModelClutch runs servers under your own login. It doesn’t download weights, run a proxy or send test prompts.

[Download for Apple Silicon](https://github.com/JTPerez01/modelclutch/releases/tag/v0.1.0-alpha.1) · [Mac setup guide](https://jtperez01.github.io/modelclutch/#setup) · [GGUF memory calculator](https://jtperez01.github.io/modelclutch/gguf-memory-calculator/) · [Build from source](#build-from-source)

![ModelClutch setup with an example GGUF, its context settings and memory estimate](docs/setup.png)

## Try it

**Apple Silicon:** Download `ModelClutch-arm64.dmg` and its `.sha256` file into the same folder. Run `shasum -a 256 -c ModelClutch-arm64.dmg.sha256` there to check the download. Open the disk image, drag ModelClutch to Applications, then open it from Applications. This alpha is ad-hoc signed and **not notarized**. macOS may block first launch. You can also build locally from the tagged source below.

For managed models, you need a compatible server executable and local weights. With Homebrew, `brew install llama.cpp` provides `llama-server`. MLX LM requires an appropriate Apple Silicon environment with `mlx_lm.server`.

### Build from source

Install Xcode Command Line Tools (`xcrun swiftc`, `make`, `/usr/bin/python3` 3.9+). From the project directory:

```sh
make build
open .build/ModelClutch.app --args --setup
```

### Set up a model

1. Open **Set Up Models…** from the switches icon. Pick a discovered file or use **Choose Model…** for a GGUF file (first shard) or MLX directory. Discovery checks common model folders, not the entire disk. Use **Scan Folder…** for external drives.
2. Select the server executable, give the model a name and choose a free loopback port. Check the context and memory estimate, then **Add to Menu**. Nothing starts until you ask.
3. Choose **Start Model**. Use **Copy API URL** and **Copy Model ID** to configure a client. For MLX LM, the server ID is the resolved model path.
4. Add more models, then pick a runtime, model and optional context in the menu. **Apply & Restart** switches to your draft selection.
5. **Stop Model** unloads a managed job. **Quit ModelClutch** closes the menu and leaves the job running. Stop the model before editing or deleting a running profile.

Already running Ollama or LM Studio? Choose **Running servers** to view a read-only snapshot of installed and loaded models. **Rescan** refreshes Ollama on `127.0.0.1:11434` (`/api/tags`, `/api/ps`) and LM Studio on `127.0.0.1:1234` (`/api/v1/models`). Custom ports and authenticated servers aren't discovered automatically.

## Reading the menu

| Signal | Meaning |
| --- | --- |
| Ready | The managed PID owns the listener and the adapter verified the model through a health or loaded-model check. |
| Listed | The server advertises this ID. It may load on demand. |
| Working | A runtime or enabled gateway reported active or queued work. |
| No listener / Unavailable / Unhealthy | The expected process, model API or health check could not be confirmed. |
| Context | The requested or configured window. **Reported context** is the live runtime value where available; a mismatch produces a warning. |
| CPU / GiB | Process CPU and physical footprint, including runtime overhead. These are not per-model allocations. |
| Estimate | File size plus an estimated FP16 cache for the selected window when dimensions are known. At 80% of physical RAM, the menu flags low headroom. This is not free RAM or a guarantee of fit. Unrecognized, hybrid and sliding-window layouts may show “cache unknown.” |
| Activity | Active and queued requests, median first-token latency and macOS memory pressure, when available. |
| `15 t/s` or `~15 t/s` | Decode throughput from changes in server token and decode-time counters. `~` means the estimate used wall time instead. Sampling is roughly every five seconds; concurrent requests can share one burst. A counter reset, gap or switch clears the estimate. |

Hover over a notice to see all warnings. Inspect the same state as JSON with `/usr/bin/python3 -B control.py status`. The menu runs the bundled Python files; rebuild after editing the source.

## Profiles and adapters

**Edit Catalog…** opens `~/Library/Application Support/ModelClutch/catalog.json` for custom profiles. The [example](catalog.example.json) shows a single GGUF. Setup adds models without replacing existing entries.

`schema_version` is `1`. Each key under `runtimes` is a stable instance ID (lowercase letters, digits, `_` or `-`). Multiple profiles can share an adapter. Every runtime needs `name`, `adapter`, `base_url`, `command` and `models`. Use a local HTTP URL ending in `/v1` on `127.0.0.1` with an explicit port.

`command` is an argument array executed by launchd. Use a foreground process that owns the listener directly. Do not import a catalog you wouldn’t run as a command. The executable and model paths accept `/…` or `~/…`. Placeholders must be whole arguments:

| Argument | Substitution |
| --- | --- |
| `{path}` | Absolute model file or MLX directory |
| `{id}` | Model key, matching the ID advertised by the server |
| `{host}`, `{port}` | Listener from `base_url` |
| `{context}` | Selected token count |

Each model requires `name`, `path` and positive integer `context`. Omit `max_context` for runtime-managed context. Otherwise set it to a supported upper limit (minimum 2,048) and supply `{context}` or an oMLX settings file. ModelClutch remembers windows per runtime and model. At launch, `control.py refresh` corrects stale ceilings from what each model file itself declares — GGUF metadata, MLX `config.json`, or a nano-style `params.json` — because a running server only echoes the window it was asked for. Unknown ceilings never overwrite saved values. The Context menu derives its options from the ceiling: powers of two from 2,048 up, plus the exact maximum and the current window.

| Adapter | Checks | Activity | Speed |
| --- | --- | --- | --- |
| `llama` | `/v1/models`, `/health`, `/slots` | Slot activity | `/metrics` when `--metrics` is configured |
| `mlx` | `/v1/models`, `/health` | Unknown | — |
| `omlx` | `/api/status`, `/v1/models` | Active and waiting requests | `/api/status` completion-token counter (server-wide wall-clock estimate) |
| `openai` | `/v1/models` | Unknown | — |
| `splash` | `/v1/models`, `/metrics` | Active and waiting requests when reported | Splash counters and prefill gauge |
| `magnitude` | Local CLI load, `/v1/models` | Unknown | — |

These are API contracts, not a list of certified server versions. `openai` means a **local OpenAI-compatible server**, not a cloud account. Managed MLX LM runs offline with an isolated Hub cache to support local files even on a fresh account. Ollama and LM Studio are observe-only.

Splash profiles work without a catalog override. If Splash is listed but does not report activity, the app asks before stopping or switching. Known active or queued requests block the operation.

By default a failed activity check blocks a stop or switch. `mlx`, `openai` and `magnitude` lack a reliable busy signal: to launch one, set `"allow_unverified_stop": true` **on that runtime** if you can ensure requests have finished yourself. The MLX setup checkbox configures this. Existing Splash profiles with this option keep their activity warning in place of the confirmation when metrics are unavailable. The option does not override failed listener checks, missing model IDs, a known busy state or failed `llama`/`omlx` probes.

### Optional integrations

Both integrations are off by default. Add a top-level `"integrations": {"hermes": true, "opencode": true}` or enable just the one you use.

- **OpenCode**: add `"opencode": {"provider": "local", "model": "my-model"}` to a model to sync that existing mapping in `~/.config/opencode/opencode.json`: `limit.context`, plus the reasoning effort levels the *running* server advertises via `/v1/models`. A configured effort survives switches while the server still offers it; otherwise the server's default applies, and models that do not reason have their reasoning config removed. Plain JSON only. The default model, provider registry and other entries are preserved.
- **Hermes**: advanced mode for the `~/.local/bin/hermes` CLI, `ai.hermes.gateway` user agent, and a two-space `model:` section in `~/.hermes/config.yaml`. Switching stops/starts that gateway and updates its model, endpoint, context and optional `penalty_override` values. The dashboard uses port 9119. This is a shared client configuration; see the [review](REVIEW.md) before enabling it.
- **oMLX**: optional runtime `settings_path` points to a **dedicated** JSON settings file. The adapter merges model `settings`, sets the context, and makes the chosen model the sole pinned/default entry in that file.

## Troubleshooting and recovery

Runtime output goes to `~/Library/Application Support/ModelClutch/<runtime-id>.log`. Controller state changes go to `~/Library/Logs/ModelClutch.log`. Check the executable, model ID, port, server flags and `/slots` availability if startup or activity checks fail. With a healthy endpoint, choose **Stop Model** before editing setup.

Before switching, the controller snapshots affected files in `switch-in-progress` inside the support directory and rechecks the active process and activity. If startup fails it checks file hashes before restoring snapshots and restarting the previous job. Unexpected edits or damaged snapshots block automatic restoration. If a switch was interrupted or recovery failed:

1. Inspect the logs and `switch-in-progress/info.json`. Keep the journal private: it may contain copies of enabled integrations’ configuration files.
2. Check for running jobs with `launchctl list | grep local.modelclutch.runtime`. Confirm work has finished. A stuck managed job can be unloaded with `launchctl bootout "gui/$(id -u)/local.modelclutch.runtime.PROFILE_ID"` using the exact profile ID. If integrated, stop the Hermes gateway too.
3. With the original catalog in place, review any intervening edits to the listed files. `/usr/bin/python3 -B control.py recover` restores snapshots and can restart previously running services.

For a packaged install, replace `/usr/bin/python3 -B control.py` with `/Applications/ModelClutch.app/Contents/Helpers/ModelClutchHelper.app/Contents/MacOS/ModelClutchHelper`. To uninstall, stop the managed model, quit the app and remove the `.app`. You can remove the ModelClutch support folder and log separately once no journal needs recovery. Optional client configuration edits persist.

## Development

```sh
make test                            # offline controller and Swift checks
make build
/usr/bin/python3 -B tests/launchd_smoke.py
```

The optional smoke test uses a temporary home, a unique launchd job and a loopback HTTP fixture. It exercises a switch, an intentional startup failure, rollback and shutdown. Stop existing ModelClutch jobs first. No model is loaded.

### Build a drag-and-drop disk image

Use a redistributable CPython 3.12 installation with its license file. The packaging environment is local to this checkout:

```sh
python3.12 -m venv .build/packaging
.build/packaging/bin/python -m pip install -r scripts/requirements.txt
make dmg
```

The architecture-specific `.build/ModelClutch-*.dmg` includes the controller and Python runtime. The build writes a SHA-256 checksum alongside the image. Users still provide inference engines and weights. Builds are ad-hoc signed by default. A notarized distribution needs a Developer ID build (`SIGN_IDENTITY`), Apple notarization and stapling. For a mounted image, run the optional smoke test with `MODELCLUTCH_APP=/Volumes/ModelClutch/ModelClutch.app`.

To extend a server protocol, implement an `Observation` in [probes.py](probes.py), register it in `ADAPTERS`, specify how activity is handled, and add fixtures for idle, busy, missing fields, wrong model and offline behavior. Profiles using an existing protocol need only JSON. See [the review and release plan](REVIEW.md) for what remains.
