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
