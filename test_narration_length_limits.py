"""Regression tests for account-scoped narration length limits."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

# The lightweight worker CI does not install the Google SDK.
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


class NarrationLengthLimitTests(unittest.TestCase):
    def test_truncation_keeps_complete_sentences_within_section_budget(self):
        narration = "First sentence ends here. Second sentence must be removed."
        result = generate_script.truncate_narration_to_sentence_boundary(
            narration, len("First sentence ends here.") + 4
        )
        self.assertEqual(result, "First sentence ends here.")
        self.assertLessEqual(len(result), len("First sentence ends here.") + 4)

    def test_truncation_rejects_a_budget_that_cannot_hold_a_complete_sentence(self):
        with self.assertRaisesRegex(RuntimeError, "no complete sentence"):
            generate_script.truncate_narration_to_sentence_boundary(
                "A very long sentence without an early stop.",
                8,
            )

    def test_generate_section_respects_its_per_section_character_budget(self):
        generated = "First sentence ends here. Second sentence must be removed."
        with patch.object(
            generate_script,
            "generate_content_with_retry",
            return_value=SimpleNamespace(text=generated, provider="groq"),
        ), patch.object(generate_script, "write_generation_activity"):
            result = generate_script.generate_section(
                client=None,
                story={"title": "A grounded test topic"},
                section_number=1,
                previous_summary="",
                current_total=0,
                publication_terms=[],
                max_characters=len("First sentence ends here.") + 4,
                target_total=55000,
            )

        self.assertEqual(result, "First sentence ends here.")
        self.assertLessEqual(len(result), len("First sentence ends here.") + 4)

    def test_exact_fifty_thousand_characters_passes_the_final_floor(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(generate_script, "OUTPUT_DIR", Path(temporary)):
                generate_script.save_final_files(
                    {"title": "Test episode"},
                    ["x" * 50000],
                    50000,
                    60000,
                )
                self.assertEqual(
                    (Path(temporary) / "narration.txt").stat().st_size,
                    50000,
                )

    def test_49990_characters_still_fails_the_hard_minimum(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(generate_script, "OUTPUT_DIR", Path(temporary)):
                with self.assertRaisesRegex(RuntimeError, "49990"):
                    generate_script.save_final_files(
                        {"title": "Test episode"},
                        ["x" * 49990],
                        50000,
                        60000,
                    )

    def test_extending_a_saved_narration_preserves_its_completed_conclusion_flag(self):
        with tempfile.TemporaryDirectory() as temporary:
            progress_path = Path(temporary) / "sections_progress.json"
            story = {"title": "Checkpoint story"}
            generate_script.save_generation_section_progress(
                progress_path,
                story,
                ["Existing conclusion."],
                conclusion_completed=True,
                target_total=55000,
                minimum_total=50000,
                maximum_total=60000,
            )
            generate_script.save_generation_section_progress(
                progress_path,
                story,
                ["Existing conclusion.", "Additional body section."],
                conclusion_completed=True,
                target_total=55000,
                minimum_total=50000,
                maximum_total=60000,
            )
            saved = json.loads(progress_path.read_text(encoding="utf-8"))

        self.assertTrue(saved["conclusion_completed"])
        self.assertEqual(saved["minimum_required_characters"], 50000)
        self.assertEqual(saved["target_narration_characters"], 55000)
        self.assertEqual(saved["maximum_narration_characters"], 60000)
        self.assertEqual(len(saved["sections"]), 2)

    def test_more_than_sixty_thousand_characters_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(generate_script, "OUTPUT_DIR", Path(temporary)):
                with self.assertRaisesRegex(RuntimeError, "account limit is 60000"):
                    generate_script.save_final_files(
                        {"title": "Test episode"},
                        ["x" * 60001],
                        50000,
                        60000,
                    )


if __name__ == "__main__":
    unittest.main()
