"""Regression tests for keeping healthy AI providers available across sections."""
import os
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

# The lightweight worker test environment intentionally does not install the
# Google SDK. These tests exercise provider rotation, not Gemini's SDK client.
_fake_google = ModuleType("google")
_fake_genai = ModuleType("google.genai")
_fake_types = ModuleType("google.genai.types")
_fake_google.genai = _fake_genai
_fake_genai.types = _fake_types
with patch.dict(sys.modules, {
    "google": _fake_google,
    "google.genai": _fake_genai,
    "google.genai.types": _fake_types,
}):
    import generate_script
from ai_provider_fallback import RUN_DISABLED_PROVIDERS


class SectionProviderRotationTests(unittest.TestCase):
    def setUp(self):
        RUN_DISABLED_PROVIDERS.clear()

    def tearDown(self):
        RUN_DISABLED_PROVIDERS.clear()

    def test_invalid_repair_skips_provider_only_for_current_section(self):
        responses = iter([
            SimpleNamespace(
                text="The FBI reported that she was arrested.",
                provider="groq",
            ),
            SimpleNamespace(
                text='["Federal Bureau of Investigation"]',
                provider="gemini",
            ),
            SimpleNamespace(
                text="The search ended at sunrise.",
                provider="groq",
            ),
        ])
        observed_exclusions = []

        def fake_generate(_client, _prompt, **kwargs):
            observed_exclusions.append((
                set(kwargs["excluded_providers"]),
                kwargs["provider_role"],
            ))
            return next(responses)

        with patch.object(
            generate_script,
            "generate_content_with_retry",
            side_effect=fake_generate,
        ), patch.object(generate_script, "write_generation_activity"):
            repaired = generate_script.generate_section(
                None,
                {"title": "Test story"},
                1,
                "",
                0,
                publication_terms=[],
            )
            next_section = generate_script.generate_section(
                None,
                {"title": "Another test story"},
                2,
                "",
                len(repaired),
                publication_terms=[],
            )

        self.assertEqual(repaired, "The Federal Bureau of Investigation reported that she was arrested.")
        self.assertEqual(next_section, "The search ended at sunrise.")
        self.assertEqual(observed_exclusions, [
            (set(), "generation"),
            ({"groq"}, "repair"),
            (set(), "generation"),
        ])
        self.assertEqual(RUN_DISABLED_PROVIDERS, set())

    def test_generate_section_repairs_only_exact_tokens_and_preserves_the_rest(self):
        draft = (
            "The US team won 3-1 after a difficult match with several late chances."
        )
        responses = iter([
            SimpleNamespace(text=draft, provider="groq"),
            SimpleNamespace(text='["United States", "three to one"]', provider="gemini"),
        ])
        prompts = []

        def fake_generate(_client, prompt, **kwargs):
            prompts.append((prompt, kwargs["provider_role"]))
            return next(responses)

        with patch.object(
            generate_script,
            "generate_content_with_retry",
            side_effect=fake_generate,
        ), patch.object(generate_script, "write_generation_activity"):
            result = generate_script.generate_section(
                None,
                {"title": "Test story"},
                1,
                "",
                0,
                publication_terms=[],
            )

        self.assertEqual(
            result,
            "The United States team won three to one after a difficult match with several late chances.",
        )
        self.assertEqual([role for _prompt, role in prompts], ["generation", "repair"])
        repair_prompt = prompts[1][0]
        self.assertIn('"exact_token_to_replace": "US"', repair_prompt)
        self.assertIn('"exact_token_to_replace": "3-1"', repair_prompt)
        self.assertNotIn("Do not return the sentence", "")  # prompt is token-only, not a sentence rewrite
        self.assertIn("Do not return the sentence, paragraph, section, or full script.", repair_prompt)
        self.assertNotIn("The US team won 3-1 after a difficult match with several late chances.", repair_prompt)

    def test_script_generation_prefers_groq_openrouter_and_zai_before_emergency_fallbacks(self):
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "test-groq-key",
                "GEMINI_API_KEY": "test-gemini-key",
                "OPENROUTER_API_KEY": "test-openrouter-key",
                "CLOUDFLARE_WORKERS_AI_API_TOKEN": "test-cloudflare-token",
                "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                "ZAI_API_KEY": "test-zai-key",
            },
            clear=True,
        ), patch.object(
            generate_script.requests,
            "post",
            side_effect=RuntimeError("HTTP 429 quota exceeded"),
        ) as groq_post, patch.object(
            generate_script,
            "generate_gemini_content",
        ) as gemini, patch.object(
            generate_script,
            "generate_openrouter_content",
            side_effect=RuntimeError("OpenRouter unavailable"),
        ) as openrouter, patch.object(
            generate_script,
            "generate_cloudflare_workers_ai_content",
        ) as cloudflare, patch.object(
            generate_script,
            "generate_zai_content",
            return_value=SimpleNamespace(text="A valid section draft."),
        ) as zai, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Write a test section.",
                provider_role="generation",
            )

        self.assertEqual(result.provider, "zai")
        groq_post.assert_called_once()
        openrouter.assert_called_once()
        zai.assert_called_once()
        gemini.assert_not_called()
        cloudflare.assert_not_called()

    def test_gemini_generates_full_script_after_all_three_primary_generators_fail(self):
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "test-groq-key",
                "GEMINI_API_KEY": "test-gemini-key",
                "OPENROUTER_API_KEY": "test-openrouter-key",
                "CLOUDFLARE_WORKERS_AI_API_TOKEN": "test-cloudflare-token",
                "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                "ZAI_API_KEY": "test-zai-key",
            },
            clear=True,
        ), patch.object(
            generate_script.requests,
            "post",
            side_effect=RuntimeError("HTTP 429 quota exceeded"),
        ) as groq_post, patch.object(
            generate_script,
            "generate_gemini_content",
            return_value=SimpleNamespace(text="Gemini full section draft.", key_number=1),
        ) as gemini, patch.object(
            generate_script,
            "generate_openrouter_content",
            side_effect=RuntimeError("OpenRouter unavailable"),
        ) as openrouter, patch.object(
            generate_script,
            "generate_cloudflare_workers_ai_content",
        ) as cloudflare, patch.object(
            generate_script,
            "generate_zai_content",
            side_effect=RuntimeError("Z.AI unavailable"),
        ) as zai, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Write a complete test section, not a sentence repair.",
                provider_role="generation",
            )

        self.assertEqual(result.provider, "gemini")
        self.assertEqual(result.text, "Gemini full section draft.")
        groq_post.assert_called_once()
        openrouter.assert_called_once()
        zai.assert_called_once()
        gemini.assert_called_once()
        cloudflare.assert_not_called()

    def test_cloudflare_generates_full_script_after_gemini_emergency_fallback_fails(self):
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "test-groq-key",
                "GEMINI_API_KEY": "test-gemini-key",
                "OPENROUTER_API_KEY": "test-openrouter-key",
                "CLOUDFLARE_WORKERS_AI_API_TOKEN": "test-cloudflare-token",
                "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                "ZAI_API_KEY": "test-zai-key",
            },
            clear=True,
        ), patch.object(
            generate_script.requests,
            "post",
            side_effect=RuntimeError("HTTP 429 quota exceeded"),
        ) as groq_post, patch.object(
            generate_script,
            "generate_gemini_content",
            side_effect=RuntimeError("Gemini unavailable"),
        ) as gemini, patch.object(
            generate_script,
            "generate_openrouter_content",
            side_effect=RuntimeError("OpenRouter unavailable"),
        ) as openrouter, patch.object(
            generate_script,
            "generate_cloudflare_workers_ai_content",
            return_value=SimpleNamespace(text="Cloudflare full section draft."),
        ) as cloudflare, patch.object(
            generate_script,
            "generate_zai_content",
            side_effect=RuntimeError("Z.AI unavailable"),
        ) as zai, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Write a complete test section, not a sentence repair.",
                provider_role="generation",
            )

        self.assertEqual(result.provider, "cloudflare_ai")
        self.assertEqual(result.text, "Cloudflare full section draft.")
        groq_post.assert_called_once()
        openrouter.assert_called_once()
        zai.assert_called_once()
        gemini.assert_called_once()
        cloudflare.assert_called_once()

    def test_sentence_repair_uses_gemini_before_cloudflare_only(self):
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "test-groq-key",
                "GEMINI_API_KEYS": '["test-gemini-primary","test-gemini-backup"]',
                "OPENROUTER_API_KEY": "test-openrouter-key",
                "CLOUDFLARE_WORKERS_AI_API_TOKEN": "test-cloudflare-token",
                "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                "ZAI_API_KEY": "test-zai-key",
            },
            clear=True,
        ), patch.object(
            generate_script.requests,
            "post",
        ) as groq_post, patch.object(
            generate_script,
            "generate_gemini_content",
            return_value=SimpleNamespace(text='["The corrected sentence."]', key_number=1),
        ) as gemini, patch.object(
            generate_script,
            "generate_openrouter_content",
        ) as openrouter, patch.object(
            generate_script,
            "generate_cloudflare_workers_ai_content",
        ) as cloudflare, patch.object(
            generate_script,
            "generate_zai_content",
        ) as zai, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Repair only the supplied sentence.",
                provider_role="repair",
            )

        self.assertEqual(result.provider, "gemini")
        gemini.assert_called_once()
        groq_post.assert_not_called()
        openrouter.assert_not_called()
        cloudflare.assert_not_called()
        zai.assert_not_called()

    def test_cloudflare_is_the_repair_fallback_after_gemini_fails(self):
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "test-groq-key",
                "GEMINI_API_KEY": "test-gemini-key",
                "OPENROUTER_API_KEY": "test-openrouter-key",
                "CLOUDFLARE_WORKERS_AI_API_TOKEN": "test-cloudflare-token",
                "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "0123456789abcdef0123456789abcdef",
                "ZAI_API_KEY": "test-zai-key",
            },
            clear=True,
        ), patch.object(
            generate_script.requests,
            "post",
        ) as groq_post, patch.object(
            generate_script,
            "generate_gemini_content",
            side_effect=RuntimeError("Gemini temporarily unavailable"),
        ) as gemini, patch.object(
            generate_script,
            "generate_openrouter_content",
        ) as openrouter, patch.object(
            generate_script,
            "generate_cloudflare_workers_ai_content",
            return_value=SimpleNamespace(text='["The corrected sentence."]'),
        ) as cloudflare, patch.object(
            generate_script,
            "generate_zai_content",
        ) as zai, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Repair only the supplied sentence.",
                provider_role="repair",
            )

        self.assertEqual(result.provider, "cloudflare_ai")
        gemini.assert_called_once()
        cloudflare.assert_called_once()
        groq_post.assert_not_called()
        openrouter.assert_not_called()
        zai.assert_not_called()




    def test_local_qwen_can_generate_script_without_hosted_provider_keys(self):
        with patch.dict(os.environ, {
            "PODCASTI_LOCAL_AI_ENABLED": "true",
        }, clear=True), patch.object(
            generate_script,
            "local_model_providers",
            return_value=["local_qwen3_8b", "local_gemma4_e4b"],
        ), patch.object(
            generate_script,
            "generate_local_model_content",
            return_value=SimpleNamespace(
                text="A local Qwen script draft.",
                provider="local_qwen3_8b",
            ),
        ) as local_generator, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Write a grounded test script.",
                provider_role="generation",
            )

        self.assertEqual(result.provider, "local_qwen3_8b")
        self.assertEqual(result.text, "A local Qwen script draft.")
        local_generator.assert_called_once()

    def test_local_qwen_can_repair_sentence_without_hosted_provider_keys(self):
        with patch.dict(os.environ, {
            "PODCASTI_LOCAL_AI_ENABLED": "true",
        }, clear=True), patch.object(
            generate_script,
            "local_model_providers",
            return_value=["local_qwen3_4b", "local_gemma4_e4b"],
        ), patch.object(
            generate_script,
            "generate_local_model_content",
            return_value=SimpleNamespace(
                text='["The corrected sentence."]',
                provider="local_qwen3_4b",
            ),
        ) as local_generator, patch.object(
            generate_script,
            "write_generation_activity",
        ):
            result = generate_script.generate_content_with_retry(
                None,
                "Repair only the flagged sentence.",
                provider_role="repair",
            )

        self.assertEqual(result.provider, "local_qwen3_4b")
        self.assertEqual(result.text, '["The corrected sentence."]')
        local_generator.assert_called_once()


if __name__ == "__main__":
    unittest.main()
