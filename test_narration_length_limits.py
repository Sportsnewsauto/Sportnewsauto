"""Regression tests for user-selected narration length targets."""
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
    def test_selected_target_is_a_minimum_without_a_plan_ceiling(self):
        self.assertEqual(
            generate_script.narration_generation_budget(5000, 5000, None),
            (5000, None, 0),
        )
        self.assertEqual(
            generate_script.narration_generation_budget(16000, 16000, None),
            (16000, None, 0),
        )
        self.assertEqual(
            generate_script.narration_generation_budget(100000, 100000, None),
            (100000, None, 0),
        )

    def test_zero_target_still_generates_a_complete_episode(self):
        self.assertEqual(
            generate_script.narration_generation_budget(0, 0, None),
            (1, None, 0),
        )

    def test_saved_conclusion_is_moved_to_the_end_when_target_increases(self):
        sections, conclusion_done = generate_script.reopen_completed_conclusion_for_extension(
            ["Body section.", "Old conclusion."], True, 20000
        )
        self.assertEqual(sections, ["Body section."])
        self.assertFalse(conclusion_done)

    def test_saved_conclusion_is_kept_when_existing_script_already_reaches_target(self):
        original = ["Existing body and conclusion " * 100]
        sections, conclusion_done = generate_script.reopen_completed_conclusion_for_extension(
            original, True, len("\\n\\n".join(original)) - 1
        )
        self.assertEqual(sections, original)
        self.assertTrue(conclusion_done)

    def test_generate_section_has_no_additional_character_cap(self):
        generated = "First sentence ends here. Second sentence remains in this section."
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
                max_characters=None,
                target_total=5000,
            )

        self.assertEqual(result, generated)

    def test_final_narration_must_reach_the_user_selected_minimum(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(generate_script, "OUTPUT_DIR", Path(temporary)):
                with self.assertRaisesRegex(RuntimeError, "4990"):
                    generate_script.save_final_files(
                        {"title": "Test episode"},
                        ["x" * 4990],
                        5000,
                        None,
                    )

    def test_final_narration_can_exceed_the_old_sixty_thousand_ceiling(self):
        narration = "x" * 100001
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(generate_script, "OUTPUT_DIR", Path(temporary)):
                generate_script.save_final_files(
                    {"title": "Test episode"},
                    [narration],
                    5000,
                    None,
                )
                self.assertEqual(
                    (Path(temporary) / "narration.txt").stat().st_size,
                    100001,
                )

    def test_zero_target_accepts_a_short_complete_episode(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(generate_script, "OUTPUT_DIR", Path(temporary)):
                generate_script.save_final_files(
                    {"title": "Test episode"},
                    ["A complete short episode."],
                    0,
                    None,
                )
                self.assertEqual(
                    (Path(temporary) / "narration.txt").read_text(encoding="utf-8"),
                    "A complete short episode.",
                )

    def test_progress_preserves_zero_target_and_unlimited_maximum(self):
        with tempfile.TemporaryDirectory() as temporary:
            progress_path = Path(temporary) / "sections_progress.json"
            generate_script.save_progress(
                progress_path,
                {"title": "Checkpoint story"},
                ["Existing section."],
                conclusion_completed=False,
                target_total=0,
                minimum_total=0,
                maximum_total=None,
            )
            saved = json.loads(progress_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["minimum_required_characters"], 0)
        self.assertEqual(saved["target_narration_characters"], 0)
        self.assertIsNone(saved["maximum_narration_characters"])


if __name__ == "__main__":
    unittest.main()
