import ctypes
import fcntl
import hashlib
import shutil
import tempfile
import json
import os
from pathlib import Path
import plistlib
import re
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit
from catalog import JOB_PREFIX, add_model, arguments, load_catalog, refresh_contexts
from model_info import gguf_files, inspect_model, mlx_files
from probes import NO_ACTIVITY_PROBE, Observation, fetch, observe, reasoning_caps

HOME = Path.home()
HERMES = HOME / ".local/bin/hermes"
DOMAIN = f"gui/{os.getuid()}"
GATEWAY = "ai.hermes.gateway"
DASHBOARD = "local.modelclutch.dashboard"
SUPPORT = HOME / "Library/Application Support/ModelClutch"
CATALOG = SUPPORT / "catalog.json"
SELECTION = SUPPORT / "selection.json"
HERMES_CONFIG = HOME / ".hermes/config.yaml"
JOURNAL = SUPPORT / "switch-in-progress"
WEB = "http://127.0.0.1:9119/"
OPENCODE_CONFIG = HOME / ".config/opencode/opencode.json"
LOG = HOME / "Library/Logs/ModelClutch.log"
WARNINGS = []
SYSTEM = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
RUSAGE = SYSTEM.proc_pid_rusage
RUSAGE.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_void_p)

def log(message):
    try:
        with LOG.open("a") as file:
            file.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except OSError:
        pass

SIGNATURE_CACHE = SUPPORT / ".log-signature"
SIGNATURE_KEYS = ("model", "model_id", "runtime_id", "context", "gateway", "telegram",
                  "dashboard", "enabled", "model_busy", "warnings", "chain")

def state_signature(state):
    return json.dumps({key: state.get(key) for key in SIGNATURE_KEYS}, sort_keys=True)

def log_state_change(state):
    try:
        current = state_signature(state)
        previous = SIGNATURE_CACHE.read_text() if SIGNATURE_CACHE.is_file() else None
        if current == previous:
            return
        if previous is None:
            chain = state.get("chain") or {}
            summary = " ".join(f"{key}={state.get(key)}" for key in SIGNATURE_KEYS if key != "chain")
            summary += " chain=" + ",".join(f"{name}={chain.get(name)}" for name in ("selected", "runtime", "hermes", "opencode"))
            message = "state: " + summary
        else:
            old, new = json.loads(previous), json.loads(current)
            changes = [f"{key}: {old.get(key)} -> {new.get(key)}" for key in SIGNATURE_KEYS if old.get(key) != new.get(key)]
            message = "state changed: " + (", ".join(changes) if changes else "no signature change")
        SIGNATURE_CACHE.write_text(current)
        log(message)
    except (OSError, ValueError):
        pass

def command(*args, timeout=12, check=False):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip()).splitlines()
        raise RuntimeError(detail[0][:230] if detail else f"{Path(args[0]).name} failed")
    return result.stdout if result.returncode == 0 else ""

def launch(*args, check=False):
    return command("/bin/launchctl", *args, check=check)

def jobs():
    result = {}
    lines = launch("list", check=True).splitlines()
    if not lines or not lines[0].startswith("PID"):
        raise RuntimeError("Could not read launchd job status.")
    for pid, _, name in [line.split(None, 2) for line in lines[1:] if line.strip()]:
        result[name] = int(pid) if pid.isdecimal() else None
    return result

def gateway_state():
    try:
        state = json.loads((HOME / ".hermes/gateway_state.json").read_text())
        os.kill(int(state["pid"]), 0)
        return state
    except (OSError, ValueError, KeyError, TypeError):
        return {}

def dashboard_listener():
    output = command("/usr/sbin/lsof", "-nP", "-iTCP:9119", "-sTCP:LISTEN", "-Fp")
    pids = {int(line[1:]) for line in output.splitlines() if re.fullmatch(r"p\d+", line)}
    for pid in pids:
        process = command("/bin/ps", "-ww", "-p", str(pid), "-o", "uid=,command=").strip()
        uid, _, argv = process.partition(" ")
        if uid == str(os.getuid()) and str(HOME / ".hermes/tools") in argv and re.search(r"\bdashboard(?:\s|$)", argv) and "hermes_cli.main" in argv:
            return pid, True
    return None, bool(pids)

def footprint(pid):
    data = (ctypes.c_uint64 * 12)()
    if pid and RUSAGE(pid, 0, ctypes.byref(data)) == 0:
        return round(data[9] / 2**30, 2)
    return None


def memory_pressure():
    level = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(level))
    if SYSTEM.sysctlbyname(b"kern.memorystatus_vm_pressure_level", ctypes.byref(level),
                           ctypes.byref(size), None, 0) == 0:
        return {1: "Normal", 2: "Elevated", 4: "Critical"}.get(level.value)
    return None

def read_json(path):
    return json.loads(path.read_text())


def atomic_write(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if path.exists():
            temp.chmod(path.stat().st_mode & 0o777)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, value):
    atomic_write(path, (json.dumps(value, indent=2) + "\n").encode())


def digest(path):
    if path.is_symlink():
        raise RuntimeError(f"Refusing to replace symlink: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def switch_write(path, data):
    """Record the intended replacement *before* renaming, so either crash state is recoverable."""
    manifest = JOURNAL / "info.json"
    detail = read_json(manifest)
    entry = next((item for item in detail["files"] if item["path"] == str(path)), None)
    if entry is None or digest(path) != entry["before"]:
        raise RuntimeError(f"{path.name} changed during the switch. No overwrite attempted.")
    if not isinstance(data, bytes):
        data = (json.dumps(data, indent=2) + "\n").encode()
    entry["after"] = hashlib.sha256(data).hexdigest()
    write_json(manifest, detail)
    atomic_write(path, data)


def model_available(model):
    path = Path(model["path"])
    if path.is_dir():
        return (path / "config.json").is_file() and any(path.glob("*.safetensors"))
    if not path.is_file():
        return False
    try:
        return all(part.is_file() for part in gguf_files(path))
    except ValueError:
        return False


def context_for(selection, runtime_id, model_id, model):
    maximum = model.get("max_context")
    if maximum is None:
        return model["context"]
    context = selection.get("contexts", {}).get(runtime_id, {}).get(model_id)
    if type(context) is int and 2048 <= context <= maximum:
        return context
    return model["context"]


def set_context(selection, context):
    selection.setdefault("contexts", {}).setdefault(selection["runtime"], {})[selection["model"]] = context


def validate_context(model, context):
    if model.get("max_context") is not None and not 2048 <= context <= model["max_context"]:
        raise RuntimeError(f"Context must be between 2,048 and {model['max_context']:,} tokens.")


def hermes_context():
    try:
        match = re.search(r"(?m)^  context_length:[ \t]*\"?(\d+)\"?", HERMES_CONFIG.read_text())
        return int(match.group(1)) if match else None
    except OSError:
        return None


def opencode_state(runtime, model_id, warnings):
    spec = (runtime["models"].get(model_id) or {}).get("opencode") or {}
    if not spec:
        return None
    state = {"provider": spec.get("provider"), "model": spec.get("model"), "path": str(OPENCODE_CONFIG), "context": None}
    try:
        entry = read_json(OPENCODE_CONFIG)["providers"][spec["provider"]]["models"][spec["model"]]
        value = (entry.get("limit") or {}).get("context")
        state["context"] = value if type(value) is int and value > 0 else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        warnings.append(f"OpenCode entry unreadable: {spec.get('provider')}/{spec.get('model')}")
    return state


def resolve_selection(selection, catalog):
    """Use the saved selection when installed, otherwise the first installed model."""
    runtime = catalog.get(selection.get("runtime")) or {}
    model = runtime.get("models", {}).get(selection.get("model"))
    if model and model_available(model):
        return selection, None
    candidates = []
    if runtime:
        candidates = [(selection["runtime"], mid, item)
                      for mid, item in runtime.get("models", {}).items() if model_available(item)]
        spec = (model or {}).get("opencode")
        if spec:
            preferred = [candidate for candidate in candidates if candidate[2].get("opencode") == spec]
            if preferred:
                candidates = preferred
    if not candidates:
        for runtime_id, item in catalog.items():
            candidates = [(runtime_id, mid, model)
                          for mid, model in item.get("models", {}).items() if model_available(model)]
            if candidates:
                break
    if not candidates:
        raise RuntimeError("No installed models. Edit catalog.json to point to a GGUF file or MLX directory.")
    runtime_id, model_id, _ = candidates[0]
    note = (f"Saved model is missing; using {runtime_id}/{model_id}." if selection else None)
    resolved = dict(selection, runtime=runtime_id, model=model_id)
    return resolved, note


def saved():
    return read_json(SELECTION) if SELECTION.is_file() else {}


def owns_port(runtime, pid):
    port = urlsplit(runtime["base_url"]).port
    output = command("/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp")
    return f"p{pid}" in output.splitlines()


def status(catalog):
    previous = saved()
    selection, fallback = resolve_selection(previous, catalog.runtimes)
    warnings = list(WARNINGS)
    if fallback:
        warnings.append(fallback)
    runtime_id, model_id = selection["runtime"], selection["model"]
    live = jobs()
    runtime = catalog.runtimes[runtime_id]
    active = {job for job in live if job.startswith(JOB_PREFIX)}
    if active and (active != {runtime["job"]} or not previous or fallback):
        raise RuntimeError("Running jobs disagree with the saved selection. Check launchctl list and catalog.json.")
    pid = live.get(runtime["job"])
    info = Observation("Off", False)
    if pid:
        info = observe(runtime, model_id) if owns_port(runtime, pid) else Observation("No listener")
    elif active:
        info = Observation("Exited", False)
    gateway = gateway_state() if catalog.hermes and live.get(GATEWAY) else {}
    platforms = gateway.get("platforms") or {}
    dashboard, occupied = dashboard_listener() if catalog.hermes else (None, False)
    qualifier = command("/bin/ps", "-p", str(pid), "-o", "%cpu=").strip() if pid else ""
    selected = context_for(selection, runtime_id, model_id, runtime["models"][model_id])
    opencode = opencode_state(runtime, model_id, warnings) if catalog.opencode else None
    chain = {"selected": selected,
             "runtime": info.context,
             "hermes": hermes_context() if catalog.hermes else None,
             "opencode": opencode and opencode["context"]}
    for source, value in chain.items():
        if isinstance(value, int) and value != selected:
            warnings.append(f"Context: requested {selected:,}, {source} reports {value:,}.")
    busy = True if gateway.get("active_agents") or gateway.get("active_work") else info.busy
    gateway_unknown = catalog.hermes and bool(live.get(GATEWAY)) and not gateway
    if gateway_unknown:
        busy = None
    blocker = None
    confirmation_pid = None
    if busy is True:
        blocker = "Requests in progress. Wait before switching or stopping."
    elif busy is None:
        adapter = runtime["adapter"]
        can_confirm = info.available and not gateway_unknown
        if (can_confirm and (adapter in NO_ACTIVITY_PROBE or adapter == "splash")
                and runtime.get("allow_unverified_stop")):
            warnings.append("Activity unknown. Stopping may interrupt requests.")
        elif can_confirm and adapter == "splash":
            confirmation_pid = pid
            warnings.append("Splash activity is unknown. Switching or stopping requires confirmation.")
        else:
            blocker = "Activity unknown. Stop and switch are locked until the runtime responds."
    return {
        "model": info.state,
        "pid": pid,
        "speed": info.speed,
        "requests_active": info.active,
        "requests_waiting": info.waiting,
        "ttft_ms": info.ttft_ms,
        "pressure": memory_pressure(),
        "base_url": runtime["base_url"],
        "stop_blocker": blocker,
        "stop_confirmation_pid": confirmation_pid,
        "model_id": model_id,
        "runtime_id": runtime_id,
        "selection_valid": fallback is None,
        "context": selected,
        "chain": chain,
        "opencode": opencode,
        "warnings": warnings,
        "runtimes": [
            {"id": key, "name": item["name"], "models": [
                {"id": mid, "name": m["name"], "available": model_available(m), "path": m["path"],
                 "context": context_for(selection, key, mid, m), "max_context": m.get("max_context")}
                for mid, m in item["models"].items()
            ]}
            for key, item in catalog.runtimes.items()
        ],
        "model_busy": busy,
        "model_gib": footprint(pid),
        "model_cpu": qualifier,
        "gateway": ("Running" if gateway.get("gateway_state") == "running" else ("Starting" if live.get(GATEWAY) else "Off")) if catalog.hermes else None,
        "telegram": (platforms.get("telegram") or {}).get("state"),
        "dashboard": ("Online" if dashboard else ("Port in use" if occupied else "Off")) if catalog.hermes else None,
        "enabled": bool(active) or (catalog.hermes and GATEWAY in live),
    }


def wait_for(predicate, seconds, message):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.5)
    raise RuntimeError(message)

def agent_path(label):
    folder = HOME / "Library/LaunchAgents" if label == GATEWAY else SUPPORT
    return folder / f"{label}.plist"


def activate(label):
    plist = agent_path(label)
    if not plist.is_file():
        raise RuntimeError(f"Missing LaunchAgent: {plist}.")
    log(f"activate {label}")
    if label not in jobs():
        launch("bootstrap", DOMAIN, str(plist), check=True)
    if not jobs().get(label):
        launch("kickstart", f"{DOMAIN}/{label}", check=True)

def deactivate(label):
    log(f"deactivate {label}")
    if label in jobs():
        launch("bootout", f"{DOMAIN}/{label}", check=True)
        wait_for(lambda: label not in jobs(), 25, f"{label} is still stopping")

def set_model_config(data, model_id, base_url, context):
    updated = {
        "provider": "custom", "default": json.dumps(model_id), "base_url": base_url,
        "api_mode": "chat_completions", "context_length": str(context),
    }
    block = re.search(r"(?m)^model:[ \t]*(?:#.*)?\n(?:[ \t].*(?:\n|$)|\n)*", data)
    if block is None:
        raise RuntimeError("Hermes config needs a model section")
    text = block.group()
    for field, value in updated.items():
        pattern = rf"(?m)^  {field}:[^\r\n]*"
        text, count = re.subn(pattern, lambda _: f"  {field}: {value}", text, count=1)
        if not count:
            text = text.rstrip() + f"\n  {field}: {value}\n"
    return data[:block.start()] + text + data[block.end():]


def preflight(selection, catalog):
    rt, model_id = selection["runtime"], selection["model"]
    runtime = catalog.runtimes[rt]
    model = runtime["models"][model_id]
    if not model_available(model):
        raise RuntimeError(f"Model files are missing for {model['name']}")
    if Path(model["path"]).is_dir():
        for part in mlx_files(Path(model["path"])):
            if not part.is_file() or not part.stat().st_size:
                raise RuntimeError(f"Missing or empty model shard: {part.name}")
    context = context_for(selection, rt, model_id, model)
    validate_context(model, context)
    executable = Path(runtime["command"][0])
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise RuntimeError(f"Check the executable for {runtime['name']}: {executable}")
    if "settings_path" in runtime:
        if not isinstance(read_json(Path(runtime["settings_path"]))["models"], dict):
            raise ValueError("Invalid oMLX settings file.")
    if catalog.hermes:
        if not os.access(HERMES, os.X_OK) or not agent_path(GATEWAY).is_file():
            raise RuntimeError("Check the Hermes CLI and gateway LaunchAgent.")
        set_model_config(HERMES_CONFIG.read_text(), model_id, runtime["base_url"], context)
    if runtime["adapter"] == "magnitude" and not os.access(HOME / ".magnitude/bin/magnitude", os.X_OK):
        raise RuntimeError("Magnitude CLI is missing.")
    if runtime["adapter"] in NO_ACTIVITY_PROBE and not runtime.get("allow_unverified_stop"):
        raise RuntimeError("No activity probe. See allow_unverified_stop in README before starting.")


def configure(selection, catalog):
    rt, model_id = selection["runtime"], selection["model"]
    runtime = catalog.runtimes[rt]
    model = runtime["models"][model_id]
    context = context_for(selection, rt, model_id, model)
    log(f"configure: runtime={rt} model={model_id} context={context}")
    plist_path = agent_path(runtime["job"])
    output = str(SUPPORT / f"{rt}.log")
    plist = {"Label": runtime["job"], "ProgramArguments": arguments(runtime, model_id, context),
             "WorkingDirectory": str(HOME), "StandardOutPath": output, "StandardErrorPath": output}
    if runtime["adapter"] == "mlx":
        # Older MLX LM servers fail GET /v1/models if the Hub cache doesn't exist.
        # These profiles load explicit local paths, not a shared model cache.
        cache = SUPPORT / "mlx-hub"
        cache.mkdir(mode=0o700, exist_ok=True)
        plist["EnvironmentVariables"] = {"HF_HUB_CACHE": str(cache), "HF_HUB_OFFLINE": "1"}
    if "settings_path" in runtime:
        path = Path(runtime["settings_path"])
        settings = read_json(path)
        models = settings["models"]
        model_settings = models.setdefault(model_id, {})
        model_settings.update(model.get("settings", {}))
        model_settings["max_context_window"] = context
        for mid, item in models.items():
            item["is_default"] = item["is_pinned"] = mid == model_id
        switch_write(path, settings)
    switch_write(plist_path, plistlib.dumps(plist))
    log(f"plist: wrote {plist_path.name}")
    save_selection(selection, runtime, context, catalog)


def sync_opencode(catalog, selection, model, runtime):
    """Align the mapped OpenCode entry with the chosen context and the reasoning
    levels the *running* server advertises. Called once the runtime is up, so a
    single journal-guarded write covers both."""
    spec = model.get("opencode") or {}
    if not spec:
        return None
    context = context_for(selection, selection["runtime"], selection["model"], model)
    caps = reasoning_caps(runtime, selection["model"])
    try:
        data = read_json(OPENCODE_CONFIG)
        entry = data["providers"][spec["provider"]]["models"][spec["model"]]
    except (OSError, ValueError, KeyError):
        WARNINGS.append(f"OpenCode sync skipped: no entry for {spec.get('provider')}/{spec.get('model')} in {OPENCODE_CONFIG}")
        log(f"opencode: skipped, entry missing ({spec.get('provider')}/{spec.get('model')})")
        return None
    changes = []
    old = (entry.get("limit") or {}).get("context")
    if old != context:
        entry.setdefault("limit", {})["context"] = context
        changes.append(f"limit.context {old} -> {context}")
    if caps is None:
        WARNINGS.append(f"OpenCode reasoning unchanged: {runtime['name']} did not describe {selection['model']}.")
        log(f"opencode: reasoning unchanged, server did not describe {selection['model']}")
    else:
        efforts, default = caps
        if efforts:
            current = (entry.get("body") or {}).get("reasoning_effort")
            active = current if current in efforts else (default if default in efforts else efforts[0])
            capabilities = entry.setdefault("capabilities", {})
            reasoning = capabilities.get("reasoning") or {}
            if reasoning.get("supported") is not True or reasoning.get("effort") != efforts:
                capabilities["reasoning"] = {"supported": True, "effort": efforts}
                changes.append(f"capabilities.reasoning.effort {reasoning.get('effort')} -> {efforts}")
            body = entry.setdefault("body", {})
            if current != active:
                body["reasoning_effort"] = active
                changes.append(f"body.reasoning_effort {current} -> {active}")
        elif "reasoning" in entry.get("capabilities", {}) or "reasoning_effort" in entry.get("body", {}):
            entry.get("capabilities", {}).pop("reasoning", None)
            entry.get("body", {}).pop("reasoning_effort", None)
            changes.append("removed reasoning capability")
    if not changes:
        return None
    switch_write(OPENCODE_CONFIG, data)
    log(f"opencode: {spec['model']} " + "; ".join(changes))
    return {"model": spec["model"], "changes": changes}


def apply_sampling_profile(config, selection, profile):
    """Temporarily apply per-model penalties. Restore the prior values on exit."""
    saved = selection.pop("previous_penalties", {})
    if not saved and not profile:
        return config
    match = re.search(r"(?m)^model:[ \t]*(?:#.*)?(?:\n(?:[ \t].*)?)*", config)
    if not match:
        raise RuntimeError("Missing Hermes model configuration")
    block = match.group()
    for key in ("presence_penalty", "frequency_penalty", "repetition_penalty", "temperature", "top_p", "top_k", "min_p"):
        pattern = rf"(?m)^  {key}:[^\r\n]*"
        old = re.search(pattern, block)
        if key in profile:
            saved.setdefault(key, old.group() if old else None)
            line = f"  {key}: {profile[key]}"
        elif key in saved:
            line = saved[key]
        else:
            continue
        if line is None:
            block = re.sub(pattern + r"\n?", "", block, count=1)
        elif old:
            block = block[:old.start()] + line + block[old.end():]
        else:
            block = block.rstrip() + "\n" + line + "\n"
    if profile:
        selection["previous_penalties"] = saved
    return config[:match.start()] + block + config[match.end():]


def save_selection(selection, runtime, context, catalog):
    model = runtime["models"][selection["model"]]
    if catalog.hermes:
        config = set_model_config(HERMES_CONFIG.read_text(), selection["model"], runtime["base_url"], context)
        config = apply_sampling_profile(config, selection, model.get("penalty_override", {}))
        switch_write(HERMES_CONFIG, config.encode())
    set_context(selection, context)
    switch_write(SELECTION, selection)


def check_port(runtime):
    url = urlsplit(runtime["base_url"])
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((url.hostname, url.port))
        except OSError as exc:
            raise RuntimeError(f"Port {url.port} unavailable: {exc}") from exc


def start_runtime(selection, catalog):
    runtime_id, model_id = selection["runtime"], selection["model"]
    runtime = catalog.runtimes[runtime_id]
    job = runtime["job"]
    check_port(runtime)
    activate(job)

    def listening():
        pid = jobs().get(job)
        if not pid:
            raise RuntimeError(f"{runtime['name']} exited. Check {runtime_id}.log.")
        return owns_port(runtime, pid)

    if runtime["adapter"] == "magnitude":
        wait_for(lambda: listening() and fetch(runtime["base_url"] + "/models"), 45, "Magnitude did not start.")
        command(str(HOME / ".magnitude/bin/magnitude"), "models", "load", model_id, timeout=200, check=True)
    wait_for(lambda: listening() and observe(runtime, model_id).available,
             240, f"{runtime['name']} did not advertise {model_id}. Check {runtime_id}.log.")


def start_gateway():
    activate(GATEWAY)
    wait_for(lambda: gateway_state().get("gateway_state") == "running", 65, "Hermes gateway did not become ready.")


def stop_stack(catalog, runtime_id, expected=None, confirmed_pid=None):
    job = catalog.runtimes[runtime_id]["job"]
    if catalog.hermes and GATEWAY in jobs():
        command(str(HERMES), "gateway", "stop", timeout=115, check=True)
        deactivate(GATEWAY)
        if expected and expected["pid"]:
            verify_idle(catalog, expected, confirmed_pid)
    if expected and jobs().get(job) != expected["pid"]:
        raise RuntimeError("The runtime process changed. Refresh and try again.")
    deactivate(job)


def require_idle(catalog, confirmed_pid=None):
    state = status(catalog)
    if confirmed_pid is not None and confirmed_pid != state["pid"]:
        raise RuntimeError("The runtime process changed. Refresh and try again.")
    if state["stop_blocker"]:
        raise RuntimeError(state["stop_blocker"])
    if state["stop_confirmation_pid"] is not None and confirmed_pid is None:
        raise RuntimeError("Splash activity is unknown. Confirm in ModelClutch before switching or stopping.")
    return state


def verify_idle(catalog, expected, confirmed_pid=None):
    current = require_idle(catalog, confirmed_pid)
    if any(current[key] != expected[key] for key in ("runtime_id", "model_id", "pid", "context")):
        raise RuntimeError("Active model or process changed during preparation.")


def turn_off(catalog, confirmed_pid=None):
    state = require_idle(catalog, confirmed_pid)
    stop_stack(catalog, state["runtime_id"], expected=state, confirmed_pid=confirmed_pid)
    if catalog.hermes:
        deactivate(DASHBOARD)


def snapshots(catalog, target):
    runtime = catalog.runtimes[target["runtime"]]
    paths = [SELECTION, agent_path(runtime["job"])]
    if catalog.hermes:
        paths.append(HERMES_CONFIG)
    if "settings_path" in runtime:
        paths.append(Path(runtime["settings_path"]))
    if catalog.opencode and runtime["models"][target["model"]].get("opencode") and OPENCODE_CONFIG.is_file():
        paths.append(OPENCODE_CONFIG)
    return paths


def record_switch(catalog, target, state):
    staged = Path(tempfile.mkdtemp(dir=SUPPORT, prefix=".switch-"))
    try:
        files = []
        for index, path in enumerate(snapshots(catalog, target)):
            if path.is_symlink():
                raise RuntimeError(f"Cannot safely replace symlink: {path}")
            existed = path.exists()
            if existed:
                shutil.copy2(path, staged / str(index))
            files.append({"path": str(path), "before": digest(staged / str(index))})
        write_json(staged / "info.json", {
            "version": 2, "was_on": bool(state["pid"]), "gateway_on": state["gateway"] == "Running",
            "target": {"runtime": target["runtime"], "model": target["model"]}, "files": files,
        })
        if JOURNAL.exists():
            raise RuntimeError(f"A rollback journal already exists at {JOURNAL}.")
        staged.rename(JOURNAL)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise


def restore_switch(catalog, *, automatic=False):
    details = read_json(JOURNAL / "info.json")
    target = details["target"]
    paths = snapshots(catalog, target)
    if details["version"] != 2 or [str(p) for p in paths] != [f["path"] for f in details["files"]]:
        raise RuntimeError("Catalog and rollback journal disagree. Check the original catalog.")
    def validate():
        for index, entry in enumerate(details["files"]):
            if digest(JOURNAL / str(index)) != entry["before"]:
                raise RuntimeError(f"Missing or damaged snapshot: {paths[index].name}.")
            if digest(paths[index]) not in (entry["before"], entry.get("after", entry["before"])):
                raise RuntimeError(f"{paths[index].name} changed outside ModelClutch. Reconcile edits before recovery.")
    validate()
    if automatic:
        runtime = catalog.runtimes[target["runtime"]]
        pid = jobs().get(runtime["job"])
        if pid and owns_port(runtime, pid) and observe(runtime, target["model"]).busy is True:
            raise RuntimeError("New runtime is busy. Finish requests before recovery.")
        stop_stack(catalog, target["runtime"])
    elif any(label.startswith(JOB_PREFIX) or (catalog.hermes and label == GATEWAY) for label in jobs()):
        raise RuntimeError("Recovery requires stopped runtime and gateway jobs. See README.")
    validate()
    for index, path in enumerate(paths):
        entry = details["files"][index]
        if digest(path) == entry["before"]:
            continue
        if entry["before"] is not None:
            atomic_write(path, (JOURNAL / str(index)).read_bytes())
        else:
            path.unlink(missing_ok=True)
    if details["was_on"]:
        start_runtime(read_json(SELECTION), catalog)
    if details["gateway_on"] and catalog.hermes:
        start_gateway()
    shutil.rmtree(JOURNAL)


def apply_selection(catalog, selection, context=None, confirmed_pid=None):
    model = catalog.runtimes.get(selection["runtime"], {}).get("models", {}).get(selection["model"])
    if not model or not model_available(model):
        raise RuntimeError("Select an installed model for that runtime.")
    if context is not None:
        validate_context(model, context)
        if model.get("max_context") is not None:
            set_context(selection, context)
    preflight(selection, catalog)
    state = require_idle(catalog, confirmed_pid)
    target = catalog.runtimes[selection["runtime"]]
    current = catalog.runtimes[state["runtime_id"]]
    if not state["pid"] or urlsplit(target["base_url"]).port != urlsplit(current["base_url"]).port:
        check_port(target)
    record_switch(catalog, selection, state)
    try:
        if state["pid"]:
            verify_idle(catalog, state, confirmed_pid)
    except (Exception, KeyboardInterrupt):
        # Nothing has been stopped or written; no recovery is required.
        shutil.rmtree(JOURNAL)
        raise
    try:
        stop_stack(catalog, state["runtime_id"], expected=state, confirmed_pid=confirmed_pid)
    except (Exception, KeyboardInterrupt) as exc:
        # Nothing has been reconfigured. Never retry a refused stop as part of rollback.
        raise RuntimeError(f"Could not confirm shutdown: {exc}. Check the recovery journal.") from exc
    try:
        configure(selection, catalog)
        start_runtime(selection, catalog)
        if catalog.opencode:
            sync_opencode(catalog, selection, model, target)
        if catalog.hermes:
            start_gateway()
    except (Exception, KeyboardInterrupt) as exc:
        try:
            restore_switch(catalog, automatic=True)
        except Exception as recovery:
            raise RuntimeError(f"Switch failed: {exc}. Rollback needs attention: {recovery}") from recovery
        raise RuntimeError(f"Switch failed and the prior selection was restored: {exc}") from exc
    shutil.rmtree(JOURNAL)


def turn_on(catalog):
    selection, fallback = resolve_selection(saved(), catalog.runtimes)
    if fallback:
        log(fallback)
        WARNINGS.append(fallback)
    apply_selection(catalog, selection)


def open_dashboard(catalog):
    if not catalog.hermes or not status(catalog)["enabled"]:
        raise RuntimeError("Enable Hermes and start a model first.")
    pid, occupied = dashboard_listener()
    if occupied and not pid:
        raise RuntimeError("Another app is listening on dashboard port 9119.")
    if not pid:
        path = agent_path(DASHBOARD)
        log = str(SUPPORT / "dashboard.log")
        # Bootstrap on demand and leave the dashboard stopped at future logins.
        atomic_write(path, plistlib.dumps({
            "Label": DASHBOARD,
            "ProgramArguments": [str(HERMES), "dashboard", "--host", "127.0.0.1", "--port", "9119", "--skip-build", "--no-open"],
            "WorkingDirectory": str(HOME),
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }))
        activate(DASHBOARD)
    wait_for(lambda: dashboard_listener()[0] and fetch(WEB, raw=True), 35, "Dashboard did not open. Check dashboard.log.")

def main():
    try:
        action = sys.argv[1] if len(sys.argv) > 1 else "status"
        if action == "discover":
            from discovery import discover
            print(json.dumps(discover(HOME, sys.argv[2] if len(sys.argv) > 2 else None)))
            return 0
        if action == "inspect":
            print(json.dumps(inspect_model(sys.argv[2])))
            return 0
        if action in ("add", "refresh"):
            SUPPORT.mkdir(parents=True, exist_ok=True)
        elif not CATALOG.is_file():
            raise RuntimeError("Choose Set Up Models… to add your first model.")
        with (SUPPORT / "control.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another ModelClutch operation is in progress.")
            if JOURNAL.exists() and action != "recover":
                raise RuntimeError("Interrupted switch. Check switch-in-progress and run control.py recover. See README.")
            if action == "add":
                if CATALOG.is_symlink():
                    raise RuntimeError("Edit a symlinked catalog manually.")
                content = CATALOG.read_text() if CATALOG.exists() else None
                data, runtime, mid = add_model(content, json.loads(sys.argv[2]))
                if content != (CATALOG.read_text() if CATALOG.exists() else None):
                    raise RuntimeError("The catalog changed. Try again.")
                write_json(CATALOG, data)
                print(json.dumps({"runtime": runtime, "model": mid}))
                return 0
            if action == "refresh":
                if CATALOG.is_symlink():
                    raise RuntimeError("Edit a symlinked catalog manually.")
                content = CATALOG.read_text() if CATALOG.exists() else None
                if content is None:
                    print(json.dumps({"changes": []}))
                    return 0
                data, changes = refresh_contexts(content)
                if content != CATALOG.read_text():
                    raise RuntimeError("The catalog changed. Try again.")
                if changes:
                    write_json(CATALOG, data)
                    log("context refresh: " + "; ".join(changes))
                print(json.dumps({"changes": changes}))
                return 0
            catalog = load_catalog(CATALOG)
            if action == "restart":
                selection = saved()
                selection.update(runtime=sys.argv[2], model=sys.argv[3])
                confirmed_pid = int(sys.argv[5]) if len(sys.argv) > 5 else None
                apply_selection(catalog, selection, int(sys.argv[4]), confirmed_pid)
            elif action == "off":
                confirmed_pid = int(sys.argv[2]) if len(sys.argv) > 2 else None
                turn_off(catalog, confirmed_pid)
            elif action != "status":
                {"on": turn_on, "dashboard": open_dashboard, "recover": restore_switch}[action](catalog)
            state = status(catalog)
            log_state_change(state)
        print(json.dumps(state))
    except Exception as exc:
        if len(sys.argv) > 1 and sys.argv[1] != "status":
            log(f"error: {exc}")
        print(json.dumps({"error": str(exc)}))
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
