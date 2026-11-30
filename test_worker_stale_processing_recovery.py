"""Tests for safe recovery of abandoned worker leases."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

import tenant_worker


class FakeDatabase:
    def __init__(self, rows):
        self.rows = rows
        self.patches = []

    def select(self, table, **params):
        self.select_params = params
        cutoff = params["updated_at"].removeprefix("lt.")
        return [
            row for row in self.rows
            if row["status"] == "processing" and row["updated_at"] < cutoff
        ]

    def patch(self, table, params, body):
        self.patches.append((table, params, body))
        row = next((item for item in self.rows if item["id"] == params["id"].removeprefix("eq.")), None)
        if not row or row["status"] != "processing" or row["updated_at"] != params["updated_at"].removeprefix("eq."):
            return []
        row.update(body)
        return [row]


class StaleProcessingRecoveryTests(unittest.TestCase):
    def test_requeues_abandoned_job_after_four_hours(self):
        now = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
        old = (now - timedelta(hours=5)).isoformat()
        db = FakeDatabase([{
            "id": "job-old", "status": "processing", "updated_at": old,
            "payload": {"source": "manual"},
        }])

        count = tenant_worker.requeue_stale_processing_jobs(db, now)

        self.assertEqual(count, 1)
        self.assertEqual(db.rows[0]["status"], "queued")
        self.assertIn("expired worker lease", db.rows[0]["last_error"])

    def test_recent_jobs_are_untouched_but_expired_spreaker_checkpoints_are_requeued(self):
        now = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
        db = FakeDatabase([
            {"id": "job-recent", "status": "processing",
             "updated_at": (now - timedelta(minutes=30)).isoformat(), "payload": {}},
            {"id": "job-checkpoint", "status": "processing",
             "updated_at": (now - timedelta(hours=5)).isoformat(),
             "worker_id": "old-worker",
             "worker_claimed_at": (now - timedelta(hours=5)).isoformat(),
             "payload": {"worker_stage": "spreaker_published", "recovery_episode": {"id": "ep"}}},
        ])

        count = tenant_worker.requeue_stale_processing_jobs(db, now)

        self.assertEqual(count, 1)
        self.assertEqual(db.rows[0]["status"], "processing")
        self.assertEqual(db.rows[1]["status"], "queued")
        self.assertIsNone(db.rows[1]["worker_id"])
        self.assertIsNone(db.rows[1]["worker_claimed_at"])
        self.assertEqual(len(db.patches), 1)

if __name__ == "__main__":
    unittest.main()
