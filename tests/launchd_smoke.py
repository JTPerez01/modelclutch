"""Optional Mac integration test. Uses one temporary job and a loopback fixture, no weights."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import uuid


def serve(port, mid, context):
    if mid == "broken":
        raise SystemExit(1)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = {
                "/v1/models": {"data": [{"id": mid}]},
                "/health": {"status": "ok"},
                "/slots": [{"is_processing": False, "n_ctx": int(context)}],
                "/metrics": "llamacpp:tokens_predicted_total 30\n",
            }[self.path]
            self.send_response(200)
            self.end_headers()
            self.wfile.write((payload if isinstance(payload, str) else json.dumps(payload)).encode())

    HTTPServer(("127.0.0.1", int(port)), Handler).serve_forever()


def smoke(home):
    root = Path(__file__).resolve().parents[1]
    app = Path(os.environ.get("MODELCLUTCH_APP", root / ".build/ModelClutch.app"))
    helper = app / "Contents/Helpers/ModelClutchHelper.app/Contents/MacOS/ModelClutchHelper"
    controller = ([str(helper)] if helper.exists() else
                  ["/usr/bin/python3", "-B", "-E", "-s", str(app / "Contents/Resources/control.py")])
    profile = "test-" + uuid.uuid4().hex
    job = "local.modelclutch.runtime." + profile
    if "local.modelclutch.runtime." in subprocess.check_output(["/bin/launchctl", "list"], text=True):
        raise SystemExit("Stop existing ModelClutch runtimes before this integration test.")
    folder = home / "Library/Application Support/ModelClutch"
    folder.mkdir(parents=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    model = home / "dummy model.gguf"
    model.touch()
    runtime = {
        "name": "Fixture", "adapter": "llama", "base_url": f"http://127.0.0.1:{port}/v1",
        "command": ["/usr/bin/python3", "-I", "-B", str(Path(__file__).resolve()), "--serve",
                    "{port}", "{id}", "{context}", "--metrics"],
        "models": {key: {"name": key, "path": str(model), "context": 4096, "max_context": 8192}
                   for key in ("first", "second", "broken")},
    }
    (folder / "catalog.json").write_text(json.dumps({"schema_version": 1, "runtimes": {profile: runtime}}))

    def run(*args, fail=False):
        proc = subprocess.run([*controller, *args],
                              env=dict(os.environ, HOME=str(home)), text=True, capture_output=True, timeout=45)
        if proc.returncode != int(fail):
            raise AssertionError(proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    try:
        initial = run("on")
        assert initial["model"] == "Ready" and initial["speed"]["tokens"] == 30
        result = run("restart", profile, "second", "8192")
        assert result["model_id"] == "second" and result["chain"]["runtime"] == 8192
        error = run("restart", profile, "broken", "4096", fail=True)
        assert "restored" in error["error"], error
        restored = run("status")
        assert restored["model_id"] == "second" and restored["model"] == "Ready"
        stopped = run("off")
        assert not stopped["enabled"]
        print("launchd: start, switch, failed start, rollback and stop passed")
    finally:
        if job in subprocess.check_output(["/bin/launchctl", "list"], text=True):
            subprocess.run(["/bin/launchctl", "bootout", f"gui/{os.getuid()}/{job}"], check=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        serve(*sys.argv[2:5])
    else:
        with tempfile.TemporaryDirectory() as folder:
            smoke(Path(folder))
