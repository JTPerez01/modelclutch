# Engineering review and release plan

The original menu already had several good foundations: a draft selection, per-model context memory, atomic file replacement, a switch journal, serialized actions and low-cost polling. The public preview keeps these ideas and changes what the controller is allowed to infer or manage.

## Findings from the original source

Line numbers refer to the pre-preview `control.py` and `main.swift`, not the staged files.

| Priority | Original behavior | Preview change |
| --- | --- | --- |
| Critical | `control.py:436–531` mirrored the full catalog into OpenCode, removed unrelated entries and changed the default. Its duplicate-key branch unpacked a three-element tuple into two variables. | Replaced mirroring with opt-in context updates to an explicitly mapped existing entry. |
| Critical | `control.py:174–186,604–628` treated probe failures as idle, stopped anyway on status exceptions, and persistently disabled every configured service. | Use three states for activity, check listener ownership, derive private job labels, and stop the selected job. Integrations require opt-in. |
| High | `control.py:631–719` missed newly created files and some client writes in rollback. Several configuration exceptions escaped recovery. | Journal the target’s write set, including missing files. Verify destinations and snapshots before restoration. Separate interrupted recovery from normal commands. |
| High | `control.py:17–33,348–406` tied launches to particular app builds, job names, model folders and a machine-specific template. | Versioned catalog with explicit argument arrays and adapter IDs. The executable, endpoint and model location come from each profile. |
| High | `main.swift:367–425` always queried one metrics endpoint, required Hermes for readiness, and ignored controller warnings and context mismatches. | Attach observations to the selected runtime and PID. Show reported context and warnings, distinguish listed from ready, and label speed as an estimate. |
| High | `main.swift:482–514` preferred a mutable support-directory controller over the bundled copy. These copies had drifted, including sampling code. | One bundled controller and an ad-hoc signed build. Failed status clears stale state and disables actions. |

## Validation so far

- The native setup window discovers GGUF and MLX candidates, accepts an explicit executable, estimates memory, and lists Ollama and LM Studio instances separately from managed servers.
- A local Apple Silicon test on macOS 26.5.1 switched from llama.cpp to MLX LM and back using tiny synthetic weights. llama.cpp generated two tokens. The test uncovered an older MLX LM cache-directory requirement; managed MLX profiles now use a private offline cache.
- Offline Swift and Python checks cover probe semantics, setup, telemetry, rollback conflicts and work arriving during a switch. A launchd fixture exercised start, switch, failed startup, restoration and stop, including from the packaged helper. Ollama and LM Studio responses were tested with fixtures.
- The local DMG includes a bundled controller. Ad-hoc signatures and image integrity were verified. This is not a notarized distribution.

## Next, in order

### 1. Prove safe handoffs before a stable release

- A final idle check still races new requests. Add a drain phase where the runtime supports it. Verify job definitions in addition to PID and listener ownership.
- The journal now guards restoration with content hashes. Add explicit phases and test abrupt exit after each write, disk full, refused shutdown and failed rollback. Show a recovery action and log location in the menu.
- Isolate optional integrations. Replace the narrow Hermes YAML edits with a round-trip parser, preserve user edits to sampling values, and support JSONC and alternate config locations for OpenCode. Keep client writes off by default.
- Run production GGUF and MLX models on clean Macs, including cold and warm starts, macOS 13 and a current release, sleep/wake, port collisions and missing tools.

### 2. Support the way people already run models

- Test read-only discovery on live Ollama and LM Studio servers. Support configurable loopback ports and authenticated APIs via Keychain.
- Split adapters into discovery, start/load, observation, drain and stop/unload capabilities. Validate adapter-specific options before changing a running process. Give third-party adapters versioned fixtures rather than loading arbitrary plugin code.
- Extend setup with editing, removal, command previews and **Test Connection**. Verify draft models and add architecture-specific cache estimates.

### 3. Make status worth trusting

- Record the source and age of each metric. Never infer tool use, vision support or output limits from a model name.
- Prefer completed-request timing when the runtime supplies it. Keep aggregate rates distinct from per-prompt speed and report heterogeneous slot windows individually.
- Replace five-second Python process launches and repeated process listings with a lightweight persistent helper or native service. Add adaptive backoff, log rotation, a redacted diagnostics export and measured idle CPU/energy budgets.

### 4. Package a release

Choose a license and publish a tested compatibility matrix. Verify installation and upgrades from a clean account. Sign and notarize the bundled app and disk image, then publish a Homebrew cask tied to the release.
