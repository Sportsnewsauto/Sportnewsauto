"""Tests for durable podcast script-generation checkpoints."""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch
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
    def test_worker_bundle_includes_description_and_story_policy_dependencies(self):
        self.assertIn("generate_metadata.py", tenant_worker.SCRIPT_FILES)
        self.assertIn("podcast_description.py", tenant_worker.SCRIPT_FILES)
        self.assertIn("news_story_policy.py", tenant_worker.SCRIPT_FILES)

    def test_worker_bundles_news_coverage_as_support_without_executing_it(self):
        self.assertIn("news_coverage.py", tenant_worker.SUPPORT_FILES)
        self.assertNotIn("news_coverage.py", tenant_worker.SCRIPT_FILES)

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

    def test_checkpoint_limits_are_rebased_to_the_current_account_plan(self):
        checkpoint = {
            "story": {"title": "Plan changed during recovery"},
            "sections": ["An accepted section."],
            "minimum_narration_characters": 16000,
            "minimum_required_narration_characters": 15000,
            "maximum_narration_characters": 25000,
            "conclusion_completed": True,
            "script_complete": True,
        }

        rebased = tenant_worker.rebase_generation_checkpoint_limits(
            checkpoint, target=55000, minimum_required=50000, maximum_allowed=60000
        )

        self.assertEqual(rebased["sections"], checkpoint["sections"])
        self.assertTrue(rebased["conclusion_completed"])
        self.assertEqual(rebased["minimum_narration_characters"], 55000)
        self.assertEqual(rebased["minimum_required_narration_characters"], 50000)
        self.assertEqual(rebased["maximum_narration_characters"], 60000)
        self.assertNotIn("previous_maximum_narration_characters", rebased)

    def test_admin_checkpoint_downgrade_remembers_the_old_maximum_for_safe_trimming(self):
        checkpoint = {
            "story": {"title": "Plan downgraded"},
            "sections": ["x" * 30000],
            "minimum_narration_characters": 55000,
            "minimum_required_narration_characters": 50000,
            "maximum_narration_characters": 60000,
        }
        rebased = tenant_worker.rebase_generation_checkpoint_limits(
            checkpoint, target=20000, minimum_required=15000, maximum_allowed=25000
        )
        self.assertEqual(rebased["previous_maximum_narration_characters"], 60000)
        self.assertEqual(rebased["maximum_narration_characters"], 25000)

    def test_workspace_narration_target_and_floor_survive_worker_restart(self):
        story = {"title": "Workspace-specific narration target"}
        checkpoint = {
            "story": story,
            "sections": ["Accepted paid-plan narration."],
            "minimum_narration_characters": 55000,
            "minimum_required_narration_characters": 50000,
            "maximum_narration_characters": 60000,
            "conclusion_completed": False,
            "script_complete": False,
        }

        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            tenant_worker.restore_generation_checkpoint(workdir, checkpoint)
            progress = json.loads(
                (workdir / "output" / "episode" / "sections_progress.json").read_text()
            )
            resumed = tenant_worker.read_generation_checkpoint(workdir, {}, 55000)

        self.assertEqual(progress["target_narration_characters"], 55000)
        self.assertEqual(progress["minimum_required_characters"], 50000)
        self.assertEqual(progress["maximum_narration_characters"], 60000)
        self.assertEqual(resumed["minimum_narration_characters"], 55000)
        self.assertEqual(resumed["minimum_required_narration_characters"], 50000)
        self.assertEqual(resumed["maximum_narration_characters"], 60000)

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

    def test_worker_streams_and_persists_section_provider_activity(self):
        db = FakeDatabase()
        story = {"title": "Live activity test story"}
        payload = {}

        class FinishedProcess:
            def __init__(self, *args, **kwargs):
                self.stdout = iter(["Generating section one.\\n"])
                self.returncode = 0

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            episode_dir = workdir / "output" / "episode"
            episode_dir.mkdir(parents=True)
            (episode_dir / "sections_progress.json").write_text(
                json.dumps({
                    "headline": story["title"],
                    "completed_sections": 1,
                    "current_narration_characters": 34,
                    "minimum_required_characters": 5000,
                    "sections": ["An accepted and durable section."],
                    "conclusion_completed": False,
                }),
                encoding="utf-8",
            )
            (episode_dir / "generation_activity.json").write_text(
                json.dumps({
                    "phase": "provider_request",
                    "section_number": 2,
                    "attempt": 1,
                    "provider": "Groq",
                    "message": "Generating section 2 with Groq.",
                    "updated_at": "2026-11-30T06:30:00+00:00",
                }),
                encoding="utf-8",
            )

            with patch("tenant_worker.subprocess.Popen", side_effect=FinishedProcess):
                tenant_worker.run_script_with_progress_checkpoint(
                    db,
                    "job-1",
                    payload,
                    "generate_script.py",
                    workdir,
                    {},
                    story,
                    5000,
                    timeout_seconds=60,
                )

        self.assertEqual(payload["generation_checkpoint"]["sections"], [
            "An accepted and durable section."
        ])
        self.assertEqual(payload["generation_activity"]["phase"], "provider_request")
        self.assertEqual(payload["generation_activity"]["provider"], "Groq")
        self.assertEqual(payload["generation_activity"]["section_number"], 2)
        self.assertTrue(any(
            body.get("payload", {}).get("generation_activity", {}).get("provider") == "Groq"
            for _table, _params, body in db.patches
        ))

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
        self.assertEqual(body["payload"]["generation_activity"]["phase"], "retry_queued")
        self.assertIn("1 accepted section(s) are saved", body["payload"]["generation_activity"]["message"])


if __name__ == "__main__":
    unittest.main()
