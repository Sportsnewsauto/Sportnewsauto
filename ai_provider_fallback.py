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


OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_FREE_MODELS = (
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
)
OPENROUTER_MAX_ATTEMPTS = 2


class OpenRouterError(RuntimeError):
    """A safe, non-secret-bearing OpenRouter request failure."""


def _status_code(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) or getattr(exc, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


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
                    "models": list(OPENROUTER_FREE_MODELS),
                    "messages": [{"role": "user", "content": current_prompt}],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "reasoning": {"enabled": False},
                },
                timeout=180,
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
