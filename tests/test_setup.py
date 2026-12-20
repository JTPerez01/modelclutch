import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import catalog
import discovery
from model_info import inspect_model


def gguf_header():
    header = struct.pack("<4sIQQ", b"GGUF", 3, 0, 5)
    for key, value in [(b"llama.block_count", 16), (b"llama.context_length", 8192),
                       (b"llama.attention.head_count_kv", 4), (b"llama.embedding_length", 2048),
                       (b"llama.attention.head_count", 16)]:
        header += struct.pack("<Q", len(key)) + key + struct.pack("<II", 4, value)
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
