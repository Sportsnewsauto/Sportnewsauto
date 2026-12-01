"""Tests for the optional CPU-only local open-weight fallback pool."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import local_model_fallback as local


class FakeLlama:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        self.instances.append(self)

    def create_chat_completion(self, **kwargs):
        return {
            "choices": [{
                "message": {
                    "content": "A locally generated Podcasti test response.",
                },
            }],
        }

    def close(self):
        self.closed = True


class LocalModelFallbackTests(unittest.TestCase):
    def tearDown(self):
        local.unload_local_model()
        FakeLlama.instances.clear()

    def test_role_specific_local_model_order(self):
        with patch.object(local, "local_model_runtime_enabled", return_value=True):
            self.assertEqual(
                local.local_model_providers("generation"),
                ["local_qwen3_8b", "local_gemma4_e4b", "local_qwen3_4b"],
            )
            self.assertEqual(
                local.local_model_providers("repair"),
                ["local_qwen3_4b", "local_gemma4_e4b", "local_qwen3_8b"],
            )

    def test_no_local_candidates_when_runtime_is_not_enabled(self):
        with patch.object(local, "local_model_runtime_enabled", return_value=False):
            self.assertEqual(local.local_model_providers("generation"), [])
            self.assertEqual(local.local_model_providers("repair"), [])

    @patch.dict(os.environ, {
        "PODCASTI_LOCAL_AI_ENABLED": "true",
    }, clear=True)
    def test_local_model_runs_without_any_provider_api_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"PODCASTI_LOCAL_MODEL_CACHE": temporary}), \
                 patch.object(local, "local_model_runtime_enabled", return_value=True), \
                 patch.object(local, "available_memory_mb", return_value=16000), \
                 patch.object(local, "_download_model") as download, \
                 patch.dict("sys.modules", {"llama_cpp": self._fake_llama_module()}):
                def write_fake_model(provider, target):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"model")
                    return target
                download.side_effect = write_fake_model

                result = local.generate_local_model_content(
                    "Draft an original short podcast script.",
                    "local_qwen3_4b",
                    max_tokens=256,
                )

                self.assertEqual(
                    result.text,
                    "A locally generated Podcasti test response.",
                )
                self.assertEqual(result.provider, "local_qwen3_4b")
                self.assertEqual(len(FakeLlama.instances), 1)
                self.assertEqual(FakeLlama.instances[0].kwargs["n_gpu_layers"], 0)
                self.assertEqual(FakeLlama.instances[0].kwargs["n_ctx"], local.LOCAL_CONTEXT_SIZE)
                self.assertEqual(download.call_count, 1)

    def test_switching_models_closes_old_model_and_keeps_only_one_gguf(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {
                "PODCASTI_LOCAL_AI_ENABLED": "true",
                "PODCASTI_LOCAL_MODEL_CACHE": temporary,
            }), patch.object(local, "local_model_runtime_enabled", return_value=True), \
                 patch.object(local, "available_memory_mb", return_value=16000), \
                 patch.object(local, "_download_model") as download, \
                 patch.dict("sys.modules", {"llama_cpp": self._fake_llama_module()}):
                def write_fake_model(provider, target):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"model")
                    return target
                download.side_effect = write_fake_model

                local.generate_local_model_content("Repair a sentence.", "local_qwen3_4b")
                first = FakeLlama.instances[0]
                local.generate_local_model_content("Review a script.", "local_gemma4_e4b")

                self.assertTrue(first.closed)
                self.assertEqual(len(FakeLlama.instances), 2)
                cached_models = list(Path(temporary).glob("*.gguf"))
                self.assertEqual(len(cached_models), 1)
                self.assertEqual(cached_models[0].name, local._model_path("local_gemma4_e4b").name)

    def test_unknown_available_memory_skips_model_safely(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {
                "PODCASTI_LOCAL_AI_ENABLED": "true",
                "PODCASTI_LOCAL_MODEL_CACHE": temporary,
            }), patch.object(local, "local_model_runtime_enabled", return_value=True), \
                 patch.object(local, "available_memory_mb", return_value=0), \
                 patch.object(local, "_download_model") as download:
                with self.assertRaisesRegex(RuntimeError, "only 0 MB available"):
                    local.generate_local_model_content("Write.", "local_qwen3_4b")
                download.assert_not_called()

    def test_low_memory_runner_skips_large_model_before_downloading(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {
                "PODCASTI_LOCAL_AI_ENABLED": "true",
                "PODCASTI_LOCAL_MODEL_CACHE": temporary,
            }), patch.object(local, "local_model_runtime_enabled", return_value=True), \
                 patch.object(local, "available_memory_mb", return_value=4000), \
                 patch.object(local, "_download_model") as download, \
                 patch.dict("sys.modules", {"llama_cpp": self._fake_llama_module()}):
                with self.assertRaisesRegex(RuntimeError, "available"):
                    local.generate_local_model_content("Write.", "local_qwen3_8b")
                download.assert_not_called()

    @staticmethod
    def _fake_llama_module():
        module = ModuleType("llama_cpp")
        module.Llama = FakeLlama
        return module


if __name__ == "__main__":
    unittest.main()
