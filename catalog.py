"""Local catalog v1. Profile IDs identify instances; adapters describe their APIs."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from probes import ADAPTERS
from model_info import inspect_model, native_context


JOB_PREFIX = "local.modelclutch.runtime."
FIELDS = {"{path}", "{id}", "{host}", "{port}", "{context}"}


@dataclass(frozen=True)
class Catalog:
    runtimes: dict
    hermes: bool = False
    opencode: bool = False


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate catalog key: {key}")
        result[key] = value
    return result


def text(value):
    return isinstance(value, str) and value.strip() and not any(ord(c) < 32 for c in value)


def local_path(value, field):
    require(text(value) and value.startswith(("/", "~/")), f"{field}: use an absolute or ~/ path.")
    return str(Path(value).expanduser())


def load_catalog(path):
    return parse_catalog(path.read_text())


def parse_catalog(content):
    data = json.loads(content, object_pairs_hook=unique_keys)
    require(isinstance(data, dict) and type(data.get("schema_version")) is int
            and data["schema_version"] == 1, "Expected catalog schema_version 1.")
    runtimes = data.get("runtimes")
    require(isinstance(runtimes, dict) and runtimes, "Configure at least one runtime.")
    options = data.get("integrations", {})
    require(isinstance(options, dict) and all(k in ("hermes", "opencode") and type(v) is bool
            for k, v in options.items()), "integrations accepts hermes and opencode booleans.")
    for key, runtime in runtimes.items():
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key), f"Invalid runtime ID: {key}")
        require(isinstance(runtime, dict) and text(runtime.get("name")), f"{key}: name required.")
        require("job" not in runtime, f"{key}: job labels are assigned by ModelClutch.")
        runtime["job"] = JOB_PREFIX + key
        adapter = runtime.get("adapter")
        require(text(adapter) and adapter in ADAPTERS, f"{key}: unknown adapter {adapter}.")
        require(type(runtime.get("allow_unverified_stop", False)) is bool,
                f"{key}: allow_unverified_stop must be boolean.")
        url = runtime.get("base_url")
        require(text(url) and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}(/[\w.-]+)*/v1/?", url)
                and urlsplit(url).port, f"{key}: expected http://127.0.0.1:PORT/v1.")
        runtime["base_url"] = url.rstrip("/")
        argv = runtime.get("command")
        require(isinstance(argv, list) and argv and all(map(text, argv)), f"{key}: command array required.")
        argv[0] = local_path(argv[0], f"{key} command")
        for arg in argv:
            require(not ("{" in arg or "}" in arg) or arg in FIELDS, f"{key}: bad placeholder {arg}.")
        if "settings_path" in runtime:
            require(adapter == "omlx", f"{key}: settings_path requires omlx.")
            runtime["settings_path"] = local_path(runtime["settings_path"], f"{key} settings")
        models = runtime.get("models")
        require(isinstance(models, dict) and models, f"{key}: models required.")
        for mid, model in models.items():
            label = f"{key}/{mid}"
            require(text(mid) and isinstance(model, dict) and text(model.get("name")),
                    f"{label}: model ID and name required.")
            model["path"] = local_path(model.get("path"), label)
            context, maximum = model.get("context"), model.get("max_context")
            require(type(context) is int and 0 < context <= 2**31 - 1, f"{label}: invalid context.")
            if maximum is not None:
                require(type(maximum) is int and 2048 <= context <= maximum <= 2**31 - 1,
                        f"{label}: expected 2048 ≤ context ≤ max_context.")
                require("{context}" in argv or "settings_path" in runtime,
                        f"{label}: configure a context argument or omit max_context.")
            if "opencode" in model:
                spec = model["opencode"]
                require(isinstance(spec, dict) and text(spec.get("provider")) and text(spec.get("model")),
                        f"{label}: invalid OpenCode mapping.")
            require(isinstance(model.get("settings", {}), dict), f"{label}: invalid settings.")
            profile = model.get("penalty_override", {})
            require(isinstance(profile, dict) and all(type(v) in (int, float) for v in profile.values()),
                    f"{label}: expected numeric sampling overrides.")
    return Catalog(runtimes, **options)


def arguments(runtime, model_id, context):
    url = urlsplit(runtime["base_url"])
    fields = {"{path}": runtime["models"][model_id]["path"], "{id}": model_id,
              "{host}": url.hostname, "{port}": str(url.port), "{context}": str(context)}
    return [fields.get(arg, arg) for arg in runtime["command"]]


def add_model(content, request):
    """Build an additive catalog edit. Never change a user's existing command or model."""
    data = (json.loads(content, object_pairs_hook=unique_keys) if content is not None
            else {"schema_version": 1, "runtimes": {}})
    if content is not None:
        parse_catalog(content)
    info = inspect_model(request["path"])
    mlx = info["kind"] == "mlx"
    name = request["name"].strip()
    require(text(name) and len(name) <= 120, "Choose a model name of 1–120 characters.")
    port = request["port"]
    require(type(port) is int and 1024 <= port <= 65535, "Use a port from 1024 to 65535.")
    exe = local_path(request["executable"], "Server")
    require(Path(exe).is_file() and os.access(exe, os.X_OK), "Select an executable server file.")
    context = request["context"]
    require(type(context) is int and context > 0, "Enter a positive context window.")
    model = {"name": name, "path": info["path"], "context": context}
    command = [exe, "--host", "{host}", "--port", "{port}"]
    url = f"http://127.0.0.1:{port}/v1"
    runtime = {"adapter": "mlx" if mlx else "llama", "name": "MLX LM" if mlx else "llama.cpp",
               "command": command, "base_url": url}
    if mlx:
        require(request.get("allow_unverified_stop") is True, "MLX LM cannot verify active requests.")
        command.extend(["--model", "{path}"])
        runtime["allow_unverified_stop"] = True
        mid = str(Path(info["path"]).resolve())
        model["context"] = info["max_context"] or context
    else:
        maximum = request["maximum"]
        require(type(maximum) is int and 2048 <= context <= maximum, "Use 2,048 ≤ context ≤ maximum.")
        require(not info["max_context"] or maximum <= info["max_context"], "Maximum exceeds the GGUF metadata.")
        model["max_context"] = maximum
        command.extend(["-m", "{path}", "--alias", "{id}", "-c", "{context}",
                        "--parallel", "1", "--slots", "--metrics"])
        mid = re.sub("[^a-z0-9._-]+", "-", name.lower()).strip(".-_")
        require(mid, "Include at least one Latin letter or digit in the name for the server alias.")
    runtimes = data["runtimes"]
    key = next((key for key, item in runtimes.items()
                if {k: v for k, v in item.items() if k != "models"} == runtime), None)
    if key is None:
        stem = f"local-{info['kind']}-{port}"
        key = stem
        index = 1
        while key in runtimes:
            index += 1
            key = f"{stem}-{index}"
        runtimes[key] = dict(runtime, models={})
    models = runtimes[key]["models"]
    require(mid not in models, "This model ID already exists. Use another name or edit the catalog.")
    models[mid] = model
    parse_catalog(json.dumps(data))
    return data, key, mid


def refresh_contexts(content):
    """Correct stale context ceilings from what each model file itself declares.

    Returns (data, changes). The running server only echoes the window we ask
    for, so the model metadata is the source of truth. A model whose declared
    window is below its saved context, or whose command cannot pass a context,
    is reported and left alone rather than breaking the catalog.
    """
    data = json.loads(content, object_pairs_hook=unique_keys)
    parse_catalog(content)
    changes = []
    for key, runtime in data["runtimes"].items():
        switchable = "{context}" in runtime.get("command", []) or "settings_path" in runtime
        for mid, model in runtime["models"].items():
            label = f"{key}/{mid}"
            native = native_context(model.get("path", ""))
            current = model.get("max_context")
            if native is None or native == current:
                continue
            if not switchable:
                changes.append(f"{label}: model declares {native:,} tokens but its command cannot pass a context")
            elif native < max(2048, model["context"]):
                changes.append(f"{label}: model declares {native:,} tokens, too small for the saved context {model['context']:,}")
            else:
                model["max_context"] = native
                changes.append(f"{label}: max_context {current if current is not None else 'unset'} -> {native:,}")
    parse_catalog(json.dumps(data))
    return data, changes
