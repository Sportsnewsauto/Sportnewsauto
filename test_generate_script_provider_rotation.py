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
                text='["Federal investigators said she was arrested."]',
                provider="gemini",
            ),
            SimpleNamespace(
                text="The search ended at sunrise.",
                provider="groq",
            ),
        ])
        observed_exclusions = []

        def fake_generate(_client, _prompt, **kwargs):
            observed_exclusions.append(set(kwargs["excluded_providers"]))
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

        self.assertEqual(repaired, "Federal investigators said she was arrested.")
        self.assertEqual(next_section, "The search ended at sunrise.")
        self.assertEqual(observed_exclusions, [set(), {"groq"}, set()])
        self.assertEqual(RUN_DISABLED_PROVIDERS, set())

    def test_section_exclusion_skips_groq_but_keeps_gemini_available(self):
        with patch.dict(
            os.environ,
            {
                "GROQ_API_KEY": "test-groq-key",
                "GEMINI_API_KEY": "test-gemini-key",
            },
            clear=True,
        ), patch.object(
            generate_script,
            "generate_gemini_content",
            return_value=SimpleNamespace(text="Gemini response", key_number=1),
        ) as gemini, patch.object(
            generate_script,
            "write_generation_activity",
        ), patch.object(generate_script.requests, "post") as groq_post:
            result = generate_script.generate_content_with_retry(
                None,
                "Write a test section.",
                excluded_providers={"groq"},
            )

        self.assertEqual(result.provider, "gemini")
        gemini.assert_called_once()
        groq_post.assert_not_called()
        self.assertTrue(generate_script.provider_enabled_for_run("groq"))


if __name__ == "__main__":
    unittest.main()
