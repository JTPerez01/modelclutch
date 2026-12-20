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
    return Observation("Ready", busy, listed(runtime, mid).context, active=counts[0], waiting=counts[1])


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
            "splash_ttft_p50_milliseconds": "ttft_ms"}
    stats = read_metrics(runtime["base_url"].removesuffix("/v1"), keys)
    latency = stats.pop("ttft_ms", None)
    return Observation("Listed", context=result.context, speed=stats if "tokens" in stats else None, ttft_ms=latency)


ADAPTERS = {"llama": llama, "omlx": omlx, "openai": listed, "splash": splash, "magnitude": listed, "mlx": mlx}
NO_ACTIVITY_PROBE = {"openai", "splash", "magnitude", "mlx"}


def observe(runtime, mid):
    return ADAPTERS[runtime["adapter"]](runtime, mid)
