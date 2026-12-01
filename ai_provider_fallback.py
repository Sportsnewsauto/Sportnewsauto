"""OpenRouter fallback using explicitly free, open-weight Nemotron models.

This module deliberately calls only :free model variants. It does not fall
back to paid models and does not require an OpenRouter credit balance.
"""
from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace
from typing import Iterable

import requests


# Provider health is scoped to one Python process (one episode script or metadata run).
# A quota/auth failure disables that provider for remaining sections, rather than
# hammering it again for every newly generated section.
RUN_DISABLED_PROVIDERS: set[str] = set()
SUPPORTED_PROVIDER_NAMES = frozenset({"groq", "gemini", "openrouter", "cloudflare_ai", "zai", "nvidia_nim", "local_qwen3_4b", "local_gemma4_e4b", "local_qwen3_8b"})


def disable_provider_for_run(provider: str) -> None:
    name = str(provider).strip().casefold()
    if name in SUPPORTED_PROVIDER_NAMES:
        RUN_DISABLED_PROVIDERS.add(name)


def provider_enabled_for_run(provider: str) -> bool:
    name = str(provider).strip().casefold()
    return name in SUPPORTED_PROVIDER_NAMES and name not in RUN_DISABLED_PROVIDERS


OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_FREE_ROUTER_MODEL = "openrouter/free"
OPENROUTER_MAX_ATTEMPTS = 2
AI_PROVIDER_REQUEST_TIMEOUT = (15, 120)


class OpenRouterError(RuntimeError):
    """A safe, non-secret-bearing OpenRouter request failure."""


def _status_code(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = (
        getattr(response, "status_code", None)
        or getattr(exc, "status_code", None)
        or getattr(exc, "code", None)
    )
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def is_provider_quota_error(exc: BaseException) -> bool:
    """Identify exhausted quotas/rate limits that should trigger provider failover immediately."""
    status = _status_code(exc)
    if status == 429:
        return True

    code = getattr(exc, "code", None)
    try:
        if code is not None and int(code) == 429:
            return True
    except (TypeError, ValueError):
        pass

    message = f"{type(exc).__name__}: {exc} {code or ''}".upper()
    quota_markers = (
        "RESOURCE_EXHAUSTED",
        "QUOTA_EXCEEDED",
        "QUOTA EXCEEDED",
        "RATE_LIMIT",
        "RATE LIMIT",
        "TOO MANY REQUESTS",
        "DAILY LIMIT",
        "REQUESTS PER MINUTE",
        "FREE TIER LIMIT",
    )
    return any(marker in message for marker in quota_markers)


def _is_retryable(exc: BaseException) -> bool:
    status = _status_code(exc)
    if status is not None:
        return status in (408, 409, 425) or 500 <= status <= 599
    return isinstance(
        exc,
        (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ),
    )


def _extract_text(payload: dict) -> str:
    error = payload.get("error")
    if error:
        raise OpenRouterError("OpenRouter returned an API error.")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise OpenRouterError("OpenRouter returned no completion choices.")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        content = "".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
        )
    if not isinstance(content, str) or not content.strip():
        raise OpenRouterError("OpenRouter returned an empty completion.")
    return content.strip()


def _parse_json_object(content: str, required_fields: Iterable[str]) -> dict:
    text = content.strip()
    text = re.sub(r"\A```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*\Z", "", text)

    candidates = [text]
    first = text.find("{")
    last = text.rfind("}")
    if first >= 0 and last > first:
        candidates.append(text[first:last + 1])

    parsed = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            break
        except json.JSONDecodeError:
            continue

    if not isinstance(parsed, dict):
        raise OpenRouterError("OpenRouter did not return a valid JSON object.")

    missing = [field for field in required_fields if field not in parsed]
    if missing:
        raise OpenRouterError("OpenRouter metadata response is missing required fields.")
    return parsed


def generate_openrouter_content(
    prompt: str,
    api_key: str,
    *,
    temperature: float = 0.55,
    max_tokens: int = 3500,
    required_json_fields: tuple[str, ...] | None = None,
):
    """Return a text response or a validated JSON object from free models only."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise OpenRouterError("OpenRouter API key is not configured.")

    current_prompt = prompt
    last_error: BaseException | None = None

    for attempt in range(1, OPENROUTER_MAX_ATTEMPTS + 1):
        try:
            response = requests.post(
                OPENROUTER_CHAT_COMPLETIONS_URL,
                headers={
                    "Authorization": f"Bearer {api_key.strip()}",
                    "Content-Type": "application/json",
                    "X-Title": "Podcasti",
                },
                json={
                    "model": OPENROUTER_FREE_ROUTER_MODEL,
                    "messages": [{"role": "user", "content": current_prompt}],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "reasoning": {"enabled": False},
                },
                timeout=AI_PROVIDER_REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
            content = _extract_text(payload)

            if required_json_fields is not None:
                try:
                    return _parse_json_object(content, required_json_fields)
                except OpenRouterError:
                    if attempt >= OPENROUTER_MAX_ATTEMPTS:
                        raise
                    current_prompt += (
                        "\n\nFORMAT CORRECTION: Return one valid JSON object only. "
                        "Include every required key exactly as requested. Do not "
                        "include markdown fences or commentary."
                    )
                    time.sleep(2)
                    continue

            return SimpleNamespace(text=content)

        except requests.exceptions.HTTPError as exc:
            last_error = exc
            status = _status_code(exc)
            # A 429 can be the free-account daily allowance. Retrying wastes
            # free requests, so stop; OpenRouter already performs model/provider
            # failover inside this single request.
            if status == 429:
                raise OpenRouterError(
                    "OpenRouter free-tier rate limit reached (HTTP 429)."
                ) from None
            if status in (400, 401, 403, 404, 405, 410, 422):
                raise OpenRouterError(
                    f"OpenRouter rejected the request or API key (HTTP {status})."
                ) from None
            if attempt >= OPENROUTER_MAX_ATTEMPTS or not _is_retryable(exc):
                raise OpenRouterError(
                    f"OpenRouter request failed (HTTP {status or 'unknown'})."
                ) from None

        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError) as exc:
            last_error = exc
            if attempt >= OPENROUTER_MAX_ATTEMPTS:
                raise OpenRouterError("OpenRouter could not be reached after a retry.") from None

        except OpenRouterError as exc:
            last_error = exc
            if attempt >= OPENROUTER_MAX_ATTEMPTS:
                raise

        except (ValueError, KeyError, TypeError) as exc:
            last_error = exc
            if attempt >= OPENROUTER_MAX_ATTEMPTS:
                raise OpenRouterError("OpenRouter returned an unreadable response.") from None

        time.sleep(2)

    raise OpenRouterError("OpenRouter generation failed.") from last_error


CLOUDFLARE_WORKERS_AI_MODEL = "@cf/google/gemma-4-26b-a4b-it"
CLOUDFLARE_WORKERS_AI_CHAT_URL = (
    "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
)
ZAI_MODEL = "glm-4.7-flash"
ZAI_CHAT_COMPLETIONS_URL = "https://api.z.ai/api/paas/v4/chat/completions"
FREE_PROVIDER_MAX_ATTEMPTS = 2


class FreeProviderError(RuntimeError):
    """A safe, non-secret-bearing error from a free AI provider."""


def _generate_openai_compatible_content(
    provider_name: str,
    url: str,
    api_key: str,
    model: str,
    prompt: str,
    *,
    temperature: float,
    max_tokens: int,
    required_json_fields: tuple[str, ...] | None = None,
):
    """Call a fixed free model through an OpenAI-compatible chat endpoint."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise FreeProviderError(f"{provider_name} API key is not configured.")

    current_prompt = prompt
    for attempt in range(1, FREE_PROVIDER_MAX_ATTEMPTS + 1):
        try:
            response = requests.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key.strip()}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": current_prompt}],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "stream": False,
                    **({"reasoning_effort": "low"} if provider_name == "NVIDIA NIM" else {}),
                },
                timeout=AI_PROVIDER_REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
            content = _extract_text(payload)
            if required_json_fields is not None:
                try:
                    return _parse_json_object(content, required_json_fields)
                except OpenRouterError:
                    if attempt >= FREE_PROVIDER_MAX_ATTEMPTS:
                        raise FreeProviderError(
                            f"{provider_name} did not return valid required JSON."
                        ) from None
                    current_prompt += (
                        "\n\nFORMAT CORRECTION: Return one valid JSON object only. "
                        "Include every required key exactly as requested. Do not "
                        "include markdown fences or commentary."
                    )
                    time.sleep(2)
                    continue
            return SimpleNamespace(text=content)

        except requests.exceptions.HTTPError as exc:
            status = _status_code(exc)
            # Do not waste free quota by retrying a rate-limit response.
            if status == 429:
                raise FreeProviderError(
                    f"{provider_name} rate limit reached (HTTP 429)."
                ) from None
            if status in (400, 401, 403, 404, 405, 410, 422):
                raise FreeProviderError(
                    f"{provider_name} rejected the request or credential (HTTP {status})."
                ) from None
            if attempt >= FREE_PROVIDER_MAX_ATTEMPTS or not _is_retryable(exc):
                raise FreeProviderError(
                    f"{provider_name} request failed (HTTP {status or 'unknown'})."
                ) from None

        except (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ):
            if attempt >= FREE_PROVIDER_MAX_ATTEMPTS:
                raise FreeProviderError(
                    f"{provider_name} could not be reached after a retry."
                ) from None

        except FreeProviderError:
            raise
        except (ValueError, KeyError, TypeError, OpenRouterError):
            if attempt >= FREE_PROVIDER_MAX_ATTEMPTS:
                raise FreeProviderError(
                    f"{provider_name} returned an unreadable or incomplete response."
                ) from None

        time.sleep(2)

    raise FreeProviderError(f"{provider_name} generation failed.")


def generate_cloudflare_workers_ai_content(
    prompt: str,
    api_token: str,
    account_id: str,
    *,
    temperature: float = 0.55,
    max_tokens: int = 3500,
    required_json_fields: tuple[str, ...] | None = None,
):
    """Generate content through Cloudflare Workers AI's Gemma 4 26B A4B model."""
    if not isinstance(account_id, str) or not account_id.strip():
        raise FreeProviderError("Cloudflare Workers AI Account ID is not configured.")
    if not re.fullmatch(r"[a-fA-F0-9]{32}", account_id.strip()):
        raise FreeProviderError("Cloudflare Workers AI Account ID is invalid.")
    url = CLOUDFLARE_WORKERS_AI_CHAT_URL.format(account_id=account_id.strip())
    return _generate_openai_compatible_content(
        "Cloudflare Workers AI",
        url,
        api_token,
        CLOUDFLARE_WORKERS_AI_MODEL,
        prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        required_json_fields=required_json_fields,
    )


def generate_zai_content(
    prompt: str,
    api_key: str,
    *,
    temperature: float = 0.55,
    max_tokens: int = 3500,
    required_json_fields: tuple[str, ...] | None = None,
):
    """Generate content through Z.AI's free GLM-4.7-Flash model."""
    return _generate_openai_compatible_content(
        "Z.AI",
        ZAI_CHAT_COMPLETIONS_URL,
        api_key,
        ZAI_MODEL,
        prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        required_json_fields=required_json_fields,
    )



NVIDIA_NIM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
NVIDIA_NIM_CHAT_COMPLETIONS_URL = "https://integrate.api.nvidia.com/v1/chat/completions"


def generate_nvidia_nim_content(
    prompt: str,
    api_key: str,
    *,
    temperature: float = 0.55,
    max_tokens: int = 3500,
    required_json_fields: tuple[str, ...] | None = None,
):
    """Call NVIDIA's explicitly free prototype endpoint with a fixed open-weight model."""
    return _generate_openai_compatible_content(
        "NVIDIA NIM",
        NVIDIA_NIM_CHAT_COMPLETIONS_URL,
        api_key,
        NVIDIA_NIM_MODEL,
        prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        required_json_fields=required_json_fields,
    )


def parse_gemini_api_keys(primary_key: str | None = None, serialized_keys: str | None = None) -> list[str]:
    """Read legacy single-key credentials or an encrypted JSON bundle of Gemini keys."""
    keys: list[str] = []
    for raw in (serialized_keys, primary_key):
        if not isinstance(raw, str) or not raw.strip():
            continue
        candidate = raw.strip()
        try:
            parsed = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = None

        values = None
        if isinstance(parsed, dict) and isinstance(parsed.get("api_keys"), list):
            values = parsed["api_keys"]
        elif isinstance(parsed, list):
            values = parsed
        if values is None:
            values = [candidate]

        for value in values:
            if isinstance(value, str):
                value = value.strip()
                if value and value not in keys:
                    keys.append(value)
    return keys


def _gemini_key_error_is_permanent(exc: BaseException) -> bool:
    status = _status_code(exc)
    if status in (400, 401, 403, 404, 405, 410, 422):
        return True
    message = f"{type(exc).__name__}: {exc}".upper()
    return any(marker in message for marker in (
        "API KEY NOT VALID", "INVALID API KEY", "API_KEY_INVALID",
        "UNAUTHENTICATED", "PERMISSION_DENIED", "PERMISSION DENIED",
        "FORBIDDEN", "UNAUTHORIZED", "MODEL NOT FOUND", "INVALID MODEL",
        "UNSUPPORTED MODEL", "NOT_FOUND",
    ))


def generate_gemini_content(
    prompt: str,
    api_keys: list[str],
    *,
    model: str,
    temperature: float = 0.55,
    max_output_tokens: int = 3500,
    response_mime_type: str | None = None,
    max_attempts_per_key: int = 2,
    key_number_offset: int = 0,
):
    """Try Gemini keys in order, rotating on quota, authentication, and key-specific failures."""
    from google import genai
    from google.genai import types

    keys = list(dict.fromkeys(key.strip() for key in api_keys if isinstance(key, str) and key.strip()))
    if not keys:
        raise RuntimeError("No Gemini API keys are configured.")

    last_error: BaseException | None = None
    for key_number, api_key in enumerate(keys, start=1 + max(0, int(key_number_offset))):
        try:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=120_000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        except Exception as exc:
            last_error = exc
            print(
                f"Gemini key {key_number} could not initialize a client "
                f"({type(exc).__name__}); trying the next saved key.",
                flush=True,
            )
            continue

        for attempt in range(1, max_attempts_per_key + 1):
            try:
                config_args = {
                    "temperature": temperature,
                    "max_output_tokens": max_output_tokens,
                }
                if response_mime_type:
                    config_args["response_mime_type"] = response_mime_type
                print(
                    f"Gemini request started for key slot {key_number} "
                    "with a 120-second request deadline.",
                    flush=True,
                )
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config_args),
                )
                content = getattr(response, "text", None)
                if not isinstance(content, str) or not content.strip():
                    raise RuntimeError("Gemini returned an empty response.")
                return SimpleNamespace(text=content.strip(), key_number=key_number)
            except Exception as exc:
                last_error = exc
                if is_provider_quota_error(exc) or _gemini_key_error_is_permanent(exc):
                    print(
                        f"Gemini key {key_number} is unavailable for this request "
                        f"({type(exc).__name__}); rotating to the next saved Gemini key.",
                        flush=True,
                    )
                    break
                if not _is_retryable(exc):
                    print(
                        f"Gemini key {key_number} could not complete this request "
                        f"({type(exc).__name__}); trying the next saved Gemini key.",
                        flush=True,
                    )
                    break
                if attempt >= max_attempts_per_key:
                    print(
                        f"Gemini key {key_number} remained temporarily unavailable; "
                        "trying the next saved Gemini key.",
                        flush=True,
                    )
                    break
                delay = min(30, 5 * (2 ** (attempt - 1)))
                print(
                    f"Gemini temporary failure for key {key_number} "
                    f"(attempt {attempt}/{max_attempts_per_key}); retrying in {delay}s.",
                    flush=True,
                )
                time.sleep(delay)

    if last_error is not None:
        raise last_error
    raise RuntimeError("All configured Gemini API keys failed.")
