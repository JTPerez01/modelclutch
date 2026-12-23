"""Bounded, read-only local probes. Missing activity data is never an idle signal."""
from dataclasses import dataclass
from http.client import HTTPException
import json
import math
from typing import Optional
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def fetch(url, *, raw=False):
    try:
        with HTTP.open(url, timeout=1) as response:
            body = response.read(2**20 + 1)
            if len(body) > 2**20:
                return None
            return body.decode() if raw else json.loads(body)
    except (OSError, ValueError, HTTPException):
        return None


@dataclass(frozen=True)
class Observation:
    state: str
    busy: Optional[bool] = None
    context: Optional[int] = None
    speed: Optional[dict] = None
    active: Optional[int] = None
    waiting: Optional[int] = None
    ttft_ms: Optional[float] = None

    @property
    def available(self):
        return self.state in ("Ready", "Listed")


def listed(runtime, mid):
    payload = fetch(runtime["base_url"] + "/models")
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return Observation("Unavailable")
    for row in rows:
        if isinstance(row, dict) and row.get("id") == mid:
            context = row.get("max_model_len") or row.get("context_length")
            return Observation("Listed", context=context if type(context) is int and context > 0 else None)
    return Observation("Not listed")


def reasoning_caps(runtime, mid):
    """Reasoning levels the running server advertises for a listed model.

    Returns (efforts, default) when the model thinks, ([], None) when it is
    listed without reasoning, and None whenever the answer is unknown (server
    silent, model absent, or malformed data). Unknown never means "clear".
    """
    payload = fetch(runtime["base_url"] + "/models")
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not (isinstance(row, dict) and row.get("id") == mid):
            continue
        caps = row.get("reasoning")
        if not isinstance(caps, dict):
            return None
        if caps.get("thinks") is not True:
            return [], None
        efforts = caps.get("efforts")
        if (not isinstance(efforts, list) or not efforts
                or not all(isinstance(e, str) and e.strip() for e in efforts)):
            return None
        default = caps.get("default")
        return efforts, default if isinstance(default, str) and default.strip() else None
    return None


def llama(runtime, mid):
    result = listed(runtime, mid)
    if not result.available:
        return result
    base = runtime["base_url"].removesuffix("/v1")
    health = fetch(base + "/health")
    if not isinstance(health, dict) or health.get("status") != "ok":
        return Observation("Unhealthy")
    slots = fetch(base + "/slots")
    busy = None
    active = None
    waiting = None
    context = result.context
    if isinstance(slots, list) and slots and all(
        isinstance(s, dict) and type(s.get("is_processing")) is bool for s in slots
    ):
        active = sum(s["is_processing"] for s in slots)
        busy = active > 0
        window = slots[0].get("n_ctx")
        if type(window) is int and window > 0 and all(s.get("n_ctx") == window for s in slots):
            context = window
    speed = None
    if "--metrics" in runtime["command"]:
        stats = read_metrics(base, {"llamacpp:tokens_predicted_total": "tokens",
                                    "llamacpp:tokens_predicted_seconds_total": "decode_seconds",
                                    "llamacpp:prompt_tokens_seconds": "prefill",
                                    "llamacpp:requests_processing": "processing",
                                    "llamacpp:requests_deferred": "waiting"})
        queued = stats.pop("waiting", None)
        processing = stats.pop("processing", None)
        if queued is not None and queued.is_integer() and queued < 2**31:
            waiting = int(queued)
        if processing is not None and processing.is_integer() and processing < 2**31:
            active = max(active or 0, int(processing))
        if active or waiting:
            busy = True
        speed = stats if "tokens" in stats else None
    return Observation("Ready", busy, context, speed, active, waiting)


def omlx(runtime, mid):
    state = fetch(runtime["base_url"].removesuffix("/v1") + "/api/status")
    if not isinstance(state, dict) or not isinstance(state.get("loaded_models"), list):
        return Observation("Unavailable")
    if mid not in state["loaded_models"]:
        return Observation("Not loaded")
    counts = [state.get(key) for key in ("active_requests", "waiting_requests")]
    counts = [n if type(n) is int and 0 <= n < 2**31 else None for n in counts]
    busy = True if any(counts) else (None if None in counts else False)
    # oMLX exposes a cumulative completion-token counter publicly. Reuse the
    # Splash-style burst sampler; without decode-time counters the UI marks
    # the resulting rate with '~' because it uses wall-clock time.
    tokens = state.get("total_completion_tokens")
    speed = None
    if type(tokens) in (int, float) and math.isfinite(tokens) and tokens >= 0:
        speed = {"tokens": tokens}
    return Observation("Ready", busy, listed(runtime, mid).context, speed,
                       active=counts[0], waiting=counts[1])


def mlx(runtime, mid):
    result = listed(runtime, mid)
    if not result.available:
        return result
    health = fetch(runtime["base_url"].removesuffix("/v1") + "/health")
    if not isinstance(health, dict) or health.get("status") != "ok":
        return Observation("Unhealthy")
    # MLX LM can swap the loaded model on demand. A healthy list isn't residency.
    return result


def read_metrics(base, keys):
    metrics = fetch(base + "/metrics", raw=True)
    sample = {}
    for line in (metrics or "").splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[0] not in keys:
            continue
        try:
            value = float(fields[1])
        except ValueError:
            continue
        if math.isfinite(value) and value >= 0:
            sample[keys[fields[0]]] = value
    return sample


def splash(runtime, mid):
    result = listed(runtime, mid)
    if not result.available:
        return result
    keys = {"splash_decode_output_tokens_total": "tokens", "splash_prefill_tokens_per_second": "prefill",
            "splash_ttft_p50_milliseconds": "ttft_ms", "splash_frontend_active": "active",
            "splash_frontend_waiting": "waiting", "splash_decode_wall_milliseconds_total": "decode_ms"}
    stats = read_metrics(runtime["base_url"].removesuffix("/v1"), keys)
    latency = stats.pop("ttft_ms", None)
    counts = [stats.pop(key, None) for key in ("active", "waiting")]
    if "decode_ms" in stats:
        # Cumulative decode-only time: lets the UI divide by engine time
        # instead of wall clock, matching the server's own tok/s.
        stats["decode_seconds"] = stats.pop("decode_ms") / 1000.0
    active, waiting = [int(n) if n is not None and n.is_integer() and n < 2**31 else None for n in counts]
    busy = True if active or waiting else (None if None in (active, waiting) else False)
    return Observation("Listed", busy, result.context, stats if "tokens" in stats else None,
                       active, waiting, latency)


ADAPTERS = {"llama": llama, "omlx": omlx, "openai": listed, "splash": splash, "magnitude": listed, "mlx": mlx}
NO_ACTIVITY_PROBE = {"openai", "magnitude", "mlx"}


def observe(runtime, mid):
    return ADAPTERS[runtime["adapter"]](runtime, mid)
