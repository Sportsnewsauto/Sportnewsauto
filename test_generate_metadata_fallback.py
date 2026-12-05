"""Regression tests for resilient metadata repair and provider fallback."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_provider_fallback import RUN_DISABLED_PROVIDERS
from generate_metadata import (
    MetadataContentRejectedError,
    TITLE_STYLE_GUIDANCE,
    generate_metadata,
    generate_validated_metadata_with_repair,
    validate_metadata_candidate,
)


def metadata(title="A clear episode title"):
    return {
        "title": title,
        "description": "On Podcasti, this episode explains the key developments.",
        "tags": ["episode topic", "analysis"],
    }


class MetadataFallbackTests(unittest.TestCase):
    def setUp(self):
        RUN_DISABLED_PROVIDERS.clear()

    def tearDown(self):
        RUN_DISABLED_PROVIDERS.clear()

    def env(self, **overrides):
        values = {
            "GROQ_API_KEY": "",
            "GEMINI_API_KEY": "",
            "GEMINI_API_KEYS": "",
            "OPENROUTER_API_KEY": "",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "",
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "",
            "ZAI_API_KEY": "",
            "GEMINI_TEXT_MODEL": "gemini-test-model",
        }
        values.update(overrides)
        return patch.dict(os.environ, values, clear=True)

    def test_title_guidance_demands_distinctive_clickworthy_but_fact_grounded_headlines(self):
        self.assertIn("high-click-through editorial headline", TITLE_STYLE_GUIDANCE)
        self.assertIn("Do not merely repeat or lightly reword the source headline", TITLE_STYLE_GUIDANCE)
        self.assertIn("Team: Topic One, Topic Two, and Topic Three", TITLE_STYLE_GUIDANCE)
        self.assertIn("Never manufacture", TITLE_STYLE_GUIDANCE)
        self.assertIn("under 100 characters", TITLE_STYLE_GUIDANCE)

    def test_gemini_repairs_rejected_metadata_before_disabling_provider(self):
        calls = []

        def fake_gemini(prompt, keys, **kwargs):
            calls.append((prompt, keys, kwargs))
            response = metadata("Coverage from The Daily Outlet") if len(calls) == 1 else metadata()
            return SimpleNamespace(text=json.dumps(response), key_number=1)

        with self.env(GEMINI_API_KEYS='["gemini-primary","gemini-backup"]'):
            with patch("generate_metadata.generate_gemini_content", side_effect=fake_gemini):
                result = generate_metadata(
                    None,
                    "Create metadata from the supplied episode.",
                    publication_terms=["The Daily Outlet"],
                )

        self.assertEqual(result["title"], "A clear episode title")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], ["gemini-primary"])
        self.assertEqual(calls[1][1], ["gemini-primary"])
        self.assertIn("METADATA CORRECTION REQUIRED", calls[1][0])
        self.assertEqual(calls[1][2]["key_number_offset"], 0)

    def test_gemini_tries_next_saved_key_after_corrected_response_is_still_invalid(self):
        calls = []

        def fake_gemini(prompt, keys, **kwargs):
            calls.append((prompt, keys, kwargs))
            response = metadata("Still mentions The Daily Outlet") if keys == ["gemini-primary"] else metadata()
            return SimpleNamespace(text=json.dumps(response), key_number=1)

        with self.env(GEMINI_API_KEYS='["gemini-primary","gemini-backup"]'):
            with patch("generate_metadata.generate_gemini_content", side_effect=fake_gemini):
                result = generate_metadata(
                    None,
                    "Create metadata from the supplied episode.",
                    publication_terms=["The Daily Outlet"],
                )

        self.assertEqual(result["title"], "A clear episode title")
        self.assertEqual([call[1] for call in calls], [
            ["gemini-primary"],
            ["gemini-primary"],
            ["gemini-backup"],
        ])
        self.assertEqual(calls[2][2]["key_number_offset"], 1)

    def test_other_provider_is_used_after_all_gemini_keys_fail_validation(self):
        def fake_gemini(prompt, keys, **kwargs):
            return SimpleNamespace(
                text=json.dumps(metadata("Still names The Daily Outlet")),
                key_number=1,
            )

        valid = metadata("OpenRouter recovered the metadata")
        with self.env(
            GEMINI_API_KEYS='["gemini-primary"]',
            OPENROUTER_API_KEY="openrouter-test-key",
        ):
            with patch("generate_metadata.generate_gemini_content", side_effect=fake_gemini):
                with patch("generate_metadata.generate_openrouter_content", return_value=valid) as openrouter:
                    result = generate_metadata(
                        None,
                        "Create metadata from the supplied episode.",
                        publication_terms=["The Daily Outlet"],
                    )

        self.assertEqual(result["title"], "OpenRouter recovered the metadata")
        self.assertEqual(openrouter.call_count, 1)

    def test_openrouter_retries_same_provider_with_corrective_prompt(self):
        prompts = []
        valid = metadata()

        def generate(prompt):
            prompts.append(prompt)
            if len(prompts) == 1:
                return metadata("Still names The Daily Outlet")
            return valid

        result = generate_validated_metadata_with_repair(
            "OpenRouter",
            generate,
            "Create metadata.",
            publication_terms=["The Daily Outlet"],
        )

        self.assertEqual(result, valid)
        self.assertEqual(len(prompts), 2)
        self.assertIn("METADATA CORRECTION REQUIRED", prompts[1])

    def test_publication_rejection_reports_exact_metadata_field_and_matched_term(self):
        cases = [
            ("title", metadata(title="News from The Daily Outlet")),
            ("description", metadata()),
            ("tags", metadata()),
        ]
        cases[1][1]["description"] = "On Podcasti, The Daily Outlet covered this topic."
        cases[2][1]["tags"] = ["analysis", "The Daily Outlet"]

        for expected_field, candidate in cases:
            with self.subTest(field=expected_field):
                with self.assertRaises(MetadataContentRejectedError) as raised:
                    validate_metadata_candidate(
                        candidate,
                        publication_terms=["The Daily Outlet"],
                    )
                self.assertIn(expected_field, str(raised.exception))
                self.assertIn("The Daily Outlet", str(raised.exception))

    def test_invalid_metadata_shape_is_rejected_for_repair(self):
        with self.assertRaises(MetadataContentRejectedError):
            generate_validated_metadata_with_repair(
                "Provider",
                lambda prompt: {"title": "", "description": "", "tags": []},
                "Create metadata.",
            )


if __name__ == "__main__":
    unittest.main()
