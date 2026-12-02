"""Regression tests for Podcasti's subscription and worker entitlements."""
from __future__ import annotations

import base64
import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch
from datetime import datetime, timezone

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-only-supabase-key")
os.environ.setdefault(
    "CREDENTIAL_ENCRYPTION_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii"),
)

import tenant_worker  # noqa: E402


class RecordingDatabase:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []
        self.patch_calls = []
        self.rpc_calls = []
        self.rpc_result = []
        self.patch_result = [{"id": "job-1"}]

    def select(self, table, **params):
        self.calls.append((table, params))
        return self.rows

    def patch(self, table, params, body):
        self.patch_calls.append((table, params, body))
        return self.patch_result

    def rpc(self, function, arguments):
        self.rpc_calls.append((function, arguments))
        return self.rpc_result


class PendingWorkerOutputTests(unittest.TestCase):
    def test_pending_check_keeps_stdout_machine_readable(self):
        stdout = io.StringIO()
        stderr = io.StringIO()

        def noisy_pending_check():
            print("Scheduled generation job for 2026-11-22T09:00:00+00:00.")
            return True

        with patch.object(tenant_worker, "check_pending_work", side_effect=noisy_pending_check):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                tenant_worker.report_pending_work_status()

        self.assertEqual(stdout.getvalue().strip(), "true")
        self.assertIn("Scheduled generation job", stderr.getvalue())


class PodcastWorkspaceIdentityTests(unittest.TestCase):
    def test_generic_workspace_placeholder_uses_selected_spreaker_show_title(self):
        self.assertEqual(
            tenant_worker.workspace_podcast_identity(
                {"podcast_name": "My Podcast", "category": "Sports"},
                "The Real Show Name",
            ),
            ("The Real Show Name", "Sports"),
        )

    def test_blank_and_podcasti_placeholders_use_selected_spreaker_title(self):
        for placeholder in ("", "Podcasti"):
            with self.subTest(placeholder=placeholder):
                self.assertEqual(
                    tenant_worker.workspace_podcast_identity(
                        {"podcast_name": placeholder, "category": "General"},
                        "Verified Spreaker Show",
                    )[0],
                    "Verified Spreaker Show",
                )

    def test_explicit_workspace_podcast_name_is_preserved(self):
        self.assertEqual(
            tenant_worker.workspace_podcast_identity(
                {"podcast_name": "My Custom Brand", "category": "Sports"},
                "Different Spreaker Title",
            )[0],
            "My Custom Brand",
        )

    def test_no_placeholder_falls_back_to_product_name_not_my_podcast(self):
        self.assertEqual(
            tenant_worker.workspace_podcast_identity({"podcast_name": "", "category": ""}),
            ("Podcasti", "General"),
        )

    def test_restored_metadata_is_rebranded_with_the_current_show_name(self):
        metadata = {
            "title": "An episode title",
            "description": "contains AI\n\nIn this episode of my podcast, we examine a major change.",
            "tags": ["analysis"],
        }
        result = tenant_worker.normalize_workspace_metadata_identity(
            metadata,
            "Sports News Podcast",
        )
        self.assertTrue(result["description"].startswith(
            "contains AI\n\nIn this episode of Sports News Podcast,"
        ))
        self.assertNotIn("my podcast", result["description"].lower())

    def test_resolves_title_from_selected_spreaker_show(self):
        response = Mock()
        response.ok = True
        response.json.return_value = {
            "response": {"show": {"show_id": "12345", "title": "Verified Show"}}
        }
        with patch("tenant_worker.requests.get", return_value=response) as get:
            title = tenant_worker.resolve_spreaker_show_title("secure-token", "12345")
        self.assertEqual(title, "Verified Show")
        self.assertIn("/v2/shows/12345", get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer secure-token")

    def test_rejects_missing_show_title(self):
        response = Mock()
        response.ok = True
        response.json.return_value = {"response": {"show": {"title": ""}}}
        with patch("tenant_worker.requests.get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "did not return a title"):
                tenant_worker.resolve_spreaker_show_title("secure-token", "12345")


class SubscriptionEntitlementTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 22, 9, 0, tzinfo=timezone.utc)

    def test_admin_plan_never_expires(self):
        workspace = {
            "plan": "admin",
            "subscription_status": "inactive",
            "subscription_expires_at": None,
        }
        self.assertEqual(tenant_worker.effective_workspace_plan(workspace, self.now), "admin")

    def test_lifetime_promo_plan_gets_unlimited_product_entitlements(self):
        workspace = {
            "plan": "lifetime",
            "subscription_status": "active",
            "subscription_expires_at": None,
        }
        self.assertEqual(tenant_worker.effective_workspace_plan(workspace, self.now), "admin")

    def test_active_monthly_subscription_is_paid_until_expiry(self):
        workspace = {
            "plan": "pro",
            "subscription_status": "active",
            "subscription_expires_at": "2026-12-22T09:00:00+00:00",
        }
        self.assertEqual(tenant_worker.effective_workspace_plan(workspace, self.now), "pro")

    def test_expired_subscription_falls_back_to_free(self):
        workspace = {
            "plan": "pro",
            "subscription_status": "active",
            "subscription_expires_at": "2026-11-21T09:00:00+00:00",
        }
        self.assertEqual(tenant_worker.effective_workspace_plan(workspace, self.now), "free")

    def test_pending_or_missing_expiry_is_not_paid(self):
        for status, expiry in (
            ("pending", "2026-12-22T09:00:00+00:00"),
            ("active", None),
            ("inactive", "2026-12-22T09:00:00+00:00"),
        ):
            workspace = {
                "plan": "pro",
                "subscription_status": status,
                "subscription_expires_at": expiry,
            }
            self.assertEqual(tenant_worker.effective_workspace_plan(workspace, self.now), "free")

    def test_free_workspace_only_uses_two_rss_feeds(self):
        feeds = [{"name": f"feed-{n}", "url": f"https://example.com/{n}.xml"} for n in range(4)]
        self.assertEqual(len(tenant_worker.workspace_feeds_for_plan(feeds, "free")), 2)
        self.assertEqual(len(tenant_worker.workspace_feeds_for_plan(feeds, "pro")), 4)
        self.assertEqual(len(tenant_worker.workspace_feeds_for_plan(feeds, "admin")), 4)

    def test_pro_and_business_targets_are_user_selected_up_to_sixteen_thousand(self):
        for plan in ("pro", "business"):
            with self.subTest(plan=plan):
                self.assertEqual(
                    tenant_worker.workspace_narration_limits(
                        {"minimum_narration_characters": 12000}, plan
                    ),
                    (12000, 12000, None),
                )
                self.assertEqual(
                    tenant_worker.workspace_narration_limits(
                        {"minimum_narration_characters": 25000}, plan
                    ),
                    (16000, 16000, None),
                )
                self.assertEqual(
                    tenant_worker.workspace_narration_limits(
                        {"minimum_narration_characters": 0}, plan
                    ),
                    (0, 0, None),
                )

    def test_admin_and_lifetime_targets_have_no_plan_imposed_ceiling(self):
        for plan in ("admin", "lifetime"):
            with self.subTest(plan=plan):
                self.assertEqual(
                    tenant_worker.workspace_narration_limits(
                        {"minimum_narration_characters": 100000}, plan
                    ),
                    (100000, 100000, None),
                )
                self.assertEqual(
                    tenant_worker.workspace_narration_limits(
                        {"minimum_narration_characters": 0}, plan
                    ),
                    (0, 0, None),
                )

    def test_free_workspace_can_choose_zero_through_five_thousand_characters(self):
        self.assertEqual(
            tenant_worker.workspace_narration_limits(
                {"minimum_narration_characters": 7000}, "free"
            ),
            (5000, 5000, None),
        )
        self.assertEqual(
            tenant_worker.workspace_narration_limits(
                {"minimum_narration_characters": 0}, "free"
            ),
            (0, 0, None),
        )
        self.assertEqual(
            tenant_worker.workspace_narration_limits({}, "free"),
            (5000, 5000, None),
        )

    def test_free_workspace_always_uses_the_single_bella_voice(self):
        self.assertEqual(
            tenant_worker.workspace_kokoro_voice({"tts_voice": "bm_george"}, "free"),
            "af_bella",
        )

    def test_paid_workspace_cannot_use_admin_only_voices(self):
        for voice in ("af_heart", "am_michael"):
            with self.subTest(voice=voice):
                self.assertEqual(
                    tenant_worker.workspace_kokoro_voice({"tts_voice": voice}, "pro"),
                    "af_bella",
                )

    def test_paid_workspace_can_use_the_other_customer_voices(self):
        for voice in ("bf_emma", "bm_george"):
            with self.subTest(voice=voice):
                self.assertEqual(
                    tenant_worker.workspace_kokoro_voice({"tts_voice": voice}, "pro"),
                    voice,
                )

    def test_paid_usage_allowance_defaults_to_six_daily_and_180_in_30_days(self):
        self.assertEqual(tenant_worker.workspace_episode_limits({}, "pro"), (6, 180))

    def test_free_usage_allowance_is_one_daily_and_rolling_episode(self):
        self.assertEqual(tenant_worker.workspace_episode_limits({}, "free"), (1, 1))

    def test_free_lifetime_episode_lookup_uses_all_non_failed_episode_statuses(self):
        db = RecordingDatabase(rows=[{"id": "episode-1"}])
        self.assertTrue(tenant_worker.has_lifetime_episode(db, "owner-1"))
        table, params = db.calls[0]
        self.assertEqual(table, "episodes")
        self.assertEqual(params["owner_id"], "eq.owner-1")
        self.assertEqual(params["status"], "in.(draft,queued,processing,ready,published)")
        self.assertEqual(params["limit"], "1")

    def test_free_lifetime_episode_lookup_is_false_when_no_episode_exists(self):
        db = RecordingDatabase(rows=[])
        self.assertFalse(tenant_worker.has_lifetime_episode(db, "owner-1"))

    def test_admin_workspace_can_keep_reserved_voice(self):
        self.assertEqual(
            tenant_worker.workspace_kokoro_voice({"tts_voice": "af_heart"}, "admin"),
            "af_heart",
        )

    def test_worker_loads_more_than_one_hundred_ad_slots(self):
        class PagedAdSlotDatabase:
            def __init__(self, rows):
                self.rows = rows
                self.calls = []

            def select(self, table, **params):
                self.calls.append((table, params))
                start = int(params["offset"])
                limit = int(params["limit"])
                return self.rows[start:start + limit]

        rows = [
            {
                "position_seconds": 9000 + index,
                "ads_max_count": 4,
            }
            for index in range(125)
        ]
        db = PagedAdSlotDatabase(rows)

        slots = tenant_worker.workspace_ad_slots(db, "owner-1")

        self.assertEqual(len(slots), 125)
        self.assertEqual(slots[0]["timecode"], 9_000_000)
        self.assertEqual(slots[-1]["timecode"], 9_124_000)
        self.assertEqual([call[1]["offset"] for call in db.calls], ["0", "100"])


    def test_rolling_episode_count_uses_last_30_days(self):
        db = RecordingDatabase(rows=[{"id": "episode-1"}, {"id": "episode-2"}])
        self.assertEqual(
            tenant_worker.rolling_episode_count(db, "owner-1", self.now),
            2,
        )
        table, params = db.calls[0]
        self.assertEqual(table, "episodes")
        self.assertEqual(params["owner_id"], "eq.owner-1")
        self.assertEqual(params["created_at"], "gte.2026-10-23T09:00:00+00:00")
        self.assertEqual(
            params["status"],
            "in.(draft,queued,processing,ready,published)",
        )


class ParallelWorkerClaimTests(unittest.TestCase):
    def test_claim_uses_stable_worker_id_through_idempotent_rpc(self):
        db = RecordingDatabase()
        db.rpc_result = [{"id": "job-1", "owner_id": "owner-1", "status": "processing"}]

        job = tenant_worker.claim_next_publishing_job(db, "run-123-attempt-1-slot-2")

        self.assertEqual(job["id"], "job-1")
        self.assertEqual(
            db.rpc_calls,
            [("claim_next_publishing_job", {"p_worker_id": "run-123-attempt-1-slot-2"})],
        )

    def test_terminal_job_update_releases_worker_lease(self):
        db = RecordingDatabase()

        tenant_worker.mark_job(db, "job-1", "completed")

        table, params, body = db.patch_calls[0]
        self.assertEqual(table, "publishing_jobs")
        self.assertEqual(params, {"id": "eq.job-1"})
        self.assertEqual(body["status"], "completed")
        self.assertIsNone(body["worker_id"])
        self.assertIsNone(body["worker_claimed_at"])

    def test_incomplete_generation_retry_releases_worker_lease(self):
        db = RecordingDatabase()
        payload = {
            "generation_in_progress": True,
            "generation_checkpoint": {"sections": ["accepted section"]},
        }

        tenant_worker.queue_generation_retry(db, "job-1", payload, RuntimeError("provider failure"))

        table, params, body = db.patch_calls[0]
        self.assertEqual(table, "publishing_jobs")
        self.assertEqual(params, {"id": "eq.job-1", "status": "eq.processing"})
        self.assertEqual(body["status"], "queued")
        self.assertIsNone(body["worker_id"])
        self.assertIsNone(body["worker_claimed_at"])
        self.assertFalse(body["payload"]["generation_in_progress"])
        self.assertEqual(body["payload"]["generation_checkpoint"], {"sections": ["accepted section"]})

    def test_stale_post_spreaker_checkpoint_can_be_reclaimed_after_lease_expires(self):
        stale_job = {
            "id": "job-1",
            "updated_at": "2026-11-22T07:00:00+00:00",
            "payload": {
                "worker_stage": "spreaker_published",
                "recovery_episode": {"spreaker_episode_id": "123"},
            },
        }

        class StaleDatabase(RecordingDatabase):
            def select(self, table, **params):
                self.calls.append((table, params))
                return [stale_job]

        db = StaleDatabase()
        current = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)

        requeued = tenant_worker.requeue_stale_processing_jobs(db, current)

        self.assertEqual(requeued, 1)
        table, params, body = db.patch_calls[0]
        self.assertEqual(table, "publishing_jobs")
        self.assertEqual(params["id"], "eq.job-1")
        self.assertEqual(params["status"], "eq.processing")
        self.assertEqual(params["updated_at"], "eq.2026-11-22T07:00:00+00:00")
        self.assertEqual(body["status"], "queued")
        self.assertIsNone(body["worker_id"])
        self.assertIsNone(body["worker_claimed_at"])


if __name__ == "__main__":
    unittest.main()
