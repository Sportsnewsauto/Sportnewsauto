"""Unit tests for per-workspace provider credential isolation.

These tests use synthetic credentials only; no real provider or platform keys
are required.
"""
from __future__ import annotations

import base64
import json
import os
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

# tenant_worker reads its required environment at import time. Set harmless
# test-only values before importing it.
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-only-supabase-key")
os.environ.setdefault(
    "CREDENTIAL_ENCRYPTION_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii"),
)

import tenant_worker  # noqa: E402


class WorkspaceScopedDatabase:
    def __init__(self, rows_by_owner):
        self.rows_by_owner = rows_by_owner
        self.calls = []

    def select(self, table, **params):
        self.calls.append((table, params))
        owner_filter = params.get("owner_id", "")
        owner_id = owner_filter.removeprefix("eq.")
        return self.rows_by_owner.get(owner_id, [])


def encrypted_row(provider: str, value: str) -> dict[str, str]:
    encrypted = tenant_worker.encrypt_bundle({"credential": value})
    return {"provider": provider, **encrypted}

def encrypted_raw_row(provider: str, value: str) -> dict[str, str]:
    iv = os.urandom(12)
    encrypted = tenant_worker.AESGCM(tenant_worker.CREDENTIAL_ENCRYPTION_KEY).encrypt(
        iv, value.encode("utf-8"), None
    )
    return {
        "provider": provider,
        "ciphertext": base64.b64encode(encrypted[:-16]).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "auth_tag": base64.b64encode(encrypted[-16:]).decode("ascii"),
        "key_version": "aes-256-gcm-v1",
    }


class CredentialIsolationTests(unittest.TestCase):
    def test_workspace_podcast_identity_preserves_each_workspaces_saved_values(self):
        env = tenant_worker.build_workspace_process_env(
            {"PATH": "/usr/bin"},
            settings={
                "podcast_name": "History After Dark",
                "podcast_description": "Stories from the past",
                "category": "History",
            },
            groq_key="customer-groq-key",
            gemini_key="",
            verified_providers={"groq"},
            spreaker_token="customer-spreaker-token",
            show_id="show-history",
            ad_slots=[],
        )

        self.assertEqual(env["PODCAST_NAME"], "History After Dark")
        self.assertEqual(env["PODCAST_DESCRIPTION"], "Stories from the past")
        self.assertEqual(env["PODCAST_CATEGORY"], "History")

    def test_workspace_podcast_identity_uses_neutral_defaults_when_unset_or_blank(self):
        for settings in ({}, {"podcast_name": "  ", "category": ""}):
            env = tenant_worker.build_workspace_process_env(
                {"PATH": "/usr/bin"},
                settings=settings,
                groq_key="customer-groq-key",
                gemini_key="",
                verified_providers={"groq"},
                spreaker_token="customer-spreaker-token",
                show_id="show-general",
                ad_slots=[],
            )

            self.assertEqual(env["PODCAST_NAME"], "My Podcast")
            self.assertEqual(env["PODCAST_CATEGORY"], "General")

    def test_admin_only_kokoro_voices_are_blocked_for_customer_workspaces(self):
        for reserved_voice in ("af_heart", "am_michael"):
            env = tenant_worker.build_workspace_process_env(
                {"PATH": "/usr/bin"},
                settings={"tts_voice": reserved_voice},
                groq_key="customer-groq-key",
                gemini_key="",
                verified_providers={"groq"},
                spreaker_token="customer-spreaker-token",
                show_id="show-a",
                ad_slots=[],
                workspace_plan="free",
            )
            self.assertEqual(env["KOKORO_VOICE"], "af_bella")

    def test_admin_workspace_can_use_reserved_kokoro_voices(self):
        for reserved_voice in ("af_heart", "am_michael"):
            env = tenant_worker.build_workspace_process_env(
                {"PATH": "/usr/bin"},
                settings={"tts_voice": reserved_voice},
                groq_key="admin-groq-key",
                gemini_key="",
                verified_providers={"groq"},
                spreaker_token="admin-spreaker-token",
                show_id="admin-show",
                ad_slots=[],
                workspace_plan="admin",
            )
            self.assertEqual(env["KOKORO_VOICE"], reserved_voice)

    def test_selected_interval_generates_schedule_slots_in_workspace_timezone(self):
        current = datetime(2026, 11, 22, 3, 30, tzinfo=timezone.utc)
        slot = tenant_worker.due_schedule_slot(
            {"timezone": "Africa/Nairobi", "publishing_interval_hours": 6},
            {"timezone": "Africa/Nairobi"},
            current,
        )
        self.assertEqual(slot, datetime(2026, 11, 22, 3, 0, tzinfo=timezone.utc))

    @patch("tenant_worker.enqueue_due_workspaces")
    @patch("tenant_worker.SupabaseRest")
    def test_lightweight_queue_check_reports_pending_manual_jobs(self, database, enqueue):
        db = database.return_value
        db.select.return_value = []
        db.rpc.return_value = [{"id": "queued-manual-job", "owner_id": "owner-1"}]

        with patch.dict(os.environ, {"PODCASTI_WORKER_ID": "test-slot-1"}):
            self.assertTrue(tenant_worker.check_pending_work())

        enqueue.assert_called_once_with(db)
        db.rpc.assert_called_once_with(
            "claim_next_publishing_job",
            {"p_worker_id": "test-slot-1"},
        )

    @patch("tenant_worker.enqueue_due_workspaces")
    @patch("tenant_worker.SupabaseRest")
    def test_lightweight_queue_check_skips_pipeline_when_queue_is_empty(self, database, enqueue):
        db = database.return_value
        db.select.return_value = []
        db.rpc.return_value = []

        with patch.dict(os.environ, {"PODCASTI_WORKER_ID": "test-slot-1"}):
            self.assertFalse(tenant_worker.check_pending_work())

        enqueue.assert_called_once_with(db)
        db.rpc.assert_called_once_with(
            "claim_next_publishing_job",
            {"p_worker_id": "test-slot-1"},
        )

    def test_credentials_are_requested_only_for_the_current_owner(self):
        db = WorkspaceScopedDatabase({
            "customer-a": [
                encrypted_row("groq", "customer-a-groq-key"),
                encrypted_row("openrouter", "customer-a-openrouter-key"),
                encrypted_raw_row("cloudflare_ai", json.dumps({"api_token": "customer-a-cf-token", "account_id": "a" * 32})),
                encrypted_raw_row("zai", "customer-a-zai-key"),
            ],
            "customer-b": [encrypted_row("groq", "customer-b-groq-key")],
        })

        a = tenant_worker.load_credentials(db, "customer-a")
        b = tenant_worker.load_credentials(db, "customer-b")

        self.assertEqual(
            json.loads(a["groq"])["credential"],
            "customer-a-groq-key",
        )
        self.assertEqual(
            json.loads(a["openrouter"])["credential"],
            "customer-a-openrouter-key",
        )
        self.assertEqual(
            json.loads(a["cloudflare_ai"])["api_token"],
            "customer-a-cf-token",
        )
        self.assertEqual(json.loads(a["cloudflare_ai"])["account_id"], "a" * 32)
        self.assertEqual(a["zai"], "customer-a-zai-key")
        self.assertEqual(
            json.loads(b["groq"])["credential"],
            "customer-b-groq-key",
        )
        self.assertEqual(
            [call[1]["owner_id"] for call in db.calls],
            ["eq.customer-a", "eq.customer-b"],
        )

    def test_platform_secrets_never_enter_customer_pipeline_environment(self):
        platform_values = {
            "SUPABASE_URL": "platform-url",
            "SUPABASE_SECRET_KEY": "platform-supabase-secret",
            "SUPABASE_SERVICE_ROLE_KEY": "platform-service-role",
            "CREDENTIAL_ENCRYPTION_KEY": "platform-encryption-key",
            "SPREAKER_CLIENT_ID": "platform-spreaker-client-id",
            "SPREAKER_CLIENT_SECRET": "platform-spreaker-client-secret",
            "SPREAKER_ACCESS_TOKEN": "platform-spreaker-token",
            "GROQ_API_KEY": "platform-groq-key",
            "GEMINI_API_KEY": "platform-gemini-key",
            "OPENROUTER_API_KEY": "platform-openrouter-key",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "platform-cloudflare-token",
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "f" * 32,
            "ZAI_API_KEY": "platform-zai-key",
            "NVIDIA_NIM_API_KEY": "platform-nvidia-nim-key",
            "AI_WRITING_INSTRUCTIONS": "unwanted external prompt override",
        }
        base_env = {"PATH": "/usr/bin", **platform_values}

        env = tenant_worker.build_workspace_process_env(
            base_env,
            settings={"ai_model": "customer-choice", "ai_provider": "gemini", "ai_writing_instructions": "customer prompt", "publishing_mode": "automatic"},
            groq_key="customer-a-groq-key",
            gemini_key="customer-a-gemini-key",
            verified_providers={"groq", "gemini", "openrouter", "cloudflare_ai", "zai", "nvidia_nim", "spreaker"},
            spreaker_token="customer-a-spreaker-token",
            show_id="show-a",
            ad_slots=[],
            openrouter_key="customer-a-openrouter-key",
            cloudflare_ai_token="customer-a-cloudflare-token",
            cloudflare_ai_account_id="a" * 32,
            zai_key="customer-a-zai-key",
            nvidia_nim_key="customer-a-nvidia-nim-key",
        )

        self.assertEqual(env["GROQ_API_KEY"], "customer-a-groq-key")
        self.assertEqual(env["GEMINI_API_KEY"], "customer-a-gemini-key")
        self.assertEqual(env["OPENROUTER_API_KEY"], "customer-a-openrouter-key")
        self.assertEqual(env["CLOUDFLARE_WORKERS_AI_API_TOKEN"], "customer-a-cloudflare-token")
        self.assertEqual(env["CLOUDFLARE_WORKERS_AI_ACCOUNT_ID"], "a" * 32)
        self.assertEqual(env["ZAI_API_KEY"], "customer-a-zai-key")
        self.assertEqual(env["NVIDIA_NIM_API_KEY"], "customer-a-nvidia-nim-key")
        self.assertEqual(env["SPREAKER_ACCESS_TOKEN"], "customer-a-spreaker-token")
        self.assertEqual(env["SPREAKER_SHOW_ID"], "show-a")
        self.assertEqual(env["GROQ_TEXT_MODEL"], "openai/gpt-oss-120b")
        self.assertEqual(env["GEMINI_TEXT_MODEL"], "gemini-3.5-flash-lite")
        self.assertNotIn("AI_WRITING_INSTRUCTIONS", env)
        self.assertEqual(env["PATH"], "/usr/bin")
        for name in platform_values:
            self.assertNotEqual(env.get(name), platform_values[name], name)
        for name in (
            "SUPABASE_URL",
            "SUPABASE_SECRET_KEY",
            "SUPABASE_SERVICE_ROLE_KEY",
            "CREDENTIAL_ENCRYPTION_KEY",
            "SPREAKER_CLIENT_ID",
            "SPREAKER_CLIENT_SECRET",
        ):
            self.assertNotIn(name, env)

    def test_unverified_gemini_key_is_not_passed_as_groq_fallback(self):
        env = tenant_worker.build_workspace_process_env(
            {"PATH": "/usr/bin", "GEMINI_API_KEY": "platform-gemini-key"},
            settings={},
            groq_key="customer-groq-key",
            gemini_key="customer-unverified-gemini-key",
            verified_providers={"groq", "spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-a",
            ad_slots=[],
        )

        self.assertEqual(env["GROQ_API_KEY"], "customer-groq-key")
        self.assertEqual(env["GEMINI_API_KEY"], "")

    def test_openrouter_is_supported_as_a_standalone_verified_ai_provider(self):
        env = tenant_worker.build_workspace_process_env(
            {
                "PATH": "/usr/bin",
                "GROQ_API_KEY": "platform-groq-key",
                "GEMINI_API_KEY": "platform-gemini-key",
                "OPENROUTER_API_KEY": "platform-openrouter-key",
            },
            settings={},
            groq_key="",
            gemini_key="",
            verified_providers={"openrouter", "spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-openrouter",
            ad_slots=[],
            openrouter_key="customer-openrouter-key",
        )

        self.assertEqual(env["GROQ_API_KEY"], "")
        self.assertEqual(env["GEMINI_API_KEY"], "")
        self.assertEqual(env["OPENROUTER_API_KEY"], "customer-openrouter-key")
        self.assertNotEqual(env["OPENROUTER_API_KEY"], "platform-openrouter-key")

    def test_unverified_openrouter_key_is_not_passed_to_workspace_pipeline(self):
        env = tenant_worker.build_workspace_process_env(
            {"PATH": "/usr/bin", "OPENROUTER_API_KEY": "platform-openrouter-key"},
            settings={},
            groq_key="",
            gemini_key="",
            verified_providers={"spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-a",
            ad_slots=[],
            openrouter_key="customer-unverified-openrouter-key",
        )

        self.assertEqual(env["OPENROUTER_API_KEY"], "")

    def test_groq_is_primary_and_verified_gemini_is_fallback_for_every_workspace(self):
        env = tenant_worker.build_workspace_process_env(
            {
                "PATH": "/usr/bin",
                "GROQ_API_KEY": "platform-groq-key",
                "GEMINI_API_KEY": "platform-gemini-key",
            },
            settings={"ai_provider": "gemini", "ai_model": "customer-choice"},
            groq_key="customer-groq-key",
            gemini_key="customer-gemini-key",
            verified_providers={"groq", "gemini", "openrouter", "spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-b",
            ad_slots=[],
            openrouter_key="customer-openrouter-key",
        )

        self.assertEqual(env["GROQ_API_KEY"], "customer-groq-key")
        self.assertEqual(env["GEMINI_API_KEY"], "customer-gemini-key")
        self.assertEqual(env["OPENROUTER_API_KEY"], "customer-openrouter-key")
        self.assertEqual(env["GROQ_TEXT_MODEL"], "openai/gpt-oss-120b")
        self.assertEqual(env["GEMINI_TEXT_MODEL"], "gemini-3.5-flash-lite")
        self.assertEqual(env["SPREAKER_ACCESS_TOKEN"], "customer-spreaker-token")
        self.assertEqual(env["SPREAKER_SHOW_ID"], "show-b")

    def test_unverified_nvidia_nim_credential_is_not_passed_to_pipeline(self):
        env = tenant_worker.build_workspace_process_env(
            {"PATH": "/usr/bin", "NVIDIA_NIM_API_KEY": "platform-nvidia-key"},
            settings={},
            groq_key="",
            gemini_key="",
            verified_providers={"spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-a",
            ad_slots=[],
            nvidia_nim_key="customer-unverified-nvidia-key",
        )
        self.assertEqual(env["NVIDIA_NIM_API_KEY"], "")

    def test_local_runtime_flags_are_passed_without_api_credentials(self):
        env = tenant_worker.build_workspace_process_env(
            {
                "PATH": "/usr/bin",
                "PODCASTI_LOCAL_AI_ENABLED": "true",
                "PODCASTI_LOCAL_MODEL_CACHE": "/tmp/podcasti-models",
            },
            settings={},
            groq_key="",
            gemini_key="",
            verified_providers={"spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-local",
            ad_slots=[],
        )
        self.assertEqual(env["PODCASTI_LOCAL_AI_ENABLED"], "true")
        self.assertEqual(env["PODCASTI_LOCAL_MODEL_CACHE"], "/tmp/podcasti-models")

    def test_unverified_cloudflare_and_zai_credentials_are_not_passed_to_pipeline(self):
        env = tenant_worker.build_workspace_process_env(
            {
                "PATH": "/usr/bin",
                "CLOUDFLARE_WORKERS_AI_API_TOKEN": "platform-cloudflare-token",
                "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "f" * 32,
                "ZAI_API_KEY": "platform-zai-key",
            },
            settings={},
            groq_key="",
            gemini_key="",
            verified_providers={"spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-a",
            ad_slots=[],
            cloudflare_ai_token="customer-unverified-cloudflare-token",
            cloudflare_ai_account_id="a" * 32,
            zai_key="customer-unverified-zai-key",
        )

        self.assertEqual(env["CLOUDFLARE_WORKERS_AI_API_TOKEN"], "")
        self.assertEqual(env["CLOUDFLARE_WORKERS_AI_ACCOUNT_ID"], "")
        self.assertEqual(env["ZAI_API_KEY"], "")



    def test_verified_gemini_backup_keys_are_passed_as_private_json_env(self):
        backup_keys = ["customer-primary-gemini-key", "customer-backup-gemini-key"]
        env = tenant_worker.build_workspace_process_env(
            {"PATH": "/usr/bin", "GEMINI_API_KEYS": "platform-credential"},
            settings={},
            groq_key="",
            gemini_key=backup_keys[0],
            gemini_keys=backup_keys,
            verified_providers={"gemini", "spreaker"},
            spreaker_token="customer-spreaker-token",
            show_id="show-gemini",
            ad_slots=[],
        )
        self.assertEqual(env["GEMINI_API_KEY"], backup_keys[0])
        self.assertEqual(json.loads(env["GEMINI_API_KEYS"]), backup_keys)
        self.assertNotEqual(env["GEMINI_API_KEYS"], "platform-credential")

if __name__ == "__main__":
    unittest.main()
