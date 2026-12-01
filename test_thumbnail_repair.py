"""Regression tests for repairing thumbnails on existing Spreaker episodes."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import tenant_worker


class ThumbnailRepairFakeDatabase:
    def __init__(self, *, spreaker_episode_id="76518333", plan="admin"):
        self.episode = {
            "id": "episode-1",
            "title": "A saved episode title",
            "description": "An existing episode description",
            "status": "published",
            "spreaker_episode_id": spreaker_episode_id,
            "source_data": {"worker_job_id": "original-job", "spreaker_status": "published"},
        }
        self.plan = plan
        self.patch_calls = []

    def select(self, table, **params):
        if table == "episodes":
            if params.get("id") == "eq.episode-1" and params.get("owner_id") == "eq.owner-1":
                return [copy.deepcopy(self.episode)]
            return []
        if table == "workspaces":
            return [{
                "plan": self.plan,
                "subscription_status": "active",
                "subscription_expires_at": None,
            }]
        if table == "workspace_settings":
            return [{"category": "General"}]
        raise AssertionError(f"Unexpected select from {table}")

    def patch(self, table, params, body):
        self.patch_calls.append((table, params, copy.deepcopy(body)))
        if table == "episodes":
            self.episode.update(copy.deepcopy(body))
            return [copy.deepcopy(self.episode)]
        raise AssertionError(f"Unexpected patch to {table}")


class ThumbnailRepairTests(unittest.TestCase):
    def test_repairs_remote_thumbnail_without_changing_episode_or_uploading_audio(self):
        db = ThumbnailRepairFakeDatabase()
        job = {"owner_id": "owner-1", "payload": {"episode_id": "episode-1"}}
        credentials = {
            "spreaker": "workspace-spreaker-bundle",
            "cloudflare_ai": json.dumps({
                "api_token": "workspace-image-token",
                "account_id": "workspace-account-id",
            }),
        }

        def generate_only_thumbnail(command, *, cwd, env, check, timeout):
            self.assertEqual(command[-1], "generate_thumbnail.py")
            self.assertTrue(check)
            self.assertEqual(env["PODCASTI_THUMBNAIL_REVIEWER_ENABLED"], "false")
            self.assertEqual(env["CLOUDFLARE_WORKERS_AI_API_TOKEN"], "workspace-image-token")
            self.assertEqual(env["PODCAST_CATEGORY"], "General")
            self.assertNotIn("SPREAKER_ACCESS_TOKEN", env)
            self.assertEqual(timeout, 12 * 60)
            output = Path(cwd) / "output" / "episode" / "thumbnail.jpg"
            Image.new("RGB", (1400, 1400), (12, 34, 56)).save(output, format="JPEG")
            (output.with_name("thumbnail.json")).write_text(json.dumps({
                "provider": "cloudflare_workers_ai",
                "review": {"status": "passed"},
            }), encoding="utf-8")

        def upload_existing_spreaker_cover(url, *, headers, files, timeout):
            self.assertEqual(url, "https://api.spreaker.com/v2/episodes/76518333")
            self.assertEqual(headers["Authorization"], "Bearer workspace-access-token")
            self.assertEqual(files["image_file"][0], "thumbnail.jpg")
            self.assertEqual(files["image_file"][2], "image/jpeg")
            self.assertEqual(timeout, (30, 120))
            return SimpleNamespace(ok=True, status_code=200, text="")

        with (
            patch.object(tenant_worker, "load_credentials", return_value=credentials),
            patch.object(tenant_worker, "connected_providers", return_value={"spreaker", "cloudflare_ai"}),
            patch.object(tenant_worker, "usable_spreaker_token", return_value=("workspace-access-token", {})),
            patch.object(tenant_worker, "effective_workspace_plan", return_value="admin"),
            patch.object(tenant_worker.subprocess, "run", side_effect=generate_only_thumbnail) as run,
            patch.object(tenant_worker.requests, "post", side_effect=upload_existing_spreaker_cover) as upload,
        ):
            tenant_worker.process_thumbnail_repair_job(db, job)

        run.assert_called_once()
        upload.assert_called_once()
        self.assertEqual(db.episode["status"], "published")
        self.assertEqual(db.episode["title"], "A saved episode title")
        self.assertEqual(db.episode["spreaker_episode_id"], "76518333")
        self.assertEqual(db.episode["source_data"]["spreaker_status"], "published")
        self.assertEqual(db.episode["source_data"]["thumbnail_repair"]["status"], "succeeded")
        self.assertEqual(db.episode["source_data"]["thumbnail_repair"]["provider"], "cloudflare_workers_ai")
        self.assertEqual(len(db.patch_calls), 1)
        self.assertEqual(db.patch_calls[0][0], "episodes")
        self.assertNotIn("status", db.patch_calls[0][2])

    def test_repair_is_rejected_for_non_admin_and_non_lifetime_workspaces(self):
        db = ThumbnailRepairFakeDatabase(plan="pro")
        job = {"owner_id": "owner-1", "payload": {"episode_id": "episode-1"}}
        with (
            patch.object(tenant_worker, "effective_workspace_plan", return_value="pro"),
            patch.object(tenant_worker, "load_credentials") as credentials,
            patch.object(tenant_worker.subprocess, "run") as run,
            self.assertRaisesRegex(RuntimeError, "Admin and permanent Lifetime"),
        ):
            tenant_worker.process_thumbnail_repair_job(db, job)
        credentials.assert_not_called()
        run.assert_not_called()

    def test_repair_is_rejected_when_episode_has_no_spreaker_id(self):
        db = ThumbnailRepairFakeDatabase(spreaker_episode_id=None)
        job = {"owner_id": "owner-1", "payload": {"episode_id": "episode-1"}}
        with (
            patch.object(tenant_worker, "effective_workspace_plan", return_value="admin"),
            patch.object(tenant_worker, "load_credentials") as credentials,
            self.assertRaisesRegex(RuntimeError, "no valid Spreaker episode ID"),
        ):
            tenant_worker.process_thumbnail_repair_job(db, job)
        credentials.assert_not_called()


if __name__ == "__main__":
    unittest.main()
