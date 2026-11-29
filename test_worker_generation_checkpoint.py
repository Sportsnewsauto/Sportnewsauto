"""Tests for durable podcast script-generation checkpoints."""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-only-supabase-key")
os.environ.setdefault(
    "CREDENTIAL_ENCRYPTION_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii"),
)

import tenant_worker  # noqa: E402


class FakeDatabase:
    def __init__(self):
        self.patches = []

    def patch(self, table, params, body):
        self.patches.append((table, params, body))
        return [{"id": params.get("id", "eq.job-1").removeprefix("eq.")}]


class GenerationCheckpointTests(unittest.TestCase):
    def test_restore_and_read_checkpoint_keeps_same_story_and_sections(self):
        story = {"title": "A test podcast story", "story_id": "story-123"}
        checkpoint = {
            "story": story,
            "sections": ["Accepted section one.", "Accepted section two."],
            "minimum_narration_characters": 5000,
            "conclusion_completed": False,
            "script_complete": False,
        }

        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            restored_story = tenant_worker.restore_generation_checkpoint(workdir, checkpoint)
            progress = json.loads(
                (workdir / "output" / "episode" / "sections_progress.json").read_text()
            )
            resumed = tenant_worker.read_generation_checkpoint(workdir, {}, 13500)

        self.assertEqual(restored_story, story)
        self.assertEqual(resumed["story"], story)
        self.assertEqual(resumed["sections"], checkpoint["sections"])
        self.assertEqual(resumed["minimum_narration_characters"], 5000)
        self.assertFalse(resumed["conclusion_completed"])
        self.assertEqual(progress["completed_sections"], 2)

    def test_completed_conclusion_is_restored_without_generating_another(self):
        story = {"title": "Completed test story"}
        checkpoint = {
            "story": story,
            "sections": ["First section.", "Conclusion section."],
            "minimum_narration_characters": 5000,
            "conclusion_completed": True,
            "script_complete": True,
        }

        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            tenant_worker.restore_generation_checkpoint(workdir, checkpoint)
            script_path = workdir / "output" / "episode" / "script.md"
            script_path.write_text("Completed script", encoding="utf-8")
            resumed = tenant_worker.read_generation_checkpoint(workdir, {}, 13500)

        self.assertTrue(resumed["conclusion_completed"])
        self.assertTrue(resumed["script_complete"])
        self.assertEqual(resumed["sections"], checkpoint["sections"])

    def test_incomplete_generation_is_queued_with_saved_sections(self):
        db = FakeDatabase()
        payload = {
            "source": "manual",
            "generation_in_progress": True,
            "generation_checkpoint": {
                "story": {"title": "Story"},
                "sections": ["One accepted section."],
            },
        }

        tenant_worker.queue_generation_retry(
            db, "job-1", payload, RuntimeError("all providers unavailable")
        )

        self.assertEqual(len(db.patches), 1)
        table, params, body = db.patches[0]
        self.assertEqual(table, "publishing_jobs")
        self.assertEqual(params["id"], "eq.job-1")
        self.assertEqual(body["status"], "queued")
        self.assertFalse(body["payload"]["generation_in_progress"])
        self.assertEqual(body["payload"]["generation_retry_count"], 1)
        self.assertEqual(
            body["payload"]["generation_checkpoint"]["sections"],
            ["One accepted section."],
        )
        self.assertIn("resume automatically", body["last_error"])


if __name__ == "__main__":
    unittest.main()
