import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import clean_script


class CleanScriptCheckpointTests(unittest.TestCase):
    def test_paid_workspace_can_clean_narration_up_to_sixty_thousand_and_keeps_its_own_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output" / "episode"
            output.mkdir(parents=True)
            script_path = output / "script.md"
            narration_path = output / "narration.txt"
            progress_path = output / "sections_progress.json"
            story_path = root / "output" / "selected_story.json"
            config_path = root / "config.json"

            original = "x" * 59952
            script_path.write_text(
                "BEGIN_NARRATION\n" + original + "\nEND_NARRATION",
                encoding="utf-8",
            )
            story_path.write_text(json.dumps({"title": "Paid workspace story"}), encoding="utf-8")
            config_path.write_text(json.dumps({
                "minimum_narration_characters": 55000,
                "minimum_required_narration_characters": 50000,
                "maximum_narration_characters": 60000,
                "rss_feeds": [],
            }), encoding="utf-8")
            progress_path.write_text(json.dumps({
                "headline": "Paid workspace story",
                "completed_sections": 1,
                "current_narration_characters": len(original),
                "minimum_required_characters": 50000,
                "target_narration_characters": 55000,
                "maximum_narration_characters": 60000,
                "sections": [original],
                "conclusion_completed": True,
            }), encoding="utf-8")

            with patch.object(clean_script, "SCRIPT_FILE", script_path), \
                 patch.object(clean_script, "NARRATION_FILE", narration_path), \
                 patch.object(clean_script, "OUTPUT_DIR", output), \
                 patch.object(clean_script, "CONFIG_FILE", config_path), \
                 patch.object(clean_script, "STORY_FILE", story_path):
                clean_script.main()

            narration = narration_path.read_text(encoding="utf-8")
            progress = json.loads(progress_path.read_text(encoding="utf-8"))

        self.assertEqual(len(narration), 59952)
        self.assertEqual(progress["minimum_required_characters"], 50000)
        self.assertEqual(progress["target_narration_characters"], 55000)
        self.assertEqual(progress["maximum_narration_characters"], 60000)
        self.assertTrue(progress["conclusion_completed"])

    def test_cleaner_accepts_pro_plan_floor_target_and_maximum(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output" / "episode"
            output.mkdir(parents=True)
            script_path = output / "script.md"
            narration_path = output / "narration.txt"
            story_path = root / "output" / "selected_story.json"
            config_path = root / "config.json"

            original = ("A grounded sentence. " * 1000).strip()
            script_path.write_text(
                "BEGIN_NARRATION\n" + original + "\nEND_NARRATION",
                encoding="utf-8",
            )
            story_path.write_text(json.dumps({"title": "Pro plan story"}), encoding="utf-8")
            config_path.write_text(json.dumps({
                "minimum_narration_characters": 20000,
                "minimum_required_narration_characters": 15000,
                "maximum_narration_characters": 25000,
            }), encoding="utf-8")

            with patch.object(clean_script, "SCRIPT_FILE", script_path), \
                 patch.object(clean_script, "NARRATION_FILE", narration_path), \
                 patch.object(clean_script, "OUTPUT_DIR", output), \
                 patch.object(clean_script, "CONFIG_FILE", config_path), \
                 patch.object(clean_script, "STORY_FILE", story_path):
                clean_script.main()

            narration = narration_path.read_text(encoding="utf-8")
            self.assertGreaterEqual(len(narration), 15000)
            self.assertLessEqual(len(narration), 25000)

    def test_cleaner_rejects_trimmed_script_that_falls_below_required_floor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output" / "episode"
            output.mkdir(parents=True)
            script_path = output / "script.md"
            narration_path = output / "narration.txt"
            story_path = root / "output" / "selected_story.json"
            config_path = root / "config.json"

            original = ("A" * 3000) + ". " + ("B" * 6000)
            script_path.write_text(
                "BEGIN_NARRATION\n" + original + "\nEND_NARRATION",
                encoding="utf-8",
            )
            story_path.write_text(json.dumps({"title": "Trimmed free plan story"}), encoding="utf-8")
            config_path.write_text(json.dumps({
                "minimum_narration_characters": 6000,
                "minimum_required_narration_characters": 5000,
                "maximum_narration_characters": 7500,
            }), encoding="utf-8")

            with (
                patch.object(clean_script, "SCRIPT_FILE", script_path),
                patch.object(clean_script, "NARRATION_FILE", narration_path),
                patch.object(clean_script, "OUTPUT_DIR", output),
                patch.object(clean_script, "CONFIG_FILE", config_path),
                patch.object(clean_script, "STORY_FILE", story_path),
            ):
                with self.assertRaisesRegex(RuntimeError, "At least 5000 are required"):
                    clean_script.main()

    def test_cleaner_rejects_a_workspace_maximum_above_sixty_thousand(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output" / "episode"
            output.mkdir(parents=True)
            script_path = output / "script.md"
            narration_path = output / "narration.txt"
            story_path = root / "output" / "selected_story.json"
            config_path = root / "config.json"

            script_path.write_text(
                "BEGIN_NARRATION\nValid narration.\nEND_NARRATION",
                encoding="utf-8",
            )
            story_path.write_text(json.dumps({"title": "Overflow story"}), encoding="utf-8")
            config_path.write_text(json.dumps({
                "minimum_narration_characters": 50000,
                "minimum_required_narration_characters": 50000,
                "maximum_narration_characters": 60001,
            }), encoding="utf-8")

            with patch.object(clean_script, "SCRIPT_FILE", script_path), \
                 patch.object(clean_script, "NARRATION_FILE", narration_path), \
                 patch.object(clean_script, "OUTPUT_DIR", output), \
                 patch.object(clean_script, "CONFIG_FILE", config_path), \
                 patch.object(clean_script, "STORY_FILE", story_path):
                with self.assertRaisesRegex(ValueError, "between 5000 and 60000"):
                    clean_script.main()

    def test_cleaned_tts_sections_are_persisted_for_editorial_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output" / "episode"
            output.mkdir(parents=True)
            script_path = output / "script.md"
            narration_path = output / "narration.txt"
            progress_path = output / "sections_progress.json"
            story_path = root / "output" / "selected_story.json"
            config_path = root / "config.json"

            original = ("The U.S. event matters to the audience. " * 150).strip()
            script_path.write_text(
                "BEGIN_NARRATION\n" + original + "\nEND_NARRATION",
                encoding="utf-8",
            )
            story_path.write_text(json.dumps({"title": "Research update"}), encoding="utf-8")
            config_path.write_text(json.dumps({
                "minimum_narration_characters": 5000,
                "maximum_narration_characters": 10000,
                "rss_feeds": [],
            }), encoding="utf-8")
            progress_path.write_text(json.dumps({
                "headline": "Research update",
                "completed_sections": 1,
                "current_narration_characters": len(original),
                "minimum_required_characters": 5000,
                "sections": [original],
                "conclusion_completed": True,
            }), encoding="utf-8")

            with patch.object(clean_script, "SCRIPT_FILE", script_path), \
                 patch.object(clean_script, "NARRATION_FILE", narration_path), \
                 patch.object(clean_script, "OUTPUT_DIR", output), \
                 patch.object(clean_script, "CONFIG_FILE", config_path), \
                 patch.object(clean_script, "STORY_FILE", story_path):
                clean_script.main()

            narration = narration_path.read_text(encoding="utf-8")
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
            updated_script = script_path.read_text(encoding="utf-8")

            self.assertIn("United States", narration)
            self.assertNotIn("U.S.", narration)
            self.assertEqual(progress["sections"], [narration])
            self.assertEqual(progress["current_narration_characters"], len(narration))
            self.assertIn("United States", updated_script)
            self.assertNotIn("U.S.", updated_script)


if __name__ == "__main__":
    unittest.main()
