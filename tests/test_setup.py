import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import catalog
import discovery
from model_info import inspect_model, native_context


def gguf_header():
    header = struct.pack("<4sIQQ", b"GGUF", 3, 0, 5)
    for key, value in [(b"llama.block_count", 16), (b"llama.context_length", 8192),
                       (b"llama.attention.head_count_kv", 4), (b"llama.embedding_length", 2048),
                       (b"llama.attention.head_count", 16)]:
        header += struct.pack("<Q", len(key)) + key + struct.pack("<II", 4, value)
    return header


def gguf_with_tags(context):
    """A GGUF whose string array precedes the architecture keys, like real exports."""
    header = struct.pack("<4sIQQ", b"GGUF", 3, 0, 2)
    tags = [b"qwen4moe", b"bert"]
    payload = struct.pack("<IQ", 8, len(tags))
    for tag in tags:
        payload += struct.pack("<Q", len(tag)) + tag
    key = b"general.tags"
    header += struct.pack("<Q", len(key)) + key + struct.pack("<I", 9) + payload
    key = b"qwen4exp.context_length"
    header += struct.pack("<Q", len(key)) + key + struct.pack("<II", 4, context)
    return header


class Discovery(unittest.TestCase):
    @patch("discovery.fetch")
    def test_ollama_installed_vs_loaded_and_unknown(self, fetch):
        tags = {"models": [{"name": "a"}, {"name": "b"}]}
        fetch.side_effect = [tags, {"models": [{"name": "b", "context_length": 32768}]}, tags, None]
        models = discovery.ollama()["models"]
        self.assertEqual(models, [{"id": "a", "state": "Installed"},
                                  {"id": "b", "state": "Loaded", "context": 32768}])
        self.assertEqual(discovery.ollama()["models"][0]["state"], "Activity unknown")

    @patch("discovery.fetch")
    def test_studio_instances_use_instance_context_not_training_limit(self, fetch):
        fetch.return_value = {"models": [{"key": "demo", "max_context_length": 65536,
                                          "loaded_instances": [{"id": "short", "config": {"context_length": 2048}},
                                                               {"id": "long", "config": {"context_length": 4096}}]},
                                         {"key": "offline", "loaded_instances": []}]}
        rows = discovery.studio()["models"]
        self.assertEqual([r.get("context") for r in rows], [2048, 4096, None])
        self.assertEqual(rows[-1]["state"], "Installed")

    def test_scan_avoids_duplicate_shards_and_directory_cycles(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "loop").symlink_to(root)
            (root / "mmproj-example.gguf").touch()
            first = root / "a-00001-of-00002.gguf"
            first.write_bytes(gguf_header())
            second = root / "a-00002-of-00002.gguf"
            with self.assertRaisesRegex(ValueError, "Missing"):
                inspect_model(first)
            second.write_bytes(b"second")
            self.assertEqual(discovery.scan([root])[0], [str(first)])
            info = inspect_model(first)
            self.assertEqual(info["bytes"], len(gguf_header()) + 6)
            self.assertEqual(info["kv_per_token"], 32768)


class ContextDiscovery(unittest.TestCase):
    def catalog(self, root, command, models):
        return json.dumps({"schema_version": 1, "runtimes": {"local": {
            "name": "Local", "adapter": "llama", "base_url": "http://127.0.0.1:18080/v1",
            "command": command, "models": models}}})

    def test_gguf_context_survives_string_arrays(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.gguf"
            path.write_bytes(gguf_with_tags(1048576))
            self.assertEqual(native_context(path), 1048576)
            self.assertEqual(inspect_model(path)["max_context"], 1048576)

    def test_mlx_params_json_and_unknown_shapes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mlx = root / "mlx-model"
            mlx.mkdir()
            (mlx / "config.json").write_text(json.dumps(
                {"model_type": "llama", "text_config": {"max_position_embeddings": 32768}}))
            self.assertEqual(native_context(mlx), 32768)
            weights = root / "weights"
            weights.mkdir()
            (weights / "params.json").write_text(json.dumps({"max_position_embeddings": 1048576}))
            shard = weights / "consolidated-00001-of-00004.safetensors"
            shard.write_bytes(b"")
            self.assertEqual(native_context(shard), 1048576)
            sushi = root / "sushi-model"
            sushi.mkdir()
            (sushi / "params.json").write_text(json.dumps({"max_position_embeddings": 65536}))
            (sushi / ".sushi-pull.json").write_text("{}")
            self.assertEqual(native_context(sushi / ".sushi-pull.json"), 65536)
            junk = root / "junk.gguf"
            junk.write_bytes(b"not a gguf")
            self.assertIsNone(native_context(junk))
            self.assertIsNone(native_context(root / "nowhere"))

    def test_refresh_corrects_stale_ceilings_and_leaves_unknown_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            gguf = root / "m.gguf"
            gguf.write_bytes(gguf_with_tags(1048576))
            content = self.catalog(root, ["/usr/bin/true", "-c", "{context}"], {
                "stale": {"name": "Stale", "path": str(gguf), "context": 131072, "max_context": 131072},
                "unset": {"name": "Unset", "path": str(gguf), "context": 4096},
                "same": {"name": "Same", "path": str(gguf), "context": 4096, "max_context": 1048576},
                "missing": {"name": "Missing", "path": str(root / "gone.gguf"), "context": 4096,
                            "max_context": 8192}})
            data, changes = catalog.refresh_contexts(content)
            models = data["runtimes"]["local"]["models"]
            self.assertEqual(models["stale"]["max_context"], 1048576)
            self.assertEqual(models["unset"]["max_context"], 1048576)
            self.assertEqual(models["same"]["max_context"], 1048576)
            self.assertEqual(models["missing"]["max_context"], 8192)
            self.assertEqual(len(changes), 2)
            catalog.parse_catalog(json.dumps(data))

    def test_refresh_reports_conflicts_instead_of_breaking_the_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tiny = root / "tiny.gguf"
            tiny.write_bytes(gguf_with_tags(4096))
            content = self.catalog(root, ["/usr/bin/true", "-c", "{context}"], {
                "small": {"name": "Small", "path": str(tiny), "context": 8192, "max_context": 16384}})
            data, changes = catalog.refresh_contexts(content)
            self.assertEqual(data["runtimes"]["local"]["models"]["small"]["max_context"], 16384)
            self.assertTrue(any("too small" in change for change in changes))
            fixed = self.catalog(root, ["/usr/bin/true"], {
                "fixed": {"name": "Fixed", "path": str(tiny), "context": 4096}})
            data, changes = catalog.refresh_contexts(fixed)
            self.assertNotIn("max_context", data["runtimes"]["local"]["models"]["fixed"])
            self.assertTrue(any("cannot pass a context" in change for change in changes))


class Setup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        path = self.root / "A model file.gguf"
        path.write_bytes(gguf_header())
        self.request = dict(executable="/usr/bin/true", path=str(path), name="My Model",
                            port=18080, context=4096, maximum=8192)

    def test_add_is_preserving_and_validated(self):
        data, key, mid = catalog.add_model(None, self.request)
        data["integrations"] = {"opencode": True}
        original = json.dumps(data)
        updated, key2, _ = catalog.add_model(original, dict(self.request, name="Second"))
        self.assertEqual(key2, key)
        self.assertEqual(updated["integrations"], data["integrations"])
        self.assertEqual(updated["runtimes"][key]["models"][mid], data["runtimes"][key]["models"][mid])
        loaded = catalog.parse_catalog(json.dumps(updated))
        args = catalog.arguments(loaded.runtimes[key], mid, 4096)
        self.assertIn(self.request["path"], args)
        self.assertIn("my-model", args)
        with self.assertRaisesRegex(ValueError, "already exists"):
            catalog.add_model(original, self.request)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            catalog.add_model(None, dict(self.request, maximum=16384))

    def test_mlx_index_and_explicit_unverified_stop(self):
        (self.root / "config.json").write_text(json.dumps({"model_type": "llama", "max_position_embeddings": 16384}))
        (self.root / "model.safetensors.index.json").write_text(json.dumps(
            {"weight_map": {"first": "a.safetensors", "second": "b.safetensors"}}))
        (self.root / "a.safetensors").write_bytes(b"first")
        request = dict(self.request, path=str(self.root))
        with self.assertRaisesRegex(ValueError, "b.safetensors"):
            catalog.add_model(None, request)
        (self.root / "b.safetensors").write_bytes(b"second")
        with self.assertRaisesRegex(ValueError, "active requests"):
            catalog.add_model(None, request)
        data, key, mid = catalog.add_model(None, dict(request, allow_unverified_stop=True))
        self.assertEqual(mid, os.path.realpath(self.root))
        self.assertEqual(data["runtimes"][key]["models"][mid]["context"], 16384)
        self.assertIsNone(inspect_model(self.root)["kv_per_token"])
