#!/usr/bin/env python3
"""Multi-workspace podcast worker.

Runs separately from the original single-account podcast workflow. It loads each
workspace's own feeds, provider keys, Spreaker show, schedule and ad slots.
Sensitive Supabase and provider credentials are read only from GitHub Actions
secrets and encrypted Supabase records; they are never printed.
"""
from __future__ import annotations

import base64
import json
from contextlib import redirect_stdout
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time as time_module
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ai_provider_fallback import parse_gemini_api_keys
from local_model_fallback import local_model_runtime_enabled
from news_story_policy import promotional_story_reason
from podcast_description import ensure_podcast_name_reference


ROOT = Path(__file__).resolve().parent
SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
# Prefer the legacy service_role JWT when explicitly configured; otherwise use the new sb_secret_* key.
SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SECRET_KEY")
if not SUPABASE_SECRET_KEY:
    raise RuntimeError("Add SUPABASE_SECRET_KEY to GitHub Actions secrets.")
CREDENTIAL_ENCRYPTION_KEY = base64.b64decode(os.environ["CREDENTIAL_ENCRYPTION_KEY"])
WORKFLOW_WINDOW_HOURS = 1.5

KOKORO_ENGLISH_VOICES = frozenset({
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica",
    "af_kore", "af_nicole", "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
    "am_onyx", "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
    "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
})
DEFAULT_CUSTOMER_KOKORO_VOICE = "af_bella"
ADMIN_ONLY_KOKORO_VOICES = frozenset({"af_heart", "am_michael"})
PUBLISHING_INTERVAL_OPTIONS = frozenset({2, 4, 6, 8})
SCRIPT_FILES = [
    "news_story_policy.py",
    "fetch_news.py",
    "podcast_policy.py",
    "script_section_repair.py",
    "ai_provider_fallback.py",
    "generate_script.py",
    "clean_script.py",
    "generate_metadata.py",
    "podcast_description.py",
    "generate_thumbnail.py",
    "generate_audio.py",
    "upload_spreaker.py",
]

# Import-only modules required by one or more pipeline scripts.
# Copy these into the isolated workspace without executing them as pipeline steps.
SUPPORT_FILES = [
    "news_coverage.py",
    "workspace_editorial_policy.py",
    "editorial_agents.py",
    "local_model_fallback.py",
]


class SupabaseTransientError(RuntimeError):
    """A retryable Supabase HTTP response, such as 429 or 5xx."""


class ThumbnailReviewRetryError(RuntimeError):
    """The thumbnail review exceeded one worker lease and must resume next cycle."""


class SupabaseRest:
    RETRYABLE_METHODS = {"GET", "PATCH", "DELETE"}
    RETRYABLE_STATUSES = {408, 425, 429, 500, 502, 503, 504}

    def __init__(self) -> None:
        self.base = f"{SUPABASE_URL}/rest/v1"
        self.session = requests.Session()
        # Supabase's new sb_secret_* keys are opaque API keys, not JWTs.
        # Send them only as apikey. Legacy service_role keys are JWTs and
        # must also be sent as the Bearer token to select the service_role.
        self.session.headers.update({
            "apikey": SUPABASE_SECRET_KEY,
            "Content-Type": "application/json",
        })
        if not SUPABASE_SECRET_KEY.startswith("sb_secret_"):
            self.session.headers["Authorization"] = f"Bearer {SUPABASE_SECRET_KEY}"

    def request(self, method: str, table: str, *, params=None, body=None, prefer=None, retry_safe: bool = False):
        method = method.upper()
        headers = {}
        if prefer:
            headers["Prefer"] = prefer
        retry_safe = retry_safe or method in self.RETRYABLE_METHODS

        for attempt in range(4):
            try:
                response = self.session.request(
                    method,
                    f"{self.base}/{table}",
                    params=params,
                    json=body,
                    headers=headers,
                    timeout=(20, 120),
                )
            except requests.exceptions.RequestException:
                if not retry_safe or attempt == 3:
                    raise
                delay = min(2 ** attempt, 8)
                print(
                    f"Supabase {method} {table} timed out; retrying in {delay}s "
                    f"(attempt {attempt + 2}/4).",
                    file=sys.stderr,
                    flush=True,
                )
                time_module.sleep(delay)
                continue

            if retry_safe and response.status_code in self.RETRYABLE_STATUSES and attempt < 3:
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = min(max(int(retry_after), 1), 15) if retry_after else min(2 ** attempt, 8)
                except ValueError:
                    delay = min(2 ** attempt, 8)
                print(
                    f"Supabase {method} {table} returned HTTP {response.status_code}; "
                    f"retrying in {delay}s (attempt {attempt + 2}/4).",
                    file=sys.stderr,
                    flush=True,
                )
                time_module.sleep(delay)
                continue

            if not response.ok:
                message = (
                    f"Supabase {method} {table} failed with HTTP {response.status_code}: "
                    f"{response.text[:1200]}"
                )
                if response.status_code in self.RETRYABLE_STATUSES:
                    raise SupabaseTransientError(message)
                raise RuntimeError(message)
            if not response.text:
                return []
            try:
                return response.json()
            except ValueError:
                return []

        raise RuntimeError(f"Supabase {method} {table} failed after retry attempts.")

    def select(self, table: str, **params):
        return self.request("GET", table, params=params)

    def insert(self, table: str, body, *, params=None, prefer="return=representation"):
        return self.request("POST", table, params=params, body=body, prefer=prefer)

    def patch(self, table: str, params, body):
        return self.request("PATCH", table, params=params, body=body, prefer="return=representation")

    def rpc(self, function: str, arguments: dict[str, Any]):
        """Call an idempotent worker RPC through Supabase PostgREST."""
        return self.request("POST", f"rpc/{function}", body=arguments, retry_safe=True)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def decrypt_record(row: dict[str, Any]) -> str:
    iv = base64.b64decode(row["iv"])
    ciphertext = base64.b64decode(row["ciphertext"])
    tag = base64.b64decode(row["auth_tag"])
    plaintext = AESGCM(CREDENTIAL_ENCRYPTION_KEY).decrypt(iv, ciphertext + tag, None)
    return plaintext.decode("utf-8")


def parse_spreaker_bundle(serialized: str) -> dict[str, Any]:
    try:
        item = json.loads(serialized)
        if isinstance(item, dict) and any(
            isinstance(item.get(key), str)
            for key in ("access_token", "client_id", "client_secret")
        ):
            return item
    except json.JSONDecodeError:
        pass
    # Backward compatibility with the earlier manually saved access-token field.
    return {"access_token": serialized}


def encrypt_bundle(bundle: dict[str, Any]) -> dict[str, str]:
    iv = os.urandom(12)
    encrypted = AESGCM(CREDENTIAL_ENCRYPTION_KEY).encrypt(
        iv, json.dumps(bundle, separators=(",", ":")).encode("utf-8"), None
    )
    return {
        "ciphertext": base64.b64encode(encrypted[:-16]).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "auth_tag": base64.b64encode(encrypted[-16:]).decode("ascii"),
        "key_version": "aes-256-gcm-v1",
        "updated_at": iso_utc(now_utc()),
    }


def load_credentials(db: SupabaseRest, owner_id: str) -> dict[str, str]:
    rows = db.select(
        "integration_credentials",
        select="provider,ciphertext,iv,auth_tag,key_version",
        owner_id=f"eq.{owner_id}",
    )
    credentials: dict[str, str] = {}
    for row in rows:
        provider = row.get("provider")
        if provider in {"spreaker", "groq", "gemini", "openrouter", "cloudflare_ai", "zai"}:
            credentials[provider] = decrypt_record(row)
    return credentials


def connected_providers(db: SupabaseRest, owner_id: str) -> set[str]:
    rows = db.select(
        "integration_connections",
        select="provider,status",
        owner_id=f"eq.{owner_id}",
    )
    return {
        str(row.get("provider"))
        for row in rows
        if row.get("status") == "connected"
    }


def load_workspace_editorial_agents(
    db: SupabaseRest,
    owner_id: str,
    workspace_plan: str,
) -> dict[str, dict[str, Any]]:
    """Load only this Admin/Lifetime workspace's creation-agent preferences."""
    if workspace_plan not in {"admin", "lifetime"}:
        return {}

    # The thumbnail reviewer is on by default for eligible workspaces. A saved
    # explicit false value still allows the owner to turn off its AI proofreader;
    # baseline OCR/text-free-art safeguards remain active regardless.
    defaults: dict[str, dict[str, Any]] = {
        "thumbnail_reviewer": {"enabled": True, "run_frequency": "per_episode"}
    }
    try:
        rows = db.select(
            "workspace_agents",
            select="agent_key,enabled,run_frequency",
            owner_id=f"eq.{owner_id}",
            limit="20",
        )
    except Exception as exc:
        # A not-yet-applied migration must not break episode production.
        # Keep the deterministic thumbnail safety gate active; the optional
        # AI title proofreader can still run using the workspace's AI keys.
        print(
            f"[{owner_id}] Editorial agent preferences could not be loaded "
            f"({type(exc).__name__}); using safe thumbnail-review defaults.",
            file=sys.stderr,
            flush=True,
        )
        return defaults

    settings = {
        str(row.get("agent_key")): {
            "enabled": row.get("enabled") is True,
            "run_frequency": (
                row.get("run_frequency")
                if row.get("run_frequency") in {"manual", "per_episode"}
                else "per_episode"
            ),
        }
        for row in rows
        if isinstance(row, dict) and row.get("agent_key")
    }
    if "thumbnail_reviewer" not in settings:
        settings.update(defaults)
    return settings


def build_thumbnail_agent_process_env(base_env: dict[str, str]) -> dict[str, str]:
    """Give the thumbnail reviewer its own AI keys, never hosting/platform access."""
    allowed = {
        "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP",
        "PYTHONPATH", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
        "GEMINI_API_KEY", "GEMINI_API_KEYS", "GEMINI_TEXT_MODEL",
        "GROQ_API_KEY", "GROQ_TEXT_MODEL", "OPENROUTER_API_KEY", "ZAI_API_KEY",
        "NVIDIA_NIM_API_KEY",
        "CLOUDFLARE_WORKERS_AI_API_TOKEN", "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID",
        "PODCAST_CATEGORY", "PODCAST_LANGUAGE", "PODCASTI_THUMBNAIL_REVIEWER_ENABLED",
        "PODCASTI_LOCAL_AI_ENABLED", "PODCASTI_LOCAL_MODEL_CACHE",
    }
    return {key: value for key, value in base_env.items() if key in allowed}


def usable_spreaker_token(db: SupabaseRest, owner_id: str, raw: str) -> tuple[str, dict[str, Any]]:
    bundle = parse_spreaker_bundle(raw)
    access_token = bundle.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise RuntimeError("Spreaker access token is missing.")

    expiry = bundle.get("expires_at")
    expires_soon = isinstance(expiry, (int, float)) and expiry <= int(now_utc().timestamp()) + 120
    if not expires_soon:
        return access_token, bundle

    refresh_token = bundle.get("refresh_token")
    client_id = bundle.get("client_id")
    client_secret = bundle.get("client_secret")
    if not refresh_token or not client_id or not client_secret:
        raise RuntimeError("The Spreaker token expired; reconnect this workspace's Spreaker account.")

    fields = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
    }
    response = requests.post(
        "https://api.spreaker.com/oauth2/token",
        files={key: (None, value) for key, value in fields.items()},
        timeout=(20, 60),
    )
    payload = response.json() if response.content else {}
    tokens = payload.get("response", payload)
    if not response.ok or not isinstance(tokens.get("access_token"), str):
        raise RuntimeError("Spreaker could not refresh the account token. Reconnect the account.")

    expires_in = int(tokens.get("expires_in") or 0)
    bundle = {
        "client_id": client_id,
        "client_secret": client_secret,
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token") or refresh_token,
        "token_type": tokens.get("token_type") or "Bearer",
        "scope": tokens.get("scope") or bundle.get("scope", "basic"),
        "expires_at": int(now_utc().timestamp()) + expires_in if expires_in > 0 else None,
    }
    encrypted = encrypt_bundle(bundle)
    db.patch(
        "integration_credentials",
        {"owner_id": f"eq.{owner_id}", "provider": "eq.spreaker"},
        encrypted,
    )
    db.patch(
        "integration_connections",
        {"owner_id": f"eq.{owner_id}", "provider": "eq.spreaker"},
        {
            "status": "connected",
            "masked_suffix": bundle["access_token"][-4:],
            "updated_at": iso_utc(now_utc()),
        },
    )
    return bundle["access_token"], bundle


def workspace_timezone(settings: dict[str, Any], workspace: dict[str, Any]) -> ZoneInfo:
    name = settings.get("timezone") or workspace.get("timezone") or "Africa/Nairobi"
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        print(f"Skipping workspace with invalid timezone: {name}", flush=True)
        return ZoneInfo("Africa/Nairobi")


def due_schedule_slot(settings: dict[str, Any], workspace: dict[str, Any], current: datetime):
    zone = workspace_timezone(settings, workspace)
    local_now = current.astimezone(zone)
    try:
        interval_hours = int(settings.get("publishing_interval_hours") or 8)
    except (TypeError, ValueError):
        interval_hours = 8
    if interval_hours not in PUBLISHING_INTERVAL_OPTIONS:
        interval_hours = 8

    candidates: list[datetime] = []
    for day in (local_now.date(), local_now.date() - timedelta(days=1)):
        for hour in range(0, 24, interval_hours):
            slot = datetime.combine(day, time(hour, 0), tzinfo=zone)
            delta = (current - slot.astimezone(timezone.utc)).total_seconds()
            if 0 <= delta <= WORKFLOW_WINDOW_HOURS * 3600:
                candidates.append(slot)
    if not candidates:
        return None
    return max(candidates).astimezone(timezone.utc)


def effective_workspace_plan(workspace: dict[str, Any], current: datetime | None = None) -> str:
    """Resolve an account's paid status from trusted subscription fields."""
    plan = str(workspace.get("plan") or "free")
    if plan in {"admin", "lifetime"}:
        return "admin"
    if plan not in {"pro", "business"} or workspace.get("subscription_status") != "active":
        return "free"
    expiry_value = workspace.get("subscription_expires_at")
    if not expiry_value:
        return "free"
    try:
        expiry = datetime.fromisoformat(str(expiry_value).replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return "free"
    now = current or now_utc()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return "pro" if expiry > now else "free"


def daily_episode_count(db: SupabaseRest, owner_id: str, settings: dict[str, Any], workspace: dict[str, Any], current: datetime) -> int:
    zone = workspace_timezone(settings, workspace)
    local_midnight = datetime.combine(current.astimezone(zone).date(), time.min, tzinfo=zone)
    rows = db.select(
        "episodes",
        select="id",
        owner_id=f"eq.{owner_id}",
        created_at=f"gte.{iso_utc(local_midnight)}",
        status="in.(draft,queued,processing,ready,published)",
        limit="1000",
    )
    return len(rows)


def rolling_episode_count(db: SupabaseRest, owner_id: str, current: datetime) -> int:
    """Count active/successful episodes in the previous 30 days."""
    rows = db.select(
        "episodes",
        select="id",
        owner_id=f"eq.{owner_id}",
        created_at=f"gte.{iso_utc(current - timedelta(days=30))}",
        status="in.(draft,queued,processing,ready,published)",
        limit="1000",
    )
    return len(rows)


def has_lifetime_episode(db: SupabaseRest, owner_id: str) -> bool:
    """Return whether this workspace already has a non-failed episode."""
    rows = db.select(
        "episodes",
        select="id",
        owner_id=f"eq.{owner_id}",
        status="in.(draft,queued,processing,ready,published)",
        limit="1",
    )
    return bool(rows)


def workspace_episode_limits(workspace: dict[str, Any], workspace_plan: str) -> tuple[int, int]:
    """Return daily and rolling 30-day limits with plan-aware safe defaults."""
    if workspace_plan == "free":
        return 1, 1
    default_daily_limit = 6
    default_monthly_limit = 180
    daily_limit = max(1, int(workspace.get("daily_episode_limit") or default_daily_limit))
    monthly_limit = max(1, int(workspace.get("monthly_episode_limit") or default_monthly_limit))
    return daily_limit, monthly_limit


def workspace_narration_limits(
    settings: dict[str, Any], workspace_plan: str
) -> tuple[int, int, None]:
    """Return the account's chosen minimum target; generated output has no plan ceiling."""
    if workspace_plan in {"admin", "lifetime"}:
        maximum_target = None
    elif workspace_plan in {"pro", "business"}:
        maximum_target = 9000
    else:
        maximum_target = 5000

    raw_target = settings.get("minimum_narration_characters")
    try:
        target = int(raw_target) if raw_target is not None else 5000
    except (TypeError, ValueError):
        target = 5000

    target = max(0, target)
    if maximum_target is not None:
        target = min(target, maximum_target)

    # The user-selected value is the minimum narration length, not an
    # episode or per-section maximum.
    return target, target, None


def rebase_generation_checkpoint_limits(
    checkpoint: dict[str, Any],
    target: int,
    minimum_required: int,
    maximum_allowed: int | None,
) -> dict[str, Any]:
    """Keep accepted text and replace obsolete plan-based script ceilings."""
    rebased = dict(checkpoint)
    previous_value = checkpoint.get("maximum_narration_characters")
    try:
        previous_maximum = int(previous_value) if previous_value is not None else None
    except (TypeError, ValueError):
        previous_maximum = None

    if maximum_allowed is not None and previous_maximum is not None and previous_maximum > maximum_allowed:
        rebased["previous_maximum_narration_characters"] = previous_maximum
    else:
        rebased.pop("previous_maximum_narration_characters", None)

    rebased.update({
        "minimum_narration_characters": target,
        "minimum_required_narration_characters": minimum_required,
        "maximum_narration_characters": maximum_allowed,
    })
    return rebased


def covered_history(db: SupabaseRest, owner_id: str) -> dict[str, list[str]]:
    rows = db.select(
        "episodes",
        select="source_data",
        owner_id=f"eq.{owner_id}",
        order="created_at.desc",
        limit="1000",
    )
    history = {"story_ids": [], "urls": [], "titles": []}
    for row in rows:
        source = row.get("source_data") or {}
        if isinstance(source, str):
            try:
                source = json.loads(source)
            except json.JSONDecodeError:
                source = {}
        if not isinstance(source, dict):
            continue
        for field, key in (("story_id", "story_ids"), ("url", "urls"), ("title", "titles")):
            value = source.get(field)
            if value:
                history[key].append(str(value))
    return history


def workspace_feeds(db: SupabaseRest, owner_id: str) -> list[dict[str, str]]:
    rows = db.select(
        "news_feeds",
        select="name,feed_url,sport,league",
        owner_id=f"eq.{owner_id}",
        enabled="eq.true",
        order="name.asc",
        limit="500",
    )
    return [
        {"name": row["name"], "url": row["feed_url"]}
        for row in rows
        if row.get("name") and row.get("feed_url", "").startswith("https://")
    ]


def workspace_ad_slots(db: SupabaseRest, owner_id: str) -> list[dict[str, int]]:
    """Load all enabled cuepoints for a workspace, paging past the REST row limit."""
    rows: list[dict[str, Any]] = []
    page_size = 100
    offset = 0

    while True:
        page = db.select(
            "ad_slots",
            select="position_seconds,ads_max_count",
            owner_id=f"eq.{owner_id}",
            enabled="eq.true",
            order="position_seconds.asc",
            limit=str(page_size),
            offset=str(offset),
        )
        rows.extend(page)
        if len(page) < page_size:
            break
        offset += len(page)

    return [
        {
            "timecode": int(row["position_seconds"]) * 1000,
            "ads_max_count": max(1, min(4, int(row.get("ads_max_count") or 4))),
        }
        for row in rows
        if int(row.get("position_seconds") or 0) > 0
    ]


def mark_job(db: SupabaseRest, job_id: str, status: str, error: str | None = None):
    patch = {
        "status": status,
        "updated_at": iso_utc(now_utc()),
        "last_error": error[:2000] if error else None,
        "worker_id": None,
        "worker_claimed_at": None,
    }
    db.patch("publishing_jobs", {"id": f"eq.{job_id}"}, patch)


def find_episode_for_worker_job(db: SupabaseRest, owner_id: str, job_id: str):
    return db.select(
        "episodes",
        select="id,spreaker_episode_id",
        owner_id=f"eq.{owner_id}",
        **{"source_data->>worker_job_id": f"eq.{job_id}"},
        limit="1",
    )


def save_worker_episode(db: SupabaseRest, episode: dict[str, Any], job_id: str) -> None:
    """Idempotently save an episode and resolve ambiguous POST timeouts by job ID."""
    owner_id = episode["owner_id"]
    for attempt in range(4):
        existing = find_episode_for_worker_job(db, owner_id, job_id)
        if existing:
            db.patch(
                "episodes",
                {"id": f"eq.{existing[0]['id']}", "owner_id": f"eq.{owner_id}"},
                {key: value for key, value in episode.items() if key != "owner_id"},
            )
            return

        try:
            db.insert("episodes", episode)
            return
        except (requests.exceptions.RequestException, SupabaseTransientError):
            # A response timeout can happen after Postgres committed the row.
            # Always check by job ID before repeating the insert.
            existing = find_episode_for_worker_job(db, owner_id, job_id)
            if existing:
                db.patch(
                    "episodes",
                    {"id": f"eq.{existing[0]['id']}", "owner_id": f"eq.{owner_id}"},
                    {key: value for key, value in episode.items() if key != "owner_id"},
                )
                return
            if attempt == 3:
                raise
            delay = min(2 ** attempt, 8)
            print(
                f"Episode save response was uncertain; no row is visible yet. "
                f"Retrying safely in {delay}s.",
                file=sys.stderr,
                flush=True,
            )
            time_module.sleep(delay)


def checkpoint_published_episode(
    db: SupabaseRest,
    job_id: str,
    job_payload: dict[str, Any],
    episode: dict[str, Any],
) -> dict[str, Any]:
    """Persist the confirmed Spreaker result before writing the Episodes row."""
    payload = dict(job_payload or {})
    payload.update({
        "worker_stage": "spreaker_published" if episode["status"] == "published" else "spreaker_review_ready",
        "recovery_episode": episode,
    })
    db.patch(
        "publishing_jobs",
        {"id": f"eq.{job_id}"},
        {"payload": payload, "updated_at": iso_utc(now_utc())},
    )
    return payload


def create_schedule_job(db: SupabaseRest, owner_id: str, slot: datetime) -> None:
    db.insert(
        "publishing_jobs",
        {
            "owner_id": owner_id,
            "job_type": "generate_episode",
            "status": "queued",
            "scheduled_at": iso_utc(slot),
            "payload": {"source": "workspace_schedule", "scheduled_slot": iso_utc(slot)},
        },
        params={"on_conflict": "owner_id,job_type,scheduled_at"},
        prefer="resolution=ignore-duplicates,return=representation",
    )


PLATFORM_SECRET_ENV_VARS = (
    "SUPABASE_URL",
    "SUPABASE_SECRET_KEY",
    "SUPABASE_SERVICE_ROLE_KEY",
    "CREDENTIAL_ENCRYPTION_KEY",
    "NEXT_PUBLIC_SUPABASE_URL",
    "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY",
    "SPREAKER_CLIENT_ID",
    "SPREAKER_CLIENT_SECRET",
    "SPREAKER_ACCESS_TOKEN",
    "SPREAKER_SHOW_ID",
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "GEMINI_API_KEYS",
    "OPENROUTER_API_KEY",
    "CLOUDFLARE_WORKERS_AI_API_TOKEN",
    "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID",
    "ZAI_API_KEY",
    "NVIDIA_NIM_API_KEY",
)


def workspace_feeds_for_plan(feeds: list[dict[str, str]], workspace_plan: str) -> list[dict[str, str]]:
    """Free accounts may use only the first two saved RSS feeds."""
    return feeds[:2] if workspace_plan == "free" else feeds


def workspace_kokoro_voice(settings: dict[str, Any], workspace_plan: str) -> str:
    voice = str(settings.get("tts_voice") or DEFAULT_CUSTOMER_KOKORO_VOICE)
    if workspace_plan == "free":
        return DEFAULT_CUSTOMER_KOKORO_VOICE
    if voice not in KOKORO_ENGLISH_VOICES:
        return DEFAULT_CUSTOMER_KOKORO_VOICE
    if workspace_plan != "admin" and voice in ADMIN_ONLY_KOKORO_VOICES:
        return DEFAULT_CUSTOMER_KOKORO_VOICE
    return voice


GENERIC_PODCAST_NAME_VALUES = {"", "my podcast", "podcast", "podcasti"}


def is_generic_podcast_name(value: Any) -> bool:
    """Identify placeholder names that must be replaced by the selected show title."""
    return not isinstance(value, str) or value.strip().casefold() in GENERIC_PODCAST_NAME_VALUES


def resolve_spreaker_show_title(access_token: str, show_id: str) -> str:
    """Read the exact title of the selected Spreaker show for workspace branding."""
    normalized_show_id = str(show_id or "").strip()
    if not normalized_show_id.isdigit():
        raise ValueError("A valid selected Spreaker Show ID is required to resolve the podcast name.")

    try:
        response = requests.get(
            f"https://api.spreaker.com/v2/shows/{normalized_show_id}",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=(10, 30),
        )
    except requests.exceptions.RequestException as exc:
        raise RuntimeError("Could not reach Spreaker to verify the selected show's name.") from exc

    if not response.ok:
        raise RuntimeError(
            f"Spreaker could not resolve selected show {normalized_show_id} "
            f"(HTTP {response.status_code})."
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("Spreaker returned invalid show details while resolving the podcast name.") from exc

    show = payload.get("response", {}).get("show", {}) if isinstance(payload, dict) else {}
    title = show.get("title") if isinstance(show, dict) else None
    normalized_title = " ".join(str(title or "").split())
    if not normalized_title:
        raise RuntimeError(
            f"Spreaker did not return a title for selected show {normalized_show_id}."
        )
    return normalized_title


def workspace_podcast_identity(
    settings: dict[str, Any],
    spreaker_show_title: str = "",
) -> tuple[str, str]:
    """Return the workspace podcast identity, preferring a resolved title over placeholders."""
    raw_name = settings.get("podcast_name")
    podcast_name = raw_name.strip() if isinstance(raw_name, str) else ""
    if is_generic_podcast_name(podcast_name) and str(spreaker_show_title or "").strip():
        podcast_name = " ".join(str(spreaker_show_title).split())
    raw_category = settings.get("category")
    podcast_category = raw_category.strip() if isinstance(raw_category, str) else ""
    return podcast_name or "Podcasti", podcast_category or "General"


def build_workspace_process_env(
    base_env: dict[str, str],
    *,
    settings: dict[str, Any],
    workspace_plan: str = "free",
    groq_key: str,
    gemini_key: str,
    verified_providers: set[str],
    spreaker_token: str,
    show_id: str,
    ad_slots: list[dict[str, int]],
    openrouter_key: str = "",
    cloudflare_ai_token: str = "",
    cloudflare_ai_account_id: str = "",
    zai_key: str = "",
    nvidia_nim_key: str = "",
    gemini_keys: list[str] | None = None,
    editorial_agent_settings: dict[str, dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Build a subprocess environment using only this workspace's provider credentials."""
    env = dict(base_env)
    for name in PLATFORM_SECRET_ENV_VARS:
        env.pop(name, None)
    # Platform-level prompt overrides must not enter a customer run. The
    # customer-authored instructions are read only from that workspace's row.
    env.pop("AI_WRITING_INSTRUCTIONS", None)
    env.pop("PODCASTI_EDITORIAL_INSTRUCTIONS", None)

    # Keep the fallback order identical for every workspace. Only credentials
    # verified for this workspace are passed into its generation subprocess.
    groq_for_run = groq_key if "groq" in verified_providers else ""
    gemini_keys_for_run = (
        list(gemini_keys or ([gemini_key] if gemini_key else []))
        if "gemini" in verified_providers else []
    )
    if "gemini" in verified_providers and gemini_key and gemini_key not in gemini_keys_for_run:
        gemini_keys_for_run.insert(0, gemini_key)
    gemini_for_run = gemini_keys_for_run[0] if gemini_keys_for_run else ""
    openrouter_for_run = openrouter_key if "openrouter" in verified_providers else ""
    cloudflare_token_for_run = cloudflare_ai_token if "cloudflare_ai" in verified_providers else ""
    cloudflare_account_for_run = cloudflare_ai_account_id if "cloudflare_ai" in verified_providers else ""
    zai_for_run = zai_key if "zai" in verified_providers else ""
    nvidia_nim_for_run = nvidia_nim_key if "nvidia_nim" in verified_providers else ""

    podcast_name, podcast_category = workspace_podcast_identity(settings)
    editorial_instructions = str(settings.get("editorial_instructions") or "").strip()[:4000]

    env.update({
        "GROQ_API_KEY": groq_for_run,
        "GEMINI_API_KEY": gemini_for_run,
        "GEMINI_API_KEYS": json.dumps(gemini_keys_for_run),
        "OPENROUTER_API_KEY": openrouter_for_run,
        "CLOUDFLARE_WORKERS_AI_API_TOKEN": cloudflare_token_for_run,
        "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": cloudflare_account_for_run,
        "ZAI_API_KEY": zai_for_run,
        "NVIDIA_NIM_API_KEY": nvidia_nim_for_run,
        "PODCASTI_LOCAL_AI_ENABLED": str(base_env.get("PODCASTI_LOCAL_AI_ENABLED") or "false"),
        "PODCASTI_LOCAL_MODEL_CACHE": str(base_env.get("PODCASTI_LOCAL_MODEL_CACHE") or "/tmp/podcasti-local-models"),
        "GROQ_TEXT_MODEL": "openai/gpt-oss-120b",
        "GEMINI_TEXT_MODEL": "gemini-3.5-flash-lite",
        "PODCAST_NAME": podcast_name,
        "PODCAST_DESCRIPTION": str(settings.get("podcast_description") or ""),
        "PODCAST_CATEGORY": podcast_category,
        "PODCAST_LANGUAGE": str(settings.get("language") or "en"),
        "PODCAST_COUNTRY": str(settings.get("country") or "KE"),
        "PODCAST_COVERAGE_REGION": str(settings.get("news_coverage_region") or "global"),
        "PODCASTI_EDITORIAL_INSTRUCTIONS": editorial_instructions,
        "PODCASTI_THUMBNAIL_REVIEWER_ENABLED": (
            "true" if (
                isinstance(editorial_agent_settings, dict)
                and isinstance(editorial_agent_settings.get("thumbnail_reviewer"), dict)
                and editorial_agent_settings["thumbnail_reviewer"].get("enabled") is True
                and editorial_agent_settings["thumbnail_reviewer"].get("run_frequency", "per_episode") == "per_episode"
            ) else "false"
        ),
        "SPREAKER_ACCESS_TOKEN": spreaker_token,
        "SPREAKER_SHOW_ID": show_id,
        "KOKORO_VOICE": workspace_kokoro_voice(settings, workspace_plan),
        "PUBLISHING_MODE": str(settings.get("publishing_mode") or "automatic"),
        "AD_CUEPOINTS_JSON": json.dumps(ad_slots),
        "KOKORO_TORCH_THREADS": "4",
        "OMP_NUM_THREADS": "4",
        "MKL_NUM_THREADS": "4",
        "OPENBLAS_NUM_THREADS": "4",
    })
    return env


def persist_generation_checkpoint(
    db: SupabaseRest,
    job_id: str,
    job_payload: dict[str, Any],
    checkpoint: dict[str, Any],
) -> None:
    """Persist accepted script sections on the job before a runner is interrupted."""
    job_payload["generation_checkpoint"] = checkpoint
    db.patch(
        "publishing_jobs",
        {"id": f"eq.{job_id}", "status": "eq.processing"},
        {"payload": job_payload, "updated_at": iso_utc(now_utc())},
    )


def build_editorial_agent_process_env(base_env: dict[str, str]) -> dict[str, str]:
    """Expose only this workspace's AI keys and podcast identity to editorial agents."""
    allowed = {
        "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP",
        "PYTHONPATH", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
        "GEMINI_API_KEY", "GEMINI_API_KEYS", "GEMINI_TEXT_MODEL",
        "CLOUDFLARE_WORKERS_AI_API_TOKEN", "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID",
        "NVIDIA_NIM_API_KEY", "OPENROUTER_API_KEY", "ZAI_API_KEY",
        "PODCASTI_LOCAL_AI_ENABLED", "PODCASTI_LOCAL_MODEL_CACHE",
        "PODCAST_NAME", "PODCAST_DESCRIPTION", "PODCAST_CATEGORY",
        "PODCAST_LANGUAGE", "PODCAST_COUNTRY", "PODCAST_COVERAGE_REGION",
        "PODCASTI_EDITORIAL_INSTRUCTIONS",
        "PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON", "PODCASTI_JOB_SOURCE",
    }
    return {key: value for key, value in base_env.items() if key in allowed}


def normalize_workspace_metadata_identity(
    metadata: dict[str, Any],
    podcast_name: str,
) -> dict[str, Any]:
    """Enforce the selected workspace show name on generated or restored metadata."""
    normalized = dict(metadata)
    description = str(normalized.get("description") or "").strip()
    description = re.sub(
        r"^\s*contains\s+ai[^\r\n]*(?:\r?\n|$)",
        "",
        description,
        count=1,
        flags=re.IGNORECASE,
    ).strip()
    if description:
        branded = ensure_podcast_name_reference(description, podcast_name)
        normalized["description"] = "contains AI\n\n" + branded
    return normalized


def run_editorial_agent_stage(
    stage: str,
    db: SupabaseRest,
    job_id: str,
    job_payload: dict[str, Any],
    workdir: Path,
    env: dict[str, str],
    minimum_characters: int,
) -> None:
    """Run one account-scoped editorial stage and persist its approved assets."""
    completed = job_payload.get("editorial_agent_stages_completed")
    if not isinstance(completed, list):
        completed = []

    metadata_path = workdir / "output" / "episode" / "youtube_metadata.json"
    metadata_text_path = workdir / "output" / "episode" / "youtube_metadata.txt"
    if stage in completed:
        if stage == "metadata" and isinstance(job_payload.get("editorial_metadata"), dict):
            metadata = normalize_workspace_metadata_identity(
                job_payload["editorial_metadata"],
                str(env.get("PODCAST_NAME") or "Podcasti"),
            )
            job_payload["editorial_metadata"] = metadata
            metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            metadata_text_path.write_text(
                "YOUTUBE TITLE\n" + str(metadata.get("title") or "")
                + "\n\nYOUTUBE DESCRIPTION\n" + str(metadata.get("description") or "")
                + "\n\nYOUTUBE TAGS\n" + ", ".join(metadata.get("tags") or []) + "\n",
                encoding="utf-8",
            )
        print(f"[{stage}] Editorial agent stage already approved; restoring its saved result.", flush=True)
        return

    if stage == "metadata" and isinstance(job_payload.get("editorial_metadata"), dict):
        metadata = normalize_workspace_metadata_identity(
            job_payload["editorial_metadata"],
            str(env.get("PODCAST_NAME") or "Podcasti"),
        )
        job_payload["editorial_metadata"] = metadata
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    story_path = workdir / "output" / "selected_story.json"
    if stage == "research":
        checkpoint = job_payload.get("generation_checkpoint")
        if not isinstance(checkpoint, dict):
            if not story_path.exists():
                raise RuntimeError("Topic Researcher cannot checkpoint a missing selected story.")
            story = json.loads(story_path.read_text(encoding="utf-8"))
            checkpoint = {
                "story": story,
                "sections": [],
                "minimum_narration_characters": minimum_characters,
                "conclusion_completed": False,
                "script_complete": False,
            }
            job_payload["generation_checkpoint"] = checkpoint

        # Every research-stage attempt must be recoverable, including retries
        # that already have an initial story checkpoint from a previous lease.
        # queue_generation_retry() clears this flag after requeueing; restore it
        # before invoking Topic Researcher so another failure is requeued again.
        job_payload["generation_in_progress"] = True
        persist_generation_checkpoint(db, job_id, job_payload, checkpoint)

    print(f"Running Podcasti editorial agent stage: {stage}", flush=True)
    try:
        subprocess.run(
            [sys.executable, "editorial_agents.py", stage],
            cwd=workdir,
            env=build_editorial_agent_process_env(env),
            check=True,
            timeout=165 * 60,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        # Persist accepted editorial changes before the temporary workspace is
        # deleted, so the same job can resume rather than restarting the review.
        if stage == "metadata" and metadata_path.exists():
            try:
                candidate = json.loads(metadata_path.read_text(encoding="utf-8"))
                if isinstance(candidate, dict):
                    candidate = normalize_workspace_metadata_identity(
                        candidate,
                        str(env.get("PODCAST_NAME") or "Podcasti"),
                    )
                    metadata_path.write_text(
                        json.dumps(candidate, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    job_payload["editorial_metadata"] = candidate
                    db.patch(
                        "publishing_jobs",
                        {"id": f"eq.{job_id}", "status": "eq.processing"},
                        {"payload": job_payload, "updated_at": iso_utc(now_utc())},
                    )
            except (OSError, json.JSONDecodeError):
                pass
        if stage in {"script", "final"}:
            current_story = {}
            if story_path.exists():
                candidate = json.loads(story_path.read_text(encoding="utf-8"))
                if isinstance(candidate, dict):
                    current_story = candidate
            checkpoint = read_generation_checkpoint(workdir, current_story, minimum_characters)
            if checkpoint.get("checkpoint_valid"):
                persist_generation_checkpoint(db, job_id, job_payload, checkpoint)
        raise

    if stage == "metadata":
        if not metadata_path.exists():
            raise RuntimeError("Metadata Editor exited without saving reviewed metadata.")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict):
            raise RuntimeError("Metadata Editor saved an invalid metadata object.")
        metadata = normalize_workspace_metadata_identity(
            metadata,
            str(env.get("PODCAST_NAME") or "Podcasti"),
        )
        job_payload["editorial_metadata"] = metadata
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        metadata_text_path.write_text(
            "YOUTUBE TITLE\n" + str(metadata.get("title") or "")
            + "\n\nYOUTUBE DESCRIPTION\n" + str(metadata.get("description") or "")
            + "\n\nYOUTUBE TAGS\n" + ", ".join(metadata.get("tags") or []) + "\n",
            encoding="utf-8",
        )

    completed = list(completed)
    completed.append(stage)
    job_payload["editorial_agent_stages_completed"] = completed

    if stage in {"research", "script", "final"}:
        story = {}
        if story_path.exists():
            candidate = json.loads(story_path.read_text(encoding="utf-8"))
            if isinstance(candidate, dict):
                story = candidate
        checkpoint = read_generation_checkpoint(workdir, story, minimum_characters)
        if stage == "research" and not checkpoint.get("checkpoint_valid"):
            checkpoint.update({
                "story": story,
                "sections": [],
                "minimum_narration_characters": minimum_characters,
                "conclusion_completed": False,
                "script_complete": False,
            })
        persist_generation_checkpoint(db, job_id, job_payload, checkpoint)
    else:
        db.patch(
            "publishing_jobs",
            {"id": f"eq.{job_id}", "status": "eq.processing"},
            {"payload": job_payload, "updated_at": iso_utc(now_utc())},
        )


def read_generation_checkpoint(
    workdir: Path,
    fallback_story: dict[str, Any],
    minimum_characters: int,
) -> dict[str, Any]:
    """Read accepted script sections from the current workspace."""
    story = fallback_story
    story_path = workdir / "output" / "selected_story.json"
    progress_path = workdir / "output" / "episode" / "sections_progress.json"

    if story_path.exists():
        try:
            candidate = json.loads(story_path.read_text(encoding="utf-8"))
            if isinstance(candidate, dict) and candidate.get("title"):
                story = candidate
        except (OSError, json.JSONDecodeError):
            pass

    sections: list[str] = []
    conclusion_completed = False
    checkpoint_valid = False
    progress: dict[str, Any] = {}
    if progress_path.exists():
        try:
            progress = json.loads(progress_path.read_text(encoding="utf-8"))
            if (
                isinstance(progress, dict)
                and progress.get("headline") == story.get("title")
                and isinstance(progress.get("sections"), list)
            ):
                checkpoint_valid = True
                raw_sections = progress["sections"]
                for section in raw_sections:
                    if not isinstance(section, str) or not section.strip():
                        break
                    sections.append(section)
                conclusion_completed = (
                    bool(progress.get("conclusion_completed"))
                    and len(sections) == len(raw_sections)
                )
                saved_target = progress.get("target_narration_characters")
                if saved_target is None:
                    saved_target = progress.get("minimum_required_characters")
                if saved_target is not None:
                    minimum_characters = int(saved_target)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            # save_progress writes the JSON file in place. Ignore a read that
            # happens midway through a write so an older durable checkpoint
            # is never overwritten with an empty or partial one.
            checkpoint_valid = False

    script_path = workdir / "output" / "episode" / "script.md"
    return {
        "story": story,
        "sections": sections,
        "minimum_narration_characters": minimum_characters,
        "minimum_required_narration_characters": int(
            progress.get("minimum_required_characters")
            if isinstance(progress, dict) and progress.get("minimum_required_characters") is not None
            else minimum_characters
        ),
        "maximum_narration_characters": (
            progress.get("maximum_narration_characters")
            if isinstance(progress, dict)
            else None
        ),
        "previous_maximum_narration_characters": int(
            progress.get("previous_maximum_narration_characters") or 0
        ) if isinstance(progress, dict) else 0,
        "conclusion_completed": conclusion_completed,
        "script_complete": bool(checkpoint_valid and script_path.exists() and conclusion_completed),
        "checkpoint_valid": checkpoint_valid,
    }

def restore_generation_checkpoint(workdir: Path, checkpoint: dict[str, Any]) -> dict[str, Any]:
    """Restore the same selected story and accepted sections after a worker restart."""
    story = checkpoint.get("story")
    sections = checkpoint.get("sections")
    if not isinstance(story, dict) or not story.get("title") or not isinstance(sections, list):
        raise RuntimeError("Saved generation checkpoint is incomplete and cannot be resumed.")

    output_dir = workdir / "output"
    episode_dir = output_dir / "episode"
    output_dir.mkdir(parents=True, exist_ok=True)
    episode_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "selected_story.json").write_text(
        json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    narration = "\n\n".join(str(section) for section in sections)
    progress = {
        "headline": story.get("title", ""),
        "completed_sections": len(sections),
        "current_narration_characters": len(narration),
        "minimum_required_characters": int(
            checkpoint.get("minimum_required_narration_characters")
            if checkpoint.get("minimum_required_narration_characters") is not None
            else checkpoint.get("minimum_narration_characters")
            if checkpoint.get("minimum_narration_characters") is not None
            else 5000
        ),
        "target_narration_characters": int(
            checkpoint.get("minimum_narration_characters")
            if checkpoint.get("minimum_narration_characters") is not None
            else 5000
        ),
        "maximum_narration_characters": checkpoint.get("maximum_narration_characters"),
        "sections": sections,
        "conclusion_completed": bool(checkpoint.get("conclusion_completed")),
    }
    if checkpoint.get("previous_maximum_narration_characters"):
        progress["previous_maximum_narration_characters"] = int(
            checkpoint["previous_maximum_narration_characters"]
        )
    (episode_dir / "sections_progress.json").write_text(
        json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return story


def run_script_with_progress_checkpoint(
    db: SupabaseRest,
    job_id: str,
    job_payload: dict[str, Any],
    filename: str,
    workdir: Path,
    env: dict[str, str],
    story: dict[str, Any],
    minimum_characters: int,
    timeout_seconds: int = 165 * 60,
) -> None:
    """Stream script logs and persist accepted sections plus live provider activity."""
    command = [sys.executable, "-u", filename]
    log_path = workdir / "script-generation.log"
    activity_path = workdir / "output" / "episode" / "generation_activity.json"
    started = time_module.monotonic()
    last_checkpoint_signature = None
    last_activity_signature = None

    def sync_progress(force: bool = False) -> None:
        nonlocal last_checkpoint_signature
        checkpoint = read_generation_checkpoint(workdir, story, minimum_characters)
        if not checkpoint.get("checkpoint_valid"):
            return
        signature = (
            checkpoint["story"].get("title"),
            len(checkpoint["sections"]),
            sum(len(section) for section in checkpoint["sections"]),
            checkpoint["conclusion_completed"],
            checkpoint["script_complete"],
        )
        if force or signature != last_checkpoint_signature:
            persist_generation_checkpoint(db, job_id, job_payload, checkpoint)
            last_checkpoint_signature = signature
            print(
                f"Saved generation progress: {len(checkpoint['sections'])} accepted section(s), "
                f"{sum(len(section) for section in checkpoint['sections'])} characters.",
                flush=True,
            )

    def sync_activity(force: bool = False) -> None:
        nonlocal last_activity_signature
        if not activity_path.exists():
            return
        try:
            raw_activity = json.loads(activity_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return
        if not isinstance(raw_activity, dict):
            return
        # Only persist the small, safe status fields authored by the generator.
        activity = {
            key: raw_activity.get(key)
            for key in (
                "phase", "section_number", "attempt", "provider", "message", "updated_at"
            )
        }
        if not isinstance(activity.get("message"), str):
            return
        signature = tuple(activity.get(key) for key in activity)
        if force or signature != last_activity_signature:
            job_payload["generation_activity"] = activity
            db.patch(
                "publishing_jobs",
                {"id": f"eq.{job_id}", "status": "eq.processing"},
                {"payload": job_payload, "updated_at": iso_utc(now_utc())},
            )
            last_activity_signature = signature
            print(f"Generation activity: {activity['message']}", flush=True)

    job_payload["generation_activity"] = {
        "phase": "starting",
        "section_number": None,
        "attempt": None,
        "provider": None,
        "message": "Starting the script generator and restoring its saved sections.",
        "updated_at": iso_utc(now_utc()),
    }
    db.patch(
        "publishing_jobs",
        {"id": f"eq.{job_id}", "status": "eq.processing"},
        {"payload": job_payload, "updated_at": iso_utc(now_utc())},
    )
    sync_progress(force=True)

    output_queue: queue.Queue[str | None] = queue.Queue()

    with log_path.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            command,
            cwd=workdir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        def relay_subprocess_output() -> None:
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    output_queue.put(line)
            finally:
                output_queue.put(None)

        output_thread = threading.Thread(
            target=relay_subprocess_output,
            name=f"podcast-script-output-{job_id[:8]}",
            daemon=True,
        )
        output_thread.start()
        reader_finished = False
        timed_out = False

        try:
            while process.poll() is None or not reader_finished:
                try:
                    line = output_queue.get(timeout=1)
                    if line is None:
                        reader_finished = True
                    else:
                        log_file.write(line)
                        log_file.flush()
                        print(line, end="", flush=True)
                except queue.Empty:
                    pass

                sync_progress()
                sync_activity()

                if (
                    process.poll() is None
                    and not timed_out
                    and time_module.monotonic() - started >= timeout_seconds
                ):
                    timed_out = True
                    print(
                        "Script generation reached its execution deadline; "
                        "stopping this attempt after saving the latest checkpoint.",
                        file=sys.stderr,
                        flush=True,
                    )
                    process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

            process.wait()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            output_thread.join(timeout=10)

        sync_progress(force=True)
        sync_activity(force=True)

    if timed_out:
        raise subprocess.TimeoutExpired(command, timeout_seconds)
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)


def queue_thumbnail_review_retry(
    db: SupabaseRest,
    job_id: str,
    job_payload: dict[str, Any],
    error: BaseException,
) -> None:
    """Requeue a long-running thumbnail review without failing the episode."""
    retry_count = int(job_payload.get("thumbnail_review_retry_count") or 0) + 1
    job_payload["thumbnail_review_retry_count"] = retry_count
    job_payload["thumbnail_review_pending"] = True
    checkpoint = job_payload.get("generation_checkpoint")
    section_count = len(checkpoint.get("sections") or []) if isinstance(checkpoint, dict) else 0
    message = (
        "Thumbnail spelling/artwork review needs more time. The accepted script is saved; "
        "the same episode will resume its review on the next worker cycle."
    )
    job_payload["thumbnail_review_activity"] = {
        "phase": "retry_queued",
        "attempt": retry_count,
        "message": message,
        "updated_at": iso_utc(now_utc()),
    }
    db.patch(
        "publishing_jobs",
        {"id": f"eq.{job_id}", "status": "eq.processing"},
        {
            "status": "queued",
            "updated_at": iso_utc(now_utc()),
            "last_error": (
                f"Thumbnail review has not been approved yet; saved script with "
                f"{section_count} section(s) will be kept. Retry {retry_count}: "
                f"{type(error).__name__}: {error}"
            )[:2000],
            "payload": job_payload,
            "worker_id": None,
            "worker_claimed_at": None,
        },
    )
    print(
        f"Thumbnail review remains unresolved. Job {job_id} was returned to the queue "
        f"with its {section_count} accepted section(s) preserved; retry {retry_count}.",
        flush=True,
    )


def queue_generation_retry(
    db: SupabaseRest,
    job_id: str,
    job_payload: dict[str, Any],
    error: BaseException,
) -> None:
    """Requeue unfinished script generation without creating a failed episode row."""
    retry_count = int(job_payload.get("generation_retry_count") or 0) + 1
    job_payload["generation_retry_count"] = retry_count
    job_payload["generation_in_progress"] = False
    checkpoint = job_payload.get("generation_checkpoint") or {}
    sections = checkpoint.get("sections") if isinstance(checkpoint, dict) else []
    section_count = len(sections) if isinstance(sections, list) else 0
    previous_activity = job_payload.get("generation_activity")
    previous_activity = previous_activity if isinstance(previous_activity, dict) else {}
    previous_message = previous_activity.get("message")
    previous_provider = previous_activity.get("provider")
    previous_section = previous_activity.get("section_number")
    activity_message = (
        f"Generation paused after a bounded attempt. {section_count} accepted "
        "section(s) are saved; the next scheduled worker run will resume this same story."
    )
    if isinstance(previous_message, str) and previous_message:
        activity_message += f" Last attempt: {previous_message}"
    job_payload["generation_activity"] = {
        "phase": "retry_queued",
        "section_number": previous_section if isinstance(previous_section, int) else section_count,
        "attempt": None,
        "provider": previous_provider if isinstance(previous_provider, str) else None,
        "message": activity_message[:500],
        "updated_at": iso_utc(now_utc()),
    }
    db.patch(
        "publishing_jobs",
        {"id": f"eq.{job_id}", "status": "eq.processing"},
        {
            "status": "queued",
            "updated_at": iso_utc(now_utc()),
            "last_error": (
                "Podcast script is incomplete. Its accepted sections are saved and "
                f"will resume automatically. Retry {retry_count}: "
                f"{type(error).__name__}: {error}"
            )[:2000],
            "payload": job_payload,
            "worker_id": None,
            "worker_claimed_at": None,
        },
    )
    print(
        f"Generation remains incomplete. Job {job_id} was returned to the queue with "
        f"{section_count} accepted section(s) saved; the next scheduled worker run "
        "will resume the same story.",
        flush=True,
    )


def run_pipeline(
    db: SupabaseRest,
    owner_id: str,
    settings: dict[str, Any],
    workspace: dict[str, Any],
    job_id: str,
    job_payload: dict[str, Any],
) -> None:
    credentials = load_credentials(db, owner_id)
    verified = connected_providers(db, owner_id)
    if "spreaker" not in verified or not credentials.get("spreaker"):
        raise RuntimeError("Connect and verify Spreaker in API Connections before enabling automation.")
    show_id = (settings.get("spreaker_show_id") or "").strip()
    if not show_id:
        raise RuntimeError("Choose a Spreaker show in API Connections before enabling automation.")

    groq_key = credentials.get("groq", "")
    gemini_keys = parse_gemini_api_keys(credentials.get("gemini", ""))
    gemini_key = gemini_keys[0] if gemini_keys else ""
    openrouter_key = credentials.get("openrouter", "")
    cloudflare_ai_token = ""
    cloudflare_ai_account_id = ""
    cloudflare_bundle = credentials.get("cloudflare_ai", "")
    if cloudflare_bundle:
        try:
            cloudflare_data = json.loads(cloudflare_bundle)
            if isinstance(cloudflare_data, dict):
                cloudflare_ai_token = str(cloudflare_data.get("api_token") or "")
                cloudflare_ai_account_id = str(cloudflare_data.get("account_id") or "")
        except json.JSONDecodeError:
            print(f"[{owner_id}] Saved Cloudflare Workers AI credential is malformed; it will be skipped.", file=sys.stderr, flush=True)
    zai_key = credentials.get("zai", "")
    nvidia_nim_key = credentials.get("nvidia_nim", "")
    has_verified_ai = (
        ("groq" in verified and groq_key)
        or ("gemini" in verified and gemini_keys)
        or ("openrouter" in verified and openrouter_key)
        or ("cloudflare_ai" in verified and cloudflare_ai_token and cloudflare_ai_account_id)
        or ("zai" in verified and zai_key)
        or ("nvidia_nim" in verified and nvidia_nim_key)
        or local_model_runtime_enabled()
    )
    if not has_verified_ai:
        raise RuntimeError(
            "Connect and verify at least one AI provider (Groq, Google Gemini, "
            "OpenRouter, Cloudflare Workers AI, Z.AI, or NVIDIA NIM in API Connections, or install the local Qwen/Gemma runtime."
        )

    workspace_plan = effective_workspace_plan(workspace, now_utc())
    editorial_agent_settings = load_workspace_editorial_agents(db, owner_id, workspace_plan)
    spreaker_token, _ = usable_spreaker_token(db, owner_id, credentials["spreaker"])
    if is_generic_podcast_name(settings.get("podcast_name")):
        selected_show_title = resolve_spreaker_show_title(spreaker_token, show_id)
        settings = dict(settings)
        settings["podcast_name"] = selected_show_title
        try:
            db.patch(
                "workspace_settings",
                {"owner_id": f"eq.{owner_id}"},
                {
                    "podcast_name": selected_show_title,
                    "updated_at": iso_utc(now_utc()),
                },
            )
            print(
                f"[{owner_id}] Replaced the generic podcast-name placeholder with the verified Spreaker show title: {selected_show_title}.",
                flush=True,
            )
        except Exception as exc:
            # Keep this run correctly branded even if the settings write fails.
            print(
                f"[{owner_id}] Could not persist the Spreaker show title ({type(exc).__name__}); "
                "using the verified title for this episode.",
                file=sys.stderr,
                flush=True,
            )
    feeds = workspace_feeds_for_plan(workspace_feeds(db, owner_id), workspace_plan)
    if not feeds:
        raise RuntimeError("Add and enable at least one source feed for this podcast.")
    ad_slots = workspace_ad_slots(db, owner_id)

    history = covered_history(db, owner_id)
    (
        minimum_narration_characters,
        minimum_required_narration_characters,
        maximum_narration_characters,
    ) = workspace_narration_limits(settings, workspace_plan)

    config = {
        "rss_feeds": feeds,
        "news_coverage_region": str(settings.get("news_coverage_region") or "global"),
        "editorial_instructions": str(settings.get("editorial_instructions") or "").strip()[:4000],
        "max_story_age_hours": 24,
        "minimum_narration_characters": minimum_narration_characters,
        "minimum_required_narration_characters": minimum_required_narration_characters,
        "maximum_narration_characters": maximum_narration_characters,
        "tts_enabled": True,
        "timezone": settings.get("timezone") or workspace.get("timezone") or "Africa/Nairobi",
        "max_episodes_per_run": 1,
        "skip_previously_covered_stories": True,
    }

    with tempfile.TemporaryDirectory(prefix=f"podcast-{owner_id[:8]}-") as temp:
        workdir = Path(temp)
        for filename in (*SCRIPT_FILES, *SUPPORT_FILES):
            shutil.copy2(ROOT / filename, workdir / filename)
        (workdir / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        (workdir / "covered_stories.json").write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")

        # Only this workspace's verified provider credentials enter the pipeline.
        env = build_workspace_process_env(
            os.environ,
            settings=settings,
            workspace_plan=workspace_plan,
            groq_key=groq_key,
            gemini_key=gemini_key,
            verified_providers=verified,
            spreaker_token=spreaker_token,
            show_id=show_id,
            ad_slots=ad_slots,
            openrouter_key=openrouter_key,
            cloudflare_ai_token=cloudflare_ai_token,
            cloudflare_ai_account_id=cloudflare_ai_account_id,
            zai_key=zai_key,
            nvidia_nim_key=nvidia_nim_key,
            gemini_keys=gemini_keys,
            editorial_agent_settings=editorial_agent_settings,
        )

        # Editorial subprocesses receive only this account's reviewer settings and AI keys.
        env["PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON"] = json.dumps(editorial_agent_settings)
        env["PODCASTI_JOB_SOURCE"] = str(job_payload.get("source") or "workspace_schedule")

        generation_checkpoint = job_payload.get("generation_checkpoint")
        if not isinstance(generation_checkpoint, dict):
            generation_checkpoint = None

        if generation_checkpoint:
            generation_checkpoint = rebase_generation_checkpoint_limits(
                generation_checkpoint,
                minimum_narration_characters,
                minimum_required_narration_characters,
                maximum_narration_characters,
            )
            job_payload["generation_checkpoint"] = generation_checkpoint
            config["minimum_narration_characters"] = minimum_narration_characters
            config["minimum_required_narration_characters"] = minimum_required_narration_characters
            config["maximum_narration_characters"] = maximum_narration_characters
            story = restore_generation_checkpoint(workdir, generation_checkpoint)
            promotion_reason = promotional_story_reason(story)
            if promotion_reason:
                accepted_count = len(generation_checkpoint.get("sections") or [])
                print(
                    f"[{owner_id}] Rejecting the saved story because it is promotional "
                    f"({promotion_reason}); discarding {accepted_count} saved section(s) "
                    "and fetching a different editorial story.",
                    file=sys.stderr,
                    flush=True,
                )
                # A checkpoint can pre-date the promotional-content filter. Do not
                # resume narration from an ad/affiliate item after this deployment.
                job_payload.pop("generation_checkpoint", None)
                job_payload.pop("generation_in_progress", None)
                job_payload.pop("generation_retry_count", None)
                job_payload.pop("editorial_agent_stages_completed", None)
                job_payload.pop("editorial_metadata", None)
                job_payload["generation_activity"] = {
                    "phase": "selecting_story",
                    "section_number": None,
                    "attempt": None,
                    "provider": None,
                    "message": "A promotional source was rejected; selecting a new editorial story.",
                    "updated_at": iso_utc(now_utc()),
                }
                db.patch(
                    "publishing_jobs",
                    {"id": f"eq.{job_id}", "status": "eq.processing"},
                    {"payload": job_payload, "updated_at": iso_utc(now_utc())},
                )
                shutil.rmtree(workdir / "output", ignore_errors=True)
                generation_checkpoint = None
                story = None
            else:
                print(
                    f"[{owner_id}] Resuming the same selected story from "
                    f"{len(generation_checkpoint.get('sections') or [])} saved section(s).",
                    flush=True,
                )
        else:
            story = None

        for filename in SCRIPT_FILES:
            if filename == "fetch_news.py" and generation_checkpoint:
                print(
                    f"[{owner_id}] Skipping source fetch; restoring the original selected story.",
                    flush=True,
                )
                run_editorial_agent_stage(
                    "research", db, job_id, job_payload, workdir, env,
                    minimum_narration_characters,
                )
                continue

            print(f"[{owner_id}] Running {filename}", flush=True)

            if filename == "generate_script.py":
                story_path_for_script = workdir / "output" / "selected_story.json"
                if not story_path_for_script.exists():
                    raise RuntimeError("The selected story was not saved before script generation.")
                if story is None:
                    story = json.loads(story_path_for_script.read_text(encoding="utf-8"))
                    episode_workdir = workdir / "output" / "episode"
                    episode_workdir.mkdir(parents=True, exist_ok=True)
                    progress_path = episode_workdir / "sections_progress.json"
                    if not progress_path.exists():
                        progress_path.write_text(
                            json.dumps({
                                "headline": story.get("title", ""),
                                "completed_sections": 0,
                                "current_narration_characters": 0,
                                "minimum_required_characters": minimum_narration_characters,
                                "sections": [],
                                "conclusion_completed": False,
                            }, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                    checkpoint = read_generation_checkpoint(
                        workdir, story, minimum_narration_characters
                    )
                    persist_generation_checkpoint(db, job_id, job_payload, checkpoint)

                job_payload["generation_in_progress"] = True
                persist_generation_checkpoint(
                    db,
                    job_id,
                    job_payload,
                    job_payload.get("generation_checkpoint") or read_generation_checkpoint(
                        workdir, story, minimum_narration_characters
                    ),
                )

                generation_error = None
                for generation_cycle in range(1, 4):
                    print(
                        f"[{owner_id}] Script completion attempt {generation_cycle} of 3.",
                        flush=True,
                    )
                    try:
                        run_script_with_progress_checkpoint(
                            db,
                            job_id,
                            job_payload,
                            filename,
                            workdir,
                            env,
                            story,
                            minimum_narration_characters,
                        )
                        generation_error = None
                        break
                    except subprocess.TimeoutExpired as exc:
                        generation_error = exc
                        print(
                            f"[{owner_id}] Script generation reached its execution limit. "
                            "Its accepted sections are saved for the next worker run.",
                            file=sys.stderr,
                            flush=True,
                        )
                        break
                    except subprocess.CalledProcessError as exc:
                        generation_error = exc
                        print(
                            f"[{owner_id}] Script generation attempt {generation_cycle} failed; "
                            "accepted sections remain checkpointed.",
                            file=sys.stderr,
                            flush=True,
                        )
                        if generation_cycle < 3:
                            time_module.sleep(10 * generation_cycle)

                if generation_error is not None:
                    job_payload["generation_in_progress"] = True
                    raise RuntimeError(
                        "Script generation is still incomplete after three recovery attempts."
                    ) from generation_error

                completed_checkpoint = read_generation_checkpoint(
                    workdir, story, minimum_narration_characters
                )
                if not completed_checkpoint.get("script_complete"):
                    raise RuntimeError(
                        "Script generator exited without a complete saved script and conclusion."
                    )
                completed_checkpoint["script_complete"] = True
                job_payload["generation_checkpoint"] = completed_checkpoint
                # Keep the text-generation recovery flag active until the
                # metadata file is also generated successfully.
                persist_generation_checkpoint(
                    db, job_id, job_payload, completed_checkpoint
                )
                print(
                    f"[{owner_id}] Complete script saved with "
                    f"{len(completed_checkpoint['sections'])} accepted sections.",
                    flush=True,
                )
                continue

            script_env = (
                build_thumbnail_agent_process_env(env)
                if filename == "generate_thumbnail.py"
                else env
            )
            try:
                subprocess.run(
                    [sys.executable, filename],
                    cwd=workdir,
                    env=script_env,
                    check=True,
                    timeout=165 * 60,
                )
            except subprocess.TimeoutExpired as exc:
                if filename == "generate_thumbnail.py":
                    raise ThumbnailReviewRetryError(
                        "Thumbnail reviewer did not reach approval within the worker execution window."
                    ) from exc
                raise

            if filename == "fetch_news.py":
                # Start a durable checkpoint before optional agents run so a
                # reviewer rejection never turns a valid episode into a failed job.
                run_editorial_agent_stage(
                    "research", db, job_id, job_payload, workdir, env,
                    minimum_narration_characters,
                )

            if filename == "clean_script.py":
                run_editorial_agent_stage(
                    "script", db, job_id, job_payload, workdir, env,
                    minimum_narration_characters,
                )

            if filename == "generate_metadata.py":
                metadata_checkpoint_path = workdir / "output" / "episode" / "youtube_metadata.json"
                if not metadata_checkpoint_path.exists():
                    raise RuntimeError(
                        "Metadata generation exited without saving the required episode metadata."
                    )
                run_editorial_agent_stage(
                    "metadata", db, job_id, job_payload, workdir, env,
                    minimum_narration_characters,
                )

            if filename == "generate_thumbnail.py":
                # Thumbnail title proofreading may correct the final metadata
                # title. Persist that exact value so retries cannot restore
                # the pre-proofread title from the metadata-editor checkpoint.
                thumbnail_metadata_path = workdir / "output" / "episode" / "youtube_metadata.json"
                if thumbnail_metadata_path.exists():
                    job_payload["editorial_metadata"] = json.loads(
                        thumbnail_metadata_path.read_text(encoding="utf-8")
                    )
                completed_agent_stages = job_payload.get("editorial_agent_stages_completed")
                if isinstance(completed_agent_stages, list) and "final" in completed_agent_stages:
                    # Thumbnail generation can alter the title on a later
                    # recovery attempt, so the final gate must re-check it.
                    job_payload["editorial_agent_stages_completed"] = [
                        item for item in completed_agent_stages if item != "final"
                    ]
                db.patch(
                    "publishing_jobs",
                    {"id": f"eq.{job_id}", "status": "eq.processing"},
                    {"payload": job_payload, "updated_at": iso_utc(now_utc())},
                )
                run_editorial_agent_stage(
                    "final", db, job_id, job_payload, workdir, env,
                    minimum_narration_characters,
                )
                job_payload["generation_in_progress"] = False
                checkpoint = read_generation_checkpoint(
                    workdir, story or {}, minimum_narration_characters
                )
                persist_generation_checkpoint(db, job_id, job_payload, checkpoint)

        story_path = workdir / "output" / "selected_story.json"
        metadata_path = workdir / "output" / "episode" / "youtube_metadata.json"
        result_path = workdir / "output" / "episode" / "spreaker_upload.json"
        if not story_path.exists() or not metadata_path.exists() or not result_path.exists():
            raise RuntimeError("Episode pipeline ended without all required output records.")

        story = json.loads(story_path.read_text(encoding="utf-8"))
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        result = json.loads(result_path.read_text(encoding="utf-8"))
        result_status = result.get("status")
        if result_status not in {"published", "review_required"}:
            raise RuntimeError(f"Spreaker upload did not finish successfully (status: {result_status}).")

        published = result_status == "published"
        source_data = {
            "story_id": story.get("story_id"),
            "url": story.get("url"),
            "title": story.get("title"),
            "source": story.get("source"),
            "published_at": story.get("published_at"),
            "worker_job_id": job_id,
            "spreaker_status": result_status,
            "advertising_markers": result.get("details", {}).get("advertising_markers", {}),
        }
        episode = {
            "owner_id": owner_id,
            "title": metadata.get("title") or story.get("title") or "Sports news episode",
            "description": metadata.get("description") or "",
            "status": "published" if published else "draft",
            "spreaker_episode_id": str(result.get("episode_id") or ""),
            "source_data": source_data,
            "generated_at": iso_utc(now_utc()),
            "published_at": iso_utc(now_utc()) if published else None,
            "updated_at": iso_utc(now_utc()),
        }
        # Spreaker has already accepted the upload/publish request. Record
        # a recovery checkpoint on the job before saving the Episodes row.
        # If Supabase times out while writing the episode, the next worker run
        # can finish the database save without generating or publishing again.
        job_payload.pop("generation_checkpoint", None)
        job_payload.pop("generation_in_progress", None)
        job_payload.pop("generation_retry_count", None)
        job_payload["generation_activity"] = {
            "phase": "episode_ready",
            "section_number": None,
            "attempt": None,
            "provider": None,
            "message": "The episode is ready and its Spreaker result is saved.",
            "updated_at": iso_utc(now_utc()),
        }
        saved_payload = checkpoint_published_episode(db, job_id, job_payload, episode)
        job_payload.clear()
        job_payload.update(saved_payload)
        save_worker_episode(db, episode, job_id)
        print(f"[{owner_id}] Episode completed: {episode['title']} ({episode['status']})", flush=True)


def process_publish_job(db: SupabaseRest, job: dict[str, Any]) -> None:
    owner_id = job["owner_id"]
    payload = job.get("payload") or {}
    episode_id = payload.get("episode_id")
    if not episode_id:
        raise RuntimeError("Publish job is missing episode_id.")

    episode_rows = db.select(
        "episodes",
        select="id,status,spreaker_episode_id",
        id=f"eq.{episode_id}",
        owner_id=f"eq.{owner_id}",
        limit="1",
    )
    if not episode_rows:
        raise RuntimeError("The episode does not belong to this workspace.")
    episode = episode_rows[0]
    if episode.get("status") == "published":
        return
    if episode.get("status") not in {"draft", "queued"}:
        raise RuntimeError("Only an unpublished draft can be published.")
    spreaker_episode_id = episode.get("spreaker_episode_id")
    if not spreaker_episode_id:
        raise RuntimeError("The episode is missing its Spreaker episode ID.")

    credentials = load_credentials(db, owner_id)
    if "spreaker" not in connected_providers(db, owner_id) or not credentials.get("spreaker"):
        raise RuntimeError("Connect and verify Spreaker again before publishing this episode.")
    token, _ = usable_spreaker_token(db, owner_id, credentials["spreaker"])
    published_at = now_utc().strftime("%Y-%m-%d %H:%M:%S")
    response = requests.post(
        f"https://api.spreaker.com/v2/episodes/{spreaker_episode_id}",
        headers={"Authorization": f"Bearer {token}"},
        data={"published_at": published_at},
        timeout=(20, 120),
    )
    if not response.ok:
        raise RuntimeError(f"Spreaker refused to publish the episode (HTTP {response.status_code}).")

    db.patch(
        "episodes",
        {"id": f"eq.{episode_id}", "owner_id": f"eq.{owner_id}"},
        {"status": "published", "published_at": iso_utc(now_utc()), "updated_at": iso_utc(now_utc())},
    )


def process_thumbnail_repair_job(db: SupabaseRest, job: dict[str, Any]) -> None:
    """Regenerate only the thumbnail for an existing Spreaker episode."""
    owner_id = str(job.get("owner_id") or "")
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    episode_id = str(payload.get("episode_id") or "").strip()
    if not owner_id or not episode_id:
        raise RuntimeError("Thumbnail repair job is missing its workspace or episode ID.")

    episode_rows = db.select(
        "episodes",
        select="id,title,description,status,spreaker_episode_id,source_data",
        id=f"eq.{episode_id}",
        owner_id=f"eq.{owner_id}",
        limit="1",
    )
    if not episode_rows:
        raise RuntimeError("The episode does not belong to this workspace.")
    episode = episode_rows[0]
    spreaker_episode_id = str(episode.get("spreaker_episode_id") or "").strip()
    if not re.fullmatch(r"\d{1,32}", spreaker_episode_id):
        raise RuntimeError("This episode has no valid Spreaker episode ID, so its thumbnail cannot be replaced.")

    workspace_rows = db.select(
        "workspaces",
        select="plan,subscription_status,subscription_expires_at",
        owner_id=f"eq.{owner_id}",
        limit="1",
    )
    if not workspace_rows:
        raise RuntimeError("Workspace access could not be verified for thumbnail repair.")
    workspace = workspace_rows[0]
    plan = effective_workspace_plan(workspace, now_utc())
    if plan not in {"admin", "lifetime"}:
        raise RuntimeError("Quick thumbnail repair is available only to Admin and permanent Lifetime accounts.")

    credentials = load_credentials(db, owner_id)
    verified = connected_providers(db, owner_id)
    if "spreaker" not in verified or not credentials.get("spreaker"):
        raise RuntimeError("Reconnect this workspace's Spreaker account before repairing its thumbnail.")
    token, _ = usable_spreaker_token(db, owner_id, credentials["spreaker"])

    settings_rows = db.select(
        "workspace_settings",
        select="category",
        owner_id=f"eq.{owner_id}",
        limit="1",
    )
    settings = settings_rows[0] if settings_rows else {}
    category = str(settings.get("category") or "General").strip() or "General"
    title = " ".join(str(episode.get("title") or "").split())[:240]
    if not title:
        raise RuntimeError("The saved episode title is missing, so a replacement thumbnail cannot be composed.")

    cloudflare_token = ""
    cloudflare_account_id = ""
    cloudflare_bundle = credentials.get("cloudflare_ai", "")
    if "cloudflare_ai" in verified and cloudflare_bundle:
        try:
            cloudflare_data = json.loads(cloudflare_bundle)
            if isinstance(cloudflare_data, dict):
                cloudflare_token = str(cloudflare_data.get("api_token") or "")
                cloudflare_account_id = str(cloudflare_data.get("account_id") or "")
        except json.JSONDecodeError:
            print(
                f"[{owner_id}] Saved Cloudflare Workers AI credential is malformed; "
                "the thumbnail generator will use its text-free local fallback.",
                file=sys.stderr,
                flush=True,
            )

    with tempfile.TemporaryDirectory(prefix=f"podcasti-thumbnail-repair-{episode_id[:8]}-") as temporary:
        workdir = Path(temporary)
        output_dir = workdir / "output" / "episode"
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "generate_thumbnail.py", workdir / "generate_thumbnail.py")
        (output_dir / "youtube_metadata.json").write_text(
            json.dumps({"title": title}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # Repair the artwork only. Do not run title proofreading, audio creation,
        # metadata generation, script generation, or any episode publishing step.
        image_env = {
            "PATH": os.getenv("PATH", ""),
            "HOME": os.getenv("HOME", ""),
            "LANG": os.getenv("LANG", "C.UTF-8"),
            "LC_ALL": os.getenv("LC_ALL", "C.UTF-8"),
            "TMPDIR": os.getenv("TMPDIR", "/tmp"),
            "OMP_NUM_THREADS": "2",
            "MKL_NUM_THREADS": "2",
            "OPENBLAS_NUM_THREADS": "2",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": cloudflare_token,
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": cloudflare_account_id,
            "PODCAST_CATEGORY": category,
            "PODCASTI_THUMBNAIL_REVIEWER_ENABLED": "false",
        }
        print(
            f"[{owner_id}] Regenerating artwork only for Spreaker episode {spreaker_episode_id}.",
            flush=True,
        )
        subprocess.run(
            [sys.executable, "generate_thumbnail.py"],
            cwd=workdir,
            env=image_env,
            check=True,
            timeout=12 * 60,
        )

        thumbnail_path = output_dir / "thumbnail.jpg"
        if not thumbnail_path.is_file() or thumbnail_path.stat().st_size == 0:
            raise RuntimeError("Thumbnail generator did not save a replacement JPEG.")
        if thumbnail_path.stat().st_size > 5 * 1024 * 1024:
            raise RuntimeError("Replacement thumbnail exceeds Spreaker's five-megabyte image limit.")
        from PIL import Image
        with Image.open(thumbnail_path) as image:
            image.verify()
        with Image.open(thumbnail_path) as image:
            if image.format != "JPEG" or image.size != (1400, 1400):
                raise RuntimeError("Replacement thumbnail must be a valid 1400 by 1400 JPEG.")

        with thumbnail_path.open("rb") as image_file:
            response = requests.post(
                f"https://api.spreaker.com/v2/episodes/{spreaker_episode_id}",
                headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": "Podcasti-Thumbnail-Repair/1.0",
                },
                files={"image_file": ("thumbnail.jpg", image_file, "image/jpeg")},
                timeout=(30, 120),
            )
        if not response.ok:
            raise RuntimeError(
                f"Spreaker refused the replacement thumbnail (HTTP {response.status_code})."
            )

        try:
            thumbnail_info = json.loads(
                (output_dir / "thumbnail.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            thumbnail_info = {}

    source_data = episode.get("source_data")
    source_data = dict(source_data) if isinstance(source_data, dict) else {}
    source_data["thumbnail_repair"] = {
        "status": "succeeded",
        "repaired_at": iso_utc(now_utc()),
        "provider": thumbnail_info.get("provider"),
        "review_status": (thumbnail_info.get("review") or {}).get("status")
            if isinstance(thumbnail_info.get("review"), dict) else None,
    }
    db.patch(
        "episodes",
        {"id": f"eq.{episode_id}", "owner_id": f"eq.{owner_id}"},
        {"source_data": source_data, "updated_at": iso_utc(now_utc())},
    )
    print(
        f"[{owner_id}] Replacement thumbnail uploaded to existing Spreaker episode "
        f"{spreaker_episode_id}. Audio, script and episode status were not changed.",
        flush=True,
    )


# A pipeline subprocess is allowed up to 165 minutes. Four hours gives it
# additional shutdown/checkpoint time before treating its lease as abandoned.
STALE_PROCESSING_TIMEOUT = timedelta(hours=4)


def requeue_stale_processing_jobs(db: SupabaseRest, current: datetime | None = None) -> int:
    """Return abandoned processing jobs to the queue after their lease expires."""
    now = current or now_utc()
    cutoff = iso_utc(now - STALE_PROCESSING_TIMEOUT)
    stale = db.select(
        "publishing_jobs",
        select="id,updated_at,payload",
        status="eq.processing",
        updated_at=f"lt.{cutoff}",
        limit="100",
    )
    requeued = 0
    for job in stale:
        # Compare the observed timestamp as a lightweight lease CAS. If another
        # worker refreshed the job after our SELECT, this PATCH affects no row.
        # This also recovers durable post-Spreaker checkpoints, but only after
        # the previous worker's four-hour lease has expired.
        released = db.patch(
            "publishing_jobs",
            {
                "id": f"eq.{job['id']}",
                "status": "eq.processing",
                "updated_at": f"eq.{job['updated_at']}",
            },
            {
                "status": "queued",
                "updated_at": iso_utc(now),
                "last_error": "Recovered an expired worker lease. The saved checkpoint, if present, will be resumed safely.",
                "worker_id": None,
                "worker_claimed_at": None,
            },
        )
        if released:
            requeued += 1
            print(f"Requeued abandoned worker job {job['id']}.", flush=True)
    return requeued

def current_worker_id(*, required: bool = False) -> str:
    """Return the stable identity shared by the claim and processing steps."""
    configured = os.getenv("PODCASTI_WORKER_ID", "").strip()
    if configured:
        if len(configured) > 200:
            raise RuntimeError("PODCASTI_WORKER_ID must be 200 characters or fewer.")
        return configured
    if required:
        raise RuntimeError("PODCASTI_WORKER_ID must be set before claiming a worker job.")
    return f"local-{uuid.uuid4()}"


def claim_next_publishing_job(db: SupabaseRest, worker_id: str) -> dict[str, Any] | None:
    """Atomically claim one queued job, or resume this worker's current claim."""
    if not worker_id or len(worker_id) > 200:
        raise ValueError("A valid worker ID is required to claim a publishing job.")
    rows = db.rpc(
        "claim_next_publishing_job",
        {"p_worker_id": worker_id},
    )
    if not rows:
        return None
    if not isinstance(rows, list) or not isinstance(rows[0], dict):
        raise RuntimeError("Supabase returned an invalid worker job claim.")
    return rows[0]


def process_queued_jobs(db: SupabaseRest, worker_id: str):
    """Keep claiming distinct jobs until the queue is empty or a job needs a later retry."""
    requeue_stale_processing_jobs(db)

    while True:
        job = claim_next_publishing_job(db, worker_id)
        if job is None:
            break

        job_id = job["id"]
        owner_id = job["owner_id"]
        payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
        recovery_episode = payload.get("recovery_episode")
        recovery_stage = payload.get("worker_stage") in {"spreaker_published", "spreaker_review_ready"}
        is_recovery = recovery_stage and isinstance(recovery_episode, dict)

        try:
            if is_recovery:
                print(
                    f"[{owner_id}] Recovering the saved Spreaker result for job {job_id}; "
                    "the podcast will not be generated or uploaded again.",
                    flush=True,
                )
                save_worker_episode(db, recovery_episode, job_id)
                mark_job(db, job_id, "completed")
                print(
                    f"[{owner_id}] Recovered published episode {recovery_episode.get('spreaker_episode_id')}.",
                    flush=True,
                )
                continue

            if job["job_type"] == "publish_episode":
                process_publish_job(db, job)
            elif job["job_type"] == "repair_thumbnail":
                process_thumbnail_repair_job(db, job)
            elif job["job_type"] == "generate_episode":
                workspace_rows = db.select(
                    "workspaces",
                    select="owner_id,plan,daily_episode_limit,monthly_episode_limit,subscription_status,subscription_expires_at,timezone",
                    owner_id=f"eq.{owner_id}",
                    limit="1",
                )
                settings_rows = db.select(
                    "workspace_settings",
                    select="*",
                    owner_id=f"eq.{owner_id}",
                    limit="1",
                )
                if not workspace_rows or not settings_rows:
                    raise RuntimeError("Workspace settings were not found.")
                workspace, settings = workspace_rows[0], settings_rows[0]
                current = now_utc()
                plan = effective_workspace_plan(workspace, current)
                is_manual = payload.get("source") == "manual"

                if plan == "free" and has_lifetime_episode(db, owner_id):
                    mark_job(db, job_id, "cancelled", "The one free lifetime episode has already been used. Upgrade to continue.")
                    print(f"[{owner_id}] Cancelled job {job_id}: the one free lifetime episode was already used.", flush=True)
                    continue

                if not is_manual and plan not in {"pro", "admin"}:
                    mark_job(db, job_id, "cancelled", "Scheduled automation requires an active paid subscription.")
                    print(f"[{owner_id}] Cancelled scheduled job {job_id}: no active paid plan.", flush=True)
                    continue

                if plan != "admin":
                    limit, monthly_limit = workspace_episode_limits(workspace, plan)
                    used_today = daily_episode_count(db, owner_id, settings, workspace, current)
                    if used_today >= limit:
                        mark_job(db, job_id, "cancelled", f"Daily episode allowance reached ({used_today}/{limit}).")
                        print(f"[{owner_id}] Cancelled queued job {job_id}: daily episode allowance reached ({used_today}/{limit}).", flush=True)
                        continue

                    used_30_days = rolling_episode_count(db, owner_id, current)
                    if used_30_days >= monthly_limit:
                        mark_job(db, job_id, "cancelled", f"Rolling 30-day episode allowance reached ({used_30_days}/{monthly_limit}).")
                        print(f"[{owner_id}] Cancelled queued job {job_id}: 30-day episode allowance reached ({used_30_days}/{monthly_limit}).", flush=True)
                        continue

                run_pipeline(db, owner_id, settings, workspace, job_id, payload)
            else:
                raise RuntimeError("Unsupported publishing job type.")

            mark_job(db, job_id, "completed")
        except Exception as exc:
            if isinstance(exc, ThumbnailReviewRetryError):
                queue_thumbnail_review_retry(db, job_id, payload, exc)
                # Preserve the same episode and allow a later worker lease to
                # resume the reviewer. Do not create a failed episode record.
                return
            print(f"Job {job_id} failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            # If Spreaker has confirmed an episode, never mark the job failed
            # or re-run generation. Re-queue the checkpoint for DB-only recovery.
            if payload.get("worker_stage") in {"spreaker_published", "spreaker_review_ready"} and isinstance(payload.get("recovery_episode"), dict):
                mark_job(
                    db,
                    job_id,
                    "queued",
                    f"Spreaker completed the episode; database finalization will be retried: {exc}",
                )
                print(
                    f"[{owner_id}] Spreaker succeeded; job {job_id} queued for database-only recovery.",
                    flush=True,
                )
                # Do not immediately reclaim a just-requeued recovery job.
                return

            # If the checkpoint update may have timed out after Postgres committed it,
            # read the job before deciding whether this was a real generation failure.
            try:
                current = db.select(
                    "publishing_jobs",
                    select="payload",
                    id=f"eq.{job_id}",
                    limit="1",
                )
                current_payload = current[0].get("payload") if current and isinstance(current[0].get("payload"), dict) else {}
            except Exception:
                current_payload = {}

            if current_payload.get("worker_stage") in {"spreaker_published", "spreaker_review_ready"} and isinstance(current_payload.get("recovery_episode"), dict):
                mark_job(
                    db,
                    job_id,
                    "queued",
                    f"Spreaker completed the episode; database finalization will be retried: {exc}",
                )
                print(
                    f"[{owner_id}] Spreaker checkpoint recovered after a database response error; job queued for finalization.",
                    flush=True,
                )
                return

            if (
                job.get("job_type") == "generate_episode"
                and payload.get("generation_in_progress")
                and isinstance(payload.get("generation_checkpoint"), dict)
            ):
                queue_generation_retry(db, job_id, payload, exc)
                # Keep the existing retry cadence: an incomplete job is resumed
                # by the next worker cycle, not re-run continuously in this slot.
                return

            mark_job(db, job_id, "failed", str(exc))
            if job.get("job_type") == "generate_episode":
                failure_episode = {
                    "owner_id": owner_id,
                    "title": "Episode generation failed",
                    "description": str(exc)[:1000],
                    "status": "failed",
                    "source_data": {"worker_job_id": job_id},
                }
                try:
                    save_worker_episode(db, failure_episode, job_id)
                except Exception as save_error:
                    print(
                        f"Could not save failure detail for job {job_id}: {type(save_error).__name__}: {save_error}",
                        file=sys.stderr,
                        flush=True,
                    )

def enqueue_due_workspaces(db: SupabaseRest):
    current = now_utc()
    workspaces = db.select(
        "workspaces",
        select="owner_id,plan,daily_episode_limit,monthly_episode_limit,subscription_status,subscription_expires_at,timezone",
        limit="1000",
    )
    for workspace in workspaces:
        owner_id = workspace.get("owner_id")
        if not owner_id:
            continue
        settings_rows = db.select(
            "workspace_settings",
            select="*",
            owner_id=f"eq.{owner_id}",
            limit="1",
        )
        if not settings_rows:
            continue
        settings = settings_rows[0]
        plan = effective_workspace_plan(workspace, current)
        # Free workspaces can use one lifetime episode but never receive
        # recurring jobs, even if an older settings row still says enabled.
        if plan not in {"pro", "admin"} or not settings.get("automation_enabled", False):
            continue
        due_slot = due_schedule_slot(settings, workspace, current)
        if due_slot is None:
            continue
        if plan != "admin":
            limit = max(1, int(workspace.get("daily_episode_limit") or 6))
            used_today = daily_episode_count(db, owner_id, settings, workspace, current)
            used_30_days = rolling_episode_count(db, owner_id, current)
            monthly_limit = max(1, int(workspace.get("monthly_episode_limit") or 180))
            if used_today >= limit:
                print(f"[{owner_id}] Daily episode limit reached ({used_today}/{limit}); skipping.", flush=True)
                continue
            if used_30_days >= monthly_limit:
                print(f"[{owner_id}] Rolling 30-day episode limit reached ({used_30_days}/{monthly_limit}); skipping.", flush=True)
                continue
        create_schedule_job(db, owner_id, due_slot)
        print(f"[{owner_id}] Scheduled generation job for {iso_utc(due_slot)}.", flush=True)


def check_pending_work() -> bool:
    """Claim the first job for this matrix slot before installing heavy dependencies."""
    if len(CREDENTIAL_ENCRYPTION_KEY) != 32:
        raise RuntimeError("CREDENTIAL_ENCRYPTION_KEY must decode to exactly 32 bytes.")
    worker_id = current_worker_id(required=True)
    db = SupabaseRest()
    enqueue_due_workspaces(db)
    requeue_stale_processing_jobs(db)
    job = claim_next_publishing_job(db, worker_id)
    if job:
        print(
            f"Worker slot claimed job {job.get('id')} for workspace {job.get('owner_id')}.",
            flush=True,
        )
    return job is not None


def report_pending_work_status() -> None:
    """Print only the boolean consumed by GitHub Actions; keep diagnostics on stderr."""
    # The scheduled-slot scan may log newly created jobs. Those messages must
    # not be mixed with the machine-readable value written to GITHUB_OUTPUT.
    with redirect_stdout(sys.stderr):
        has_work = check_pending_work()
    print("true" if has_work else "false", flush=True)


def main():
    if len(CREDENTIAL_ENCRYPTION_KEY) != 32:
        raise RuntimeError("CREDENTIAL_ENCRYPTION_KEY must decode to exactly 32 bytes.")
    db = SupabaseRest()
    worker_id = current_worker_id()
    enqueue_due_workspaces(db)
    process_queued_jobs(db, worker_id)
    print(f"Multi-workspace podcast worker slot {worker_id} finished.", flush=True)


if __name__ == "__main__":
    try:
        if "--check-pending" in sys.argv:
            report_pending_work_status()
        else:
            main()
    except Exception as exc:
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
