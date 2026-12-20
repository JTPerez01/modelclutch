"""On-demand discovery. Only contacts native, read-only loopback APIs."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil

from model_info import SHARD
from probes import fetch


def rows(payload, key):
    items = payload.get(key) if isinstance(payload, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else None


def ollama():
    base = "http://127.0.0.1:11434"
    installed = rows(fetch(base + "/api/tags"), "models")
    active = rows(fetch(base + "/api/ps"), "models")
    models = {}
    for entry in installed or []:
        name = entry.get("name") or entry.get("model")
        if isinstance(name, str) and name:
            models[name] = {"id": name, "state": "Installed" if active is not None else "Activity unknown"}
    for entry in active or []:
        name = entry.get("name") or entry.get("model")
        if isinstance(name, str) and name:
            models[name] = {"id": name, "state": "Loaded", "context": window(entry)}
    return {"name": "Ollama", "url": base + "/v1", "online": installed is not None or active is not None,
            "models": list(models.values())}


def window(entry):
    n = entry.get("context_length") if isinstance(entry, dict) else None
    return n if type(n) is int and 0 < n <= 2**31 - 1 else None


def studio():
    base = "http://127.0.0.1:1234"
    entries = rows(fetch(base + "/api/v1/models"), "models")
    models = []
    for entry in entries or []:
        key = entry.get("key")
        if not isinstance(key, str) or not key:
            continue
        instances = rows(entry, "loaded_instances")
        if not instances:
            models.append({"id": key, "state": "Installed" if instances == [] else "Activity unknown"})
        for instance in instances or []:
            mid = instance.get("id")
            models.append({"id": mid if isinstance(mid, str) and mid else key, "state": "Loaded",
                           "context": window(instance.get("config"))})
    return {"name": "LM Studio", "url": base + "/v1", "online": entries is not None, "models": models}


def scan(roots):
    """Bound work even if a user chooses a large tree; never follow directory links."""
    found = set()
    engines = set()
    remaining = 12000
    for root in roots:
        if not root.is_dir():
            continue
        for folder, dirs, files in os.walk(root):
            path = Path(folder)
            remaining -= 1 + len(files)
            if remaining < 0 or len(found) >= 300:
                return sorted(found), sorted(engines), True
            for env in ("env", "venv", ".venv"):
                binary = path / env / "bin/mlx_lm.server"
                if env in dirs and binary.is_file() and os.access(binary, os.X_OK):
                    engines.add(str(binary))
            dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                             and d not in {"env", "venv", "node_modules", "blobs", "__pycache__"}
                             and len(path.relative_to(root).parts) < 7)
            if "config.json" in files and any(f.endswith(".safetensors") for f in files):
                found.add(str(path))
            for name in files:
                if not name.lower().endswith(".gguf") or name.lower().startswith(("mmproj", "ggml-vocab")):
                    continue
                shard = SHARD.fullmatch(name)
                if not shard or shard.group(2) == "00001":
                    found.add(str(path / name))
                if len(found) >= 300:
                    return sorted(found), sorted(engines), True
    return sorted(found), sorted(engines), False


def discover(home, extra=None):
    roots = [home / d for d in ("Models", ".lmstudio/models", ".cache/huggingface/hub",
                                 "Library/Application Support/LM Studio/models")]
    if extra:
        roots = [Path(extra).expanduser().absolute()]
    search = os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", str(home / ".local/bin"),
                              str(home / ".lmstudio/bin"), *filter(None, os.get_exec_path())])
    with ThreadPoolExecutor(max_workers=2) as pool:
        remote = [pool.submit(probe) for probe in (ollama, studio)]
        paths, engines, limited = scan(roots)
        servers = [task.result() for task in remote]
    for server, cli in zip(servers, ("ollama", "lms")):
        app = server["name"] + ".app"
        server["installed"] = bool(shutil.which(cli, path=search) or (Path("/Applications") / app).is_dir()
                                   or (home / "Applications" / app).is_dir() or server["online"])
    return {"paths": paths, "limited": limited, "servers": servers, "environments": engines,
            "llama": shutil.which("llama-server", path=search), "mlx": shutil.which("mlx_lm.server", path=search)}
