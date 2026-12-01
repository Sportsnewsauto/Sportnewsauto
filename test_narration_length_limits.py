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
    def test_each_plan_budget_reserves_conclusion_room_without_exceeding_its_cap(self):
        self.assertEqual(
            generate_script.narration_generation_budget(5000, 6000, 7500),
            (5750, 6500, 1000),
        )
        self.assertEqual(
            generate_script.narration_generation_budget(15000, 20000, 25000),
            (19500, 23000, 2000),
        )
        self.assertEqual(
            generate_script.narration_generation_budget(50000, 55000, 60000),
            (54500, 57500, 2500),
        )

    def test_saved_conclusion_is_moved_to_the_end_when_target_increases(self):
        sections, conclusion_done = generate_script.reopen_completed_conclusion_for_extension(
            ["Body section.", "Old conclusion."], True, 20000
        )
        self.assertEqual(sections, ["Body section."])
        self.assertFalse(conclusion_done)

    def test_saved_conclusion_is_kept_when_existing_script_already_reaches_body_target(self):
        original = ["Existing body and conclusion " * 100]
        sections, conclusion_done = generate_script.reopen_completed_conclusion_for_extension(
            original, True, len("\n\n".join(original)) - 1
        )
        self.assertEqual(sections, original)
        self.assertTrue(conclusion_done)

    def test_trimming_a_downgraded_checkpoint_preserves_the_hard_cap(self):
        sections = generate_script.truncate_sections_to_character_limit(
            ["First sentence. " * 1000], 7500
        )
        self.assertLessEqual(len("\n\n".join(sections)), 7500)
        self.assertTrue(sections)
        self.assertTrue(sections[-1].rstrip().endswith("."))

    def test_truncation_keeps_complete_sentences_within_remaining_episode_budget(self):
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
                6,
            )

    def test_generate_section_can_exceed_eight_thousand_characters(self):
        sentence = (
            "A useful detail explains the situation with clear context and careful wording. "
        )
        generated = sentence * 160
        remaining_episode_budget = len(generated) + 1200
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
                max_characters=remaining_episode_budget,
                target_total=55000,
            )

        self.assertGreater(len(result), 8000)
        self.assertEqual(result, generated.strip())
        self.assertLessEqual(len(result), remaining_episode_budget)

    def test_generation_prompt_describes_a_shared_budget_not_a_section_cap(self):
        prompt = generate_script.make_prompt(
            story={"title": "A grounded test topic"},
            section_number=1,
            previous_summary="",
            current_total=10000,
            max_section_characters=20000,
            target_total=55000,
        )
        self.assertIn("not an independent per-section cap or target", prompt)
        self.assertNotIn("Hard section limit:", prompt)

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
