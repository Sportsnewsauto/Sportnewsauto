"""Regression tests for cleaner compatibility with user-selected minimum targets."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import clean_script


class CleanScriptCheckpointTests(unittest.TestCase):
    def _run_cleaner(self, config, original, *, title="Test story", with_progress=True):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        output = root / "output" / "episode"
        output.mkdir(parents=True)
        script_path = output / "script.md"
        narration_path = output / "narration.txt"
        progress_path = output / "sections_progress.json"
        story_path = root / "output" / "selected_story.json"
        config_path = root / "config.json"

        script_path.write_text(
            "BEGIN_NARRATION\n" + original + "\nEND_NARRATION",
            encoding="utf-8",
        )
        story_path.write_text(json.dumps({"title": title}), encoding="utf-8")
        config_path.write_text(json.dumps(config), encoding="utf-8")
        if with_progress:
            progress_path.write_text(json.dumps({
                "headline": title,
                "completed_sections": 1,
                "current_narration_characters": len(original),
                "minimum_required_characters": config.get("minimum_required_narration_characters", 5000),
                "target_narration_characters": config.get("minimum_narration_characters", 5000),
                "maximum_narration_characters": config.get("maximum_narration_characters"),
                "sections": [original],
                "conclusion_completed": True,
            }), encoding="utf-8")

        with (
            patch.object(clean_script, "SCRIPT_FILE", script_path),
            patch.object(clean_script, "NARRATION_FILE", narration_path),
            patch.object(clean_script, "OUTPUT_DIR", output),
            patch.object(clean_script, "CONFIG_FILE", config_path),
            patch.object(clean_script, "STORY_FILE", story_path),
        ):
            clean_script.main()

        narration = narration_path.read_text(encoding="utf-8")
        progress = json.loads(progress_path.read_text(encoding="utf-8")) if progress_path.exists() else None
        updated_script = script_path.read_text(encoding="utf-8")
        return narration, progress, updated_script

    def test_admin_unlimited_checkpoint_accepts_none_maximum_and_keeps_full_narration(self):
        original = "x" * 59952
        narration, progress, _ = self._run_cleaner({
            "minimum_narration_characters": 5000,
            "minimum_required_narration_characters": 5000,
            "maximum_narration_characters": None,
            "rss_feeds": [],
        }, original, title="Admin workspace story")

        self.assertEqual(len(narration), 59952)
        self.assertEqual(progress["minimum_required_characters"], 5000)
        self.assertEqual(progress["target_narration_characters"], 5000)
        self.assertIsNone(progress["maximum_narration_characters"])
        self.assertTrue(progress["conclusion_completed"])

    def test_cleaner_ignores_legacy_maximum_and_does_not_trim_long_episodes(self):
        original = "x" * 100001
        narration, progress, metadata = self._run_cleaner({
            "minimum_narration_characters": 12000,
            "minimum_required_narration_characters": 12000,
            "maximum_narration_characters": 25000,
        }, original, title="Long paid workspace story")

        self.assertEqual(len(narration), 100001)
        self.assertIsNone(progress["maximum_narration_characters"])
        self.assertIn("Maximum narration characters: unlimited", metadata)

    def test_cleaner_accepts_a_zero_target_without_treating_zero_as_missing(self):
        original = "A complete short episode."
        narration, progress, _ = self._run_cleaner({
            "minimum_narration_characters": 0,
            "minimum_required_narration_characters": 0,
            "maximum_narration_characters": None,
        }, original, title="Zero target story")

        self.assertEqual(narration, original)
        self.assertEqual(progress["minimum_required_characters"], 0)
        self.assertEqual(progress["target_narration_characters"], 0)
        self.assertIsNone(progress["maximum_narration_characters"])

    def test_cleaner_uses_five_thousand_default_when_target_is_absent_or_null(self):
        original = "x" * 5001
        narration, progress, _ = self._run_cleaner({
            "minimum_narration_characters": None,
            "minimum_required_narration_characters": None,
            "maximum_narration_characters": None,
        }, original, title="Default free workspace story")

        self.assertEqual(len(narration), 5001)
        self.assertEqual(progress["target_narration_characters"], 5000)
        self.assertEqual(progress["minimum_required_characters"], 5000)

    def test_cleaner_rejects_narration_below_the_selected_minimum(self):
        with self.assertRaisesRegex(RuntimeError, "At least 5000 are required"):
            self._run_cleaner({
                "minimum_narration_characters": 5000,
                "minimum_required_narration_characters": 5000,
                "maximum_narration_characters": None,
            }, "x" * 4999, title="Too-short story")

    def test_cleaned_tts_sections_are_persisted_for_editorial_review(self):
        original = ("The U.S. event matters to the audience. " * 150).strip()
        narration, progress, updated_script = self._run_cleaner({
            "minimum_narration_characters": 5000,
            "minimum_required_narration_characters": 5000,
            "maximum_narration_characters": None,
            "rss_feeds": [],
        }, original, title="Research update")

        self.assertIn("United States", narration)
        self.assertNotIn("U.S.", narration)
        self.assertEqual(progress["sections"], [narration])
        self.assertEqual(progress["current_narration_characters"], len(narration))
        self.assertIn("United States", updated_script)
        self.assertNotIn("U.S.", updated_script)


if __name__ == "__main__":
    unittest.main()
