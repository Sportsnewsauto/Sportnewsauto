import base64
import os
import unittest

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-only-supabase-key")
os.environ.setdefault(
    "CREDENTIAL_ENCRYPTION_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii"),
)

import tenant_worker  # noqa: E402


class StubDB:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.calls = []
        self.patches = []

    def patch(self, table, params, body):
        self.patches.append((table, params, body))
        return [{"id": "job-1"}]

    def select(self, table, **params):
        self.calls.append((table, params))
        if self.error:
            raise self.error
        return self.rows


class EditorialAgentWorkerTests(unittest.TestCase):
    def test_non_eligible_workspace_does_not_load_agent_preferences(self):
        db = StubDB(rows=[{"agent_key": "thumbnail_reviewer", "enabled": True}])
        self.assertEqual(
            tenant_worker.load_workspace_editorial_agents(db, "owner-1", "pro"),
            {},
        )
        self.assertEqual(db.calls, [])

    def test_thumbnail_reviewer_defaults_on_for_admin_without_saved_row(self):
        db = StubDB()
        settings = tenant_worker.load_workspace_editorial_agents(db, "owner-1", "admin")
        self.assertTrue(settings["thumbnail_reviewer"]["enabled"])
        self.assertEqual(settings["thumbnail_reviewer"]["run_frequency"], "per_episode")
        self.assertEqual(db.calls[0][0], "workspace_agents")
        self.assertEqual(db.calls[0][1]["owner_id"], "eq.owner-1")

    def test_saved_explicit_off_setting_is_respected(self):
        db = StubDB(rows=[{
            "agent_key": "thumbnail_reviewer",
            "enabled": False,
            "run_frequency": "per_episode",
        }])
        settings = tenant_worker.load_workspace_editorial_agents(db, "owner-1", "lifetime")
        self.assertFalse(settings["thumbnail_reviewer"]["enabled"])

    def test_missing_preferences_table_keeps_safe_thumbnail_review_default(self):
        db = StubDB(error=RuntimeError("relation workspace_agents does not exist"))
        settings = tenant_worker.load_workspace_editorial_agents(db, "owner-1", "admin")
        self.assertTrue(settings["thumbnail_reviewer"]["enabled"])

    def test_thumbnail_review_timeout_requeues_job_with_accepted_script_checkpoint(self):
        db = StubDB()
        checkpoint = {
            "story": {"title": "The same selected story"},
            "sections": ["Accepted first section.", "Accepted second section."],
            "script_complete": True,
        }
        payload = {"generation_checkpoint": checkpoint}

        tenant_worker.queue_thumbnail_review_retry(
            db, "job-1", payload, TimeoutError("review exceeded worker window")
        )

        self.assertEqual(len(db.patches), 1)
        table, params, body = db.patches[0]
        self.assertEqual(table, "publishing_jobs")
        self.assertEqual(params["status"], "eq.processing")
        self.assertEqual(body["status"], "queued")
        self.assertEqual(body["worker_id"], None)
        self.assertTrue(body["payload"]["thumbnail_review_pending"])
        self.assertEqual(body["payload"]["thumbnail_review_retry_count"], 1)
        self.assertEqual(body["payload"]["generation_checkpoint"], checkpoint)
        self.assertIn("saved script", body["last_error"])

    def test_research_retry_restores_generation_in_progress_for_existing_checkpoint(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        db = StubDB()
        payload = {
            "generation_in_progress": False,
            "generation_checkpoint": {
                "story": {"title": "Saved story"},
                "sections": [],
                "minimum_narration_characters": 5000,
                "conclusion_completed": False,
                "script_complete": False,
            },
            "generation_retry_count": 1,
        }

        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            output = workdir / "output"
            output.mkdir()
            (output / "selected_story.json").write_text(
                json.dumps({"title": "Saved story"}), encoding="utf-8"
            )

            with patch.object(
                tenant_worker.subprocess,
                "run",
                side_effect=tenant_worker.subprocess.CalledProcessError(1, ["editorial_agents.py", "research"]),
            ):
                with self.assertRaises(tenant_worker.subprocess.CalledProcessError):
                    tenant_worker.run_editorial_agent_stage(
                        "research",
                        db,
                        "job-1",
                        payload,
                        workdir,
                        {"PATH": "/usr/bin"},
                        5000,
                    )

        self.assertTrue(payload["generation_in_progress"])
        self.assertEqual(len(db.patches), 1)
        body = db.patches[0][2]
        self.assertTrue(body["payload"]["generation_in_progress"])
        self.assertEqual(body["payload"]["generation_retry_count"], 1)
        self.assertEqual(body["payload"]["generation_checkpoint"]["story"]["title"], "Saved story")

    def test_editorial_agent_environment_never_contains_platform_credentials(self):
        environment = {
            "PATH": "/usr/bin",
            "GEMINI_API_KEY": "workspace-gemini-key",
            "GEMINI_API_KEYS": '["workspace-gemini-key"]',
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "workspace-cf-key",
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "workspace-account",
            "PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON": '{"script_editor":{"enabled":true}}',
            "PODCASTI_JOB_SOURCE": "manual",
            "PODCAST_NAME": "Sample Podcast",
            "SPREAKER_ACCESS_TOKEN": "must-not-leak",
            "SPREAKER_SHOW_ID": "98765",
            "SUPABASE_SECRET_KEY": "must-not-leak",
            "CREDENTIAL_ENCRYPTION_KEY": "must-not-leak",
        }
        safe = tenant_worker.build_editorial_agent_process_env(environment)
        self.assertEqual(safe["GEMINI_API_KEY"], "workspace-gemini-key")
        self.assertEqual(safe["CLOUDFLARE_WORKERS_AI_API_TOKEN"], "workspace-cf-key")
        self.assertEqual(safe["PODCASTI_JOB_SOURCE"], "manual")
        self.assertNotIn("SPREAKER_ACCESS_TOKEN", safe)
        self.assertNotIn("SPREAKER_SHOW_ID", safe)
        self.assertNotIn("SUPABASE_SECRET_KEY", safe)
        self.assertNotIn("CREDENTIAL_ENCRYPTION_KEY", safe)

    def test_thumbnail_process_environment_never_contains_hosting_credentials(self):
        environment = {
            "PATH": "/usr/bin",
            "GEMINI_API_KEY": "workspace-gemini-key",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "workspace-cf-key",
            "PODCASTI_THUMBNAIL_REVIEWER_ENABLED": "true",
            "SPREAKER_ACCESS_TOKEN": "must-not-leak",
            "SPREAKER_SHOW_ID": "98765",
            "SUPABASE_SECRET_KEY": "must-not-leak",
            "CREDENTIAL_ENCRYPTION_KEY": "must-not-leak",
        }
        safe = tenant_worker.build_thumbnail_agent_process_env(environment)
        self.assertEqual(safe["GEMINI_API_KEY"], "workspace-gemini-key")
        self.assertEqual(safe["CLOUDFLARE_WORKERS_AI_API_TOKEN"], "workspace-cf-key")
        self.assertEqual(safe["PODCASTI_THUMBNAIL_REVIEWER_ENABLED"], "true")
        self.assertNotIn("SPREAKER_ACCESS_TOKEN", safe)
        self.assertNotIn("SPREAKER_SHOW_ID", safe)
        self.assertNotIn("SUPABASE_SECRET_KEY", safe)
        self.assertNotIn("CREDENTIAL_ENCRYPTION_KEY", safe)


if __name__ == "__main__":
    unittest.main()
