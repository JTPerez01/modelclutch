"""No actual launchd changes, inference, or user files."""
from dataclasses import replace
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import Mock, patch

from catalog import load_catalog
import control
import probes


EXAMPLE = Path(__file__).resolve().parents[1] / "catalog.example.json"


class Profiles(unittest.TestCase):
    def test_rejects_unsafe_and_inconsistent_profiles(self):
        for edit in (
            {"base_url": "http://127.0.0.1:80@external.example/v1"},
            {"adapter": "typo"},
            {"job": "other.job"},
            {"command": ["/usr/bin/true", "{unknown}"]},
            {"allow_unverified_stop": "false"},
            {"models": {"m": {"name": "m", "context": 4096, "max_context": 128, "path": "/x"}}},
        ):
            with self.subTest(edit=edit), tempfile.TemporaryDirectory() as folder:
                data = json.loads(EXAMPLE.read_text())
                data["runtimes"]["local-gguf"].update(edit)
                path = Path(folder) / "catalog.json"
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    load_catalog(path)

    def test_duplicate_keys_are_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            path.write_text('{"schema_version":1,"schema_version":1}')
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_catalog(path)

    def test_missing_shard(self):
        with tempfile.TemporaryDirectory() as folder:
            piece = Path(folder) / "demo-00001-of-00002.gguf"
            piece.touch()
            self.assertFalse(control.model_available({"path": str(piece)}))
            (piece.parent / "demo-00002-of-00002.gguf").touch()
            self.assertTrue(control.model_available({"path": str(piece)}))


class Probes(unittest.TestCase):
    base = "http://127.0.0.1:20001/inference/v1"
    models = {"data": [{"id": "A", "context_length": 8192}]}

    def probe(self, adapter, *responses, command=None):
        with patch.object(probes, "fetch", side_effect=responses) as fetch:
            result = probes.observe({"adapter": adapter, "base_url": self.base, "command": command or []}, "A")
        return result, [call.args[0] for call in fetch.call_args_list]

    def test_model_list_is_not_readiness(self):
        result, _ = self.probe("openai", self.models)
        self.assertEqual(result, probes.Observation("Listed", None, 8192))
        result, _ = self.probe("openai", {"data": [{"id": "B"}]})
        self.assertFalse(result.available)

    def test_busy_idle_and_missing_slots_are_distinct(self):
        for slots, expected in ((None, None), ([], None), ([{}], None),
                                ([{"is_processing": False}], False),
                                ([{"is_processing": False}, {"is_processing": True}], True)):
            result, _ = self.probe("llama", self.models, {"status": "ok"}, slots)
            self.assertIs(result.busy, expected)

    def test_omlx_queue_counts_as_busy(self):
        result, _ = self.probe("omlx", {"loaded_models": ["A"], "active_requests": 0,
                                        "waiting_requests": 1}, self.models)
        self.assertTrue(result.busy)

    def test_actual_llama_slot_window_overrides_advertised_maximum(self):
        result, _ = self.probe("llama", self.models, {"status": "ok"},
                               [{"is_processing": True, "n_ctx": 4096}],
                               "llamacpp:tokens_predicted_total 32", command=["llama-server", "--metrics"])
        self.assertEqual(result, probes.Observation("Ready", True, 4096, {"tokens": 32}, active=1))

    def test_deferred_request_blocks_even_between_slots(self):
        result, _ = self.probe("llama", self.models, {"status": "ok"}, [{"is_processing": False}],
                               "llamacpp:requests_deferred 2\nllamacpp:tokens_predicted_total 17\n"
                               "llamacpp:tokens_predicted_seconds_total 0.5", command=["--metrics"])
        self.assertTrue(result.busy)
        self.assertEqual(result.waiting, 2)
        self.assertEqual(result.speed["decode_seconds"], 0.5)

    def test_metrics_follow_the_selected_base_and_ignore_invalid_values(self):
        result, urls = self.probe("splash", self.models,
                                  "splash_decode_output_tokens_total 33\nsplash_prefill_tokens_per_second NaN")
        self.assertEqual(urls[-1], "http://127.0.0.1:20001/inference/metrics")
        self.assertEqual(result.speed, {"tokens": 33})


class Switching(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.jobs = {"unrelated.runtime": 43, control.GATEWAY: 44}
        self.job = "local.modelclutch.runtime.local-gguf"
        self.launches = []
        self.idle = probes.Observation("Ready", False, 2048)
        isolated = patch.multiple(
            control, HOME=self.root, SUPPORT=self.root, LOG=self.root / "log",
            SELECTION=self.root / "selection.json", JOURNAL=self.root / "switch-in-progress",
            OPENCODE_CONFIG=self.root / "opencode.json", HERMES_CONFIG=self.root / "config.yaml",
            WARNINGS=[], jobs=Mock(side_effect=lambda: self.jobs.copy()),
            launch=Mock(side_effect=AssertionError("Unexpected launchctl")),
            command=Mock(return_value=""), owns_port=Mock(return_value=True),
            footprint=Mock(return_value=None), check_port=Mock(), observe=Mock(return_value=self.idle),
            activate=Mock(side_effect=self.start), deactivate=Mock(side_effect=self.stop),
        )
        isolated.start()
        self.addCleanup(isolated.stop)
        model = self.root / "a model; with spaces.gguf"
        model.touch()
        data = json.loads(EXAMPLE.read_text())
        runtime = data["runtimes"]["local-gguf"]
        runtime["command"][0] = "/usr/bin/true"
        runtime["models"]["my-model"]["path"] = str(model)
        runtime["models"]["other"] = dict(runtime["models"]["my-model"],
                                           opencode={"provider": "custom", "model": "key"})
        path = self.root / "catalog.json"
        path.write_text(json.dumps(data))
        self.catalog = load_catalog(path)
        self.target = {"runtime": "local-gguf", "model": "other"}

    def start(self, job):
        self.assertEqual(job, self.job)
        self.jobs[job] = 123
        agent = plistlib.loads(control.agent_path(job).read_bytes())
        self.launches.append(agent["ProgramArguments"])

    def stop(self, job):
        self.assertEqual(job, self.job)
        self.jobs.pop(job, None)

    def test_first_launch_switch_and_stop_preserve_unrelated_jobs(self):
        control.turn_on(self.catalog)
        self.assertIn(str(self.root / "a model; with spaces.gguf"), self.launches[0])
        state = control.status(self.catalog)
        self.assertIsNone(state["gateway"])
        self.assertTrue(any("2,048" in warning for warning in state["warnings"]))
        control.apply_selection(self.catalog, self.target, 8192)
        self.assertIn("other", self.launches[-1])
        self.assertIn("8192", self.launches[-1])
        self.assertEqual(control.status(self.catalog)["context"], 8192)
        self.assertFalse(control.OPENCODE_CONFIG.exists())
        control.turn_off(self.catalog)
        self.assertEqual(self.jobs, {"unrelated.runtime": 43, control.GATEWAY: 44})

    def test_block_on_busy_unknown_lost_ownership_or_failed_status(self):
        control.turn_on(self.catalog)
        control.deactivate.reset_mock()
        for busy in (True, None):
            control.observe.return_value = probes.Observation("Ready", busy)
            with self.assertRaises(RuntimeError):
                control.turn_off(self.catalog)
            with self.assertRaises(RuntimeError):
                control.apply_selection(self.catalog, self.target)
        control.owns_port.return_value = False
        with self.assertRaises(RuntimeError):
            control.turn_off(self.catalog)
        control.jobs.side_effect = OSError("cannot check jobs")
        with self.assertRaises(OSError):
            control.turn_off(self.catalog)
        control.deactivate.assert_not_called()
        self.assertFalse(control.JOURNAL.exists())

    def test_preflight_error_leaves_current_model_running(self):
        control.turn_on(self.catalog)
        control.deactivate.reset_mock()
        self.catalog.runtimes["local-gguf"]["command"][0] = str(self.root / "missing")
        with self.assertRaisesRegex(RuntimeError, "executable"):
            control.apply_selection(self.catalog, self.target)
        control.deactivate.assert_not_called()
        self.assertFalse(control.JOURNAL.exists())

    def test_failed_first_start_removes_new_files(self):
        control.activate.side_effect = RuntimeError("could not start")
        with self.assertRaisesRegex(RuntimeError, "restored"):
            control.turn_on(self.catalog)
        self.assertFalse(control.SELECTION.exists())
        self.assertFalse(control.agent_path(self.job).exists())
        self.assertFalse(control.JOURNAL.exists())

    def test_switch_failure_restores_previous_job_and_original_files(self):
        control.turn_on(self.catalog)
        control.OPENCODE_CONFIG.write_text('{"providers":{"custom":{"models":{"key":{}}}}}')
        before = {p: p.read_bytes() for p in (control.SELECTION, control.OPENCODE_CONFIG, control.agent_path(self.job))}
        control.observe.side_effect = [self.idle, self.idle, KeyError("invalid response"), self.idle, self.idle]
        with self.assertRaisesRegex(RuntimeError, "restored"):
            control.apply_selection(replace(self.catalog, opencode=True), self.target, 8192)
        self.assertEqual(self.launches[-1], self.launches[0])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertFalse(control.JOURNAL.exists())

    def test_work_arriving_during_snapshot_aborts_before_stop(self):
        control.turn_on(self.catalog)
        control.deactivate.reset_mock()
        control.observe.side_effect = [self.idle, probes.Observation("Ready", True)]
        with self.assertRaisesRegex(RuntimeError, "Requests in progress"):
            control.apply_selection(self.catalog, self.target)
        control.deactivate.assert_not_called()
        self.assertFalse(control.JOURNAL.exists())

    def test_external_edits_block_restore_without_overwriting_them(self):
        control.turn_on(self.catalog)
        before = control.SELECTION.read_bytes()
        control.record_switch(self.catalog, self.target, control.status(self.catalog))
        control.switch_write(control.SELECTION, self.target)
        outside = '{"runtime":"edited-in-another-app"}'
        control.SELECTION.write_text(outside)
        with self.assertRaisesRegex(RuntimeError, "changed outside"):
            control.restore_switch(self.catalog, automatic=True)
        self.assertEqual(control.SELECTION.read_text(), outside)
        self.assertEqual((control.JOURNAL / "0").read_bytes(), before)

    def test_corrupt_snapshot_does_not_replace_a_good_file(self):
        control.turn_on(self.catalog)
        control.record_switch(self.catalog, self.target, control.status(self.catalog))
        (control.JOURNAL / "0").write_text("damaged")
        before = control.SELECTION.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "damaged snapshot"):
            control.restore_switch(self.catalog, automatic=True)
        self.assertEqual(control.SELECTION.read_bytes(), before)

    def test_opencode_updates_only_mapped_context(self):
        data = {"model": "custom/mine", "providers": {"custom": {"models": {
            "key": {"limit": {"output": 256}}, "mine": {"name": "My own model"}}}}}
        control.write_json(control.OPENCODE_CONFIG, data)
        control.apply_selection(replace(self.catalog, opencode=True), self.target, 8192)
        data["providers"]["custom"]["models"]["key"]["limit"]["context"] = 8192
        self.assertEqual(control.read_json(control.OPENCODE_CONFIG), data)

    def test_sampler_restore_keeps_neighboring_yaml_sections(self):
        original = "model:\n  temperature: 0.8\nother:\n  temperature: 0.3\n"
        state = {}
        first = control.apply_sampling_profile(original, state, {"temperature": 0.1, "top_p": 0.9})
        self.assertIn("  temperature: 0.1", first)
        restored = control.apply_sampling_profile(first, state, {})
        self.assertEqual(restored, original)
